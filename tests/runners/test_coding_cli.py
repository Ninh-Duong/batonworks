"""T086 and T090: the coding-agent CLI runner, tested against a fake CLI. The real `claude` and `codex` never run."""
from __future__ import annotations

import json
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from batonworks.runners import coding_cli
from batonworks.runners.coding_cli import RUNNERS, availability, run_writer

# Records what the CLI was given (argv, stdin, working directory), then prints, sleeps and exits as told.
_FAKE_CLI = """\
import json, os, sys, time
record = {"argv": sys.argv[1:], "stdin": sys.stdin.buffer.read().decode("utf-8"), "cwd": os.getcwd()}
with open(RECORD, "w", encoding="utf-8") as out:
    json.dump(record, out)
sys.stdout.write(SAY)
sys.stdout.flush()
time.sleep(SLEEP)
sys.exit(CODE)
"""
_FORBIDDEN = re.compile(r"danger|bypass|yolo|bash|shell", re.IGNORECASE)


class FakeCliTestCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.worktree = self.root / "worktree"
        self.worktree.mkdir()
        self.record = self.root / "record.json"

    def fake(self, *, say: str = "", sleep: float = 0, code: int = 0) -> list[str]:
        script = self.root / "fake_cli.py"
        header = f"RECORD, SAY, SLEEP, CODE = {str(self.record)!r}, {say!r}, {sleep!r}, {code!r}\n"
        script.write_text(header + _FAKE_CLI, encoding="utf-8")
        return [sys.executable, str(script)]

    def recorded(self) -> dict:
        return json.loads(self.record.read_text(encoding="utf-8"))


class RunWriterTest(FakeCliTestCase):
    async def test_prompt_goes_in_on_stdin_and_the_cwd_is_the_worktree(self) -> None:
        prompt = "Change the greeting.\nKeep the tests green. " + "long " * 50000
        result = await run_writer("claude-code", prompt, self.worktree, timeout=30, executable=self.fake(say="done"))
        self.assertTrue(result.ok)
        self.assertEqual((result.exit_code, result.timed_out, result.unavailable), (0, False, None))
        self.assertEqual(result.output_tail, "done")
        record = self.recorded()
        self.assertEqual(record["stdin"], prompt)
        self.assertTrue(Path(record["cwd"]).samefile(self.worktree))
        self.assertNotIn(prompt[:20], " ".join(record["argv"]))

    async def test_argv_is_the_runner_flags_and_carries_the_model_only_when_given(self) -> None:
        for runner, spec in RUNNERS.items():
            with self.subTest(runner=runner):
                await run_writer(runner, "p", self.worktree, timeout=30, executable=self.fake())
                self.assertEqual(self.recorded()["argv"], list(spec.args))
                await run_writer(runner, "p", self.worktree, model="some-model", timeout=30, executable=self.fake())
                self.assertEqual(self.recorded()["argv"], [*spec.args, spec.model_flag, "some-model"])
                await run_writer(runner, "p", self.worktree, model="", timeout=30, executable=self.fake())
                self.assertEqual(self.recorded()["argv"], list(spec.args))

    async def test_non_zero_exit_is_not_ok(self) -> None:
        result = await run_writer(
            "codex", "p", self.worktree, timeout=30, executable=self.fake(say="it broke", code=3),
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.exit_code, 3)
        self.assertFalse(result.timed_out)
        self.assertIsNone(result.unavailable)
        self.assertEqual(result.output_tail, "it broke")

    async def test_timeout_ends_the_cli_and_keeps_its_output_so_far(self) -> None:
        started = time.monotonic()
        result = await run_writer(
            "claude-code", "p", self.worktree, timeout=1.5, executable=self.fake(say="working", sleep=60),
        )
        self.assertLess(time.monotonic() - started, 20)
        self.assertTrue(result.timed_out)
        self.assertFalse(result.ok)
        self.assertIsNone(result.exit_code)
        self.assertIsNone(result.unavailable)
        self.assertEqual(result.output_tail, "working")

    async def test_output_is_cut_to_4000_characters_and_masked(self) -> None:
        say = "x" * 6000 + " password=" + "hunter2" * 3 + " end"
        result = await run_writer("claude-code", "p", self.worktree, timeout=30, executable=self.fake(say=say))
        self.assertLessEqual(len(result.output_tail), 4000)
        self.assertTrue(result.output_tail.endswith(" end"))
        self.assertNotIn("hunter2", result.output_tail)
        self.assertIn("[REDACTED]", result.output_tail)

    async def test_missing_executable_is_unavailable_and_nothing_starts(self) -> None:
        with patch("asyncio.create_subprocess_exec", side_effect=AssertionError("started a process")):
            result = await run_writer(
                "claude-code", "p", self.worktree, timeout=30, executable=["no-such-cli-program-xyz"],
            )
        self.assertFalse(result.ok)
        self.assertIsNone(result.exit_code)
        self.assertFalse(result.timed_out)
        self.assertIn("no-such-cli-program-xyz", result.unavailable)

    async def test_runner_not_on_path_is_unavailable_and_nothing_starts(self) -> None:
        with (
            patch.object(coding_cli.shutil, "which", return_value=None),
            patch("asyncio.create_subprocess_exec", side_effect=AssertionError("started a process")),
        ):
            for runner, spec in RUNNERS.items():
                with self.subTest(runner=runner):
                    result = await run_writer(runner, "p", self.worktree, timeout=30)
                    self.assertFalse(result.ok)
                    self.assertIn(spec.program, result.unavailable)

    async def test_folder_that_cannot_be_entered_is_unavailable(self) -> None:
        result = await run_writer(
            "claude-code", "p", self.root / "no-such-folder", timeout=30, executable=self.fake(),
        )
        self.assertFalse(result.ok)
        self.assertIn("cannot start", result.unavailable)

    async def test_unknown_runner_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            await run_writer("copilot", "p", self.worktree, timeout=30, executable=self.fake())


