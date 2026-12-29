"""Rebuild what the model saw and did from one n8n execution."""

from n8n_retrace.extract.llm_calls import ModelCall, model_calls, model_notes
from n8n_retrace.extract.locate import Agent, find_agent
from n8n_retrace.extract.memory import (
    flattened,
    history_before,
    memory_notes,
    messages,
    possible_histories,
)
from n8n_retrace.extract.prompt import split_head
from n8n_retrace.extract.skip import REASONS, Skip
from n8n_retrace.extract.tool_rounds import read_history, tool_exchanges
from n8n_retrace.extract.tools import tool_specs
from n8n_retrace.schema import Message, Step, Trajectory

__all__ = ["REASONS", "Skip", "extract_trajectory"]


def extract_trajectory(execution: dict) -> Trajectory:
    """Raise `Skip` if the execution cannot be rebuilt."""
    try:
        trajectory = _extract(execution)
        trajectory.model_dump_json()  # fails on half an emoji, which no request can carry
        return trajectory
    except (
        AttributeError,
        IndexError,
        KeyError,
        RecursionError,
        TypeError,
        ValueError,
    ) as error:
        # Run data has no fixed schema. An unknown shape must not stop the other executions.
        detail = f"unexpected structure: {type(error).__name__}: {error}"
        raise Skip("missing_run_data", ascii(detail)[1:-1][:500]) from error


def _extract(execution: dict) -> Trajectory:
    agent = find_agent(execution)
    tools, tool_notes = tool_specs(agent)
    calls = model_calls(agent)
    force = agent.options.get("forceToolCallOnFirstIteration", False)
    notes = model_notes(agent, calls[0].model) + memory_notes(agent) + tool_notes
    if isinstance(force, str):
        notes.append("forceToolCallOnFirstIteration is an expression, its value is not recorded")
    return Trajectory(
        execution_id=execution["id"],
        workflow_id=execution["workflowId"],
        workflow_version_id=execution.get("workflowVersionId"),
        agent_node=agent.name,
        agent_type_version=agent.node["typeVersion"],
        recorded_model=calls[0].model,
        mode=execution["mode"],
        started_at=execution["startedAt"],
        tools=tools,
        steps=_steps(agent, calls, force is True),
        fidelity="approx" if notes else "exact",
        fidelity_notes=notes,
    )


def _steps(agent: Agent, calls: list[ModelCall], force: bool) -> list[Step]:
    exchanges = tool_exchanges(agent)
    template = agent.options.get("systemMessage")
    may_change = any(
        isinstance(value, str) and value.startswith("=")
        for value in (template, agent.node["parameters"].get("text"))
    )
    seen = read_history([call.prompt for call in calls], exchanges, may_change)
    ends = [count for _, count in seen[1:]] + [len(exchanges)]
    steps = []
    for i, (call, (head, count), end) in enumerate(zip(calls, seen, ends, strict=True)):
        context = _context(head, template, history_before(agent, call))
        asked = [e.call for e in exchanges[count:end]]
        if not asked and (call.asked_for_tools or not call.text):
            raise Skip("missing_run_data", f"the answer of model call {i} is not recorded")
        steps.append(
            Step(
                index=i,
                context=context + [m for e in exchanges[:count] for m in e.messages()],
                expected=Message(role="assistant", content=call.text or None, tool_calls=asked),
                tool_choice="required" if force and i == 0 else None,
                usage=call.usage,
            )
        )
    return steps


def _context(head: str, template: str | None, recorded: list[dict]) -> list[Message]:
    """Return the messages before this run's tool history."""
    for history in possible_histories(recorded):
        try:
            system, user = split_head(head, template, flattened(history))
        except Skip as skip:
            failure = skip
            continue
        start = [] if system is None else [Message(role="system", content=system)]
        return [*start, *messages(history), Message(role="user", content=user)]
    raise failure
