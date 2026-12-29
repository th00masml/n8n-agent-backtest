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
    return earlier + _from_last_round(agent, record["actions"])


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


def known_calls(prompts: list[str], exchanges: list[ToolExchange]) -> list[int]:
    """Return for each model call how many exchanges it saw.

    The rebuilt history must equal the recorded prompt character by character. This proves the
    history and shows which calls belong to one round.
    """
    counts = [0]
    history = prompts[0]
    for number, prompt in enumerate(prompts[1:], start=1):
        count = counts[-1]
        while history != prompt and count < len(exchanges):
            history += exchanges[count].flattened()
            count += 1
        if history != prompt or count == counts[-1]:
            detail = f"the tool history does not match the prompt of model call {number}"
            raise Skip("missing_run_data", detail)
        counts.append(count)
    return counts
