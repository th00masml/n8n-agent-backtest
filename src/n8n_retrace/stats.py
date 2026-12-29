"""Shares with a bootstrap interval over executions."""

import math
import random
from collections.abc import Iterable
from dataclasses import dataclass

RESAMPLES = 2000
SEED = 0
MIN_EXECUTIONS = 10


@dataclass(frozen=True)
class Share:
    count: int
    total: int
    executions: int  # that have at least one case
    interval: tuple[float, float] | None  # 95%, None below MIN_EXECUTIONS

    @property
    def value(self) -> float | None:
        return self.count / self.total if self.total else None


def share(per_execution: Iterable[tuple[int, int]]) -> Share:
    """Add up one (count, total) pair per execution.

    Steps of one execution depend on each other, so the bootstrap draws whole executions.
    """
    pairs = [pair for pair in per_execution if pair[1]]
    interval = None
    if len(pairs) >= MIN_EXECUTIONS:
        draw = random.Random(SEED)
        values = sorted(_value(draw.choices(pairs, k=len(pairs))) for _ in range(RESAMPLES))
        interval = _percentile(values, 0.025), _percentile(values, 0.975)
    return Share(sum(c for c, _ in pairs), sum(t for _, t in pairs), len(pairs), interval)


def _value(pairs: list[tuple[int, int]]) -> float:
    return sum(c for c, _ in pairs) / sum(t for _, t in pairs)


def _percentile(values: list[float], q: float) -> float:
    position = q * (len(values) - 1)
    low = math.floor(position)
    high = min(low + 1, len(values) - 1)
    return values[low] + (values[high] - values[low]) * (position - low)
