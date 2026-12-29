"""Read the chat history that the agent loaded from its memory."""

from collections.abc import Iterator

from n8n_agent_backtest.extract.llm_calls import ModelCall
from n8n_agent_backtest.extract.locate import LANGCHAIN, Agent
from n8n_agent_backtest.extract.prompt import js_json
from n8n_agent_backtest.extract.skip import Skip
from n8n_agent_backtest.schema import Message, ToolCall

ROLES = {
    "SystemMessage": ("system", "System"),
    "HumanMessage": ("user", "Human"),
    "AIMessage": ("assistant", "AI"),
    "AIMessageChunk": ("assistant", "AI"),
    "ToolMessage": ("tool", "Tool"),
}


def history_before(agent: Agent, call: ModelCall) -> list[dict]:
    """Return the recorded history that was loaded last before a model call."""
    nodes = agent.sub_nodes.get("ai_memory", [])
    if not nodes:
        return []
    loads = []
    for node in nodes:
        for run in agent.run_data.get(node["name"], []):
            if run["source"][0]["previousNode"] == agent.name and run.get("data"):
                record = run["data"]["ai_memory"][0][0]["json"]
                if "chatHistory" in record and run["executionIndex"] < call.execution_index:
                    loads.append((run["executionIndex"], record["chatHistory"]))
    if not loads:
        raise Skip("missing_run_data", "no recorded chat history before a model call")
    return max(loads, key=lambda load: load[0])[1]


def possible_histories(history: list[dict]) -> Iterator[list[dict]]:
    """Yield the history, then the history without the orphans at its start.

    A memory window can cut a turn in half. n8n then drops tool results without their call.
    """
    yield history
    for start, message in enumerate(history, start=1):
        if not (_kind(message) == "ToolMessage" or message["kwargs"].get("tool_calls")):
            return
        yield history[start:]


def flattened(history: list[dict]) -> str:
    lines = []
    for message in history:
        fields = message["kwargs"]
        name = f"{fields['name']}, " if fields.get("name") else ""
        calls = js_json(fields["tool_calls"]) if fields.get("tool_calls") else ""
        label = ROLES[_kind(message)][1]
        lines.append(f"{label}: {name}{fields['content'] or ''}{calls}")
    return "\n".join(lines)


def messages(history: list[dict]) -> list[Message]:
    return [_message(m) for m in history]


def _kind(message: dict) -> str:
    kind = message["id"][-1]
    if kind not in ROLES:
        raise Skip("missing_run_data", f"unknown message type {kind} in the chat history")
    fields = message["kwargs"]
    if kind.startswith("AI") and fields.get("additional_kwargs"):
        raise Skip("thinking_blocks")
    if fields["content"] and not isinstance(fields["content"], str):
        raise Skip("missing_run_data", "a message in the chat history is not plain text")
    return kind


def _message(message: dict) -> Message:
    fields = message["kwargs"]
    return Message(
        role=ROLES[_kind(message)][0],
        content=fields["content"] or (None if fields.get("tool_calls") else ""),
        tool_calls=[
            ToolCall(id=call.get("id"), name=call["name"], arguments=call["args"])
            for call in fields.get("tool_calls") or []
        ],
        tool_call_id=fields.get("tool_call_id"),
        name=fields.get("name"),
    )


def memory_notes(agent: Agent) -> list[str]:
    kinds = {n["type"].removeprefix(LANGCHAIN) for n in agent.sub_nodes.get("ai_memory", [])}
    return [
        f"memory node {k} has no wire-log fixture" for k in sorted(kinds - {"memoryBufferWindow"})
    ]
