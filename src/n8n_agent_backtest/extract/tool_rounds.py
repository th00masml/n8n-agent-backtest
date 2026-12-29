"""Read the tool calls of the agent with their results, and sort them into rounds."""

import json
import re
from dataclasses import dataclass
from itertools import pairwise

from n8n_agent_backtest.extract.llm_calls import ModelCall
from n8n_agent_backtest.extract.locate import Agent
from n8n_agent_backtest.extract.prompt import js_json
from n8n_agent_backtest.extract.skip import Skip
from n8n_agent_backtest.schema import Message, ToolCall

THINKING_KEYS = {"google", "anthropic", "deepseek"}


@dataclass
class ToolExchange:
    """One tool call and its result, as n8n sends them back to the model."""

    text: str | None  # model text beside the call. Only the first call of a round has it.
    call: ToolCall
    result: str

    def messages(self) -> list[Message]:
        return [
            Message(role="assistant", content=self.text, tool_calls=[self.call]),
            Message(role="tool", content=self.result, tool_call_id=self.call.id),
        ]

    def flattened(self) -> str:
        call = {
            "id": self.call.id,
            "name": self.call.name,
            "args": self.call.arguments,
            "type": "tool_call",
        }
        return f"\nAI: {self.text or ''}{js_json([call])}\nTool: {self.result}"


def tool_exchanges(agent: Agent) -> list[ToolExchange]:
    """Return all exchanges in the order in which the model asked for them."""
    record = (agent.run.get("metadata") or {}).get("subNodeExecutionData")
    if not record:
        return []
    earlier = [_from_previous_request(r) for r in record["metadata"].get("previousRequests", [])]
    exchanges = earlier + _from_last_round(agent, record["actions"])
    # n8n runs a call with a repeated id but leaves it out of the history.
    runs = _tool_runs(agent)
    if len(runs) != len(exchanges):
        detail = f"{len(runs)} tool runs, but {len(exchanges)} in the history"
        raise Skip("missing_run_data", detail)
    return exchanges


def tool_ran_after(agent: Agent, call: ModelCall) -> bool:
    return any(run["executionIndex"] > call.execution_index for run in _tool_runs(agent))


def _tool_runs(agent: Agent) -> list[dict]:
    return [
        run
        for node in agent.sub_nodes.get("ai_tool", [])
        for run in agent.run_data.get(node["name"], [])
        if run["source"][0]["previousNode"] == agent.name
    ]


def _from_previous_request(request: dict) -> ToolExchange:
    log = request["action"]["messageLog"]
    if len(log) != 1:  # a shared message exists only for signed thinking
        raise Skip("thinking_blocks")
    message = log[0]["kwargs"]
    if any(isinstance(part, dict) for part in message["content"]):
        raise Skip("thinking_blocks")
    if message.get("additional_kwargs"):
        raise Skip("thinking_blocks")
    call = message["tool_calls"][0]
    return ToolExchange(
        text=message["content"] or None,
        call=ToolCall(id=call["id"], name=call["name"], arguments=call["args"]),
        result=request["observation"],
    )


def _from_last_round(agent: Agent, actions: list[dict]) -> list[ToolExchange]:
    exchanges = []
    for position, entry in enumerate(actions):
        action, metadata = entry["action"], entry["action"]["metadata"]
        if metadata.get("hitl"):
            raise Skip("hitl")
        if THINKING_KEYS & metadata.keys():
            raise Skip("thinking_blocks")
        run = agent.run_data[entry["nodeName"]][entry["runIndex"]]
        exchanges.append(
            ToolExchange(
                text=(metadata.get("modelText") or None) if position == 0 else None,
                call=ToolCall(
                    id=action["id"], name=metadata["toolName"], arguments=action["input"]
                ),
                result=_result(run),
            )
        )
    return exchanges


def _result(run: dict) -> str:
    items = ((run.get("data") or {}).get("ai_tool") or [None])[0]
    if not items:
        raise Skip("missing_run_data", "a tool run has no output")
    return js_json([item["json"] for item in items])


@dataclass
class Exchanges:
    """The tool history of a run and the part of it that each model call saw."""

    messages: list[Message]
    calls: list[ToolCall]
    seen: list[tuple[str, int, int]]  # prompt before the history, messages seen, calls seen


def tool_history(agent: Agent, calls: list[ModelCall], may_change: bool) -> Exchanges:
    if agent.version < 3:
        return _from_prompts(calls)
    exchanges = tool_exchanges(agent)
    seen = read_history([call.prompt for call in calls], exchanges, may_change)
    return Exchanges(
        messages=[m for e in exchanges for m in e.messages()],
        calls=[e.call for e in exchanges],
        seen=[(head, 2 * count, count) for head, count in seen],
    )


def _from_prompts(calls: list[ModelCall]) -> Exchanges:
    """Read the history of agent 2, which records tool call ids in the prompts only.

    Each prompt repeats the last one and adds the answer with its tool results.
    """
    head = calls[0].prompt
    history = Exchanges(messages=[], calls=[], seen=[(head, 0, 0)])
    for number, (last, call) in enumerate(pairwise(calls), start=1):
        start = f"{last.prompt}\nAI: {last.text}"
        if not call.prompt.startswith(start + "["):
            detail = f"the prompt of model call {number} does not continue the last one"
            raise Skip("missing_run_data", detail)
        text = call.prompt.removeprefix(start)
        # LangChain writes a content block without text as its type, for example [tool_use].
        while block := re.match(r"\[([a-z_]+)\]", text):
            if block[1] != "tool_use":
                raise Skip("thinking_blocks", f"content block {block[1]}")
            text = text[block.end() :]
        asked, end = json.JSONDecoder().raw_decode(text)
        label = "\nTool: "
        # A result can contain the label. With one call, all text belongs to its result.
        results = text[end:].split(label, 1 if len(asked) == 1 else -1)
        if results[0] or len(results) != len(asked) + 1:
            detail = f"cannot tell the tool results in model call {number} apart"
            raise Skip("missing_run_data", detail)
        round_calls = [ToolCall(id=c["id"], name=c["name"], arguments=c["args"]) for c in asked]
        history.messages.append(
            Message(role="assistant", content=last.text or None, tool_calls=round_calls)
        )
        history.messages += [
            Message(role="tool", content=result, tool_call_id=c.id)
            for c, result in zip(round_calls, results[1:], strict=True)
        ]
        history.calls += round_calls
        history.seen.append((head, len(history.messages), len(history.calls)))
    return history


def read_history(
    prompts: list[str], exchanges: list[ToolExchange], may_change: bool
) -> list[tuple[str, int]]:
    """Return for each model call the prompt before the tool history and how many exchanges it saw.

    The rebuilt history must equal the end of the recorded prompt character by character. This
    proves the history and shows which calls belong to one round. The text before it differs
    between calls if n8n evaluated an expression such as `$now` again.
    """
    seen = [(prompts[0], 0)]
    for number, prompt in enumerate(prompts[1:], start=1):
        history, match = "", None
        for count, exchange in enumerate(exchanges, start=1):
            history += exchange.flattened()
            if count > seen[-1][1] and prompt.endswith(history):
                match = (prompt.removesuffix(history), count)
        if match is None:
            detail = f"the tool history does not match the prompt of model call {number}"
            raise Skip("missing_run_data", detail)
        # An unknown message in between would add lines.
        same_lines = match[0].count("\n") == prompts[0].count("\n")
        if match[0] != prompts[0] and not (may_change and same_lines):
            detail = f"the text before the tool history changed in model call {number}"
            raise Skip("missing_run_data", detail)
        seen.append(match)
    return seen
