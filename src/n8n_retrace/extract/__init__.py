"""Rebuild what the model saw and did from one n8n execution."""

from n8n_retrace.extract.llm_calls import ModelCall, model_calls, model_notes
from n8n_retrace.extract.locate import Agent, find_agent
from n8n_retrace.extract.prompt import split_head
from n8n_retrace.extract.skip import REASONS, Skip
from n8n_retrace.extract.tool_rounds import ToolExchange, known_calls, tool_exchanges
from n8n_retrace.extract.tools import tool_specs
from n8n_retrace.schema import Message, Step, Trajectory

__all__ = ["REASONS", "Skip", "extract_trajectory"]


def extract_trajectory(execution: dict) -> Trajectory:
    """Raise `Skip` if the execution cannot be rebuilt."""
    try:
        return _extract(execution)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError) as error:
        # Run data has no fixed schema. An unknown shape must not stop the other executions.
        detail = f"unexpected structure: {type(error).__name__}: {error}"
        raise Skip("missing_run_data", detail) from error


def _extract(execution: dict) -> Trajectory:
    agent = find_agent(execution)
    tools, notes = tool_specs(agent)
    calls = model_calls(agent)
    exchanges = tool_exchanges(agent)
    system, user = split_head(calls[0].prompt, agent.options.get("systemMessage"))
    head = [Message(role="user", content=user)]
    if system is not None:
        head.insert(0, Message(role="system", content=system))
    notes = model_notes(agent) + notes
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
        steps=_steps(agent, calls, exchanges, head),
        fidelity="approx" if notes else "exact",
        fidelity_notes=notes,
    )


def _steps(
    agent: Agent, calls: list[ModelCall], exchanges: list[ToolExchange], head: list[Message]
) -> list[Step]:
    known = known_calls([call.prompt for call in calls], exchanges)
    steps = []
    for i, call in enumerate(calls):
        is_last = i == len(calls) - 1
        asked = exchanges[known[i] : len(exchanges) if is_last else known[i + 1]]
        force = i == 0 and agent.options.get("forceToolCallOnFirstIteration")
        steps.append(
            Step(
                index=i,
                context=head + [m for e in exchanges[: known[i]] for m in e.messages()],
                expected=Message(
                    role="assistant",
                    content=call.text or None,
                    tool_calls=[e.call for e in asked],
                ),
                tool_choice="required" if force else None,
                usage=call.usage,
            )
        )
    return steps
