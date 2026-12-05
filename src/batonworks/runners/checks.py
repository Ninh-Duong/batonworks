"""Run the project's own test and lint commands in a folder; the Writer never runs them.

Each command ends within its timeout (its whole process tree is killed), its output is merged, masked and cut to a
tail, and a command that cannot start is a failed result, never an exception. `run_process` is shared with
`coding_cli`.
"""
from __future__ import annotations

import asyncio
import os
import shlex
import shutil
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from ..core.audit import SENSITIVE_FIELD_RE, SUMMARY_REDACTION_MARGIN, redact
from ..core.process_tree import kill_tree
from .worktree import kill_and_reap

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# Matches SENSITIVE_FIELD_RE ("user") but is only a folder path, and tools look their settings up under it.
_KEPT_VARIABLES = frozenset({"USERPROFILE"})


@dataclass(frozen=True)
class CheckResult:
    name: str
    command: str
    ok: bool
    exit_code: int | None  # None when the command timed out or never started
    timed_out: bool
    output_tail: str
    duration_ms: int


@dataclass(frozen=True)
class ProcessOutcome:
    exit_code: int | None  # None when it timed out
    timed_out: bool
    output_tail: str  # stdout and stderr merged, masked, at most `tail_chars` characters


async def run_process(
    argv: Sequence[str], cwd: Path, *, timeout: float, env: Mapping[str, str] | None = None,
    stdin_text: str | None = None, tail_chars: int = 4000,
) -> ProcessOutcome:
    """Run `argv` in `cwd`; past `timeout` kill its whole process tree. Raises `OSError` when it cannot start."""
    extra = {} if sys.platform == "win32" else {"start_new_session": True}  # so kill_tree can end the group
    process = await asyncio.create_subprocess_exec(
        *argv, cwd=cwd, env=None if env is None else dict(env), creationflags=_NO_WINDOW,
        stdin=subprocess.DEVNULL if stdin_text is None else subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **extra,
    )
    keep = (tail_chars + SUMMARY_REDACTION_MARGIN) * 4  # bytes: a UTF-8 character takes up to 4
    tail = bytearray()  # filled in place, so a timeout still leaves the output read so far

    async def drain() -> None:
        while chunk := await process.stdout.read(65536):
            tail.extend(chunk)
            del tail[:-keep]

    async def feed() -> None:
        try:
            process.stdin.write(stdin_text.encode("utf-8"))
            await process.stdin.drain()
        except OSError:
            pass  # the program ended without reading its input
        finally:
            process.stdin.close()

    work = [drain(), process.wait()] + ([] if stdin_text is None else [feed()])
    timed_out = False
    try:
        async with asyncio.timeout(timeout):
            await asyncio.gather(*work)
    except TimeoutError:
        timed_out = True
        await kill_and_reap(process)
    except BaseException:
        kill_tree(process)
        raise
    return ProcessOutcome(None if timed_out else process.returncode, timed_out, _tail(tail, tail_chars))


def _tail(raw: bytes | bytearray, tail_chars: int) -> str:
    text = bytes(raw).decode("utf-8", errors="replace").replace("\r\n", "\n").rstrip()
    # Mask first with a margin, so a secret cut by the limit is still recognized, then keep the last characters.
    return redact(text[-(tail_chars + SUMMARY_REDACTION_MARGIN):], limit=sys.maxsize)[-tail_chars:]


def check_environment() -> dict[str, str]:
    """The environment of a check: ours without the variables whose names look like secrets."""
    return {
        name: value for name, value in os.environ.items()
        if name in _KEPT_VARIABLES or not SENSITIVE_FIELD_RE.search(name)
    }


def _split(command: str) -> list[str]:
    windows = os.name == "nt"
    try:
        argv = shlex.split(command, posix=not windows)  # POSIX rules would eat the backslashes of a Windows path
    except ValueError as exc:
        raise ValueError(f"cannot parse the command line: {exc}") from exc
    if windows:  # the non-POSIX split keeps the quotes around a token
        argv = [p[1:-1] if len(p) > 1 and p[0] == p[-1] and p[0] in "\"'" else p for p in argv]
    if not argv:
        raise ValueError("the command line is empty")
    return argv


def _program(name: str, cwd: Path) -> str | None:
    """A path is taken relative to the project folder; a bare name is looked up on PATH (so `npm` finds `npm.cmd`)."""
    return str(cwd / name) if os.path.dirname(name) else shutil.which(name)


async def _run_check(
    name: str, command: str, cwd: Path, env: Mapping[str, str], timeout: float, tail_chars: int,
) -> CheckResult:
    started = time.monotonic()

    def result(outcome: ProcessOutcome | str) -> CheckResult:
        if isinstance(outcome, str):  # the reason the command never ran
            outcome = ProcessOutcome(None, False, outcome)
        ms = int((time.monotonic() - started) * 1000)
        ok = outcome.exit_code == 0 and not outcome.timed_out
        return CheckResult(name, command, ok, outcome.exit_code, outcome.timed_out, outcome.output_tail, ms)

    try:
        argv = _split(command)
    except ValueError as exc:
        return result(str(exc))
    program = _program(argv[0], cwd)
    if program is None:
        return result(f"program not found: {argv[0]}")
    try:
        return result(await run_process(
            [program, *argv[1:]], cwd, timeout=timeout, env=env, tail_chars=tail_chars,
        ))
    except OSError as exc:
        return result(f"cannot start {argv[0]}: {exc}")


async def run_checks(
    cwd: Path, commands: Mapping[str, str], *, timeout: float, tail_chars: int = 4000,
) -> list[CheckResult]:
    """Run each command in order, one after the other, in `cwd`; `timeout` applies to each command."""
    folder = Path(cwd).resolve()
    env = check_environment()
    return [await _run_check(name, command, folder, env, timeout, tail_chars) for name, command in commands.items()]
