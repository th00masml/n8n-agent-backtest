"""Write the JSON Schema of a tool as it leaves n8n.

n8n converts a declared schema to Zod and back, which changes it. Each rule here was seen in a
wire log of the fixtures v3-tools or v3-edges. Any other form is copied and named in `found`,
which lowers the grade of the trajectory.
"""

from typing import Any

DRAFT_7 = "http://json-schema.org/draft-07/schema#"
SCALARS = ("string", "number", "integer", "boolean", "null")
DROPPED = {"$schema", "title", "examples"}
CONSTRAINTS = {
    "string": {"minLength", "maxLength", "pattern", "format"},
    "number": {"minimum", "maximum"},
    "integer": {"minimum", "maximum"},
    "array": {"minItems", "maxItems", "items"},
    "object": {"properties", "required", "additionalProperties"},
}
# n8n removes such keys from an example. The full list is longer.
UNSAFE_KEYS = {"arguments", "constructor", "prototype", "__proto__", "binding", "caller"}


def object_schema(properties: dict[str, dict], required: list[str]) -> dict:
    """Return a complete tool schema."""
    ordered = js_order(properties)
    schema: dict[str, Any] = {"type": "object", "properties": ordered}
    if required:
        schema["required"] = [key for key in ordered if key in required]
    return {**schema, "additionalProperties": False, "$schema": DRAFT_7}


def js_order(properties: dict[str, Any]) -> dict[str, Any]:
    """JavaScript lists keys that are whole numbers first."""
    numbers = sorted((k for k in properties if k.isdecimal() and str(int(k)) == k), key=int)
    return {k: properties[k] for k in [*numbers, *(k for k in properties if k not in numbers)]}


def sent_root(schema: Any, found: list[str]) -> dict:
    root = sent_schema(schema, found)
    if not isinstance(root, dict) or root.get("type") != "object" or "properties" not in root:
        found.append("a schema without properties")
        root = root if isinstance(root, dict) else {}
    return {**root, "$schema": DRAFT_7}


def sent_schema(schema: Any, found: list[str]) -> Any:
    if not isinstance(schema, dict):
        found.append(f"the schema {schema!r}")
        return schema
    kind = schema.get("type")
    if isinstance(kind, list) and (
        "default" in schema or ("integer" in kind and (len(kind) == 1 or schema.get("description")))
    ):
        found.append("a type list with these keywords")
    if isinstance(kind, list) and len(kind) == 1:
        kind = kind[0]
    known = {"type", "description", "default"} | DROPPED
    if "enum" in schema:
        sent = _enum(schema["enum"], found)
        known |= {"enum"} | ({"minLength", "maxLength"} if sent.get("type") == "string" else set())
    elif isinstance(schema.get("const"), str):
        sent = {"type": "string", "const": schema["const"]}
        known |= {"const"}
    elif "anyOf" in schema:
        branches = schema["anyOf"]
        plain = all(isinstance(b, dict) and b.keys() == {"type"} for b in branches)
        sent = _union([b["type"] for b in branches] if plain else [], found)
        known |= {"anyOf"}
    elif isinstance(kind, list):
        sent = _union(kind, found)
    elif kind is None:
        sent = {}
    elif kind in SCALARS or kind in CONSTRAINTS:
        sent = _typed(kind, schema, found)
        known |= CONSTRAINTS.get(kind, set())
    else:
        found.append(f"the type {kind!r}")
        sent = {"type": kind}

    for keyword in sorted(schema.keys() - known):
        found.append(f"the keyword {keyword}")
        sent[keyword] = schema[keyword]
    if schema.get("description"):
        sent["description"] = schema["description"]
    if "default" in schema:
        if not fits(schema["default"], sent):
            found.append("a default that may not fit its type")
        sent["default"] = schema["default"]
    return sent


def _enum(values: list, found: list[str]) -> dict:
    if values and all(isinstance(v, str) for v in values):
        kind = "string"
    elif values and all(type(v) in (int, float) for v in values):
        kind = "number"
    else:
        found.append("an empty or mixed enum")
        return {"enum": values}
    if len(set(values)) != len(values):
        found.append("an enum with repeated values")
    if len(values) == 1:
        return {"type": kind, "const": values[0]}
    return {"type": kind, "enum": values}


def _union(kinds: list, found: list[str]) -> dict:
    plain = all(isinstance(kind, str) and kind in SCALARS for kind in kinds)
    if not plain or len(kinds) < 2 or len(set(kinds)) != len(kinds):
        found.append("a union of other than plain types")
    # A Zod integer is a number with a check, and only types without checks form a type list.
    if "integer" in kinds:
        return {"anyOf": [{"type": kind} for kind in kinds]}
    return {"type": kinds}


