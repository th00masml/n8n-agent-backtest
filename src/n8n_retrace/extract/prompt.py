"""Split the flattened prompt and write messages in its form."""

import json
import re
from decimal import Decimal
from typing import Any

from n8n_retrace.extract.skip import Skip

SYSTEM, HUMAN = "System: ", "Human: "


def split_head(prompt: str, template: str | None) -> tuple[str | None, str]:
    """Return the system and user text of a prompt without history.

    `template` is the system message parameter of the agent. It decides if the text has more
    than one possible boundary.
    """
    if prompt.startswith(HUMAN):
        return None, prompt.removeprefix(HUMAN)
    if not prompt.startswith(SYSTEM):
        raise Skip("missing_run_data", "the recorded prompt has an unknown form")
    body, boundary = prompt.removeprefix(SYSTEM), "\n" + HUMAN
    splits = [
        (body[: m.start()], body[m.start() + len(boundary) :])
        for m in re.finditer(re.escape(boundary), body)
    ]
    if len(splits) > 1 and template is not None:
        pattern = _pattern(template)
        splits = [s for s in splits if pattern.fullmatch(s[0])]
    if len(splits) != 1:
        raise Skip("prompt_boundary_ambiguous", f"{len(splits)} possible boundaries")
    return splits[0]


def _pattern(template: str) -> re.Pattern[str]:
    """Match every text the parameter can produce. Expressions match anything."""
    if not template.startswith("="):
        return re.compile(re.escape(template))
    fixed = re.split(r"\{\{.*?\}\}", template[1:], flags=re.DOTALL)
    return re.compile(".*".join(re.escape(part) for part in fixed), re.DOTALL)


def js_json(value: Any) -> str:
    """Write JSON exactly as JavaScript's JSON.stringify does."""
    if isinstance(value, dict):
        return "{" + ",".join(f"{js_json(k)}:{js_json(v)}" for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ",".join(js_json(v) for v in value) + "]"
    if isinstance(value, float):
        return _js_number(value)
    text = json.dumps(value, ensure_ascii=False)
    return re.sub(r"[\ud800-\udfff]", lambda m: f"\\u{ord(m[0]):04x}", text)


def _js_number(value: float) -> str:
    if value.is_integer() and abs(value) < 1e21:
        return str(int(value))
    if abs(value) >= 1e-6 and abs(value) < 1e21:
        return format(Decimal(repr(value)), "f")
    return re.sub(r"e([+-])0+", r"e\1", repr(value))
