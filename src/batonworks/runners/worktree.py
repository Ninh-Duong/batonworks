"""One git worktree per write run: create it, write into it, guard it, diff it, commit it, remove it.

Guarantees: every git call is non-interactive, time-bounded and output-bounded. After a writer round `guard()`
restores locked files and reports writes that left the worktree and any change to the user's main working tree.
Errors carry one trimmed line of git's message and never a credential. Imports only `core` and the standard library.
"""
from __future__ import annotations

import asyncio
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

from batonworks.core.process_tree import kill_tree

GIT_TIMEOUT_SECONDS = 120.0
MAX_OUTPUT_BYTES = 8 * 1024 * 1024
_CHUNK_BYTES = 64 * 1024
_REAP_SECONDS = 5.0
_BRANCH_KEY_LIMIT = 60
_FALLBACK_IDENTITY = (("user.name", "batonworks"), ("user.email", "batonworks@example.com"))
# LC_ALL=C keeps git's messages in English so callers can recognise them; the others forbid every prompt.
_GIT_ENVIRONMENT = {
    "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C",
}
# A hook in the repository (or a tracked `core.hooksPath` such as husky's) is code the Writer may have changed, so
# neither `git commit` nor `git push` may run one. `--no-verify` skips the pre-commit, commit-msg and pre-push hooks;
# pointing the hooks folder at the null device also skips the rest (post-commit, prepare-commit-msg, ...).
NO_HOOKS = ("-c", f"core.hooksPath={os.devnull}")
_RUN_ID = re.compile(r"[A-Za-z0-9._-]+")
_UNSAFE_PATH_CHARACTER = re.compile(r"[:\x00-\x1f]")  # ':' also blocks drive letters and NTFS streams
# Windows device names (also with an extension, in any case): creating one fails or hangs there, and git then fails.
_DEVICE_NAME = re.compile(r"(?:con|prn|aux|nul|(?:com|lpt)[1-9¹²³])", re.IGNORECASE)
_URL_USERINFO = re.compile(r"(?<=://)[^/\s]*@")
_DIFF_HEADER = re.compile(r"(?m)^(?=diff --git )")


class WorktreeError(RuntimeError):
    """The message is safe to show: one trimmed line of git's error, never credentials."""


@dataclass(frozen=True)
class CommandResult:
    code: int  # -1 when the command could not start or timed out
    stdout: str
    stderr: str
    timed_out: bool = False
    truncated: bool = False

    @property
    def ok(self) -> bool:
        return self.code == 0


@dataclass(frozen=True)
class GuardReport:
    reverted: tuple[str, ...]  # locked files the writer changed; they are restored
    escaped: tuple[str, ...]  # changed paths that resolve outside the worktree
    main_changed: bool  # the user's main working tree changed since the snapshot

    @property
    def ok(self) -> bool:
        return not (self.reverted or self.escaped or self.main_changed)


def strip_credentials(text: str) -> str:
    """`text` without the user and password of any URL in it (`https://user:secret@host/` becomes `https://host/`)."""
    return _URL_USERINFO.sub("", text)