def _typed(kind: str, schema: dict, found: list[str]) -> dict:
    if kind == "object":
        return {"type": kind, **_object(schema, found)}
    sent = {"type": kind}
    for keyword in ("minLength", "maxLength", "minimum", "maximum", "minItems", "maxItems"):
        if keyword in schema and keyword in CONSTRAINTS.get(kind, set()):
            sent[keyword] = schema[keyword]
    if kind == "string" and "pattern" in schema:
        sent["pattern"] = _pattern(schema["pattern"], found)
    if kind == "string" and "format" in schema:
        if schema["format"] not in ("email", "date"):
            found.append(f"the format {schema['format']}")
        sent["format"] = schema["format"]
    if kind == "array" and "items" in schema:
        items = sent_schema(schema["items"], found)
        if not _accepts_anything(items):
            sent["items"] = items
    return sent


def _pattern(pattern: str, found: list[str]) -> str:
    """Escape slashes outside of character classes, as the source of a JavaScript RegExp does."""
    if not pattern or "\n" in pattern:
        found.append("an empty or multi-line pattern")
    escaped, in_class, position = "", False, 0
    while position < len(pattern):
        char = pattern[position]
        if char == "\\":
            escaped += pattern[position : position + 2]
            position += 2
            continue
        in_class = char == "[" or (in_class and char != "]")
        escaped += "\\/" if char == "/" and not in_class else char
        position += 1
    return escaped


def _object(schema: dict, found: list[str]) -> dict:
    extra = schema.get("additionalProperties")
    if extra not in (None, True, False):
        found.append("additionalProperties with a schema")
    if "properties" not in schema:
        if extra is False or "required" in schema:
            found.append("a closed object without properties")
        return {"additionalProperties": {}}
    properties = {k: sent_schema(v, found) for k, v in js_order(schema["properties"]).items()}
    sent: dict[str, Any] = {
        "properties": properties,
        "additionalProperties": {} if extra else False,
    }
    # A property that accepts a missing value is never required.
    required = [
        key
        for key, value in properties.items()
        if key in schema.get("required", [])
        and not (_accepts_anything(value) or "default" in value)
    ]
    if required:
        sent["required"] = required
    return sent


def _accepts_anything(sent: Any) -> bool:
    return isinstance(sent, dict) and not sent.keys() - {"description", "default"}


def fits(default: Any, sent: dict) -> bool:
    """Say if a default surely satisfies its own schema. If it does not, n8n requires the value."""
    if "enum" in sent or "const" in sent:
        allowed = sent.get("enum", [sent.get("const")])
        return not isinstance(default, bool) and default in allowed
    kind = sent.get("type")
    if kind == "string":
        return isinstance(default, str) and not sent.keys() & CONSTRAINTS["string"]
    if kind == "boolean":
        return isinstance(default, bool)
    if kind in ("number", "integer") and type(default) in (int, float):
        whole = kind == "number" or float(default).is_integer()
        low, high = sent.get("minimum", default), sent.get("maximum", default)
        return whole and low <= default <= high
    return False


def schema_of_example(value: Any, found: list[str]) -> dict:
    """Infer the schema of an example. Every property is required."""
    if isinstance(value, dict):
        if not value or value.keys() & UNSAFE_KEYS:
            found.append("an empty object or a reserved key in the example")
        properties = {k: schema_of_example(v, found) for k, v in js_order(value).items()}
        return {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        }
    if isinstance(value, list):
        # n8n does not look into a list inside a list.
        items = [
            {"type": "array"} if isinstance(v, list) else schema_of_example(v, found) for v in value
        ]
        if any(item != items[0] for item in items):
            found.append("a list of different items in the example")
        return {"type": "array", "items": items[0]} if items else {"type": "array"}
    if isinstance(value, bool):
        return {"type": "boolean"}
    if isinstance(value, int | float):
        return {"type": "number"}
    return {"type": "null"} if value is None else {"type": "string"}


def inferred_schema(values: list) -> dict:
    """Guess a schema that accepts all recorded values."""
    if all(isinstance(value, dict) for value in values):
        keys = dict.fromkeys(key for value in values for key in value)
        schema: dict[str, Any] = {
            "type": "object",
            "properties": {k: inferred_schema([v[k] for v in values if k in v]) for k in keys},
        }
        if required := [key for key in keys if all(key in value for value in values)]:
            schema["required"] = required
        return schema
    if all(isinstance(value, list) for value in values):
        items = [item for value in values for item in value]
        return {"type": "array", "items": inferred_schema(items)} if items else {"type": "array"}
    kinds = [{"type": _type(value)} for value in values]
    return kinds[0] if all(kind == kinds[0] for kind in kinds) else {}


def _type(value: Any) -> str:
    return schema_of_example(value, [])["type"]
