"""Command line entry point."""

import json
import os
import re
import sys
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
from inspect import Parameter, Signature, signature
from pathlib import Path
from typing import Annotated, Any

import httpx
import typer

from n8n_agent_backtest.extract import Skip, extract_trajectory, observe
from n8n_agent_backtest.extract.tools import Observation
from n8n_agent_backtest.n8n_api import ApiError, N8nClient
from n8n_agent_backtest.replay import (
    ReplayError,
    Run,
    Sources,
    Target,
    load_trajectories,
    questions,
    read_skips,
    send,
)
from n8n_agent_backtest.report.build import (
    ReportError,
    build,
    console_lines,
    grades_below,
    read_prices,
    write,
)
from n8n_agent_backtest.schema import Message, Trajectory
from n8n_agent_backtest.snapshot import (
    SNAPSHOTS,
    SnapshotError,
    read_index,
    snapshot_dir,
    take_snapshot,
)

app = typer.Typer(
    help="Replay recorded n8n AI Agent decisions against another prompt or model.",
    no_args_is_help=True,
    add_completion=False,
)

EXIT_BELOW = 1
EXIT_USAGE = 2
EXIT_NOTHING_TO_REPLAY = 3
EXIT_INTERRUPTED = 130
TRAJECTORIES = Path(".backtest") / "trajectories"


@app.callback()
def main() -> None:
    # A Windows console or pipe may lack characters such as emoji.
    sys.stdout.reconfigure(errors="backslashreplace")


class Status(StrEnum):
    """Statuses of executions that no longer change."""

    success = "success"
    error = "error"
    crashed = "crashed"
    canceled = "canceled"


class Failure(typer.Exit):
    """Ends a command with a message, which the local page shows too."""

    def __init__(self, message: str) -> None:
        super().__init__(EXIT_USAGE)
        self.message = message


def _fail(message: str) -> Failure:
    typer.echo(f"error: {message}", err=True)
    return Failure(message)


def _iso_time(value: str) -> str:
    try:
        moment = datetime.fromisoformat(value)
    except ValueError as error:
        raise typer.BadParameter(f"{value!r} is not an ISO 8601 date or time") from error
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _base_url(value: str) -> str:
    try:
        url = httpx.URL(value)
    except httpx.InvalidURL as error:
        raise typer.BadParameter(str(error)) from error
    if url.scheme not in ("http", "https") or not url.host:
        raise typer.BadParameter("give a full URL, for example https://n8n.example.com")
    return value


def _endpoint(value: str | None) -> str | None:
    if value is None:
        return None
    url = httpx.URL(_base_url(value))
    # The address is stored with the run, so it must not contain a key.
    if url.userinfo or url.query:
        raise typer.BadParameter("give the address only, and the key with --api-key-env")
    return value.rstrip("/")


def _run_id(value: str | None) -> str | None:
    if value is not None and not re.fullmatch(r"[\w-]+", value):
        raise typer.BadParameter("a run id has only letters, digits, _ and -")
    return value


def _workflow_id(value: str) -> str:
    # The id becomes a folder name.
    if not re.fullmatch(r"[\w-]+", value):
        raise typer.BadParameter("a workflow id has only letters, digits, _ and -")
    return value


