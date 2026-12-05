"""P5: a timeout ends the whole process tree and returns at once."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from batonworks.core import process_tree
from batonworks.core.process_tree import kill_tree, run_bounded

_GRANDCHILD = "import time; time.sleep(60)"
# The parent starts a grandchild that inherits its output pipes, then waits.
_PARENT = (
    "import subprocess, sys, time\n"
    f"child = subprocess.Popen([sys.executable, '-c', {_GRANDCHILD!r}])\n"
    "open(sys.argv[1], 'w').write(str(child.pid))\n"
    "time.sleep(60)\n"
)


def _alive(pid: int) -> bool:
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True, check=False).stdout
    return str(pid) in out


class RunBoundedTest(unittest.TestCase):
    def test_a_finished_command_returns_its_output_and_exit_code(self) -> None:
        done = run_bounded([sys.executable, "-c", "import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)"], timeout=30)
        self.assertEqual((done.returncode, done.stdout.strip(), done.stderr.strip()), (3, "out", "err"))

    def test_a_missing_command_raises_oserror(self) -> None:
        with self.assertRaises(OSError):
            run_bounded(["definitely-not-a-command-xyz"], timeout=5)

    @unittest.skipUnless(sys.platform == "win32", "the pipe-holding grandchild hang is a Windows behavior")
    def test_a_timeout_ends_the_grandchild_and_returns_promptly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pid_file = Path(tmp) / "pid"
            started = time.monotonic()
            with self.assertRaises(subprocess.TimeoutExpired):
                run_bounded([sys.executable, "-c", _PARENT, str(pid_file)], timeout=2)
            self.assertLess(time.monotonic() - started, 20)  # subprocess.run waited for the grandchild's 60 s
            grandchild = int(pid_file.read_text())
            deadline = time.monotonic() + 5
            while _alive(grandchild) and time.monotonic() < deadline:
                time.sleep(0.2)
            self.assertFalse(_alive(grandchild))


class KillTreeTest(unittest.TestCase):
    def test_windows_uses_taskkill_for_the_whole_tree(self) -> None:
        process = MagicMock(pid=4242)
        with patch.object(process_tree.sys, "platform", "win32"), patch.object(process_tree.subprocess, "run") as run:
            kill_tree(process)
        command = run.call_args.args[0]
        self.assertEqual(command[:2], ["taskkill", "/PID"])
        self.assertTrue({"/T", "/F", "4242"} <= set(command))
        process.kill.assert_called_once()

    def test_a_failing_tree_kill_still_kills_the_child(self) -> None:
        process = MagicMock(pid=1)
        with patch.object(process_tree.sys, "platform", "win32"), \
                patch.object(process_tree.subprocess, "run", side_effect=OSError("no taskkill")):
            kill_tree(process)
        process.kill.assert_called_once()

    def test_posix_kills_the_process_group(self) -> None:
        process = MagicMock(pid=77)
        with patch.object(process_tree.sys, "platform", "linux"), \
                patch.object(process_tree.os, "killpg", create=True) as killpg,                 patch.object(process_tree.signal, "SIGKILL", 9, create=True):
            kill_tree(process)
        self.assertEqual(killpg.call_args.args[0], 77)


if __name__ == "__main__":
    unittest.main()
