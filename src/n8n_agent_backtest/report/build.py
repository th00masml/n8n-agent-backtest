"""Build report.json, report.md and report.html from a replay run."""

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Annotated, Any

import yaml
from jinja2 import Environment, PackageLoader, StrictUndefined
from pydantic import BaseModel, ConfigDict, Field

from n8n_agent_backtest.compare import (
    Answer,
    ComparedStep,
    Summary,
    compare,
    per_tool,
    summarize,
    usages,
)
from n8n_agent_backtest.replay import Run
from n8n_agent_backtest.stats import Share

METRICS = {
    "step_agreement": "Step agreement",
    "type_match": "Type match",
    "tool_match": "Tool match",
    "argument_match": "Argument match",
    "trajectory_agreement": "Trajectory agreement",
}
Amount = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class ReportError(Exception):
    """The report cannot be built."""


class Price(BaseModel):
    """Price of one million tokens."""

    model_config = ConfigDict(extra="forbid")
    input: Amount
    output: Amount

    def of(self, input_tokens: int, output_tokens: int) -> float:
        return (self.input * input_tokens + self.output * output_tokens) / 1_000_000


class Prices(BaseModel):
    model_config = ConfigDict(extra="forbid")
    currency: str = "USD"
    models: dict[str, Price]


def read_prices(path: Path) -> Prices:
    try:
        return Prices.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, yaml.YAMLError) as error:
        raise ReportError(f"cannot read {path}: {error}") from error


@dataclass(frozen=True)
class Report:
    data: dict[str, Any]  # report.json
    steps: list[ComparedStep]  # of the candidate


def build(run: Run, loose: bool, prices: Prices | None) -> Report:
    arguments = run.config["arguments"]
    sources, results = run.sources(), list(run.results())
    steps = compare(sources, results, "candidate", arguments["repeats"], loose)
    if not any(step.answers for step in steps):
        raise ReportError(f"run {run.folder.name} has no answers of the candidate")
    baseline = None
    if arguments["baseline_model"]:
        repeats = arguments["baseline_repeats"] or 1
        model = arguments["baseline_model"]
        own = [(s, t) for s, t in sources if t.recorded_model == model]
        # A model can agree with itself only. If no record has its name, it may be an alias.
        baseline = compare(own or sources, results, "baseline", repeats, loose)
    grades = [g for g in ("exact", "approx") if any(s.fidelity == g for s in steps)]

    def side(compared: list[ComparedStep] | None, grade: str, model: str) -> dict | None:
        if compared is None:
            return None
        return _side([s for s in compared if s.fidelity == grade], model, prices)

    data = {
        "schema_version": 1,
        "run": _run(run, sorted({t.recorded_model or "unknown" for _, t in sources})),
        "args_compare": "loose" if loose else "strict",
        "currency": prices.currency if prices else None,
        "extraction": run.config.get("extraction"),
        "grades": {
            grade: {
                "candidate": side(steps, grade, arguments["model"]),
                "baseline": side(baseline, grade, arguments["baseline_model"]),
            }
            for grade in grades
        },
        "changed_steps": [
            {
                "grade": step.fidelity,
                "source": step.source,
                "execution_id": step.execution_id,
                "step": step.step.index,
                "repeat": answer.repeat,
                "reason": answer.difference,
            }
            for step in steps
            for answer in step.answers
            if not answer.agrees
        ],
    }
    return Report(data, steps)


def _run(run: Run, recorded_models: list[str]) -> dict[str, Any]:
    config, arguments = run.config, run.config["arguments"]
    candidate = {
        "model": arguments["model"],
        "endpoint_host": config["endpoint_host"],
        "repeats": arguments["repeats"],
        "system_prompt": "recorded" if config["system_prompt"] is None else "replaced",
        "temperature_rejected": "candidate" in config["without_temperature"],
    }
    baseline = None
    if arguments["baseline_model"]:
        baseline = {
            "model": arguments["baseline_model"],
            "endpoint_host": config["baseline_endpoint_host"],
            "repeats": arguments["baseline_repeats"] or 1,
            "temperature_rejected": "baseline" in config["without_temperature"],
        }
    return {
        **{key: config[key] for key in ("run_id", "started_at", "tool_version", "git_commit")},
        "workflow": arguments["workflow"],
        "seed": arguments["seed"],
        "recorded_models": recorded_models,
        "candidate": candidate,
        "baseline": baseline,
    }


