"""T089: project test and lint commands run in a folder, bounded, masked and in order."""
from __future__ import annotations

import asyncio
import os
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from batonworks.runners import checks, worktree
from batonworks.runners.checks import CheckResult, check_environment, run_checks


def _py(code: str) -> str:
    """A command line that runs `code` with this interpreter; `code` must not contain double quotes."""
    argv = [sys.executable, "-c", code]
    return subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)


def _alive(pid: int) -> bool:
    if sys.platform == "win32":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True, check=False).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


class RunChecksTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)  # Windows lets go of a killed program's folder late
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    async def _one(self, command: str, *, timeout: float = 30, tail_chars: int = 4000) -> CheckResult:
        (result,) = await run_checks(self.root, {"test": command}, timeout=timeout, tail_chars=tail_chars)
        return result

    async def test_passing_command(self) -> None:
        command = _py("print('all good')")
        result = await self._one(command)
        self.assertEqual((result.name, result.command), ("test", command))
        self.assertTrue(result.ok)
        self.assertEqual(result.exit_code, 0)
        self.assertFalse(result.timed_out)
        self.assertEqual(result.output_tail, "all good")
        self.assertGreaterEqual(result.duration_ms, 0)

    async def test_failing_command_keeps_its_exit_code_and_both_streams(self) -> None:
        result = await self._one(_py("import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)"))
        self.assertFalse(result.ok)
        self.assertEqual(result.exit_code, 3)
        self.assertFalse(result.timed_out)
        self.assertIn("out", result.output_tail)
        self.assertIn("err", result.output_tail)

    async def test_command_runs_in_the_given_folder(self) -> None:
        result = await self._one(_py("import os; print(os.getcwd())"))
        self.assertTrue(Path(result.output_tail).samefile(self.root))

    async def test_timeout_reports_it_and_returns_at_once(self) -> None:
        started = time.monotonic()
        result = await self._one(_py("import time; print('start', flush=True); time.sleep(60)"), timeout=1.5)
        self.assertLess(time.monotonic() - started, 20)
        self.assertTrue(result.timed_out)
        self.assertFalse(result.ok)
        self.assertIsNone(result.exit_code)
        self.assertIn("start", result.output_tail)

    async def test_a_timeout_ends_the_process_with_the_shared_kill_helper_of_the_worktree_module(self) -> None:
        self.assertIs(checks.kill_and_reap, worktree.kill_and_reap)
        with patch.object(checks, "kill_and_reap", wraps=worktree.kill_and_reap) as kill:
            result = await self._one(_py("import time; time.sleep(60)"), timeout=1)
        self.assertTrue(result.timed_out)
        self.assertEqual(kill.call_count, 1)

    async def test_timeout_kills_the_whole_process_tree(self) -> None:
        pid_file = self.root / "grandchild.pid"
        parent = (
            "import subprocess, sys, time\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            f"open({str(pid_file)!r}, 'w').write(str(child.pid))\n"
            "time.sleep(60)\n"
        )
        script = self.root / "parent.py"
        script.write_text(parent, encoding="utf-8")
        command = _py(f"exec(open({str(script)!r}).read())")
        result = await self._one(command, timeout=4)
        self.assertTrue(result.timed_out)
        pid = int(pid_file.read_text(encoding="utf-8"))
        deadline = time.monotonic() + 5
        while await asyncio.to_thread(_alive, pid) and time.monotonic() < deadline:
            await asyncio.sleep(0.1)
        self.assertFalse(await asyncio.to_thread(_alive, pid))

    async def test_output_is_cut_to_the_last_characters(self) -> None:
        result = await self._one(_py("print('a' * 10000 + 'THE-END')"), tail_chars=100)
        self.assertEqual(len(result.output_tail), 100)
        self.assertTrue(result.output_tail.endswith("THE-END"))

    async def test_output_larger_than_the_pipe_buffers_still_finishes(self) -> None:
        result = await self._one(_py("print('line ' * 400000); print('DONE')"), tail_chars=50)
        self.assertTrue(result.ok)
        self.assertTrue(result.output_tail.endswith("DONE"))

    async def test_secrets_in_the_output_are_masked(self) -> None:
        code = "print('password=' + 'hunter2' * 3); print('sk-' + 'a' * 30)"
        result = await self._one(_py(code))
        self.assertNotIn("hunter2", result.output_tail)
        self.assertNotIn("a" * 30, result.output_tail)
        self.assertIn("[REDACTED", result.output_tail)

    async def test_missing_program_is_a_failed_result(self) -> None:
        result = await self._one("definitely-missing-program-xyz --flag")
        self.assertFalse(result.ok)
        self.assertIsNone(result.exit_code)
        self.assertFalse(result.timed_out)
        self.assertIn("not found", result.output_tail)
        self.assertIn("definitely-missing-program-xyz", result.output_tail)

    async def test_program_path_that_does_not_exist_is_a_failed_result(self) -> None:
        missing = self.root / "no-such-tool"
        result = await self._one(subprocess.list2cmdline([str(missing), "--flag"]))
        self.assertFalse(result.ok)
        self.assertIsNone(result.exit_code)
        self.assertIn("cannot start", result.output_tail)

    async def test_empty_and_unparsable_commands_are_failed_results(self) -> None:
        for command, reason in (("", "empty"), ("   ", "empty"), ("run 'unterminated", "cannot parse")):
            with self.subTest(command=command):
                result = await self._one(command)
                self.assertFalse(result.ok)
                self.assertIsNone(result.exit_code)
                self.assertIn(reason, result.output_tail)

    async def test_commands_run_in_the_given_order_one_after_the_other(self) -> None:
        marker = self.root / "marker.txt"
        first = _py(f"open({str(marker)!r}, 'w').write('written first')")
        second = _py(f"print(open({str(marker)!r}).read())")
        results = await run_checks(self.root, {"lint": first, "test": second}, timeout=30)
        self.assertEqual([r.name for r in results], ["lint", "test"])
        self.assertTrue(all(r.ok for r in results))
        self.assertEqual(results[1].output_tail, "written first")

    async def test_a_failure_does_not_stop_the_next_command(self) -> None:
        results = await run_checks(
            self.root, {"test": _py("import sys; sys.exit(1)"), "lint": _py("print('ran')")}, timeout=30,
        )
        self.assertEqual([r.ok for r in results], [False, True])

    async def test_empty_commands_give_no_results(self) -> None:
        self.assertEqual(await run_checks(self.root, {}, timeout=30), [])

    async def test_sensitive_variables_are_not_passed(self) -> None:
        env = {"BATONWORKS_TEST_API_KEY": "key-value", "BATONWORKS_TEST_TOKEN": "token-value", "BATONWORKS_TEST_PLAIN": "kept"}
        code = "import os; print(*(os.environ.get(n) for n in ('BATONWORKS_TEST_API_KEY', 'BATONWORKS_TEST_TOKEN', 'BATONWORKS_TEST_PLAIN')))"
        with patch.dict(os.environ, env):
            result = await self._one(_py(code))
        self.assertEqual(result.output_tail, "None None kept")

    async def test_user_profile_folder_is_kept(self) -> None:
        with patch.dict(os.environ, {"USERPROFILE": "profile-folder", "PROFILE_SECRET": "x"}):
            passed = check_environment()
        self.assertEqual(passed["USERPROFILE"], "profile-folder")
        self.assertNotIn("PROFILE_SECRET", passed)


class ProgramLookupTest(unittest.TestCase):
    def test_a_path_is_relative_to_the_project_folder_and_a_bare_name_uses_path(self) -> None:
        folder = Path(tempfile.gettempdir()) / "project-folder"
        self.assertEqual(checks._program("tools/run", folder), str(folder / "tools/run"))
        self.assertEqual(checks._program(sys.executable, folder), sys.executable)
        with patch.object(checks.shutil, "which", return_value="found") as which:
            self.assertEqual(checks._program("npm", folder), "found")
        which.assert_called_once_with("npm")


if __name__ == "__main__":
    unittest.main()
