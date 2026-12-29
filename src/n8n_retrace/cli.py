"""Command line entry point."""

import json
import os
import re
import sys
from collections import Counter
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import httpx
import typer

from n8n_retrace.extract import Skip, extract_trajectory, observe
from n8n_retrace.n8n_api import ApiError, N8nClient
from n8n_retrace.schema import Message, Trajectory
from n8n_retrace.snapshot import SNAPSHOTS, snapshot_dir, take_snapshot

app = typer.Typer(
    help="Replay recorded n8n AI Agent decisions against another prompt or model.",
    no_args_is_help=True,
    add_completion=False,
)

EXIT_USAGE = 2
EXIT_NOTHING_TO_REPLAY = 3
TRAJECTORIES = Path(".retrace") / "trajectories"


@app.callback()
def main() -> None:
    # A Windows console or pipe may lack characters such as emoji.
    sys.stdout.reconfigure(errors="backslashreplace")


def _stub(name: str) -> None:
    typer.echo(f"{name}: not implemented", err=True)
    raise typer.Exit(EXIT_USAGE)


class Status(StrEnum):
    """Statuses of executions that no longer change."""

    success = "success"
    error = "error"
    crashed = "crashed"
    canceled = "canceled"


def _fail(message: str) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(EXIT_USAGE)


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
    except ApiError as error:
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
    folders = [f for f in SNAPSHOTS.glob(f"*/{workflow}") if f.is_dir()]
    if not folders:
        raise _fail(f"no snapshot of workflow {workflow} in {SNAPSHOTS}, run snapshot first")
    counts: Counter[str] = Counter()
    for folder in folders:
        target = TRAJECTORIES / folder.relative_to(SNAPSHOTS)
        target.mkdir(parents=True, exist_ok=True)
        paths = sorted(folder.glob("*.json"), key=lambda p: (len(p.stem), p.stem))
        observed = _observe_all(paths)
        skips, written = [], set()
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
    grades = [f"{grade}: {counts.pop(grade, 0)}" for grade in ("exact", "approx")]
    typer.echo(", ".join(grades))
    if counts:
        typer.echo("skipped " + ", ".join(f"{r}: {n}" for r, n in sorted(counts.items())))
    if grades == ["exact: 0", "approx: 0"]:
        raise typer.Exit(EXIT_NOTHING_TO_REPLAY)


def _observe_all(paths: list[Path]) -> dict[str, list[dict]]:
    """Collect tool arguments first, so that one execution can use the calls of another."""
    observed: dict[str, list[dict]] = {}
    for path in paths:
        try:
            seen = observe(_read_snapshot(path))
        except Skip:
            continue
        for node, calls in seen.items():
            observed.setdefault(node, []).extend(calls)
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
def replay() -> None:
    """Ask another model the same questions."""
    _stub("replay")


@app.command()
def report() -> None:
    """Count the changed decisions."""
    _stub("report")


@app.command()
def run() -> None:
    """Snapshot, extract, replay and report in one call."""
    _stub("run")


if __name__ == "__main__":
    app()
