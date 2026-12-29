"""Read the recorded model calls of the agent."""

from dataclasses import dataclass

from n8n_retrace.extract.locate import LANGCHAIN, Agent
from n8n_retrace.extract.skip import Skip
from n8n_retrace.schema import Usage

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


@dataclass
class ModelCall:
    prompt: str  # all messages, flattened to text by LangChain
    text: str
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
    prompts = request["messages"]
    if len(prompts) != 1:
        raise Skip("missing_run_data", f"{len(prompts)} prompts in one model call")
    tracing = (run.get("metadata") or {}).get("tracing") or {}
    return ModelCall(
        prompt=prompts[0],
        text=answer["response"]["generations"][0][0]["text"],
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


def model_notes(agent: Agent) -> list[str]:
    """Say what makes the request differ from the wire-log fixtures."""
    notes = []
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
