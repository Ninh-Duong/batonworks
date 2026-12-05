"""The budget of one pipeline run: tool calls, time and rounds (spec 011 FR-046, NFR-005).

The limits come from the pipeline file, which settings.flow bounds. The clock runs only while the run works: the wait
for the user (input, a gate, the final choice) costs nothing. A reader agent takes one call from the budget before each
child tool call; Knowledge base calls are not counted, because they read local files.
"""
from __future__ import annotations

import time
from collections.abc import Callable

from .pipelines import BudgetLimits


class BudgetExceeded(Exception):
    """The run used up its calls (`kind` is "calls") or its time ("time")."""

    def __init__(self, kind: str) -> None:
        super().__init__(f"The run budget of {kind} is used up")
        self.kind = kind


class Budget:
    def __init__(self, limits: BudgetLimits, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.limits = limits
        self._clock = clock
        self._elapsed = 0.0
        self._started: float | None = None
        self.calls = 0

    @property
    def max_rounds_per_agent(self) -> int:
        return self.limits.max_rounds_per_agent

    @property
    def review_rounds(self) -> int:
        return self.limits.review_rounds

    @property
    def elapsed(self) -> float:
        return self._elapsed + (0.0 if self._started is None else self._clock() - self._started)

    @property
    def remaining_seconds(self) -> float:
        return max(0.0, self.limits.max_seconds - self.elapsed)

    @property
    def remaining_calls(self) -> int:
        return max(0, self.limits.max_calls - self.calls)

    @property
    def exceeded(self) -> str | None:
        """"time" or "calls" when a limit is used up, else None."""
        if self.remaining_seconds <= 0:
            return "time"
        return "calls" if self.remaining_calls <= 0 else None

    def start(self) -> None:
        if self._started is None:
            self._started = self._clock()

    def pause(self) -> None:
        if self._started is not None:
            self._elapsed += self._clock() - self._started
            self._started = None

    def take_call(self) -> None:
        """Count one child tool call, or raise BudgetExceeded without counting it."""
        if self.remaining_seconds <= 0:
            raise BudgetExceeded("time")
        if self.remaining_calls <= 0:
            raise BudgetExceeded("calls")
        self.calls += 1
