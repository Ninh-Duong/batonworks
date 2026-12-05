"""Temporary git repositories and bare remotes for the runners tests (spec 011 T087, T088).

`GitTestCase` isolates git from the machine: no global or system config, no identity from the environment, and
every repository lives under one temporary folder. Nothing here touches the network or the batonworks repository.
"""
from __future__ import annotations

import asyncio
import atexit
import os
import shutil
import subprocess
import tempfile
import unittest
from collections.abc import Callable, Mapping
from contextlib import suppress
from pathlib import Path
from unittest import mock

AUTHOR_NAME = "Test Author"
AUTHOR_EMAIL = "author@example.com"
_IDENTITY_VARIABLES = (
    "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL", "EMAIL",
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
)


def git(cwd: Path, *args: str) -> str:
    """Run git in `cwd`, fail the test on a non-zero exit, and return stdout without the trailing newline."""
    done = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL,
        check=False,
    )
    assert done.returncode == 0, f"git {' '.join(args)} failed: {done.stderr.strip()}"
    return done.stdout.rstrip("\n")


_TEMPLATES: dict[str, Path] = {}
_TEMPLATE_ROOT: list[Path] = []


def _remove_template_root() -> None:
    def make_writable(function: Callable[[str], object], path: str, _error: BaseException) -> None:
        os.chmod(path, 0o700)  # git leaves its object files read-only
        function(path)

    with suppress(OSError):
        shutil.rmtree(_TEMPLATE_ROOT[0], onexc=make_writable)


def init_repo(
    path: Path, files: Mapping[str, str] | None = None, *, identity: bool = True, branch: str = "main"
) -> Path:
    """A repository on `branch` with one commit. `identity=False` leaves user.name and user.email unset.

    Each distinct repository is built once per process and then copied: a git call costs about a tenth of a second
    on Windows and the tests need many repositories.
    """
    content = dict(files or {"README.md": "hello\n"})
    key = repr((sorted(content.items()), identity, branch))
    if key not in _TEMPLATES:
        if not _TEMPLATE_ROOT:
            _TEMPLATE_ROOT.append(Path(tempfile.mkdtemp(prefix="batonworks-git-templates-")))
            atexit.register(_remove_template_root)
        _TEMPLATES[key] = _build_repo(_TEMPLATE_ROOT[0] / f"template-{len(_TEMPLATES)}", content, identity, branch)
    shutil.copytree(_TEMPLATES[key], path)
    return path


def _build_repo(path: Path, files: Mapping[str, str], identity: bool, branch: str) -> Path:
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", branch)
    # Written directly: each git call costs about a tenth of a second on Windows.
    config = "[core]\n\tautocrlf = false\n[commit]\n\tgpgsign = false\n"
    if identity:
        config += f"[user]\n\tname = {AUTHOR_NAME}\n\temail = {AUTHOR_EMAIL}\n"
    with (path / ".git" / "config").open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(config)
    for name, text in files.items():
        target = path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))
    git(path, "add", "-A")
    git(path, "-c", f"user.name={AUTHOR_NAME}", "-c", f"user.email={AUTHOR_EMAIL}", "commit", "-q", "-m", "initial")
    return path


def init_bare(path: Path) -> Path:
    path.mkdir(parents=True)
    git(path, "init", "-q", "--bare", "-b", "main")
    return path


def clone(source: Path, destination: Path) -> Path:
    """Clone a local repository (a path, never a URL) and give the clone an identity."""
    git(destination.parent, "clone", "-q", str(source), str(destination))
    config = f"[commit]\n\tgpgsign = false\n[user]\n\tname = {AUTHOR_NAME}\n\temail = {AUTHOR_EMAIL}\n"
    with (destination / ".git" / "config").open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(config)
    return destination


HOOK_NAMES = ("pre-commit", "prepare-commit-msg", "commit-msg", "post-commit", "pre-push")


def install_marker_hooks(repo: Path, markers: Path) -> None:
    """Commit a `.githooks` folder whose hooks each write a marker file, then point `core.hooksPath` at it.

    This is the husky layout: tracked hooks and a relative `core.hooksPath`. The hooks are committed first, so
    that the commit itself runs none of them. A hook writes `markers/<hook name>` when git runs it.
    """
    markers.mkdir(parents=True, exist_ok=True)
    folder = repo / ".githooks"
    folder.mkdir()
    for name in HOOK_NAMES:
        hook = folder / name
        hook.write_bytes(f'#!/bin/sh\necho ran > "{(markers / name).as_posix()}"\nexit 0\n'.encode())
        hook.chmod(0o755)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "add hooks")
    git(repo, "config", "core.hooksPath", ".githooks")


def clear_markers(markers: Path) -> None:
    for marker in markers.iterdir():
        marker.unlink()


def symlinks_supported(directory: Path) -> bool:
    link = directory / "probe-link"
    try:
        link.symlink_to(directory, target_is_directory=True)
    except (OSError, NotImplementedError):
        return False
    link.unlink()
    return True


class GitTestCase(unittest.IsolatedAsyncioTestCase):
    """`self.tmp` is a resolved temporary folder; the process environment hides the machine's git config."""

    tmp: Path

    async def asyncSetUp(self) -> None:
        # The helpers above run git synchronously inside the test; do not flag that as a slow callback.
        asyncio.get_running_loop().slow_callback_duration = 60.0

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        home = self.tmp / "home"
        home.mkdir()
        (home / "gitconfig").write_text("", encoding="utf-8")
        self.enterContext(mock.patch.dict(os.environ, {
            "GIT_CONFIG_GLOBAL": str(home / "gitconfig"), "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
            "HOME": str(home), "USERPROFILE": str(home), "XDG_CONFIG_HOME": str(home),
        }))
        for name in _IDENTITY_VARIABLES:
            os.environ.pop(name, None)  # restored when the patch ends