@app.command()
def snapshot(
    url: Annotated[str, typer.Option(callback=_base_url, help="Address of the n8n instance.")],
    workflow: Annotated[str, typer.Option(callback=_workflow_id, help="Workflow id.")],
    since: Annotated[
        str | None, typer.Option(parser=_iso_time, metavar="ISO", help="Started after. UTC.")
    ] = None,
    until: Annotated[
        str | None, typer.Option(parser=_iso_time, metavar="ISO", help="Started before. UTC.")
    ] = None,
    status: Annotated[Status, typer.Option(help="Execution status.")] = Status.success,
    limit: Annotated[int, typer.Option(min=1, help="Newest executions to look at.")] = 200,
    reveal: Annotated[
        bool, typer.Option("--reveal", help="Ask for redacted data. Needs execution:reveal.")
    ] = False,
    allow_large: Annotated[
        bool, typer.Option("--allow-large", help="Fetch executions above the size limit.")
    ] = False,
) -> None:
    """Download executions. The API key comes from N8N_API_KEY."""
    api_key = os.environ.get("N8N_API_KEY")
    if not api_key:
        raise _fail("set the environment variable N8N_API_KEY")
    filters = {"workflowId": workflow, "status": status.value}
    if since:
        filters["startedAfter"] = since
    if until:
        filters["startedBefore"] = until
    folder = snapshot_dir(url, workflow)
    try:
        with N8nClient(url, api_key) as client:
            counts = take_snapshot(client, folder, filters, limit, reveal, allow_large)
    except (ApiError, OSError, SnapshotError) as error:
        raise _fail(str(error)) from error
    typer.echo(f"stored {counts['stored']}, already known {counts['known']} in {folder}")
    for reason, option in (("redacted", "--reveal"), ("too_large", "--allow-large")):
        if counts[reason]:
            typer.echo(f"skipped, {reason}: {counts[reason]} (see {option})")


@app.command()
def extract(
    workflow: Annotated[str, typer.Option(callback=_workflow_id, help="Workflow id.")],
) -> None:
    """Rebuild what the model saw and did."""
    try:
        counts = _extract(workflow)
    except (OSError, SnapshotError) as error:
        raise _fail(str(error)) from error
    grades = [f"{grade}: {counts.pop(grade, 0)}" for grade in ("exact", "approx")]
    typer.echo(", ".join(grades))
    if counts:
        typer.echo("skipped " + ", ".join(f"{r}: {n}" for r, n in sorted(counts.items())))
    if grades == ["exact: 0", "approx: 0"]:
        raise typer.Exit(EXIT_NOTHING_TO_REPLAY)


def _extract(workflow: str) -> Counter[str]:
    """Write the trajectories. Return the counts of each grade and skip reason."""
    folders = [f for f in SNAPSHOTS.glob(f"*/{workflow}") if f.is_dir()]
    if not folders:
        raise _fail(f"no snapshot of workflow {workflow} in {SNAPSHOTS}, run snapshot first")
    counts: Counter[str] = Counter()
    for folder in folders:
        target = TRAJECTORIES / folder.relative_to(SNAPSHOTS)
        target.mkdir(parents=True, exist_ok=True)
        paths = sorted(folder.glob("*.json"), key=lambda p: (len(p.stem), p.stem))
        index = read_index(folder)
        observed = _observe_all(paths)
        # These executions have no snapshot file.
        skips = [
            {"id": i, "reason": reason, "detail": "skipped by snapshot"}
            for i, reason in index.items()
            if reason and not (folder / f"{i}.json").is_file()
        ]
        counts.update(skip["reason"] for skip in skips)
        written = set()
        for path in paths:
            try:
                trajectory = extract_trajectory(_read_snapshot(path), observed)
            except Skip as skip:
                skips.append({"id": path.stem, "reason": skip.reason, "detail": skip.detail})
                counts[skip.reason] += 1
            else:
                text = trajectory.model_dump_json(indent=2)
                (target / path.name).write_text(text, encoding="utf-8")
                written.add(path.name)
                counts[trajectory.fidelity] += 1
        for old in target.glob("*.json"):
            if old.name not in written:
                old.unlink()
        lines = "".join(json.dumps(skip) + "\n" for skip in skips)
        (target / "skips.jsonl").write_text(lines, encoding="utf-8")
    return counts


def _observe_all(paths: list[Path]) -> list[Observation]:
    """Collect tool arguments first, so that one execution can use the calls of another."""
    observed = []
    for path in paths:
        try:
            observed += observe(_read_snapshot(path))
        except Skip:
            continue
    return observed


def _read_snapshot(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, RecursionError) as error:
        raise Skip("missing_run_data", f"unreadable snapshot file: {error}") from error


