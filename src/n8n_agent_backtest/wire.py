"""Build OpenAI chat-completions requests and bring them into a comparable form."""

import json
from typing import Any

from n8n_agent_backtest.schema import Message, Step, ToolSpec

# The candidate model and its settings may differ from the recording. See docs/fidelity.md.
IGNORED = {
    "model",
    "stream",
    "stream_options",
    "temperature",
    "top_p",
    "presence_penalty",
    "frequency_penalty",
    "seed",
}


def build_request(
    step: Step, tools: list[ToolSpec], model: str, overrides: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Return the request body for one step. `overrides` sets or replaces top-level fields."""
    body: dict[str, Any] = {"model": model, "messages": [_message(m) for m in step.context]}
    if tools:
        body["tools"] = [_tool(t) for t in tools]
    if step.tool_choice:
        body["tool_choice"] = step.tool_choice
    return {**body, **(overrides or {})}


def _message(message: Message) -> dict[str, Any]:
    wire: dict[str, Any] = {"role": message.role, "content": message.content}
    if message.tool_calls:
        wire["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {
                    "name": call.name,
                    # Compact and unescaped, as JavaScript writes it.
                    "arguments": json.dumps(
                        call.arguments, ensure_ascii=False, separators=(",", ":")
                    ),
                },
            }
            for call in message.tool_calls
        ]
    if message.tool_call_id is not None:
        wire["tool_call_id"] = message.tool_call_id
    if message.name is not None:
        wire["name"] = message.name
    return wire


def _tool(tool: ToolSpec) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.parameters,
            "strict": False,
        },
    }


def canonicalize(body: dict[str, Any]) -> dict[str, Any]:
    """Return a copy in which two requests with the same meaning are equal."""
    kept = {k: v for k, v in body.items() if k not in IGNORED}
    kept["messages"] = [_canonical_message(m) for m in body["messages"]]
    return json.loads(json.dumps(kept, sort_keys=True))


def _canonical_message(message: dict[str, Any]) -> dict[str, Any]:
    if message["role"] == "developer":  # the system role of OpenAI reasoning models
        message = {**message, "role": "system"}
    if not message.get("tool_calls"):
        return message
    calls = [
        {**c, "function": {**c["function"], "arguments": _parsed(c["function"]["arguments"])}}
        for c in message["tool_calls"]
    ]
    return {**message, "content": message.get("content") or None, "tool_calls": calls}


def _parsed(arguments: str) -> Any:
    try:
        return json.loads(arguments)
    except ValueError:
        return arguments
