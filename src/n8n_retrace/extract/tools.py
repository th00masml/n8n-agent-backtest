"""Rebuild the tool definitions the model saw from the workflow."""

import json
import re
from typing import Any

from n8n_retrace.extract.fromai import FromAiError, object_schema, schema_from_parameters
from n8n_retrace.extract.locate import LANGCHAIN, Agent
from n8n_retrace.extract.skip import Skip
from n8n_retrace.schema import ToolSpec

HTTP_TOOL = "n8n-nodes-base.httpRequestTool"
HTTP_DESCRIPTION = "Makes an HTTP request and returns the response data"
CALCULATOR_DESCRIPTION = (
    "Useful for getting the result of a math expression. The input to this tool should be a "
    "valid mathematical expression that could be executed by a simple calculator."
)
TEXT_INPUT = object_schema({"input": {"type": "string"}}, [])

PLAIN_TYPES = ("string", "number", "integer", "boolean", "null")
DROPPED = {"$schema", "title", "examples"}
COPIED = {
    "type",
    "description",
    "default",
    "minLength",
    "maxLength",
    "pattern",
    "minimum",
    "maximum",
    "minItems",
    "maxItems",
}


def tool_specs(agent: Agent) -> tuple[list[ToolSpec], list[str]]:
    """Return the tools in the order on the wire, and notes on what is not certain."""
    notes: list[str] = []
    # n8n sends the tools in reverse connection order.
    nodes = reversed(agent.sub_nodes.get("ai_tool", []))
    return [_tool(node, notes) for node in nodes], notes


def tool_name(node_name: str) -> str:
    name = re.sub(r"[^a-zA-Z0-9_-]+", "_", node_name)
    if len(name) > 64:
        name = name[:64].rstrip("_-") or name[:64]
    return name


def _tool(node: dict, notes: list[str]) -> ToolSpec:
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
            schema = schema_from_parameters(parameters)
        except FromAiError as error:
            raise Skip("missing_run_data", f"{node['name']}: {error}") from error
    else:
        raise Skip("unsupported_feature", f"tool type {kind}")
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
    parameters = node["parameters"]
    if not parameters.get("specifyInputSchema"):
        return TEXT_INPUT
    found: list[str] = []
    if parameters.get("schemaType", "fromJson") == "manual":
        declared = _json_parameter(parameters["inputSchema"])
        root = _sent_schema(declared, found)
    else:
        if node["typeVersion"] < 1.3:
            found.append(f"Code Tool {node['typeVersion']} with an example")
        root = _schema_of_example(_json_parameter(parameters["jsonSchemaExample"]), found)
    if root.get("type") != "object" or "properties" not in root:
        found.append("a schema without properties")
    notes += [f"{node['name']}: no wire-log fixture for {item}" for item in found]
    return {**root, "$schema": "http://json-schema.org/draft-07/schema#"}


def _json_parameter(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _sent_schema(schema: Any, found: list[str]) -> Any:
    """Return the schema as it leaves n8n, which converts it to Zod and back.

    Each rule was seen in the wire log of the fixture v3-tools. Anything else is copied and
    named in `found`.
    """
    if not isinstance(schema, dict):
        found.append(f"the schema {schema!r}")
        return schema
    sent = {k: v for k, v in schema.items() if k in COPIED}
    rest = schema.keys() - COPIED - DROPPED
    kind = schema.get("type")
    if isinstance(kind, list):
        if not set(kind) <= set(PLAIN_TYPES) or schema.keys() - {"type", "description"}:
            found.append("a type list with other keywords")
    elif kind == "object":
        rest -= {"properties", "required", "additionalProperties"}
        sent |= _sent_object(schema, found)
    elif kind == "array":
        rest -= {"items"}
        if "items" in schema:
            sent["items"] = _sent_schema(schema["items"], found)

    if "enum" in schema:
        rest.discard("enum")
        sent["enum"] = schema["enum"]
        if all(isinstance(v, str) for v in schema["enum"]):
            sent["type"] = "string"
        elif all(type(v) in (int, float) for v in schema["enum"]):
            sent["type"] = "number"
        else:
            found.append("a mixed enum")
    if isinstance(schema.get("const"), str):
        rest.discard("const")
        sent |= {"type": "string", "const": schema["const"]}
    if schema.get("format") in ("email", "date"):
        rest.discard("format")
        sent["format"] = schema["format"]
    branches = schema.get("anyOf")
    if isinstance(branches, list) and all(
        isinstance(b, dict) and b.keys() == {"type"} and b["type"] in PLAIN_TYPES for b in branches
    ):
        rest.discard("anyOf")
        sent["type"] = [b["type"] for b in branches]

    for keyword in sorted(rest):
        found.append(f"the keyword {keyword}")
        sent[keyword] = schema[keyword]
    return sent


def _sent_object(schema: dict, found: list[str]) -> dict:
    extra = schema.get("additionalProperties")
    if extra not in (None, True, False):
        found.append("additionalProperties with a schema")
        return {
            k: schema[k] for k in ("properties", "required", "additionalProperties") if k in schema
        }
    if "properties" not in schema:
        if extra is False or "required" in schema:
            found.append("a closed object without properties")
        return {"additionalProperties": {}}
    properties = schema["properties"]
    sent: dict[str, Any] = {
        "properties": {k: _sent_schema(v, found) for k, v in properties.items()},
        "additionalProperties": {} if extra else False,
    }
    # A property with a default is optional, even if the schema requires it.
    wanted = set(schema.get("required", []))
    required = [k for k, v in properties.items() if k in wanted and "default" not in v]
    if required:
        sent["required"] = required
    return sent


def _schema_of_example(value: Any, found: list[str]) -> dict:
    """Infer the schema of an example. Every property is required."""
    if isinstance(value, dict):
        if not value:
            found.append("an empty object in the example")
        properties = {k: _schema_of_example(v, found) for k, v in value.items()}
        return {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        }
    if isinstance(value, list):
        items = [_schema_of_example(v, found) for v in value]
        if any(item != items[0] for item in items):
            found.append("a list of different items in the example")
        return {"type": "array", "items": items[0]} if items else {"type": "array"}
    if isinstance(value, bool):
        return {"type": "boolean"}
    if isinstance(value, int | float):
        return {"type": "number"}
    return {"type": "null"} if value is None else {"type": "string"}
