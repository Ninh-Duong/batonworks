"""Run a command with a timeout that also ends its child processes.

`subprocess.run(timeout=...)` kills only the direct child, then waits for its output pipes to close. On Windows a
grandchild (an installer started by `winget` or `uv`) keeps those pipes open, so the call returns only when the
grandchild exits. Leaf module: standard library only.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
from collections.abc import Sequence

KILL_TIMEOUT_SECONDS = 10.0
_PIPE_CLOSE_SECONDS = 5.0


def kill_tree(process: subprocess.Popen) -> None:
    """End `process` and every process it started; never raises."""
    try:
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"], stdin=subprocess.DEVNULL,
                capture_output=True, timeout=KILL_TIMEOUT_SECONDS, check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        process.kill()  # also when the tree kill failed or the child was already gone
    except OSError:
        pass


def run_bounded(
    command: Sequence[str], *, timeout: float, cwd: str | os.PathLike[str] | None = None,
    env: dict[str, str] | None = None, creationflags: int = 0,
) -> subprocess.CompletedProcess[str]:
    """Run `command` with output captured as text and no stdin; past `timeout` kill its whole tree and raise
    `subprocess.TimeoutExpired`."""
    extra = {} if sys.platform == "win32" else {"start_new_session": True}
    with subprocess.Popen(
        list(command), cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, errors="replace", creationflags=creationflags, **extra,
    ) as process:
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except BaseException as exc:
            kill_tree(process)
            try:
                process.communicate(timeout=_PIPE_CLOSE_SECONDS)
            except subprocess.TimeoutExpired:
                pass
            if isinstance(exc, subprocess.TimeoutExpired):
                raise subprocess.TimeoutExpired(command, timeout) from None
            raise
    return subprocess.CompletedProcess(list(command), process.returncode, stdout, stderr)