def _side(steps: list[ComparedStep], model: str, prices: Prices | None) -> dict[str, Any]:
    summary = summarize(steps)
    return {
        "executions": len({step.execution for step in steps if step.answers}),
        "steps": summary.steps,
        "answers": sum(len(step.answers) for step in steps),
        "missing": summary.missing,
        "repeated_steps": summary.repeated,
        "unstable": summary.unstable,
        "metrics": {name: _share(getattr(summary, name)) for name in METRICS},
        "first_divergence": {str(i): n for i, n in summary.first_divergence.items()},
        "tools": [
            {
                "name": tool.name,
                "called": _share(tool.called),
                "same_calls": _share(tool.same_calls),
                "extra": tool.extra,
            }
            for tool in per_tool(steps)
        ],
        "cost": _cost(steps, summary, model, prices),
    }


def _share(share: Share) -> dict[str, Any]:
    return {
        "count": share.count,
        "total": share.total,
        "executions": share.executions,
        "share": share.value,
        "interval": list(share.interval) if share.interval else None,
    }


def _cost(
    steps: list[ComparedStep], summary: Summary, model: str, prices: Prices | None
) -> dict[str, Any]:
    known = prices.models if prices else {}
    recorded = new = None
    pairs = usages(steps)
    if pairs and all(name in known for name, _, _ in pairs):
        recorded = sum(known[name].of(u.input_tokens, u.output_tokens) for name, u, _ in pairs)
    if pairs and model in known:
        new = known[model].of(summary.cost.input, summary.cost.output)
    without = {name or "unknown" for name, _, _ in pairs if name not in known}
    without |= set() if model in known else {model}
    return {
        **asdict(summary.cost),
        "recorded_price": recorded if prices else None,
        "price": new,
        "models_without_price": sorted(without) if prices else [],
    }


def grades_below(data: dict[str, Any], threshold: float) -> list[str]:
    """Name the grades below the threshold. A missing answer counts as one that disagrees."""
    below = []
    for grade, sides in data["grades"].items():
        agreement, missing = sides["candidate"]["metrics"]["step_agreement"], _missing(sides)
        total = agreement["total"] + missing
        if agreement["count"] / total < threshold:
            note = f", {missing} of them without an answer" if missing else ""
            below.append(f"{grade} {agreement['count']} of {total}{note}")
    return below


def _missing(sides: dict[str, Any]) -> int:
    return sides["candidate"]["missing"]


# Text


def show_share(share: dict[str, Any]) -> str:
    if not share["total"]:
        return "no cases"
    counts = f"{share['count']} of {share['total']}"
    if share["interval"] is None:
        return counts
    low, high = share["interval"]
    percent = f"{_percent(share['share'])}, 95% interval {_percent(low)} to {_percent(high)}"
    return f"{counts} ({percent})"


def _percent(value: float) -> str:
    return f"{100 * value:.1f}%"


def notes(data: dict[str, Any]) -> list[str]:
    """Say what a reader must know before the numbers."""
    found = _baseline_notes(data["run"])
    for grade, sides in data["grades"].items():
        for name, side in sides.items():
            if side and side["missing"]:
                found.append(
                    f"{grade}, {name}: {side['missing']} questions without an answer. "
                    f"They are not in the numbers. Repeat the command with --run-id "
                    f"{data['run']['run_id']} to ask them. results.jsonl has the errors."
                )
    for name in ("candidate", "baseline"):
        if (side := data["run"][name]) and side["temperature_rejected"]:
            found.append(
                f"{name}: the endpoint does not accept a temperature, so it chose its own."
            )
    without = {
        model
        for sides in data["grades"].values()
        for side in sides.values()
        if side
        for model in side["cost"]["models_without_price"]
    }
    return found + [f"no price for {model}" for model in sorted(without)]


def _baseline_notes(run: dict[str, Any]) -> list[str]:
    if not run["baseline"]:
        return []
    model, recorded = run["baseline"]["model"], run["recorded_models"]
    others = ", ".join(name for name in recorded if name != model)
    if model not in recorded:
        return [
            f"the baseline {model} has another name than the recorded model {others}. "
            "If it is another model, the noise floor is a difference between two models."
        ]
    if others:
        return [f"the noise floor covers only the steps recorded by {model}, not by {others}."]
    return []


def show_floor(side: dict[str, Any] | None, metric: str) -> str:
    if side is None or not side["answers"]:
        return "not measured"
    return show_share(side["metrics"][metric])


def console_lines(data: dict[str, Any]) -> list[str]:
    lines = []
    for grade, sides in data["grades"].items():
        agreement = show_share(sides["candidate"]["metrics"]["step_agreement"])
        floor = show_floor(sides["baseline"], "step_agreement")
        lines.append(f"{grade}: step agreement {agreement}, noise floor: {floor}")
    return lines + [f"note: {note}" for note in notes(data)]


