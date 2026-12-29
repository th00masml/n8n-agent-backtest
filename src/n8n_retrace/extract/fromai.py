"""Turn the `$fromAI(...)` calls in node parameters into a JSON Schema.

`$fromAI(key, description, type, defaultValue)` marks a value that the model fills in.
"""

import json
import re
from collections.abc import Iterator
from typing import Any

START = re.compile(r"\$fromAI\s*\(", re.IGNORECASE)
KEY = re.compile(r"[A-Za-z0-9_-]{1,64}")
QUOTES = "\"'`"
TYPES = ("string", "number", "boolean", "json")


class FromAiError(ValueError):
    """n8n rejects this call too."""


def object_schema(properties: dict[str, dict], required: list[str]) -> dict:
    """Return the schema of a tool in the form n8n sends it."""
    schema: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        schema["required"] = required
    schema["additionalProperties"] = False
    schema["$schema"] = "http://json-schema.org/draft-07/schema#"
    return schema


def schema_from_parameters(parameters: dict) -> dict:
    properties: dict[str, dict] = {}
    optional = {}
    for text in _strings(parameters):
        for match in START.finditer(text):
            key, properties_of_key, is_optional = _parse(_arguments(text, match.end()))
            properties[key] = properties_of_key
            optional[key] = is_optional
    return object_schema(properties, [key for key in properties if not optional[key]])


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict | list):
        for child in value.values() if isinstance(value, dict) else value:
            yield from _strings(child)


def _arguments(text: str, start: int) -> list[str]:
    """Split the arguments that begin at `start`. Backslashes are resolved, quotes stay."""
    arguments, current, quote, depth = [], "", "", 1
    position = start
    while position < len(text):
        char = text[position]
        if char == "\\" and position + 1 < len(text):
            position += 1
            current += text[position]
        elif quote:
            current += char
            if char == quote:
                quote = ""
        elif char == ",":
            arguments.append(current.strip())
            current = ""
        else:
            if char in QUOTES:
                quote = char
            depth += (char == "(") - (char == ")")
            if depth == 0:
                if current:
                    arguments.append(current.strip())
                return arguments
            current += char
        position += 1
    raise FromAiError("a $fromAI call has no closing bracket")


def _parse(arguments: list[str]) -> tuple[str, dict, bool]:
    """Return key, property schema and whether the model may leave the value out."""
    key, description, kind, default = ([_unquoted(a) for a in arguments] + [None] * 4)[:4]
    if not key or not KEY.fullmatch(key):
        raise FromAiError(f"invalid $fromAI key {key!r}")
    kind = (kind if kind is not None else "string").lower()
    if kind not in TYPES:
        raise FromAiError(f"invalid $fromAI type {kind!r}")
    # n8n sends no type for json parameters.
    schema: dict[str, Any] = {} if kind == "json" else {"type": kind}
    if description:
        schema["description"] = description
    if default is not None and not (kind == "number" and not default.strip()):
        schema["default"] = _default(default, kind)
    return key, schema, default is not None


def _unquoted(argument: str) -> str:
    quoted = len(argument) > 1 and argument[0] in QUOTES and argument[-1] == argument[0]
    return argument[1:-1] if quoted else argument


def _default(text: str, kind: str) -> Any:
    if kind == "string":
        return text
    try:
        value = json.loads(text.lower() if kind == "boolean" else text)
    except ValueError:
        return text
    return int(value) if isinstance(value, float) and value.is_integer() else value
