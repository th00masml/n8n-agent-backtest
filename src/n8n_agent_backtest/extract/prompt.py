"""Split the flattened prompt and write messages in its form."""

import json
import re
from decimal import Decimal
from typing import Any

from n8n_agent_backtest.extract.skip import Skip

SYSTEM, HUMAN = "System: ", "Human: "


def split_head(prompt: str, template: str | None, history: str = "") -> tuple[str | None, str]:
    """Return the system and user text of a prompt without this run's tool history.

    `history` is the flattened chat history between the two texts. `template` is the system
    message parameter of the agent. It decides if the text has more than one possible boundary.
    """
    boundary = f"{history}\n{HUMAN}" if history else HUMAN
    if prompt.startswith(boundary):
        return None, prompt.removeprefix(boundary)
    if not prompt.startswith(SYSTEM):
        raise Skip("missing_run_data", "the recorded prompt has an unknown form")
    body, boundary = prompt.removeprefix(SYSTEM), "\n" + boundary
    splits = [
        (body[: m.start()], body[m.start() + len(boundary) :])
        # Boundaries can overlap if the system text ends with an example equal to the history.
        for m in re.finditer(f"(?={re.escape(boundary)})", body)
    ]
    if history and not splits:
        raise Skip("missing_run_data", "the chat history does not match the recorded prompt")
    if len(splits) > 1 and template is not None:
        splits = [s for s in splits if _can_produce(template, s[0])]
    if len(splits) != 1:
        raise Skip("prompt_boundary_ambiguous", f"{len(splits)} possible boundaries")
    return splits[0]


def _can_produce(template: str, text: str) -> bool:
    """Say if the parameter can have this value. Expressions stand for any text."""
    if not template.startswith("="):
        return text == template
    first, *middle = re.split(r"\{\{.*?\}\}", template[1:], flags=re.DOTALL)
    if not middle:
        return text == first
    last = middle.pop()
    if not text.startswith(first) or not text.endswith(last):
        return False
    position, end = len(first), len(text) - len(last)
    for part in middle:
        found = text.find(part, position, max(end, 0))
        if found < 0:
            return False
        position = found + len(part)
    return position <= end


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
