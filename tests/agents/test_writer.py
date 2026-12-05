"""The Writer's request: plan, report, locked tests, and the review of the last round, cut to a bound (spec 011 T094)."""
from __future__ import annotations

import inspect
import unittest

from batonworks.agents.writer import (
    CHECK_FAILURE_CHARS, LOCKED_NOTICE, PLAN_CHARS, REPORT_CHARS, REVIEW_CHARS, build_writer_request,
)

PLAN = "1. Refuse an order with no lines in place().\n2. Raise OrderError with a clear message."
REPORT = "The retry in orders.py is capped at three; the refund path never checks the line count."
LOCKED = ["tests/test_orders.py", "tests/fixtures/orders.json"]
FINDING = "orders.py:41 the empty-order check runs after the order is saved [src-1a2b]"
TAIL = "FAILED tests/test_orders.py::test_zero_lines - AssertionError\n1 failed, 3 passed"


class RoundOneTest(unittest.TestCase):
    def setUp(self) -> None:
        self.request = build_writer_request(PLAN, REPORT, LOCKED)

    def test_it_holds_the_plan_the_report_and_every_locked_path(self) -> None:
        for part in (PLAN, REPORT, *LOCKED):
            self.assertIn(part, self.request)
        self.assertIn("- tests/test_orders.py\n- tests/fixtures/orders.json", self.request)

    def test_it_says_plainly_that_the_tests_are_locked_and_are_the_specification(self) -> None:
        self.assertIn(LOCKED_NOTICE, self.request)
        self.assertIn("Do not change them in any way", self.request)
        self.assertIn("They are the specification", self.request)
        self.assertIn("your task is to make them pass", self.request)

    def test_it_gives_the_cli_its_rules(self) -> None:
        for rule in ("Only change files inside the working directory", "Do not run commands that need the network",
                     "Do not touch the locked test files", "Keep the change small and in the project's style",
                     "write no summary, notes or documentation file", "Do not commit, push or create a branch"):
            self.assertIn(rule, self.request)

    def test_the_first_round_has_no_round_note_and_no_review_part(self) -> None:
        for part in ("## Round", "Blocking findings", "Failing test or lint output"):
            self.assertNotIn(part, self.request)

    def test_without_a_report_there_is_no_empty_report_part(self) -> None:
        # a run passes none: the approved plan is the report, so the request holds the plan and the locked tests only
        request = build_writer_request(PLAN, "", LOCKED)
        self.assertNotIn("Analysis report", request)
        self.assertNotIn("Analysis report", build_writer_request(PLAN, "  \n", LOCKED, round_number=2, review=[FINDING]))
        self.assertTrue(request.index("## Locked test files") < request.index("## Approved plan"))

    def test_without_locked_tests_the_list_says_none(self) -> None:
        self.assertIn("- (none)", build_writer_request(PLAN, REPORT, []))

    def test_the_same_input_gives_the_same_text(self) -> None:
        again = build_writer_request(PLAN, REPORT, list(LOCKED))
        self.assertEqual(again, self.request)
        self.assertEqual(build_writer_request(PLAN, REPORT, LOCKED, round_number=2, review=[FINDING], check_failures=TAIL),
                         build_writer_request(PLAN, REPORT, tuple(LOCKED), round_number=2, review=(FINDING,), check_failures=TAIL))