class AvailabilityTest(unittest.TestCase):
    def test_real_runner_names_follow_the_executable_lookup(self) -> None:
        for runner, spec in RUNNERS.items():
            with self.subTest(runner=runner):
                with patch.object(coding_cli.shutil, "which", return_value=None) as which:
                    self.assertIn(spec.program, availability(runner))
                which.assert_called_once_with(spec.program)
                with patch.object(coding_cli.shutil, "which", return_value=f"/somewhere/{spec.program}"):
                    self.assertIsNone(availability(runner))

    def test_an_executable_prefix_replaces_the_program(self) -> None:
        self.assertIsNone(availability("codex", [sys.executable, "script.py"]))
        self.assertIn("no-such-cli-program-xyz", availability("claude-code", ["no-such-cli-program-xyz"]))

    def test_unknown_runner_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            availability("copilot")


class RunnerFlagsTest(unittest.TestCase):
    def test_no_runner_lifts_the_sandbox_or_allows_a_shell(self) -> None:
        for runner, spec in RUNNERS.items():
            with self.subTest(runner=runner):
                for part in (spec.program, *spec.args, spec.model_flag):
                    self.assertIsNone(_FORBIDDEN.search(part), f"{runner}: forbidden flag {part!r}")

    def test_claude_code_gets_edit_and_read_tools_only(self) -> None:
        args = RUNNERS["claude-code"].args
        tools = set(args[args.index("--tools") + 1].split(","))
        self.assertEqual(tools, {"Read", "Edit", "Write", "Glob", "Grep"})
        self.assertIn("-p", args)
        self.assertIn("--strict-mcp-config", args)
        self.assertNotIn("--mcp-config", args)

    def test_claude_code_loads_only_the_users_own_settings(self) -> None:
        # The repository's and the Writer's `.claude/settings*.json` (hooks, permissions) must not be read.
        args = RUNNERS["claude-code"].args
        self.assertEqual(args[args.index("--setting-sources") + 1], "user")
        self.assertNotIn("--settings", args)

    def test_codex_runs_in_the_workspace_write_sandbox(self) -> None:
        args = RUNNERS["codex"].args
        self.assertEqual(args[0], "exec")
        self.assertEqual(args[args.index("--sandbox") + 1], "workspace-write")

    def test_only_the_claude_flags_are_marked_verified(self) -> None:
        self.assertEqual({name: spec.verified for name, spec in RUNNERS.items()}, {"claude-code": True, "codex": False})


if __name__ == "__main__":
    unittest.main()