@app.command()
def inspect(execution_id: str) -> None:
    """Show one rebuilt trajectory. Ids can repeat between n8n instances, so show every match."""
    found, skipped = 0, 0
    for path in sorted(TRAJECTORIES.glob("*/*/*.json")):
        if path.stem == execution_id:
            typer.echo(path.parent.relative_to(TRAJECTORIES).as_posix())
            _show(Trajectory.model_validate_json(path.read_text(encoding="utf-8")))
            found += 1
    for path in sorted(TRAJECTORIES.glob("*/*/skips.jsonl")):
        for skip in map(json.loads, path.read_text(encoding="utf-8").splitlines()):
            if skip["id"] == execution_id:
                typer.echo(path.parent.relative_to(TRAJECTORIES).as_posix())
                typer.echo(f"skipped, {skip['reason']}: {skip['detail']}")
                skipped += 1
    if not found:
        if skipped:
            raise typer.Exit(EXIT_NOTHING_TO_REPLAY)
        raise _fail(f"execution {execution_id} is not in {TRAJECTORIES}, run extract first")


def _show(t: Trajectory) -> None:
    typer.echo(f"execution {t.execution_id}, {t.agent_node} {t.agent_type_version}")
    typer.echo(f"model {t.recorded_model}, started {t.started_at.isoformat()}")
    typer.echo(f"fidelity {t.fidelity}")
    for note in t.fidelity_notes:
        typer.echo(f"  note: {note}")
    typer.echo("tools: " + (", ".join(tool.name for tool in t.tools) or "none"))
    shown = 0
    for step in t.steps:
        typer.echo(f"\nstep {step.index}")
        for message in step.context[shown:]:
            _show_message(message.role, message)
        shown = len(step.context)
        _show_message("answer", step.expected)


def _show_message(label: str, message: Message) -> None:
    if message.content is not None:
        typer.echo(f"  {label}: {message.content}")
    for call in message.tool_calls:
        typer.echo(f"  {label}: {call.name}({json.dumps(call.arguments, ensure_ascii=False)})")


@app.command()
def replay(
    workflow: Annotated[str, typer.Option(callback=_workflow_id, help="Workflow id.")],
    model: Annotated[str, typer.Option(help="Model to ask.")],
    base_url: Annotated[
        str, typer.Option(callback=_endpoint, help="OpenAI-compatible address, ends with /v1.")
    ],
    api_key_env: Annotated[
        str | None, typer.Option(metavar="VAR", help="Environment variable with the API key.")
    ] = None,
    system_prompt: Annotated[
        Path | None, typer.Option(metavar="FILE", help="Text that replaces the system message.")
    ] = None,
    repeats: Annotated[int, typer.Option(min=1, help="Times to ask each question.")] = 1,
    seed: Annotated[int | None, typer.Option(help="Seed to send with each request.")] = None,
    include_approx: Annotated[
        bool, typer.Option("--include-approx", help="Also use trajectories graded approx.")
    ] = False,
    baseline_model: Annotated[
        str | None, typer.Option(help="The recorded model, to measure the noise floor.")
    ] = None,
    baseline_base_url: Annotated[
        str | None, typer.Option(callback=_endpoint, help="Address of the baseline model.")
    ] = None,
    baseline_repeats: Annotated[
        int | None, typer.Option(min=1, help="Times to ask the baseline. Default 1.")
    ] = None,
    baseline_api_key_env: Annotated[
        str | None,
        typer.Option(
            metavar="VAR",
            help="Variable with its API key. Default: --api-key-env if the address is the same.",
        ),
    ] = None,
    max_steps: Annotated[int, typer.Option(min=1, help="Most requests to send.")] = 500,
    concurrency: Annotated[int, typer.Option(min=1, help="Requests at the same time.")] = 4,
    run_id: Annotated[
        str | None,
        typer.Option(callback=_run_id, help="Resume this run. Repeat its other options."),
    ] = None,
) -> str:
    """Ask another model the same questions."""
    arguments = _stored(locals())
    targets, config = _plan(arguments)
    if config["system_prompt"] and "{{" in config["system_prompt"]:
        typer.echo(f"note: {{{{ }}}} in {system_prompt} is sent as it is, n8n does not evaluate it")
    current = None
    try:
        current = found = Run.resume(run_id, config) if run_id else None
        if found:
            sources = found.sources()
        else:
            sources, config["extraction"] = _replayable(workflow, include_approx)
        answered = found.answered() if found else set()
        asked = [q for q in questions(sources, targets) if q.key not in answered]
        typer.echo(f"{len(asked)} requests")
        if len(asked) > max_steps:
            raise _fail("that is more than --max-steps allows, nothing was sent")
        current = found or Run.create(config, sources)
        typer.echo(f"run {current.folder.name} in {current.folder}")
        again = f"repeat the command with --run-id {current.folder.name} to send the missing ones"
        try:
            counts = send(current, asked, seed, concurrency)
        except KeyboardInterrupt:
            typer.echo(f"interrupted, {again}", err=True)
            raise typer.Exit(EXIT_INTERRUPTED) from None
        except (OSError, ReplayError) as error:
            raise ReplayError(f"{error}\n{again}") from error
    except (OSError, ReplayError) as error:
        raise _fail(str(error)) from error
    finally:
        if current:
            current.close()
    typer.echo(f"{counts['answered']} answered, {counts['failed']} failed")
    if counts["failed"]:
        typer.echo(f"see results.jsonl for the errors, or {again}", err=True)
        if not counts["answered"] and not answered:
            raise typer.Exit(EXIT_USAGE)
    return current.folder.name


