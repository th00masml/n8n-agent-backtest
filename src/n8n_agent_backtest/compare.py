"""Compare the answers of a replay with the record. See docs/decisions.md for the rules."""

import json
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from n8n_agent_backtest.extract.parser import TOOL_NAME as PARSER_TOOL
from n8n_agent_backtest.schema import Step, Trajectory, Usage
from n8n_agent_backtest.stats import Share, share

MAX_SAFE_INTEGER = 2**53 - 1


@dataclass(frozen=True)
class Move:
    """What a model did in one step, in a form in which equal moves are equal."""

    kind: str  # "tool_call", "final_answer" or "empty"
    calls: tuple[tuple[str, str], ...]  # sorted pairs of tool name and canonical arguments

    @property
    def tools(self) -> set[str]:
        return {name for name, _ in self.calls}


@dataclass(frozen=True)
class Answer:
    """One answer of the replayed model against the record. None means not applicable."""

    repeat: int
    result: dict[str, Any]  # the line of results.jsonl
    move: Move
    type_match: bool
    tool_match: bool | None  # only if the record has calls, also of the output parser
    argument_match: bool | None  # only if the tools match and have arguments to compare

    @property
    def agrees(self) -> bool:
        return self.difference is None

    @property
    def difference(self) -> str | None:
        """The first check that fails: "type", "tools" or "arguments"."""
        if not self.type_match:
            return "type"
        if self.tool_match is False:
            return "tools"
        return "arguments" if self.argument_match is False else None


@dataclass(frozen=True)
class ComparedStep:
    source: str
    execution_id: str
    fidelity: str
    recorded_model: str | None
    step: Step
    recorded: Move
    answers: list[Answer]
    missing: int  # repeats without an answer

    @property
    def execution(self) -> tuple[str, str]:
        return self.source, self.execution_id

    @property
    def unstable(self) -> bool:
        """The model did not make the same move in every repeat."""
        return len({answer.move for answer in self.answers}) > 1


@dataclass(frozen=True)
class ToolAgreement:
    name: str
    called: Share  # answers that call the tool again, of those whose record calls it
    same_calls: Share  # answers with equal calls, of the same total. Empty for the parser tool.
    extra: int  # answers that call it although the record does not


@dataclass(frozen=True)
class Cost:
    """Tokens of the answers that have a usage on both sides."""

    answers: int
    left_out: int
    estimated: int  # answers with a recorded usage that n8n estimated
    recorded_input: int
    recorded_output: int
    input: int
    output: int


@dataclass(frozen=True)
class Summary:
    steps: int
    repeated: int  # steps with two answers or more, only these can be unstable
    unstable: int
    missing: int
    type_match: Share
    tool_match: Share
    argument_match: Share
    step_agreement: Share
    trajectory_agreement: Share
    first_divergence: dict[int, int]  # step index: number of replayed trajectories
    cost: Cost


def compare(
    sources: Iterable[tuple[str, Trajectory]],
    results: Iterable[dict[str, Any]],
    side: str = "candidate",
    repeats: int = 1,
    loose: bool = False,
) -> list[ComparedStep]:
    """Compare the answers of one side with every recorded step."""
    answered = {
        (r["source"], r["execution_id"], r["step"], r["repeat"]): r
        for r in results
        if r["side"] == side and r["error"] is None
    }
    compared = []
    for source, trajectory in sources:
        for step in trajectory.steps:
            recorded = _move(step.expected.model_dump(), loose)
            keys = [(source, trajectory.execution_id, step.index, n) for n in range(repeats)]
            answers = [_answer(recorded, answered[key], loose) for key in keys if key in answered]
            compared.append(
                ComparedStep(
                    source=source,
                    execution_id=trajectory.execution_id,
                    fidelity=trajectory.fidelity,
                    recorded_model=trajectory.recorded_model,
                    step=step,
                    recorded=recorded,
                    answers=answers,
                    missing=repeats - len(answers),
                )
            )
    return compared


def summarize(steps: list[ComparedStep]) -> Summary:
    """Count the metrics. Each answer counts once, so a step with three repeats counts three times.

    For separate numbers per fidelity grade, call this once with the steps of each grade.
    """
    executions = _by_execution(steps)

    def count(check: Callable[[Answer], bool | None]) -> Share:
        return share(_true_of([check(a) for s in group for a in s.answers]) for group in executions)

    paths = [_divergences(group) for group in executions]
    first = Counter(index for path in paths for index in path if index is not None)
    return Summary(
        steps=len(steps),
        repeated=sum(len(s.answers) > 1 for s in steps),
        unstable=sum(s.unstable for s in steps),
        missing=sum(s.missing for s in steps),
        type_match=count(lambda a: a.type_match),
        tool_match=count(lambda a: a.tool_match),
        argument_match=count(lambda a: a.argument_match),
        step_agreement=count(lambda a: a.agrees),
        trajectory_agreement=share((path.count(None), len(path)) for path in paths),
        first_divergence=dict(sorted(first.items())),
        cost=_cost(steps),
    )


