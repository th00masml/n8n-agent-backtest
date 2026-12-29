"""Read the tool calls of the agent with their results, and sort them into rounds."""

from dataclasses import dataclass

from n8n_retrace.extract.locate import Agent
from n8n_retrace.extract.prompt import js_json
from n8n_retrace.extract.skip import Skip
from n8n_retrace.schema import Message, ToolCall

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
    runs = [
        run
        for node in agent.sub_nodes.get("ai_tool", [])
        for run in agent.run_data.get(node["name"], [])
        if run["source"][0]["previousNode"] == agent.name
    ]
    if len(runs) != len(exchanges):
        detail = f"{len(runs)} tool runs, but {len(exchanges)} in the history"
        raise Skip("missing_run_data", detail)
    return exchanges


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
