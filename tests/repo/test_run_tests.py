"""The parallel test runner (scripts/run_tests.py)."""
from __future__ import annotations

import io
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from scripts import run_tests, select_tests
from scripts.import_graph import HUB_ROOT

# A pure test that runs in a few milliseconds, to run through the runner for real.
INSTANT_TEST = "tests.repo.test_package_qc.PackageQcTest.test_reports_subprocess_start_failure"
PLAYBOOKS = "src/batonworks/hub/planning/playbooks.py"


def failing_answer(_suite: unittest.TestSuite) -> dict:
    print("noise that explains the failure")
    return {"ran": 1, "skipped": 0, "problems": [("some.test", "Traceback: boom")], "durations": {}}


class RunSuiteTest(unittest.TestCase):
    def test_passes_failures_and_skips_are_counted_and_every_test_is_timed(self) -> None:
        def passing() -> None:
            pass

        def failing() -> None:
            raise AssertionError("boom")

        def skipping() -> None:
            raise unittest.SkipTest("later")

        suite = unittest.TestSuite(unittest.FunctionTestCase(test) for test in (passing, failing, skipping))
        answer = run_tests.run_suite(suite)
        self.assertEqual((answer["ran"], answer["skipped"], len(answer["problems"])), (3, 1, 1))
        self.assertIn("boom", answer["problems"][0][1])
        self.assertEqual(set(answer["durations"]), {"passing", "failing", "skipping"})

    def test_an_answer_is_plain_data_a_worker_can_send_to_the_parent(self) -> None:
        answer = run_tests.run_ids((INSTANT_TEST,))
        self.assertEqual((answer["ran"], answer["problems"]), (1, []))
        self.assertEqual(set(answer), {"ran", "skipped", "problems", "durations"})

    def test_an_id_that_cannot_be_loaded_is_a_failure_not_a_silent_skip(self) -> None:
        answer = run_tests.run_ids(("tests.repo.test_package_qc.PackageQcTest.test_there_is_no_such_test",))
        self.assertEqual(len(answer["problems"]), 1)


class CapturedOutputTest(unittest.TestCase):
    def test_what_the_block_and_its_child_processes_print_is_kept_and_stderr_stays_a_real_file(self) -> None:
        child = "import sys; sys.stderr.write('written by a child'); sys.stdout.write('also a child')"
        with run_tests.captured_output() as text:
            print("printed by the test")
            print("to stderr", file=sys.stderr)
            self.assertGreaterEqual(sys.stderr.fileno(), 0)
            subprocess.run([sys.executable, "-c", child], check=True)
        for expected in ("printed by the test", "to stderr", "written by a child", "also a child"):
            self.assertIn(expected, text[0])

    def test_output_is_attached_to_a_failure_and_dropped_for_a_pass(self) -> None:
        with patch.object(run_tests, "run_suite", side_effect=failing_answer):
            failed = run_tests.run_ids((INSTANT_TEST,))
        self.assertIn("noise that explains the failure", failed["problems"][0][1])
        self.assertTrue(failed["problems"][0][1].startswith("Traceback: boom"))

        passed = run_tests.run_ids((INSTANT_TEST,))
        self.assertEqual(passed["problems"], [])


class UnitsTest(unittest.TestCase):
    def test_a_test_is_a_unit_and_a_class_with_class_fixtures_stays_whole(self) -> None:
        class Plain(unittest.TestCase):
            def test_a(self) -> None: ...
            def test_b(self) -> None: ...

        class Fixture(unittest.TestCase):
            @classmethod
            def setUpClass(cls) -> None: ...
            def test_c(self) -> None: ...
            def test_d(self) -> None: ...

        loader = unittest.TestLoader()
        suite = unittest.TestSuite([loader.loadTestsFromTestCase(Plain), loader.loadTestsFromTestCase(Fixture)])
        units, broken = run_tests.make_units(suite)
        self.assertEqual(broken, [])
        self.assertEqual(sorted(len(ids) for ids in units), [1, 1, 2])
        self.assertTrue(any(ids[0].endswith("test_c") and ids[1].endswith("test_d") for ids in units if len(ids) == 2))

    def test_a_module_that_fails_to_import_comes_back_as_a_test_to_run_here(self) -> None:
        suite = unittest.TestLoader().loadTestsFromName("tests.there_is_no_such_module")
        units, broken = run_tests.make_units(suite)
        self.assertEqual((units, len(broken)), ([], 1))
        answer = run_tests.run_suite(unittest.TestSuite(broken))
        self.assertEqual(len(answer["problems"]), 1)

    def test_one_worker_runs_the_units_in_this_process(self) -> None:
        answers = list(run_tests.execute([(INSTANT_TEST,), (INSTANT_TEST,)], 1))
        self.assertEqual([answer["ran"] for answer in answers], [1, 1])


class ReportTest(unittest.TestCase):
    def totals(self, problems: list[tuple[str, str]]) -> run_tests.Totals:
        totals = run_tests.Totals()
        totals.add({"ran": 3, "skipped": 1, "problems": problems, "durations": {"a.test": 0.5, "b.test": 2.0}})
        totals.add({"ran": 2, "skipped": 0, "problems": [], "durations": {"c.test": 1.0}})
        return totals

    def test_a_failure_prints_its_traceback_and_makes_the_exit_code_one(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out):
            code = run_tests.report(self.totals([("tests.x.Case.test_y", "Traceback: boom")]), 12.3, 2)
        text = out.getvalue()
        self.assertEqual(code, 1)
        self.assertIn("FAILED tests.x.Case.test_y\nTraceback: boom", text)
        self.assertIn("ran 5 tests in 12.3s: 1 failed, 1 skipped", text)

    def test_the_slowest_tests_are_listed_longest_first_and_a_clean_run_exits_zero(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out):
            code = run_tests.report(self.totals([]), 1.0, 2)
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertLess(text.index("b.test"), text.index("c.test"))
        self.assertNotIn("a.test", text)


class MainTest(unittest.TestCase):
    def setUp(self) -> None:
        self.addCleanup(os.chdir, os.getcwd())

    def run_main(self, *argv: str, changed: list[str] | None = None) -> tuple[int, str]:
        out = io.StringIO()
        with patch.object(select_tests, "changed_files", return_value=changed or []), redirect_stdout(out):
            code = run_tests.main(list(argv))
        return code, out.getvalue()

    def test_list_shows_the_selection_and_the_reason_and_runs_nothing(self) -> None:
        with patch.object(run_tests, "run_all") as run_all:
            code, text = self.run_main("--changed", "--list", changed=[PLAYBOOKS])
        self.assertEqual(code, 0)
        run_all.assert_not_called()
        self.assertIn(f"tests.hub.test_playbooks   <- {PLAYBOOKS}", text)
        self.assertNotIn("test_ticket_to_pr_e2e", text)

    def test_a_change_that_no_test_reads_runs_nothing_and_succeeds(self) -> None:
        with patch.object(run_tests, "load") as load:
            code, text = self.run_main("--changed", changed=["specs/001-x/spec.md"])
        self.assertEqual(code, 0)
        load.assert_not_called()
        self.assertIn("no test is affected", text)

    def test_when_git_cannot_say_what_changed_every_test_is_selected_and_the_reason_is_shown(self) -> None:
        error = select_tests.SelectionError("git merge-base failed")
        with patch.object(select_tests, "changed_files", side_effect=error):
            selection = run_tests.choose(True, None, [])
        self.assertTrue(selection.full)
        self.assertIn("git merge-base failed", selection.notes[0])

    def test_without_arguments_every_test_is_selected_without_asking_git(self) -> None:
        with patch.object(select_tests, "changed_files") as changed:
            selection = run_tests.choose(False, None, [])
        self.assertTrue(selection.full)
        changed.assert_not_called()


class RunDepthTest(unittest.TestCase):
    def test_a_run_is_counted_for_the_processes_it_starts_and_the_count_is_restored(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(run_tests.DEPTH_ENV, None)
            with run_tests.run_depth():
                self.assertEqual(os.environ[run_tests.DEPTH_ENV], "1")
                with run_tests.run_depth():
                    self.assertEqual(os.environ[run_tests.DEPTH_ENV], "2")
                self.assertEqual(os.environ[run_tests.DEPTH_ENV], "1")
            self.assertNotIn(run_tests.DEPTH_ENV, os.environ)

    def test_a_run_inside_too_many_runs_is_refused_instead_of_starting_processes_without_end(self) -> None:
        with patch.dict(os.environ, {run_tests.DEPTH_ENV: str(run_tests.MAX_DEPTH)}):
            with self.assertRaises(SystemExit) as refused, run_tests.run_depth():
                self.fail("the block must not run")
        self.assertIn("refusing to start a test run", str(refused.exception))

    def test_a_garbled_count_is_taken_as_no_run(self) -> None:
        with patch.dict(os.environ, {run_tests.DEPTH_ENV: "many"}), run_tests.run_depth():
            self.assertEqual(os.environ[run_tests.DEPTH_ENV], "1")


class ParallelRunTest(unittest.TestCase):
    def test_a_selection_runs_through_a_pool_of_spawned_workers_and_passes(self) -> None:
        # A subprocess: this test already runs inside a worker, and a worker cannot start a pool of its own. The file it
        # names is run on its own, so this test is not selected again (select_tests.py), which once looped without end.
        done = subprocess.run(
            [sys.executable, "scripts/run_tests.py", "-j", "2", "tests/repo/test_package_qc.py"],
            cwd=HUB_ROOT, capture_output=True, text=True, encoding="utf-8", timeout=120, check=False,
        )
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertRegex(done.stdout, r"ran \d+ tests in [\d.]+s: 0 failed")


if __name__ == "__main__":
    unittest.main()