def safe_line(text: str, limit: int = 200) -> str:
    """One trimmed line of command output, preferring git's own `fatal:`/`error:` line, with URL credentials removed."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return "no details from git"
    chosen = next((line for line in reversed(lines) if line.lower().startswith(("fatal:", "error:"))), lines[-1])
    return strip_credentials(chosen)[:limit]


def safe_branch_key(key: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "-", key)[:_BRANCH_KEY_LIMIT]


def _decode(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


async def _read_bounded(stream: asyncio.StreamReader, limit: int) -> tuple[bytes, bool]:
    """Keep the first `limit` bytes and keep draining, so the process never blocks on a full pipe."""
    kept = bytearray()
    truncated = False
    while chunk := await stream.read(_CHUNK_BYTES):
        room = limit - len(kept)
        kept += chunk[:room]
        truncated = truncated or len(chunk) > room
    return bytes(kept), truncated


async def kill_and_reap(process: asyncio.subprocess.Process) -> None:
    """Kill the process and everything it started, then wait a little for it to be reaped. Also used by `checks`."""
    await asyncio.to_thread(kill_tree, process)  # duck-typed: it needs only `.pid` and `.kill()`
    with suppress(TimeoutError):
        await asyncio.wait_for(process.wait(), _REAP_SECONDS)


async def run_command(
    command: Sequence[str], *, cwd: Path | None = None, timeout: float | None = None, limit: int = MAX_OUTPUT_BYTES,
) -> CommandResult:
    """Run `command` without a prompt or a window. Past `timeout` the whole process tree is killed."""
    seconds = GIT_TIMEOUT_SECONDS if timeout is None else timeout
    extra: dict[str, object] = (
        {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {"start_new_session": True}
    )
    try:
        process = await asyncio.create_subprocess_exec(
            *command, cwd=cwd, env={**os.environ, **_GIT_ENVIRONMENT}, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, **extra,
        )
    except OSError as exc:
        return CommandResult(-1, "", f"cannot start {command[0]}: {exc.strerror or exc}")
    try:
        (out, out_cut), (err, err_cut), code = await asyncio.wait_for(
            asyncio.gather(_read_bounded(process.stdout, limit), _read_bounded(process.stderr, limit), process.wait()),
            seconds,
        )
    except BaseException as exc:
        await kill_and_reap(process)
        if isinstance(exc, TimeoutError):
            return CommandResult(-1, "", f"timed out after {seconds:g} seconds", timed_out=True)
        raise
    return CommandResult(code, _decode(out), _decode(err), truncated=out_cut or err_cut)


async def _git(args: Sequence[str], cwd: Path, *, check: bool = True) -> CommandResult:
    """Run git; raise WorktreeError on a timeout, a start failure, too much output, or (with `check`) a non-zero exit."""
    verb = next(arg for arg in args if not arg.startswith("-") and "=" not in arg)
    result = await run_command(["git", *args], cwd=cwd)
    if result.timed_out:
        raise WorktreeError(f"git {verb} {result.stderr}")
    if result.truncated:
        raise WorktreeError(f"git {verb} printed more than {MAX_OUTPUT_BYTES} bytes")
    if result.code < 0 or (check and not result.ok):
        raise WorktreeError(f"git {verb} failed: {safe_line(result.stderr or result.stdout)}")
    return result


async def _main_state(repo: Path) -> tuple[str, str]:
    head, status = await asyncio.gather(_git(["rev-parse", "HEAD"], repo), _git(["status", "--porcelain"], repo))
    return head.stdout.strip(), status.stdout


def _relative_parts(path: str) -> tuple[str, ...]:
    """The segments of a safe relative path: `/` separated, no `..`, no empty segment, no `.git`."""
    unsafe = (
        not path or "\\" in path or path.startswith("/") or _UNSAFE_PATH_CHARACTER.search(path) is not None
    )
    parts = tuple(path.split("/"))
    # Windows ignores trailing dots and spaces, so `.git.` and `.git ` name the git folder too.
    unsafe = unsafe or any(
        part in ("", ".", "..") or part.rstrip(". ").lower() in ("", ".git", "git~1") for part in parts
    )
    # `nul.py` is the null device on Windows, whatever the extension: git fails on it there for good.
    unsafe = unsafe or any(_DEVICE_NAME.fullmatch(part.rstrip(". ").split(".")[0].rstrip()) for part in parts)
    if unsafe:
        raise WorktreeError(f"unsafe path: {path[:100]!r}")
    return parts


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _remove_link(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        os.rmdir(path)  # a directory link on Windows


def _remove_links(root: Path) -> None:
    """Delete every symlink and junction under `root` without following one."""
    pending = [root]
    while pending:
        with os.scandir(pending.pop()) as scan:
            entries = list(scan)
        for entry in entries:
            if entry.is_symlink() or entry.is_junction():
                _remove_link(Path(entry.path))
            elif entry.is_dir(follow_symlinks=False):
                pending.append(Path(entry.path))


def _status_paths(porcelain_z: str) -> list[str]:
    """Paths from `git status --porcelain -z`; a rename or copy entry is followed by its origin path."""
    entries = porcelain_z.split("\0")
    paths: list[str] = []
    index = 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if len(entry) < 4:
            continue
        paths.append(entry[3:])
        if ("R" in entry[:2] or "C" in entry[:2]) and index < len(entries):
            paths.append(entries[index])
            index += 1
    return paths


def split_diff(text: str) -> list[str]:
    """Split a unified diff into one part per file, at its `diff --git ` lines; no byte is lost or changed."""
    return [part for part in _DIFF_HEADER.split(text) if part.startswith("diff --git ")]


@dataclass
class Worktree:
    path: Path
    branch: str
    repo: Path
    base: str  # the commit the branch started from, as a sha; `diff()` compares against it
    main_state: tuple[str, str] | None = None  # HEAD sha and `git status --porcelain` of the main tree
    locked: dict[str, bytes] = field(default_factory=dict, repr=False)

    @classmethod
    async def create(
        cls, repo: Path, root: Path, run_id: str, branch_key: str, base_branch: str
    ) -> Worktree:
        """`git worktree add -b baton/<key> <root>/<run_id>` from `base_branch`; refuses anything that exists."""
        repo, root = Path(repo).resolve(), Path(root).resolve()
        key = safe_branch_key(branch_key)
        branch = f"baton/{key}"
        if _RUN_ID.fullmatch(run_id) is None or run_id in (".", ".."):
            raise WorktreeError("run id may contain only letters, digits, '.', '_' and '-'")
        if not key or base_branch.startswith("-"):
            raise WorktreeError("the branch key or the base branch is empty or not valid")
        if not repo.is_dir():
            raise WorktreeError("repository folder does not exist")
        # Four independent read-only questions, asked at once; the answers are checked in order below.
        top, valid, exists, base = await asyncio.gather(*(
            _git(args, repo, check=False) for args in (
                ["rev-parse", "--show-toplevel"],
                ["check-ref-format", f"refs/heads/{branch}"],
                ["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"],
                ["rev-parse", "--verify", "--quiet", f"{base_branch}^{{commit}}"],
            )
        ))
        if not top.ok:
            raise WorktreeError(f"not a git repository with a working tree: {safe_line(top.stderr)}")
        if not valid.ok:
            raise WorktreeError(f"{branch} is not a valid branch name")
        if exists.ok:
            raise WorktreeError(f"the branch {branch} already exists in the repository; finish or delete it first")
        path = root / run_id
        if os.path.lexists(path):
            raise WorktreeError(f"worktree folder for run {run_id} already exists")
        if not base.ok:
            raise WorktreeError(f"base branch {base_branch} does not exist")
        sha = base.stdout.strip()
        await _git(["worktree", "add", "--quiet", "-b", branch, str(path), sha], repo)
        worktree = cls(path=path, branch=branch, repo=repo, base=sha)
        await worktree.snapshot()  # after the add, so a worktree folder inside the main tree is already counted
        return worktree

    @classmethod
    def open(cls, repo: Path, path: Path, branch: str, base: str) -> Worktree:
        """Reopen a worktree that `create` made (after a restart). Call `snapshot()` before `guard()`."""
        folder = Path(path).resolve()
        if not folder.is_dir():
            raise WorktreeError("worktree folder does not exist")
        return cls(path=folder, branch=branch, repo=Path(repo).resolve(), base=base)

    async def snapshot(self) -> None:
        """Record the main tree's HEAD and status; `guard()` reports any difference from this."""
        self.main_state = await _main_state(self.repo)

    def _target(self, relative: str) -> Path:
        parts = _relative_parts(relative)
        current = self.path
        for part in parts:
            current = current / part
            if _is_link(current):
                raise WorktreeError(f"path goes through a link: {relative[:100]!r}")
        if not current.resolve().is_relative_to(self.path.resolve()):
            raise WorktreeError(f"path leaves the worktree: {relative[:100]!r}")
        return current

    async def write_files(self, files: Mapping[str, str]) -> list[str]:
        """Write each NEW file (UTF-8, as given); every path is checked first, so a bad path writes nothing.

        An existing file is never replaced: the writer of these files has not seen it, and the new content would
        silently take the place of a real test that is then locked.
        """
        targets = [(relative, self._target(relative)) for relative in files]
        for relative, target in targets:
            if os.path.lexists(target):
                raise WorktreeError(f"{relative[:100]!r} already exists in the worktree and is not overwritten")
        for relative, target in targets:
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(files[relative].encode("utf-8"))
            except OSError as exc:
                raise WorktreeError(f"cannot write {relative[:100]!r}: {exc.strerror or exc}") from exc
        return [relative for relative, _ in targets]

    def lock(self, paths: Sequence[str]) -> None:
        """Remember the content of each file now; `guard()` restores it if a later round changes it."""
        for relative in paths:
            target = self._target(relative)
            if not target.is_file():
                raise WorktreeError(f"cannot lock {relative[:100]!r}: no such file")
            self.locked[relative] = target.read_bytes()

    def _current_bytes(self, parts: tuple[str, ...]) -> bytes | None:
        current = self.path
        for part in parts:
            current = current / part
            if _is_link(current):
                return None  # content seen through a link is not trusted
        try:
            return current.read_bytes() if current.is_file() else None
        except OSError:
            return None

    def _clear_obstacles(self, parts: tuple[str, ...]) -> None:
        """Remove what stands where a locked file must be written back: links, a folder, a file in a parent slot."""
        for count in range(1, len(parts) + 1):
            current = self.path.joinpath(*parts[:count])
            if _is_link(current):
                _remove_link(current)
            elif current.is_dir() and count == len(parts):
                shutil.rmtree(current)
            elif current.is_file() and count < len(parts):
                current.unlink()

    def _restore_locked(self) -> list[str]:
        reverted: list[str] = []
        for relative, saved in self.locked.items():
            parts = _relative_parts(relative)
            if self._current_bytes(parts) == saved:
                continue
            self._clear_obstacles(parts)  # first, so the write cannot follow a link out of the worktree
            target = self.path.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(saved)
            reverted.append(relative)
        return reverted

    async def _escaped_paths(self) -> list[str]:
        status = await _git(["status", "--porcelain=v1", "-z", "--untracked-files=all"], self.path)
        root = self.path.resolve()
        escaped: list[str] = []
        for relative in _status_paths(status.stdout):
            try:
                inside = (self.path / relative).resolve().is_relative_to(root)
            except (OSError, RuntimeError):  # a link loop or an unreadable path: do not trust it
                inside = False
            if not inside and relative not in escaped:
                escaped.append(relative)
        return escaped

    async def guard(self) -> GuardReport:
        """Check a writer round: restore locked files, find writes that left the worktree, compare the main tree."""
        if self.main_state is None:
            raise WorktreeError("call snapshot() before guard()")
        try:
            reverted = self._restore_locked()
        except OSError as exc:
            raise WorktreeError(f"cannot restore a locked file: {exc.strerror or exc}") from exc
        escaped = await self._escaped_paths()
        return GuardReport(tuple(reverted), tuple(escaped), await _main_state(self.repo) != self.main_state)

    async def _stage(self) -> None:
        """Stage everything. A locked file is added by force, so a `.gitignore` the Writer changed cannot drop it."""
        await _git(["add", "-A"], self.path)
        present = [name for name in self.locked if self._current_bytes(_relative_parts(name)) is not None]
        if present:
            await _git(["--literal-pathspecs", "add", "-f", "--", *present], self.path)

    async def diff(self) -> str:
        """Every change against the base commit, new files included, as one unified diff."""
        await self._stage()
        result = await _git(
            ["-c", "core.quotepath=off", "diff", "--cached", "--no-color", "--no-ext-diff", "--no-renames",
             "--src-prefix=a/", "--dst-prefix=b/", self.base, "--"],
            self.path,
        )
        return result.stdout

    async def commit(self, message: str) -> str:
        """Commit every change on the branch and return the new sha."""
        await self._stage()
        staged, *configured = await asyncio.gather(
            _git(["diff", "--cached", "--quiet"], self.path, check=False),
            *(_git(["config", "--get", key], self.path, check=False) for key, _ in _FALLBACK_IDENTITY),
        )
        if staged.code == 0:
            raise WorktreeError("nothing to commit")
        if staged.code != 1:
            raise WorktreeError(f"git diff failed: {safe_line(staged.stderr)}")
        # The batonworks identity fills only what the repository leaves unset. No signing: a signing prompt
        # could wait forever with nobody to answer it. No hook: see NO_HOOKS.
        options = ["-c", "commit.gpgsign=false", *NO_HOOKS]
        for (key, fallback), found in zip(_FALLBACK_IDENTITY, configured, strict=True):
            if not found.stdout.strip():
                options += ["-c", f"{key}={fallback}"]
        await _git([*options, "commit", "--no-verify", "--quiet", "-m", message], self.path)
        return (await _git(["rev-parse", "HEAD"], self.path)).stdout.strip()

    async def remove(self, *, delete_branch: bool = False) -> None:
        """Delete the worktree folder; the branch stays unless `delete_branch` is set and it holds no commit of its own.

        A branch with a commit beyond the base is never deleted. Calling it again is fine.
        """
        if (self.path / ".git").is_file():  # a live worktree; anything else is left alone
            # Links go first: git on Windows stops at a junction and leaves the folder behind.
            await asyncio.to_thread(_remove_links, self.path)
        result = await _git(["worktree", "remove", "--force", str(self.path)], self.repo, check=False)
        if not result.ok and self.path.exists():
            raise WorktreeError(f"git worktree remove failed: {safe_line(result.stderr)}")
        await _git(["worktree", "prune"], self.repo)
        if delete_branch:
            ahead = await _git(["rev-list", "--max-count=1", f"{self.base}..{self.branch}", "--"], self.repo, check=False)
            if ahead.ok and not ahead.stdout.strip():  # the branch exists and holds nothing beyond the base
                await _git(["branch", "-D", self.branch], self.repo)
