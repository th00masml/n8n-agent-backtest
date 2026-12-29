"""Read the recorded model calls of the agent."""

import re
from dataclasses import dataclass

from n8n_agent_backtest.extract.locate import LANGCHAIN, Agent
from n8n_agent_backtest.extract.skip import Skip
from n8n_agent_backtest.schema import Usage

# These options change no field that the wire-log comparison looks at.
HARMLESS_OPTIONS = {
    "baseURL",
    "temperature",
    "topP",
    "frequencyPenalty",
    "presencePenalty",
    "timeout",
    "maxRetries",
}
# LangChain uses the Responses API for these models, whatever the node says.
RESPONSES_MODELS = re.compile(r"codex|gpt-5\.[24]-pro")


@dataclass
class ModelCall:
    execution_index: int
    prompt: str  # all messages, flattened to text by LangChain
    text: str
    asked_for_tools: bool
    model: str | None
    usage: Usage | None


def model_calls(agent: Agent) -> list[ModelCall]:
    """Return the calls in the order in which they ran."""
    runs = [
        run
        for node in agent.sub_nodes.get("ai_languageModel", [])
        for run in agent.run_data.get(node["name"], [])
        if run["source"][0]["previousNode"] == agent.name
    ]
    if not runs:
        raise Skip("missing_run_data", "no recorded model call")
    runs.sort(key=lambda run: run["executionIndex"])
    return [_call(run) for run in runs]


def _call(run: dict) -> ModelCall:
    if run["executionStatus"] != "success":
        raise Skip("missing_run_data", "a model call failed")
    request = run["inputOverride"]["ai_languageModel"][0][0]["json"]
    answer = run["data"]["ai_languageModel"][0][0]["json"]
    generation = answer["response"]["generations"][0][0]
    info = generation.get("generationInfo") or {}
    prompts = request["messages"]
    if len(prompts) != 1:
        raise Skip("missing_run_data", f"{len(prompts)} prompts in one model call")
    tracing = (run.get("metadata") or {}).get("tracing") or {}
    return ModelCall(
        execution_index=run["executionIndex"],
        prompt=prompts[0],
        text=generation["text"],
        asked_for_tools=info.get("finish_reason") == "tool_calls",
        model=tracing.get("gen_ai.request.model"),
        usage=_usage(answer),
    )


def _usage(answer: dict) -> Usage | None:
    for key, estimated in (("tokenUsage", False), ("tokenUsageEstimate", True)):
        if tokens := answer.get(key):
            return Usage(
                input_tokens=tokens["promptTokens"],
                output_tokens=tokens["completionTokens"],
                estimated=estimated,
            )
    return None


def model_notes(agent: Agent, calls: list[ModelCall]) -> list[str]:
    """Say what makes the request differ from the wire-log fixtures."""
    model = calls[0].model
    notes = []
    if agent.version < 3 and len(calls) > 1 and "deepseek" in (model or "").lower():
        # n8n sends the reasoning back with each tool call. Agent 3 records it, agent 2 does not.
        notes.append(f"{model} may have sent reasoning_content, which agent 2 does not record")
    if agent.version not in (2.2, 3, 3.1):
        notes.append(f"AI Agent {agent.version} has no wire-log fixture")
    if agent.streamed and agent.version < 3:
        notes.append(f"streaming with AI Agent {agent.version} has no wire-log fixture")
    if model and RESPONSES_MODELS.search(model):
        notes.append(f"{model} uses the Responses API, which has no wire-log fixture")
    for node in agent.sub_nodes["ai_languageModel"]:
        kind = node["type"].removeprefix(LANGCHAIN)
        parameters = node["parameters"]
        if kind != "lmChatOpenAi":
            notes.append(f"model node {kind} has no wire-log fixture")
        elif parameters.get("responsesApiEnabled"):
            notes.append("the Responses API has no wire-log fixture")
        for option in sorted(set(parameters.get("options") or {}) - HARMLESS_OPTIONS):
            notes.append(f"model option {option} is not part of the rebuilt request")
    return notes
