"""Turn the `$fromAI(...)` calls in node parameters into a JSON Schema.

`$fromAI(key, description, type, defaultValue)` marks a value that the model fills in.
"""

import json
import re
from collections.abc import Iterator
from typing import Any

from n8n_agent_backtest.extract.schemas import fits, object_schema

START = re.compile(r"\$fromAI\s*\(", re.IGNORECASE)
KEY = re.compile(r"[A-Za-z0-9_-]{1,64}")
QUOTES = "\"'`"
NUMBER = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)(e[+-]?\d+)?", re.IGNORECASE)
TYPES = ("string", "number", "boolean", "json")


class FromAiError(ValueError):
    """n8n rejects this call too."""


def schema_from_parameters(parameters: dict, found: list[str] | None = None) -> dict:
    """Return the tool schema. `found` collects what is not certain."""
    found = [] if found is None else found
    properties: dict[str, dict] = {}
    optional: dict[str, bool] = {}
    for text in _strings(parameters):
        for match in START.finditer(text):
            key, schema, is_optional = _parse(_arguments(text, match.end()), found)
            properties[key], optional[key] = schema, is_optional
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


def _parse(arguments: list[str], found: list[str]) -> tuple[str, dict, bool]:
    """Return key, property schema and whether the model may leave the value out."""
    key, description, kind, default = ([_unquoted(a) for a in arguments] + [None] * 4)[:4]
    if not key or not KEY.fullmatch(key):
        raise FromAiError(f"invalid $fromAI key {key!r}")
    kind = (kind if kind is not None else "string").lower()
    if kind not in TYPES:
        raise FromAiError(f"invalid $fromAI type {kind!r}")
    # n8n sends no type for json parameters.
    schema: dict[str, Any] = {} if kind == "json" else {"type": kind}
    if description and description.strip():
        schema["description"] = description.strip()
    if default is not None and not (kind == "number" and not default.strip()):
        schema["default"] = value = _default(default, kind)
        fitting = bool(value) and isinstance(value, dict | list) if kind == "json" else None
        if not (fitting if fitting is not None else fits(value, schema)):
            found.append(f"the default of {key} may not fit its type")
    return key, schema, default is not None


def _unquoted(argument: str) -> str:
    if len(argument) < 2 or argument[0] not in QUOTES or argument[-1] != argument[0]:
        return argument
    # n8n resolves escapes in quoted arguments a second time.
    text = argument[1:-1]
    for char in "'`\"\\":
        text = text.replace("\\" + char, char)
    return text


def _default(text: str, kind: str) -> Any:
    if kind == "string":
        return text
    if kind == "number":
        value = float(text) if NUMBER.fullmatch(text.strip()) else text
        return int(value) if isinstance(value, float) and value.is_integer() else value
    try:
        return json.loads(text.lower() if kind == "boolean" else text)
    except ValueError:
        return text