def to_markdown(data: dict[str, Any]) -> str:
    run = data["run"]
    lines = [
        f"# Replay report {run['run_id']}",
        "",
        f"- Workflow: {_cell(run['workflow'])}",
        f"- Recorded model: {_cell(', '.join(run['recorded_models']))}",
        f"- Candidate: {_cell(run['candidate']['model'])}, "
        f"system prompt {run['candidate']['system_prompt']}, "
        f"repeats {run['candidate']['repeats']}",
    ]
    if run["baseline"]:
        lines.append(
            f"- Baseline: {_cell(run['baseline']['model'])}, repeats {run['baseline']['repeats']}"
        )
    else:
        lines.append("- noise floor: not measured")
    lines += [f"- {_cell(note)}" for note in notes(data)]
    lines += ["", "| Grade | Metric | Candidate | Noise floor |", "|---|---|---|---|"]
    for grade, sides in data["grades"].items():
        for name, title in METRICS.items():
            candidate = show_share(sides["candidate"]["metrics"][name])
            floor = show_floor(sides["baseline"], name)
            lines.append(f"| {grade} | {title} | {candidate} | {floor} |")
    lines += [
        "",
        f"Arguments compared: {data['args_compare']}. Each answer counts once. "
        "The interval comes from a bootstrap over executions. "
        "Below 10 executions, only counts are given.",
    ]
    return "\n".join(lines) + "\n"


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


# HTML


def to_html(report: Report, content: bool) -> str:
    environment = Environment(
        loader=PackageLoader("n8n_agent_backtest.report", "."),
        autoescape=True,
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    environment.filters["share"] = show_share
    return environment.get_template("template.html.j2").render(
        **report.data,
        content=content,
        metric_titles=METRICS,
        floor=show_floor,
        notes=notes(report.data),
        steps=[_view(s, changed, content) for s, changed in _shown(report.steps, False, content)],
        final_answers=[_view(s, other, True) for s, other in _shown(report.steps, True, True)]
        if content
        else [],
    )


def changed_views(report: Report) -> list[dict[str, Any]]:
    """Return the steps with changed decisions as the HTML report shows them."""
    return [_view(step, groups, True) for step, groups in _shown(report.steps, False, True)]


Group = tuple[Answer, list[int]]  # an answer and all repeats with the same one


def _shown(
    steps: list[ComparedStep], agree: bool, content: bool
) -> list[tuple[ComparedStep, list[Group]]]:
    """Return the steps with changed decisions, or those with another text of the final answer.

    Repeats that look the same on the page become one group.
    """
    shown = []
    for step in steps:
        groups: dict[str, Group] = {}
        for answer in step.answers:
            shown_message = _message(answer.result["message"], content)
            if answer.agrees != agree:
                continue
            if agree and (
                answer.move.kind != "final_answer"
                or shown_message == _message(_expected(step), content)
            ):
                continue
            key = json.dumps([answer.difference, shown_message])
            groups.setdefault(key, (answer, []))[1].append(answer.repeat)
        if groups:
            shown.append((step, list(groups.values())))
    return shown


def _view(step: ComparedStep, groups: list[Group], content: bool) -> dict[str, Any]:
    return {
        "source": step.source,
        "execution_id": step.execution_id,
        "index": step.step.index,
        "grade": step.fidelity,
        "unstable": step.unstable,
        "recorded": _message(_expected(step), content),
        "answers": [
            {
                "reason": answer.difference,
                "repeats": ", ".join(map(str, repeats)),
                **_message(answer.result["message"], content),
            }
            for answer, repeats in groups
        ],
    }


def _expected(step: ComparedStep) -> dict[str, Any]:
    return step.step.expected.model_dump()


def _message(message: dict[str, Any], content: bool) -> dict[str, Any]:
    return {
        "text": message["content"] if content else None,
        "left_out": bool(message["content"]) and not content,
        "calls": [
            {"name": call["name"], "arguments": _arguments(call["arguments"], content)}
            for call in message["tool_calls"]
        ],
    }


def _arguments(arguments: Any, content: bool) -> str:
    if not content:
        return ", ".join(arguments) if isinstance(arguments, dict) else "no JSON object"
    if isinstance(arguments, str):  # not valid JSON
        return arguments
    try:
        return json.dumps(arguments, indent=2, ensure_ascii=False)
    except RecursionError:
        return "nested too deep to show"


def write(folder: Path, report: Report, content: bool) -> list[Path]:
    """Write the three files. They can be built again, so an older report is replaced."""
    texts = {
        "report.json": json.dumps(report.data, indent=2) + "\n",
        "report.md": to_markdown(report.data),
        "report.html": to_html(report, content),
    }
    paths = []
    for name, text in texts.items():
        path = folder / name
        # A model can answer with half of a character pair, which UTF-8 does not have.
        path.write_bytes(text.encode("utf-8", errors="replace"))
        paths.append(path)
    return paths
