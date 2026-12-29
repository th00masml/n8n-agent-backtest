"""Reasons for leaving an execution out."""

from typing import Literal, get_args

Reason = Literal[
    "redacted",
    "too_large",
    "no_agent",
    "unsupported_agent_version",
    "unsupported_feature",
    "multi_item",
    "binary_input",
    "sub_agent",
    "hitl",
    "thinking_blocks",
    "prompt_boundary_ambiguous",
    "missing_run_data",
]
REASONS: tuple[str, ...] = get_args(Reason)


class Skip(Exception):
    """The request cannot be rebuilt from this execution."""

    def __init__(self, reason: Reason, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail
