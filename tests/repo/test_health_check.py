"""The health gate's runner and report (scripts/health_check.py), with stubbed cases: no Hub is started."""
from __future__ import annotations

import asyncio
import unittest
from unittest.mock import patch

from scripts.health_check import (CASES, Case, CaseResult, CheckFailed, expect, format_table, main, run_case, run_cases,
                                  select_cases)


async def _passes(_session) -> str:
    return "fine"


async def _fails(_session) -> str:
    expect(False, "reason shown")
    return "unreachable"


async def _hangs(_session) -> str:
    await asyncio.sleep(30)
    return "unreachable"


async def _breaks(_session) -> str:
    raise RuntimeError("boom")


class HealthRunnerTest(unittest.TestCase):
    def test_each_case_reports_pass_or_fail_with_its_reason(self) -> None:
        cases = (Case("H1", "ok case", 1, _passes), Case("H2", "bad case", 1, _fails), Case("H3", "broken", 1, _breaks))
        results = asyncio.run(run_cases(cases, session=None))
        self.assertEqual([(r.case_id, r.ok, r.detail) for r in results],
                         [("H1", True, "fine"), ("H2", False, "reason shown"), ("H3", False, "RuntimeError: boom")])

    def test_a_case_past_its_deadline_fails_as_a_timeout(self) -> None:
        result = asyncio.run(asyncio.wait_for(run_case(Case("H5", "slow", 0.05, _hangs), None), 5))
        self.assertFalse(result.ok)
        self.assertEqual(result.detail, "timeout after 0 s")
        self.assertLess(result.seconds, 5)

    def test_the_table_lists_every_case_and_a_verdict(self) -> None:
        lines = format_table([CaseResult("H1", "one", True, 0.2, "ok"), CaseResult("H2", "two", False, 1.5, "bad")])
        self.assertRegex(lines[0], r"^H1\s+PASS\s+one\s+0\.2 s\s+ok$")
        self.assertRegex(lines[1], r"^H2\s+FAIL\s+two\s+1\.5 s\s+bad$")
        self.assertEqual(lines[-1], "health=FAIL (1/2 cases)")

    def test_cases_are_selected_by_id_and_unknown_ids_stop_the_run(self) -> None:
        self.assertEqual([case.case_id for case in select_cases(None)], [f"H{n}" for n in range(1, 11)])
        self.assertEqual([case.case_id for case in select_cases(["h5", "H1"])], ["H1", "H5"])
        with self.assertRaises(SystemExit):
            select_cases(["H42"])

    def test_every_case_has_a_bounded_deadline(self) -> None:
        self.assertTrue(all(0 < case.deadline <= 60 for case in CASES))

    def test_exit_code_is_non_zero_when_any_case_fails(self) -> None:
        for results, code in (([CaseResult("H1", "a", True, 0, "")], 0), ([CaseResult("H1", "a", False, 0, "x")], 1)):
            with self.subTest(code=code), patch("scripts.health_check.run_offline", new=lambda _cases, r=results: r), \
                 patch("scripts.health_check.asyncio.run", side_effect=lambda value: value), patch("builtins.print"):
                self.assertEqual(main(["--case", "H1"]), code)

    def test_check_failed_carries_its_reason(self) -> None:
        with self.assertRaises(CheckFailed) as raised:
            expect(False, "why")
        self.assertEqual(str(raised.exception), "why")


if __name__ == "__main__":
    unittest.main()