def _stored(options: dict[str, Any]) -> dict[str, Any]:
    """Return the options of replay in the form that config.json has."""
    return {k: str(v) if isinstance(v, Path) else v for k, v in options.items() if k != "run_id"}


def _plan(arguments: dict[str, Any]) -> tuple[list[Target], dict[str, Any]]:
    """Check the options of replay. Return the models to ask, and what the run stores."""
    a = arguments
    if (a["baseline_model"] is None) != (a["baseline_base_url"] is None):
        raise _fail("give --baseline-model and --baseline-base-url together")
    if a["baseline_model"] is None and (a["baseline_repeats"] or a["baseline_api_key_env"]):
        raise _fail("the baseline options need --baseline-model")
    prompt = _read_prompt(Path(a["system_prompt"])) if a["system_prompt"] else None
    key = _key(a["api_key_env"])
    targets = [Target("candidate", a["model"], a["base_url"], a["repeats"], key, prompt)]
    config = {
        "endpoint_host": httpx.URL(a["base_url"]).netloc.decode(),
        "baseline_endpoint_host": None,
        "arguments": arguments,
        "system_prompt": prompt,
    }
    if a["baseline_model"]:
        baseline_key = _key(a["baseline_api_key_env"])
        if a["baseline_api_key_env"] is None and a["baseline_base_url"] == a["base_url"]:
            baseline_key = key
        repeats = a["baseline_repeats"] or 1
        targets.append(
            Target("baseline", a["baseline_model"], a["baseline_base_url"], repeats, baseline_key)
        )
        config["baseline_endpoint_host"] = httpx.URL(a["baseline_base_url"]).netloc.decode()
    return targets, config


def _replayable(workflow: str, include_approx: bool) -> tuple[Sources, dict]:
    """Return the trajectories to use, and counts of everything that extract found."""
    folders = sorted(f for f in TRAJECTORIES.glob(f"*/{workflow}") if f.is_dir())
    if not folders:
        raise _fail(f"no trajectories of workflow {workflow}, run extract first")
    sources = load_trajectories(folders)
    used = [(s, t) for s, t in sources if include_approx or t.fidelity == "exact"]
    if left_out := len(sources) - len(used):
        typer.echo(f"left out, graded approx: {left_out} (see --include-approx)")
    if not used:
        typer.echo("nothing to replay", err=True)
        raise typer.Exit(EXIT_NOTHING_TO_REPLAY)
    grades = Counter(t.fidelity for _, t in sources)
    skips = Counter(skip["reason"] for folder in folders for skip in read_skips(folder))
    return used, {
        "exact": grades["exact"],
        "approx": grades["approx"],
        "skipped": dict(sorted(skips.items())),
    }


