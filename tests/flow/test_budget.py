"""The run budget: calls, time and rounds, bounded by the pipeline and the settings (spec 011 T063, FR-046)."""
from __future__ import annotations

import unittest

from batonworks.flow.budget import Budget, BudgetExceeded
from batonworks.flow.pipelines import BudgetLimits


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class BudgetTest(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = Clock()
        self.budget = Budget(BudgetLimits(max_seconds=60, max_calls=3, max_rounds_per_agent=5, review_rounds=2), clock=self.clock)

    def test_calls_are_counted_until_the_limit(self) -> None:
        for _ in range(3):
            self.budget.take_call()
        self.assertEqual((self.budget.calls, self.budget.remaining_calls), (3, 0))
        with self.assertRaises(BudgetExceeded) as raised:
            self.budget.take_call()
        self.assertEqual(raised.exception.kind, "calls")
        self.assertEqual(self.budget.calls, 3)  # the refused call is not counted

    def test_time_counts_only_while_the_budget_runs(self) -> None:
        self.budget.start()
        self.clock.now += 20
        self.budget.pause()
        self.clock.now += 1000  # waiting for the user costs nothing
        self.assertEqual(self.budget.elapsed, 20)
        self.budget.start()
        self.clock.now += 30
        self.assertEqual((self.budget.elapsed, self.budget.remaining_seconds), (50, 10))

    def test_a_call_after_the_time_is_up_is_refused_as_a_time_overrun(self) -> None:
        self.budget.start()
        self.clock.now += 61
        with self.assertRaises(BudgetExceeded) as raised:
            self.budget.take_call()
        self.assertEqual(raised.exception.kind, "time")

    def test_the_exceeded_kind_is_reported_without_raising(self) -> None:
        self.assertIsNone(self.budget.exceeded)
        self.budget.start()
        self.clock.now += 61
        self.assertEqual(self.budget.exceeded, "time")

    def test_the_rounds_per_agent_and_the_review_rounds_come_from_the_limits(self) -> None:
        self.assertEqual((self.budget.max_rounds_per_agent, self.budget.review_rounds), (5, 2))

    def test_starting_twice_does_not_double_count(self) -> None:
        self.budget.start()
        self.clock.now += 5
        self.budget.start()
        self.clock.now += 5
        self.assertEqual(self.budget.elapsed, 10)

    def test_time_left_never_goes_below_zero(self) -> None:
        self.budget.start()
        self.clock.now += 500
        self.assertEqual(self.budget.remaining_seconds, 0)


if __name__ == "__main__":
    unittest.main()
