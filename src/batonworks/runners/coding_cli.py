"""Run a headless coding-agent CLI as the Writer inside a worktree.

The prompt goes in on stdin, the working directory is exactly the folder given, and the CLI gets edit and read tools
with no shell and no flag that lifts its sandbox. A timeout kills the whole process tree, the output comes back as a
masked tail, and a CLI that is not installed is reported as unavailable instead of being started.
"""
from __future__ import annotations

import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .checks import run_process


@dataclass(frozen=True)
class RunnerSpec:
    program: str
    args: tuple[str, ...]  # fixed flags; the prompt is not among them, it is sent on stdin
    model_flag: str
    verified: bool  # the flags were checked against the installed CLI's --help (specs 011, research R3)


RUNNERS: dict[str, RunnerSpec] = {
    # Read and edit tools only (no Bash); edits are accepted without asking, but only inside the working directory.
    # `--strict-mcp-config` without `--mcp-config` keeps every MCP server, this gateway included, out of reach.
    # `--setting-sources user` loads the user's own settings only: the repository's and the Writer's own
    # `.claude/settings.json` and `.claude/settings.local.json` (hooks, permissions) are never read.
    "claude-code": RunnerSpec(
        program="claude",
        args=(
            "-p", "--tools", "Read,Edit,Write,Glob,Grep", "--permission-mode", "acceptEdits",
            "--no-session-persistence", "--strict-mcp-config", "--setting-sources", "user",
        ),
        model_flag="--model",
        verified=True,
    ),
    # NOT verified: codex is not installed on the machine where this was written. The flags are the documented
    # non-interactive form (`codex exec`, prompt read from stdin when none is given, workspace-write sandbox, the
    # working directory is the process directory). Check them against `codex exec --help` before relying on it.
    "codex": RunnerSpec(
        program="codex",
        args=("exec", "--sandbox", "workspace-write"),
        model_flag="--model",
        verified=False,
    ),
}


@dataclass(frozen=True)
class CliResult:
    ok: bool
    exit_code: int | None  # None when it timed out or never started
    timed_out: bool
    output_tail: str
    unavailable: str | None  # why the runner could not start, else None


def _spec(runner: str) -> RunnerSpec:
    try:
        return RUNNERS[runner]
    except KeyError:
        raise ValueError(f"unknown runner {runner!r}; expected one of {sorted(RUNNERS)}") from None


def availability(runner: str, executable: Sequence[str] | None = None) -> str | None:
    """None when the CLI can run; else a plain reason. `executable` is an argv prefix that replaces the program."""
    program = executable[0] if executable else _spec(runner).program
    return None if shutil.which(program) else f"{program} was not found on PATH"


async def run_writer(
    runner: str, prompt: str, cwd: Path, *, model: str | None = None, timeout: float,
    executable: Sequence[str] | None = None,
) -> CliResult:
    """Run one Writer round in `cwd`. Never raises for a CLI that is missing or cannot start."""
    spec = _spec(runner)
    if (reason := availability(runner, executable)) is not None:
        return CliResult(False, None, False, "", reason)
    prefix = list(executable) if executable else [shutil.which(spec.program)]
    argv = [*prefix, *spec.args, *((spec.model_flag, model) if model else ())]
    try:
        outcome = await run_process(argv, cwd, timeout=timeout, stdin_text=prompt)
    except OSError as exc:
        return CliResult(False, None, False, "", f"cannot start {prefix[0]}: {exc}")
    return CliResult(
        outcome.exit_code == 0 and not outcome.timed_out, outcome.exit_code, outcome.timed_out,
        outcome.output_tail, None,
    )