def per_tool(steps: list[ComparedStep]) -> list[ToolAgreement]:
    pairs = [[(s.recorded, a.move) for s in g for a in s.answers] for g in _by_execution(steps)]
    names = {name for group in pairs for moves in group for move in moves for name in move.tools}
    return [_tool(name, pairs) for name in sorted(names)]


def _tool(name: str, executions: list[list[tuple[Move, Move]]]) -> ToolAgreement:
    def calls(move: Move) -> list[str]:
        return [arguments for tool, arguments in move.calls if tool == name]

    recorded = [[(calls(r), calls(m)) for r, m in group if calls(r)] for group in executions]
    return ToolAgreement(
        name=name,
        called=share(_true_of([bool(new) for _, new in group]) for group in recorded),
        same_calls=share(
            _true_of([None if name == PARSER_TOOL else old == new for old, new in group])
            for group in recorded
        ),
        extra=sum(bool(calls(m)) and not calls(r) for group in executions for r, m in group),
    )


def _by_execution(steps: list[ComparedStep]) -> list[list[ComparedStep]]:
    executions: dict[tuple[str, str], list[ComparedStep]] = {}
    for step in steps:
        executions.setdefault(step.execution, []).append(step)
    return list(executions.values())


def _true_of(checks: list[bool | None]) -> tuple[int, int]:
    applicable = [check for check in checks if check is not None]
    return sum(applicable), len(applicable)


def _divergences(steps: list[ComparedStep]) -> list[int | None]:
    """Return the first disagreeing step of each repeat that has an answer to every step."""
    repeats: dict[int, list[tuple[int, bool]]] = {}
    for step in steps:
        for answer in step.answers:
            repeats.setdefault(answer.repeat, []).append((step.step.index, answer.agrees))
    return [
        next((index for index, agrees in path if not agrees), None)
        for path in repeats.values()
        if len(path) == len(steps)
    ]


def usages(steps: list[ComparedStep]) -> list[tuple[str | None, Usage, dict[str, int]]]:
    """Return recorded model, recorded usage and new usage of the answers that have both."""
    return [
        (s.recorded_model, s.step.usage, a.result["usage"])
        for s in steps
        for a in s.answers
        if s.step.usage and a.result["usage"]
    ]


def _cost(steps: list[ComparedStep]) -> Cost:
    known = [(recorded, new) for _, recorded, new in usages(steps)]
    return Cost(
        answers=len(known),
        left_out=sum(len(s.answers) for s in steps) - len(known),
        estimated=sum(recorded.estimated for recorded, _ in known),
        recorded_input=sum(recorded.input_tokens for recorded, _ in known),
        recorded_output=sum(recorded.output_tokens for recorded, _ in known),
        input=sum(new["input_tokens"] for _, new in known),
        output=sum(new["output_tokens"] for _, new in known),
    )


def _answer(recorded: Move, result: dict[str, Any], loose: bool) -> Answer:
    got = _move(result["message"], loose)
    tool_match = argument_match = None
    if recorded.calls:
        tool_match = recorded.tools == got.tools
        # The arguments of the parser tool are the final answer, and texts are not scored.
        if tool_match and recorded.tools != {PARSER_TOOL}:
            argument_match = recorded.calls == got.calls
    return Answer(
        repeat=result["repeat"],
        result=result,
        move=got,
        type_match=recorded.kind == got.kind != "empty",
        tool_match=tool_match,
        argument_match=argument_match,
    )


def _move(message: dict[str, Any], loose: bool) -> Move:
    calls = message["tool_calls"]
    if any(c["name"] == PARSER_TOOL for c in calls):
        # n8n takes this call as the final answer and drops the others.
        return Move("final_answer", ((PARSER_TOOL, ""),))
    if calls:
        pairs = sorted((c["name"], _canonical(c["arguments"], loose)) for c in calls)
        return Move("tool_call", tuple(pairs))
    return Move("final_answer" if (message["content"] or "").strip() else "empty", ())


def _canonical(arguments: Any, loose: bool) -> str:
    try:
        return json.dumps(_plain(arguments, loose), sort_keys=True)
    except RecursionError:  # no recorded call is nested this deep
        return "nested too deep"


def _plain(value: Any, loose: bool) -> Any:
    if isinstance(value, dict):
        return {unicodedata.normalize("NFC", k): _plain(v, loose) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(item, loose) for item in value]
    if isinstance(value, str):
        value = value.strip().casefold() if loose else value
        return unicodedata.normalize("NFC", value)
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, int) and abs(value) > MAX_SAFE_INTEGER:
        try:
            return int(float(value))  # as JavaScript rounded the recorded number
        except OverflowError:
            return value
    return value