class LaterRoundTest(unittest.TestCase):
    def test_round_two_holds_the_blocking_findings_and_the_failure_tail_after_the_plan(self) -> None:
        request = build_writer_request(PLAN, REPORT, LOCKED, round_number=2, review=[FINDING, "second finding"], check_failures=TAIL)
        self.assertIn("## Round 2", request)
        self.assertIn(f"- {FINDING}\n- second finding", request)
        self.assertIn(TAIL, request)
        self.assertLess(request.index(PLAN), request.index(FINDING))
        self.assertLess(request.index(FINDING), request.index(TAIL))

    def test_an_empty_review_and_an_empty_tail_add_nothing(self) -> None:
        plain = build_writer_request(PLAN, REPORT, LOCKED, round_number=2)
        for review, tail in (((), ""), (("", "  "), "  \n"), ([], " ")):
            with self.subTest(review=review, tail=tail):
                request = build_writer_request(PLAN, REPORT, LOCKED, round_number=2, review=review, check_failures=tail)
                self.assertEqual(request, plain)
                self.assertNotIn("Blocking findings", request)
                self.assertNotIn("Failing test or lint output", request)

    def test_only_what_is_given_is_added(self) -> None:
        only_review = build_writer_request(PLAN, REPORT, LOCKED, round_number=2, review=[FINDING])
        self.assertIn("Blocking findings", only_review)
        self.assertNotIn("Failing test or lint output", only_review)
        only_tail = build_writer_request(PLAN, REPORT, LOCKED, round_number=3, check_failures=TAIL)
        self.assertIn("## Round 3", only_tail)
        self.assertIn("Failing test or lint output", only_tail)
        self.assertNotIn("Blocking findings", only_tail)


class BoundTest(unittest.TestCase):
    def test_a_long_report_keeps_its_start_and_says_it_was_cut(self) -> None:
        report = "START-" + "r" * (REPORT_CHARS * 2) + "-END"
        request = build_writer_request(PLAN, report, LOCKED)
        self.assertIn("START-", request)
        self.assertNotIn("-END", request)
        self.assertIn(f"The report was cut: the first {REPORT_CHARS} of {len(report)} characters are shown.", request)

    def test_a_long_failure_output_keeps_its_end_and_says_it_was_cut(self) -> None:
        output = "BEGIN-" + "f" * (CHECK_FAILURE_CHARS * 2) + "-1 failed, 3 passed"
        request = build_writer_request(PLAN, REPORT, LOCKED, round_number=2, check_failures=output)
        self.assertIn("-1 failed, 3 passed", request)
        self.assertNotIn("BEGIN-", request)
        self.assertIn(f"The output was cut: the last {CHECK_FAILURE_CHARS} of {len(output)} characters are shown.", request)

    def test_a_long_plan_and_long_findings_are_cut_too(self) -> None:
        request = build_writer_request("p" * (PLAN_CHARS + 1), REPORT, LOCKED, round_number=2, review=["f" * (REVIEW_CHARS + 1)])
        self.assertIn("The plan was cut", request)
        self.assertIn("The findings were cut", request)

    def test_text_within_the_limits_is_not_cut_and_has_no_note(self) -> None:
        request = build_writer_request("p" * PLAN_CHARS, "r" * REPORT_CHARS, LOCKED, round_number=2, check_failures="c" * CHECK_FAILURE_CHARS)
        self.assertNotIn("was cut", request)

    def test_the_worst_case_stays_under_sixty_thousand_characters(self) -> None:
        locked = [f"tests/{'d' * 180}/test_{n}.py" for n in range(20)]
        request = build_writer_request("p" * 10**6, "r" * 10**6, locked, round_number=2, review=["f" * 10**6], check_failures="c" * 10**6)
        self.assertLess(len(request), 60_000)


class IsolationTest(unittest.TestCase):
    def test_there_is_no_parameter_for_the_criteria_or_the_signatures(self) -> None:
        names = set(inspect.signature(build_writer_request).parameters)
        self.assertEqual(names, {"plan", "report", "locked_tests", "round_number", "review", "check_failures"})
        self.assertFalse({name for name in names if "criteria" in name or "signature" in name})

    def test_a_word_the_caller_kept_out_never_appears(self) -> None:
        kept_out = ("CRITERIA_MARKER_5521", "SIGNATURE_MARKER_5521")
        request = build_writer_request(PLAN, REPORT, LOCKED, round_number=2, review=[FINDING], check_failures=TAIL)
        for marker in kept_out:
            self.assertNotIn(marker, request)

    def test_the_fixed_text_never_names_the_test_agents_inputs(self) -> None:
        request = build_writer_request("", "", [], round_number=2, review=["x"], check_failures="x").lower()
        self.assertNotIn("criteria", request)
        self.assertNotIn("signature", request)


if __name__ == "__main__":
    unittest.main()
