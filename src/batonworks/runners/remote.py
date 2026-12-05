"""Push a branch with the user's own git credentials and find its pull request link.

Guarantees: the push never forces, never waits for a prompt, runs no git hook, and is killed on a timeout; a
rejected non-fast-forward push is reported as a conflict; no credential reaches the result's message or link, and
the link is a short plain http(s) URL with no control character. Imports only `core`, the sibling `worktree` module
(for its bounded git runner), and the standard library.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, urlsplit

from batonworks.runners.worktree import NO_HOOKS, run_command, safe_line, strip_credentials

PUSH_TIMEOUT_SECONDS = 120.0
DEFAULT_REMOTE = "origin"  # the remote `push_branch` and `has_remote` use unless told otherwise
MAX_LINK_CHARACTERS = 500
_BITBUCKET_CLOUD = "bitbucket.org"
_URL = re.compile(r"""https?://[^\s<>"']+""")
_REMOTE_PREFIX = re.compile(r"^\s*remote:\s?")
_SCP_FORM = re.compile(r"^[\w.-]+@(?P<host>[\w.-]+):(?P<path>.+)$")


@dataclass(frozen=True)
class PushResult:
    ok: bool
    branch: str
    pr_url: str  # "" when no link is known
    conflict: bool  # the remote has this branch with other history; nothing was pushed
    message: str  # one safe line, no credentials


def build_push_command(remote: str, branch: str) -> list[str]:
    """The git command for a plain push of one branch: an explicit refspec, never a force, no hook (see `NO_HOOKS`)."""
    if not branch or branch.startswith(("-", "+")) or ":" in branch or any(char.isspace() for char in branch):
        raise ValueError("the branch name is not a plain branch name")
    if not remote or remote.startswith(("-", "+")):
        raise ValueError("the remote name is not valid")
    return ["git", *NO_HOOKS, "push", "--no-verify", remote, f"refs/heads/{branch}:refs/heads/{branch}"]


def _is_safe_link(url: str) -> bool:
    """A link that is safe to show: http or https, with a host, at most 500 characters, nothing unprintable or blank."""
    try:
        parts = urlsplit(url)
    except ValueError:  # such as an unclosed `[` in the host
        return False
    return (
        parts.scheme in ("http", "https") and bool(parts.netloc) and len(url) <= MAX_LINK_CHARACTERS
        and all(char.isprintable() and not char.isspace() for char in url)
    )


def parse_pull_request_url(push_output: str) -> str | None:
    """The link Bitbucket (Cloud or Server/Data Center) prints after "Create pull request", else None.

    A link that is not safe to show (too long, a control character, not http or https) counts as no link.
    """
    lines = [_REMOTE_PREFIX.sub("", line).strip() for line in push_output.splitlines()]
    for index, line in enumerate(lines):
        if "create pull request" not in line.lower():
            continue
        for candidate in lines[index:index + 3]:  # the sentence, then the link on the same or a following line
            match = _URL.search(candidate)
            if match and "/pull-requests" in match.group():
                link = strip_credentials(match.group())
                return link if _is_safe_link(link) else None
    return None


def _host_and_path(remote_url: str) -> tuple[str, str]:
    if "://" in remote_url:
        parts = urlsplit(remote_url)
        return parts.hostname or "", parts.path
    match = _SCP_FORM.match(remote_url)
    return (match["host"].lower(), match["path"]) if match else ("", "")


def fallback_pull_request_url(remote_url: str, branch: str) -> str:
    """A prefilled "new pull request" link for a Bitbucket Cloud remote URL; "" for any other host or an unsafe link."""
    host, path = _host_and_path(remote_url.strip())
    segments = path.strip("/").removesuffix(".git").split("/")
    if host != _BITBUCKET_CLOUD or len(segments) != 2 or not all(segments):
        return ""
    workspace, repository = segments
    link = f"https://{_BITBUCKET_CLOUD}/{workspace}/{repository}/pull-requests/new?source={quote(branch, safe='/')}"
    return link if _is_safe_link(link) else ""


def _is_conflict(output: str) -> bool:
    text = output.lower()
    return "[rejected]" in text and ("non-fast-forward" in text or "fetch first" in text)


async def _remote_url(worktree: Path, remote: str) -> str:
    result = await run_command(["git", "remote", "get-url", remote], cwd=worktree, timeout=PUSH_TIMEOUT_SECONDS)
    return result.stdout.strip() if result.ok else remote


async def has_remote(worktree: Path, remote: str = DEFAULT_REMOTE) -> bool:
    """True when the repository of `worktree` has a remote called `remote` (a read-only `git remote get-url`)."""
    if not remote or remote.startswith(("-", "+")):
        return False
    return (await run_command(["git", "remote", "get-url", remote], cwd=worktree, timeout=PUSH_TIMEOUT_SECONDS)).ok


async def push_branch(
    worktree: Path, branch: str, *, remote: str = DEFAULT_REMOTE, timeout: float = PUSH_TIMEOUT_SECONDS,
    command: Sequence[str] | None = None,
) -> PushResult:
    """Push `branch` from `worktree` to `remote`. `command` replaces the git command; tests use it."""
    try:
        argv = list(command) if command is not None else build_push_command(remote, branch)
    except ValueError as exc:
        return PushResult(False, branch, "", False, str(exc))
    result = await run_command(argv, cwd=worktree, timeout=timeout)
    output = f"{result.stderr}\n{result.stdout}"
    if result.timed_out:
        return PushResult(False, branch, "", False, f"git push timed out after {timeout:g} seconds")
    if _is_conflict(output):
        message = f"{remote} already has {branch} with other history; nothing was pushed and no force push is tried"
        return PushResult(False, branch, "", True, safe_line(message))
    if not result.ok:
        return PushResult(False, branch, "", False, safe_line(result.stderr or result.stdout))
    link = parse_pull_request_url(output) or fallback_pull_request_url(await _remote_url(worktree, remote), branch)
    return PushResult(True, branch, link, False, safe_line(f"Pushed {branch} to {remote}"))
