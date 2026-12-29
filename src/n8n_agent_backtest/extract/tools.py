"""Rebuild the tool definitions the model saw from the workflow."""

import json
import re
from typing import Any, NamedTuple

from n8n_agent_backtest.extract.fromai import FromAiError, schema_from_parameters
from n8n_agent_backtest.extract.locate import LANGCHAIN, Agent
from n8n_agent_backtest.extract.schemas import (
    DRAFT_7,
    inferred_schema,
    object_schema,
    schema_of_example,
    sent_root,
)
from n8n_agent_backtest.extract.skip import Skip
from n8n_agent_backtest.schema import ToolSpec

HTTP_TOOL = "n8n-nodes-base.httpRequestTool"
HTTP_DESCRIPTION = "Makes an HTTP request and returns the response data"
CALCULATOR_DESCRIPTION = (
    "Useful for getting the result of a math expression. The input to this tool should be a "
    "valid mathematical expression that could be executed by a simple calculator."
)
TOOLKITS = (LANGCHAIN + "mcpClientTool", "@n8n/mcp-registry.")
TEXT_INPUT = object_schema({"input": {"type": "string"}}, [])
TEXT_TOOLS = {"toolThink", "toolWikipedia", "toolSearXng", "toolVectorStore"}
VECTOR_STORE_INPUT = {"type": "string", "description": "Query to search for. Required"}


class Observation(NamedTuple):
    """The arguments of one recorded call."""

    node: str  # node id, which stays the same if the node is renamed
    version: str | None  # workflow version
    arguments: dict


def tool_specs(
    agent: Agent, observed: list[Observation], version: str | None
) -> tuple[list[ToolSpec], list[str]]:
    """Return the tools in the order on the wire, and notes on what is not certain."""
    notes: list[str] = []
    # n8n sends the tools in reverse connection order.
    nodes = reversed(agent.sub_nodes.get("ai_tool", []))
    return [_tool(node, observed, version, notes) for node in nodes], notes


def has_unknown_definition(node: dict) -> bool:
    """Say if no rule verified on the wire gives the tool definition of this node."""
    kind = node["type"]
    known = (LANGCHAIN + "toolCalculator", LANGCHAIN + "toolCode")
    return kind not in known and not kind.endswith("Tool")


def observed_arguments(agent: Agent, version: str | None) -> list[Observation]:
    """Return the arguments of the recorded calls of tools without a verified definition."""
    observed = []
    for node in agent.sub_nodes.get("ai_tool", []):
        if not has_unknown_definition(node):
            continue
        for run in agent.run_data.get(node["name"], []):
            arguments = run["inputOverride"]["ai_tool"][0][0]["json"]
            if agent.version < 3 and arguments.keys() == {"query"}:
                # Agent 2 records the text or the arguments of these tools this way.
                query = arguments["query"]
                arguments = query if isinstance(query, dict) else {"input": query}
            observed.append(Observation(_key(node), version, arguments))
    return observed


def _key(node: dict) -> str:
    return node.get("id") or node["name"]


def tool_name(node_name: str) -> str:
    name = re.sub(r"[^a-zA-Z0-9_-]+", "_", node_name)
    if len(name) > 64:
        name = name[:64].rstrip("_-") or name[:64]
    return name


def _tool(
    node: dict, observed: list[Observation], version: str | None, notes: list[str]
) -> ToolSpec:
    kind, parameters = node["type"], node["parameters"]
    name = tool_name(node["name"])
    before = len(notes)
    if kind == LANGCHAIN + "agentTool":
        raise Skip("sub_agent", node["name"])
    if kind.endswith("HitlTool"):
        raise Skip("hitl", node["name"])
    if kind.startswith(TOOLKITS):
        raise Skip("unsupported_feature", f"{node['name']} offers several tools")
    if kind == LANGCHAIN + "toolCalculator":
        description, schema = CALCULATOR_DESCRIPTION, TEXT_INPUT
    elif kind == LANGCHAIN + "toolCode":
        if node["typeVersion"] < 1.2:
            name = parameters.get("name", "")
            notes.append(f"{node['name']}: Code Tool {node['typeVersion']} has no fixture")
        description = parameters.get("description", "")
        schema = _code_schema(node, notes)
    elif kind.endswith("Tool"):
        description = _node_description(node, notes)
        schema = _from_ai_schema(node, notes)
    else:
        name = _own_name(node) or name
        if name.startswith("="):
            notes.append(f"{node['name']}: the name is an expression, its value is not recorded")
        description = parameters.get("description") or parameters.get("toolDescription") or ""
        schema = _unverified_schema(node, notes) or _guessed_schema(node, observed, version, notes)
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


def _own_name(node: dict) -> str | None:
    """Return the name of a tool that does not take it from its node."""
    kind, version = node["type"].removeprefix(LANGCHAIN), node["typeVersion"]
    parameters = node["parameters"]
    if (kind == "toolWorkflow" and version <= 2.1) or (kind == "toolVectorStore" and version <= 1):
        return parameters.get("name")
    if parameters.get("mode") == "retrieve-as-tool" and version < 1.3:
        return parameters.get("toolName")
    if kind == "toolThink" and version == 1:
        return "thinking_tool"
    return "searxng-search" if kind == "toolSearXng" else None


def _unverified_schema(node: dict, notes: list[str]) -> dict | None:
    """Return the schema that the n8n source gives a tool without a wire-log fixture."""
    kind, parameters = node["type"].removeprefix(LANGCHAIN), node["parameters"]
    if kind in TEXT_TOOLS:
        return TEXT_INPUT
    if parameters.get("mode") == "retrieve-as-tool":
        return _from_ai_schema(node, notes, {"input": VECTOR_STORE_INPUT})
    if kind == "toolWorkflow" and node["typeVersion"] >= 2:
        inputs = (parameters.get("workflowInputs") or {}).get("schema")
        schema = _from_ai_schema(node, notes)
        return schema if inputs and schema["properties"] else TEXT_INPUT
    return None


def _from_ai_schema(node: dict, notes: list[str], extra: dict[str, dict] | None = None) -> dict:
    try:
        schema = schema_from_parameters(node["parameters"], found := [])
    except FromAiError as error:
        raise Skip("missing_run_data", f"{node['name']}: {error}") from error
    notes += [f"{node['name']}: {item}" for item in found]
    if extra:
        required = [*schema.get("required", []), *extra]
        return object_schema({**schema["properties"], **extra}, required)
    return schema


def _guessed_schema(
    node: dict, observed: list[Observation], version: str | None, notes: list[str]
) -> dict:
    """Guess the schema from recorded calls, if possible of the same workflow version."""
    seen = [o for o in observed if o.node == _key(node)]
    calls = [o.arguments for o in seen if o.version == version]
    if not calls:
        other = "the schema comes from calls in other versions of the workflow"
        none = "no recorded call, its parameters are unknown"
        notes.append(f"{node['name']}: {other if seen else none}")
    return inferred_schema(calls or [o.arguments for o in seen])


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
