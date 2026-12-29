"""Handle the output parser, which n8n shows to the model as one more tool."""

import json

from n8n_agent_backtest.extract.llm_calls import ModelCall
from n8n_agent_backtest.extract.locate import LANGCHAIN, Agent
from n8n_agent_backtest.extract.schemas import object_schema
from n8n_agent_backtest.extract.skip import Skip
from n8n_agent_backtest.extract.tools import declared_schema
from n8n_agent_backtest.schema import ToolCall, ToolSpec

TOOL_NAME = "format_final_json_response"
# Texts that n8n sends to the model. They are not recorded as such.
DESCRIPTION = (
    "Use this tool to format your final response to the user in a structured JSON format. "
    "This tool validates your output against a schema to ensure it meets the required format. "
    "ONLY use this tool when you have completed all necessary reasoning and are ready to provide "
    "your final answer. Do not use this tool for intermediate steps or for asking questions. "
    "The output from this tool will be directly returned to the user."
)

INSTRUCTIONS_START = f"IMPORTANT: For your response to user, you MUST use the `{TOOL_NAME}` tool"
INSTRUCTIONS_END = "Only use this tool once you are ready to provide your final answer."


def parser_node(agent: Agent) -> dict | None:
    if not agent.node["parameters"].get("hasOutputParser"):
        return None
    nodes = agent.sub_nodes.get("ai_outputParser", [])
    if not nodes:
        return None
    if nodes[0]["type"] != LANGCHAIN + "outputParserStructured":
        kind = nodes[0]["type"].removeprefix(LANGCHAIN)
        raise Skip("unsupported_feature", f"output parser {kind}")
    return nodes[0]


def parser_tool(node: dict, notes: list[str]) -> ToolSpec:
    before = len(notes)
    if node["typeVersion"] != 1.3 or node["parameters"].get("autoFix"):
        notes.append(f"{node['name']}: this form of the output parser has no wire-log fixture")
    inner = {k: v for k, v in declared_schema(node, notes).items() if k != "$schema"}
    return ToolSpec(
        name=TOOL_NAME,
        node_name=node["name"],
        description=DESCRIPTION,
        parameters=object_schema({"output": inner}, ["output"]),
        provenance="declared" if len(notes) == before else "inferred",
    )


def final_call(agent: Agent, node: dict, last: ModelCall) -> ToolCall | None:
    """Return the call of the parser tool, or None if the model answered with plain text.

    n8n records the arguments of the call, but not its id. It also gives a plain answer to the
    parser. The finish reason does not tell the two apart, because some servers report "stop"
    for tool calls.
    """
    texts = []
    for run in agent.run_data.get(node["name"], []):
        record = run["inputOverride"]["ai_outputParser"][0][0]["json"]
        if run["source"][0]["previousNode"] == agent.name and record.get("action") == "parse":
            if run["executionIndex"] < last.execution_index:
                detail = "the model called the output parser beside other tools"
                raise Skip("missing_run_data", detail)
            texts.append(record["text"])
    if last.asked_for_tools and not texts:
        raise Skip("missing_run_data", "the answer to the output parser is not recorded")
    if not texts or (not last.asked_for_tools and _is_plain_answer(texts[0], last.text)):
        return None
    return ToolCall(id=None, name=TOOL_NAME, arguments=json.loads(texts[0]))


def _is_plain_answer(recorded: str, answer: str) -> bool:
    """Say if n8n made the parser input from the text of the answer."""
    try:
        value = json.loads(answer)
    except ValueError:
        return recorded.strip() == answer.strip()
    return json.loads(recorded) in (value, {"output": value})


def with_instructions(prompt: str, recorded: str) -> str:
    """Return a new system text with the parser instructions that n8n added to the recorded one."""
    start = recorded.rfind(INSTRUCTIONS_START)
    if start < 0 or not recorded.endswith(INSTRUCTIONS_END):
        return prompt
    return f"{prompt}\n\n{recorded[start:]}"
