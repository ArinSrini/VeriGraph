"""A classic three-state circuit breaker (closed → open → half-open), one per provider.

Closed: calls flow. After ``failure_threshold`` consecutive failures the breaker opens and the
router skips the provider for ``reset_after`` seconds. Then one trial call is let through
(half-open); success closes it, failure re-opens it.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import StrEnum


class BreakerState(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


@dataclass
class CircuitBreaker:
    name: str
    failure_threshold: int = 3
    reset_after: float = 30.0
    clock: object = field(default=time.monotonic, repr=False)
    _failures: int = 0
    _opened_at: float | None = None
    _trial_in_flight: bool = False

    def _now(self) -> float:
        return self.clock()  # type: ignore[operator]

    @property
    def state(self) -> BreakerState:
        if self._opened_at is None:
            return BreakerState.CLOSED
        if self._now() - self._opened_at >= self.reset_after:
            return BreakerState.HALF_OPEN
        return BreakerState.OPEN

    def allow(self) -> bool:
        s = self.state
        if s is BreakerState.CLOSED:
            return True
        if s is BreakerState.HALF_OPEN and not self._trial_in_flight:
            self._trial_in_flight = True
            return True
        return False

    def record_success(self) -> None:
        self._failures = 0
        self._opened_at = None
        self._trial_in_flight = False

    def record_failure(self) -> None:
        self._trial_in_flight = False
        self._failures += 1
        if self._failures >= self.failure_threshold or self._opened_at is not None:
            self._opened_at = self._now()

    def snapshot(self) -> dict[str, object]:
        return {"provider": self.name, "state": self.state.value, "failures": self._failures}
