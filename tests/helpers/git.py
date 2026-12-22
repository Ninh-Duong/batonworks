"""Temporary git repositories and bare remotes for the runners tests (spec 011 T087, T088).

`GitTestCase` isolates git from the machine: no global or system config, no identity from the environment, and
every repository lives under one temporary folder. Nothing here touches the network or the batonworks repository.
"""
from __future__ import annotations

import asyncio
import atexit
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from collections.abc import Callable, Mapping
from contextlib import suppress
from pathlib import Path
from unittest import mock

GLOBAL_CONFIG = "[maintenance]\n\tauto = false\n[gc]\n\tauto = 0\n"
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
        _TEMPLATES[key] = _build_repo(_template_root() / f"template-{len(_TEMPLATES)}", content, identity, branch)
    shutil.copytree(_TEMPLATES[key], path)
    return path


def _template_root() -> Path:
    if not _TEMPLATE_ROOT:
        _TEMPLATE_ROOT.append(Path(tempfile.mkdtemp(prefix="batonworks-git-templates-")))
        atexit.register(_remove_template_root)
    return _TEMPLATE_ROOT[0]


_REMOTE_TEMPLATES: dict[str, tuple[Path, Path, str]] = {}


def init_repo_with_remote(repo: Path, bare: Path, files: Mapping[str, str] | None = None) -> str:
    """`init_repo` plus a bare `origin` that already has `main` pushed. Returns the commit `main` points at.

    Built once per process and copied, like `init_repo`: the `git init --bare`, `remote add`, `push` and `rev-parse`
    it saves are four more process starts for every test. The copy's `origin` is pointed at the copied bare folder.
    """
    content = dict(files or {"README.md": "hello\n"})
    key = repr(sorted(content.items()))
    if key not in _REMOTE_TEMPLATES:
        number = len(_REMOTE_TEMPLATES)
        template_repo = init_repo(_template_root() / f"remote-repo-{number}", content)
        template_bare = init_bare(_template_root() / f"remote-bare-{number}")
        git(template_repo, "remote", "add", "origin", str(template_bare))
        git(template_repo, "push", "-q", "origin", "main")
        _REMOTE_TEMPLATES[key] = (template_repo, template_bare, git(template_repo, "rev-parse", "main"))
    template_repo, template_bare, main_sha = _REMOTE_TEMPLATES[key]
    shutil.copytree(template_repo, repo)
    shutil.copytree(template_bare, bare)
    config = repo / ".git" / "config"
    text = config.read_text(encoding="utf-8")
    config.write_text(re.sub(r"(\[remote \"origin\"\][^\[]*?\burl = )[^\r\n]*", lambda match: match.group(1) + bare.as_posix(), text),
                      encoding="utf-8", newline="\n")
    return main_sha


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
        # No background `git maintenance --auto` or auto gc after a commit: on macOS it wrote `objects/maintenance.lock`
        # while `init_repo` copied a template, and the copy failed.
        (home / "gitconfig").write_text(GLOBAL_CONFIG, encoding="utf-8")
        self.enterContext(mock.patch.dict(os.environ, {
            "GIT_CONFIG_GLOBAL": str(home / "gitconfig"), "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
            "HOME": str(home), "USERPROFILE": str(home), "XDG_CONFIG_HOME": str(home),
        }))
        for name in _IDENTITY_VARIABLES:
            os.environ.pop(name, None)  # restored when the patch ends
