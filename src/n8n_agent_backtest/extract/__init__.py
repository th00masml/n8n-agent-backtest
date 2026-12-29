"""Rebuild what the model saw and did from one n8n execution."""

from n8n_agent_backtest.extract.llm_calls import ModelCall, model_calls, model_notes
from n8n_agent_backtest.extract.locate import Agent, find_agent
from n8n_agent_backtest.extract.memory import (
    flattened,
    history_before,
    memory_notes,
    messages,
    possible_histories,
)
from n8n_agent_backtest.extract.parser import INSTRUCTIONS_END, final_call, parser_node, parser_tool
from n8n_agent_backtest.extract.prompt import split_head
from n8n_agent_backtest.extract.skip import REASONS, Skip
from n8n_agent_backtest.extract.tool_rounds import tool_history, tool_ran_after
from n8n_agent_backtest.extract.tools import (
    Observation,
    has_unknown_definition,
    observed_arguments,
    tool_specs,
)
from n8n_agent_backtest.schema import Message, Step, Trajectory

__all__ = ["REASONS", "Skip", "extract_trajectory", "observe"]


STRUCTURE_ERRORS = (
    AttributeError,
    IndexError,
    KeyError,
    RecursionError,
    TypeError,
    ValueError,
)


def observe(execution: dict) -> list[Observation]:
    """Return the arguments seen for tools whose definition has to be inferred."""
    try:
        return observed_arguments(find_agent(execution), execution.get("workflowVersionId"))
    except (Skip, *STRUCTURE_ERRORS):
        return []


def extract_trajectory(execution: dict, observed: list[Observation] | None = None) -> Trajectory:
    """Raise `Skip` if the execution cannot be rebuilt.

    `observed` holds tool arguments from more executions of the workflow.
    """
    try:
        trajectory = _extract(execution, observe(execution) if observed is None else observed)
        trajectory.model_dump_json()  # fails on half an emoji, which no request can carry
        return trajectory
    except STRUCTURE_ERRORS as error:
        # Run data has no fixed schema. An unknown shape must not stop the other executions.
        detail = f"unexpected structure: {type(error).__name__}: {error}"
        raise Skip("missing_run_data", ascii(detail)[1:-1][:500]) from error


def _extract(execution: dict, observed: list[Observation]) -> Trajectory:
    agent = find_agent(execution)
    tools, tool_notes = tool_specs(agent, observed, execution.get("workflowVersionId"))
    parser = parser_node(agent)
    if parser:
        tools.append(parser_tool(parser, tool_notes))
    calls = model_calls(agent)
    # Agent 2 does not have this option. A value can be left over from another version.
    force = agent.version >= 3 and agent.options.get("forceToolCallOnFirstIteration", False)
    notes = model_notes(agent, calls) + memory_notes(agent) + tool_notes
    if isinstance(force, str):
        notes.append("forceToolCallOnFirstIteration is an expression, its value is not recorded")
    steps = _steps(agent, calls, parser, force is True)
    # Agent 3 records only calls of tools that exist. Agent 2 also records invented names.
    unknown_nodes = map(has_unknown_definition, agent.sub_nodes.get("ai_tool", []))
    if agent.version >= 3 or any(unknown_nodes):
        called = {c.name for step in steps for c in step.expected.tool_calls}
        if unknown := called - {tool.name for tool in tools}:
            raise Skip("unsupported_feature", f"no node explains the tools {sorted(unknown)}")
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
        steps=steps,
        fidelity="approx" if notes else "exact",
        fidelity_notes=notes,
    )


def _steps(agent: Agent, calls: list[ModelCall], parser: dict | None, force: bool) -> list[Step]:
    template = agent.options.get("systemMessage")
    may_change = any(
        isinstance(value, str) and value.startswith("=")
        for value in (template, agent.node["parameters"].get("text"))
    )
    history = tool_history(agent, calls, may_change)
    ends = [count for _, _, count in history.seen[1:]] + [len(history.calls)]
    steps = []
    for i, (call, end) in enumerate(zip(calls, ends, strict=True)):
        head, messages_seen, calls_seen = history.seen[i]
        asked = history.calls[calls_seen:end]
        if parser and i == len(calls) - 1:
            # n8n asks the parser about the last answer only if no other tool ran.
            final = final_call(agent, parser, call)
            asked = asked or ([final] if final else [])
        lost = call.asked_for_tools or not call.text or tool_ran_after(agent, call)
        if not asked and lost:
            raise Skip("missing_run_data", f"the answer of model call {i} is not recorded")
        context, own_system_text = _context(
            head, template, history_before(agent, call), parser is not None
        )
        steps.append(
            Step(
                index=i,
                context=context + history.messages[:messages_seen],
                expected=Message(role="assistant", content=call.text or None, tool_calls=asked),
                tool_choice="required" if force and i == 0 else None,
                usage=call.usage,
                own_system_text=own_system_text,
            )
        )
    return steps


def _context(
    head: str, template: str | None, recorded: list[dict], has_parser: bool
) -> tuple[list[Message], bool]:
    """Return the messages before this run's tool history, and if the agent has a system text."""
    if has_parser:
        # n8n adds its instructions for the parser tool to the system text.
        template = f"={(template or '').removeprefix('=')}{{{{ }}}}{INSTRUCTIONS_END}"
    for history in possible_histories(recorded):
        try:
            system, user = split_head(head, template, flattened(history))
        except Skip as skip:
            failure = skip
            continue
        start = [] if system is None else [Message(role="system", content=system)]
        context = [*start, *messages(history), Message(role="user", content=user)]
        return context, system is not None
    raise failure
