"""Rebuild the tool definitions the model saw from the workflow."""

import json
import re
from typing import Any

from n8n_retrace.extract.fromai import FromAiError, schema_from_parameters
from n8n_retrace.extract.locate import LANGCHAIN, Agent
from n8n_retrace.extract.schemas import (
    DRAFT_7,
    inferred_schema,
    object_schema,
    schema_of_example,
    sent_root,
)
from n8n_retrace.extract.skip import Skip
from n8n_retrace.schema import ToolSpec

HTTP_TOOL = "n8n-nodes-base.httpRequestTool"
HTTP_DESCRIPTION = "Makes an HTTP request and returns the response data"
CALCULATOR_DESCRIPTION = (
    "Useful for getting the result of a math expression. The input to this tool should be a "
    "valid mathematical expression that could be executed by a simple calculator."
)
KNOWN_TOOLS = {"agentTool", "toolCalculator", "toolCode"}
TOOLKITS = {LANGCHAIN + "mcpClientTool"}
TEXT_INPUT = object_schema({"input": {"type": "string"}}, [])


Observed = dict[str, list[dict]]  # node name -> arguments of its calls


def tool_specs(agent: Agent, observed: Observed) -> tuple[list[ToolSpec], list[str]]:
    """Return the tools in the order on the wire, and notes on what is not certain."""
    notes: list[str] = []
    # n8n sends the tools in reverse connection order.
    nodes = reversed(agent.sub_nodes.get("ai_tool", []))
    return [_tool(node, observed, notes) for node in nodes], notes


def has_unknown_definition(node: dict) -> bool:
    """Say if no rule derives the tool definition of this node."""
    kind = node["type"]
    return kind.startswith(LANGCHAIN) and kind.removeprefix(LANGCHAIN) not in KNOWN_TOOLS


def observed_arguments(agent: Agent) -> Observed:
    """Return the arguments of the recorded calls of tools without a derivable schema."""
    observed: Observed = {}
    for node in agent.sub_nodes.get("ai_tool", []):
        if not has_unknown_definition(node):
            continue
        for run in agent.run_data.get(node["name"], []):
            arguments = run["inputOverride"]["ai_tool"][0][0]["json"]
            if agent.version < 3 and arguments.keys() == {"query"}:
                # Agent 2 records the text of a tool with one text input this way.
                if isinstance(arguments["query"], str):
                    arguments = {"input": arguments["query"]}
            observed.setdefault(node["name"], []).append(arguments)
    return observed


def tool_name(node_name: str) -> str:
    name = re.sub(r"[^a-zA-Z0-9_-]+", "_", node_name)
    if len(name) > 64:
        name = name[:64].rstrip("_-") or name[:64]
    return name


def _tool(node: dict, observed: Observed, notes: list[str]) -> ToolSpec:
    kind, parameters = node["type"], node["parameters"]
    name = tool_name(node["name"])
    before = len(notes)
    if kind == LANGCHAIN + "agentTool":
        raise Skip("sub_agent", node["name"])
    if kind.endswith("HitlTool"):
        raise Skip("hitl", node["name"])
    if kind == LANGCHAIN + "toolCalculator":
        description, schema = CALCULATOR_DESCRIPTION, TEXT_INPUT
    elif kind == LANGCHAIN + "toolCode":
        if node["typeVersion"] < 1.2:
            name = parameters.get("name", "")
            notes.append(f"{node['name']}: Code Tool {node['typeVersion']} has no fixture")
        description = parameters.get("description", "")
        schema = _code_schema(node, notes)
    elif kind.endswith("Tool") and not kind.startswith(LANGCHAIN):
        description = _node_description(node, notes)
        try:
            schema = schema_from_parameters(parameters, found := [])
            notes += [f"{node['name']}: {item}" for item in found]
        except FromAiError as error:
            raise Skip("missing_run_data", f"{node['name']}: {error}") from error
    elif kind in TOOLKITS:
        raise Skip("unsupported_feature", f"{node['name']} offers several tools")
    else:
        description = parameters.get("description") or parameters.get("toolDescription") or ""
        schema = inferred_schema(observed.get(node["name"], []))
        notes.append(f"{node['name']}: definition inferred, type {kind.removeprefix(LANGCHAIN)}")
    if description.startswith("="):
        notes.append(f"{node['name']}: the description is an expression, its value is not recorded")
    return ToolSpec(
        name=name,
        node_name=node["name"],
        description=description,
        parameters=schema,
        provenance="declared" if len(notes) == before else "inferred",
    )


def _node_description(node: dict, notes: list[str]) -> str:
    parameters = node["parameters"]
    text = parameters.get("toolDescription") or ""
    if parameters.get("descriptionType") != "auto" and text.strip():
        return text
    if node["type"] == HTTP_TOOL:
        return HTTP_DESCRIPTION
    # n8n takes this text from its node type, which the execution does not contain.
    notes.append(f"{node['name']}: the automatic description is not recorded")
    words = [parameters.get("operation"), parameters.get("resource"), "in", node["name"]]
    return " ".join(word for word in words if word)


def _code_schema(node: dict, notes: list[str]) -> dict:
    if not node["parameters"].get("specifyInputSchema"):
        return TEXT_INPUT
    return declared_schema(node, notes)


def declared_schema(node: dict, notes: list[str]) -> dict:
    """Return the schema from the fields that Code Tool and Structured Output Parser share."""
    parameters = node["parameters"]
    found: list[str] = []
    if parameters.get("schemaType", "fromJson") == "manual":
        schema = sent_root(_json_parameter(parameters["inputSchema"]), found)
    else:
        if node["typeVersion"] < 1.3:
            found.append("an example in an old node version")
        example = _json_parameter(parameters["jsonSchemaExample"])
        if not isinstance(example, dict):
            found.append("an example that is not an object")
        schema = {**schema_of_example(example, found), "$schema": DRAFT_7}
    notes += [f"{node['name']}: no wire-log fixture for {item}" for item in found]
    return schema


def _json_parameter(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value
