"""Per-workflow spending limits, checked before every model call."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal

from app.providers.types import BudgetExceededError, Usage


@dataclass
class Budget:
    max_tokens: int | None = None
    max_cost_usd: Decimal | None = None
    max_seconds: float | None = None
    used_tokens: int = 0
    used_cost_usd: Decimal = Decimal(0)
    # True once any call had no known price: the cost total is then a lower bound.
    cost_incomplete: bool = False
    clock: Callable[[], float] = time.monotonic
    started_at: float = field(default=-1.0)

    def __post_init__(self) -> None:
        if self.started_at < 0:
            self.started_at = self.clock()

    def check(self, estimated_tokens: int) -> None:
        """Raise ``BudgetExceededError`` if a call of this size may not start."""
        if self.max_seconds is not None:
            elapsed = self.clock() - self.started_at
            if elapsed >= self.max_seconds:
                raise BudgetExceededError("time", f"{self.max_seconds}s", f"{elapsed:.0f}s")
        if self.max_tokens is not None:
            would_be = self.used_tokens + estimated_tokens
            if would_be > self.max_tokens:
                raise BudgetExceededError("token", self.max_tokens, would_be)
        if self.max_cost_usd is not None and self.used_cost_usd >= self.max_cost_usd:
            raise BudgetExceededError("cost", self.max_cost_usd, self.used_cost_usd)

    def record(self, usage: Usage, cost: Decimal | None) -> None:
        self.used_tokens += usage.total_tokens
        if cost is None:
            if usage.total_tokens:
                self.cost_incomplete = True
        else:
            self.used_cost_usd += cost