def _key(variable: str | None) -> str | None:
    if variable is None:
        return None
    # A key that was read from a file can end with a line end.
    if not (key := os.environ.get(variable, "").strip()):
        raise _fail(f"set the environment variable {variable}")
    if not (key.isascii() and key.isprintable()):
        raise _fail(f"the key in {variable} has characters that a header cannot contain")
    return key


def _read_prompt(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8-sig").rstrip("\n")
    except (OSError, UnicodeDecodeError) as error:
        raise _fail(f"cannot read {path}: {error}") from error
    if not text.strip():
        raise _fail(f"{path} is empty")
    return text


class ArgsCompare(StrEnum):
    strict = "strict"
    loose = "loose"


@app.command()
def report(
    run_id: Annotated[str, typer.Argument(callback=_run_id, help="Run to report on.")],
    args_compare: Annotated[
        ArgsCompare, typer.Option(help="loose ignores case and outer whitespace of texts.")
    ] = ArgsCompare.strict,
    fail_under: Annotated[
        float | None,
        typer.Option(
            min=0, max=1, help="Exit with code 1 if step agreement of a grade is below this share."
        ),
    ] = None,
    prices: Annotated[
        Path | None, typer.Option(metavar="FILE", help="YAML file with prices per million tokens.")
    ] = None,
    no_content: Annotated[
        bool, typer.Option("--no-content", help="Leave texts and argument values out of the HTML.")
    ] = False,
) -> None:
    """Count the changed decisions."""
    try:
        price_list = read_prices(prices) if prices else None
        opened = Run.open(run_id)
        try:
            built = build(opened, args_compare == ArgsCompare.loose, price_list)
            paths = write(opened.folder, built, not no_content)
        finally:
            opened.close()
    except (OSError, ReplayError, ReportError) as error:
        raise _fail(str(error)) from error
    for line in (*console_lines(built.data), *map(str, paths)):
        typer.echo(line)
    if fail_under is not None and (below := grades_below(built.data, fail_under)):
        typer.echo(f"below --fail-under {fail_under}: {', '.join(below)}", err=True)
        raise typer.Exit(EXIT_BELOW)


def _with_options_of(*commands: Callable) -> Callable[[Callable], Callable]:
    """Give a command the options of others. Of two with the same name, the first one counts."""

    def decorate(function: Callable) -> Callable:
        options: dict[str, Parameter] = {}
        for command in commands:
            for name, option in signature(command).parameters.items():
                options.setdefault(name, option.replace(kind=Parameter.KEYWORD_ONLY))
        function.__signature__ = Signature(list(options.values()))
        function.__annotations__ = {name: o.annotation for name, o in options.items()}
        return function

    return decorate


@app.command()
@_with_options_of(snapshot, extract, replay, report)
def run(**options: Any) -> None:
    """Snapshot, extract, replay and report in one call."""

    def of(command: Callable) -> dict[str, Any]:
        return {name: options[name] for name in signature(command).parameters}

    # Find mistakes before the download and before the first request to a model.
    _, config = _plan(_stored(of(replay)))
    try:
        if options["prices"]:
            read_prices(options["prices"])
        if options["run_id"]:
            Run.resume(options["run_id"], config).close()
    except (OSError, ReplayError, ReportError) as error:
        raise _fail(str(error)) from error

    snapshot(**of(snapshot))
    extract(**of(extract))
    run_id = replay(**of(replay))
    report(**{**of(report), "run_id": run_id})


@app.command()
def ui(
    port: Annotated[int, typer.Option(min=0, max=65535, help="Port. 0 takes a free one.")] = 8765,
    no_browser: Annotated[
        bool, typer.Option("--no-browser", help="Only print the address.")
    ] = False,
) -> None:
    """Open a page on this computer that does the work of run."""
    from n8n_agent_backtest import ui as page

    try:
        server = page.make_server(port)
    except OSError as error:
        raise _fail(f"cannot use port {port}, give another one with --port: {error}") from error
    typer.echo(f"The page is at {server.address}")
    typer.echo(f"Files are stored in {Path('.backtest').absolute()}")
    typer.echo("Press Ctrl+C to stop.")
    page.serve(server, open_browser=not no_browser)


if __name__ == "__main__":
    app()
