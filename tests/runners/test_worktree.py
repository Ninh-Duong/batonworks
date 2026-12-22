"""The git worktree of a write run: create, write, lock and guard, diff, commit, reopen, remove (spec 011 T087)."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from batonworks.runners import worktree as worktree_module
from batonworks.runners.worktree import (
    GuardReport, Worktree, WorktreeError, run_command, safe_branch_key, safe_line, split_diff,
)
from tests.helpers.git import (
    AUTHOR_EMAIL, GitTestCase, clear_markers, git, init_repo, install_marker_hooks, symlinks_supported,
)

FILES = {"README.md": "hello\n", "tests/test_a.py": "assert True\n", "src/app.py": "x = 1\n"}
UNSAFE_PATHS = (
    "/abs.txt", "../escape.txt", "a/../../escape.txt", "a//b.txt", "a/", "", ".git/config", "sub/.git/hooks/x",
    ".GIT/config", ".git./config", "a\\b.txt", "x:y.txt", "./a.txt", "a/./b.txt",
)
# Windows device names: refused on every platform, with an extension, in any case, in any segment.
DEVICE_PATHS = (
    "tests/nul.py", "CON", "aux.txt", "a/COM1.log", "lpt9", "tests/Nul.Py", "x/nul./y", "x/prn .txt", "con.d/x.py",
    "tests/com9.test.js", "a/NUL ", "COM¹.txt",
)
NOT_DEVICE_PATHS = ("tests/console.py", "tests/null.py", "com0.txt", "com10.txt", "lpt.txt", "nulls/x.py", "aux_help.py")


def overwrite(worktree: Worktree, relative: str, text: str) -> None:
    """What the Writer does: replace a file directly, outside `write_files`, which refuses an existing file."""
    (worktree.path / relative).write_bytes(text.encode("utf-8"))


def make_junction(link: Path, target: Path) -> bool:
    """A Windows directory junction needs no privilege; False when it cannot be made."""
    if sys.platform != "win32":
        return False
    done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, check=False)
    return done.returncode == 0


class WorktreeTestCase(GitTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.repo = init_repo(self.tmp / "repo", FILES)
        self.root = self.tmp / "worktrees"

    async def create(self, run_id: str = "run1", key: str = "ABC-1", base: str = "main") -> Worktree:
        return await Worktree.create(self.repo, self.root, run_id, key, base)

    def outside_folder(self) -> Path:
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "secret.txt").write_text("secret", encoding="utf-8")
        return outside

    def link_outside(self, worktree: Worktree, name: str = "link") -> Path:
        """Put a link named `name` inside the worktree that points outside it; skip when no link can be made."""
        outside = self.outside_folder()
        link = worktree.path / name
        if symlinks_supported(self.tmp):
            link.symlink_to(outside, target_is_directory=True)
        elif not make_junction(link, outside):
            self.skipTest("this platform or account can create neither a symlink nor a junction")
        return outside


class CreateTest(WorktreeTestCase):
    def test_git_runs_no_background_maintenance_in_the_tests(self) -> None:
        # A detached `git maintenance --auto` wrote a lock file while a template repository was copied (macOS CI).
        self.assertEqual(git(self.repo, "config", "--get", "maintenance.auto"), "false")
        self.assertEqual(git(self.repo, "config", "--get", "gc.auto"), "0")

    async def test_create_makes_a_worktree_on_a_new_branch(self) -> None:
        worktree = await self.create()
        self.assertEqual(worktree.branch, "baton/ABC-1")
        self.assertEqual(worktree.path, self.root / "run1")
        self.assertEqual(worktree.repo, self.repo)
        self.assertEqual(git(worktree.path, "branch", "--show-current"), "baton/ABC-1")
        self.assertEqual(worktree.base, git(self.repo, "rev-parse", "main"))
        self.assertEqual((worktree.path / "src" / "app.py").read_text(encoding="utf-8"), "x = 1\n")
        self.assertEqual(git(self.repo, "branch", "--show-current"), "main")

    async def test_the_branch_key_is_made_safe(self) -> None:
        self.assertEqual(safe_branch_key("fix: login/bug #12"), "fix--login-bug--12")
        self.assertEqual(safe_branch_key("A.b_c-9"), "A.b_c-9")
        self.assertEqual(len(safe_branch_key("k" * 100)), 60)
        worktree = await self.create(key="fix: login/bug #12")
        self.assertEqual(worktree.branch, "baton/fix--login-bug--12")
        self.assertIn("baton/fix--login-bug--12", git(self.repo, "branch", "--list"))

    async def test_create_refuses_what_already_exists_or_is_missing(self) -> None:
        await self.create()
        (self.tmp / "plain").mkdir()
        (self.root / "taken").mkdir()
        cases = {
            "branch exists": dict(run_id="run2", key="ABC-1"),
            "folder exists": dict(run_id="taken", key="OTHER-1"),
            "base missing": dict(run_id="run3", key="OTHER-2", base="no-such-branch"),
            "base is an option": dict(run_id="run4", key="OTHER-3", base="--help"),
            "run id climbs out": dict(run_id="../up", key="OTHER-4"),
            "empty key": dict(run_id="run5", key=""),
            "key is an invalid ref": dict(run_id="run6", key="a..b"),
        }
        for name, arguments in cases.items():
            with self.subTest(name), self.assertRaises(WorktreeError) as raised:
                await self.create(**arguments)
            self.assertNotIn("\n", str(raised.exception))
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), ["run1", "taken"])
        self.assertEqual(git(self.repo, "branch", "--list", "baton/OTHER-*"), "")

    async def test_the_refusal_for_an_existing_branch_says_what_to_do(self) -> None:
        await self.create()
        with self.assertRaises(WorktreeError) as raised:
            await self.create(run_id="run2")
        message = str(raised.exception)
        self.assertIn("baton/ABC-1", message)
        self.assertIn("already exists in the repository", message)
        self.assertIn("finish or delete it first", message)
        self.assertNotIn("\n", message)

    async def test_create_refuses_a_folder_that_is_not_a_repository(self) -> None:
        with self.assertRaises(WorktreeError):
            await Worktree.create(self.tmp / "plain", self.root, "run1", "ABC-1", "main")
        (self.tmp / "plain").mkdir()
        with self.assertRaises(WorktreeError):
            await Worktree.create(self.tmp / "plain", self.root, "run1", "ABC-1", "main")

    async def test_a_dirty_main_tree_is_fine(self) -> None:
        (self.repo / "README.md").write_text("changed\n", encoding="utf-8")
        (self.repo / "scratch.txt").write_text("new\n", encoding="utf-8")
        worktree = await self.create()
        self.assertEqual((worktree.path / "README.md").read_text(encoding="utf-8"), "hello\n")
        self.assertTrue((await worktree.guard()).ok)


class WriteFilesTest(WorktreeTestCase):
    async def test_writes_files_exactly_and_returns_their_paths(self) -> None:
        worktree = await self.create()
        written = await worktree.write_files({"src/new/mod.py": "a\r\nb\n", "docs/é.md": "café\n"})
        self.assertEqual(written, ["src/new/mod.py", "docs/é.md"])
        self.assertEqual((worktree.path / "src" / "new" / "mod.py").read_bytes(), b"a\r\nb\n")
        self.assertEqual((worktree.path / "docs" / "é.md").read_bytes(), "café\n".encode())

    async def test_a_file_that_already_exists_is_never_overwritten(self) -> None:
        worktree = await self.create()
        with self.assertRaises(WorktreeError) as raised:
            await worktree.write_files({"fresh.py": "x", "tests/test_a.py": "replaced\n"})
        self.assertIn("already exists", str(raised.exception))
        self.assertFalse((worktree.path / "fresh.py").exists())  # nothing is written when one path is refused
        self.assertEqual((worktree.path / "tests" / "test_a.py").read_text(encoding="utf-8"), "assert True\n")
        await worktree.write_files({"new/test_b.py": "one\n"})  # a file written earlier is protected as well
        with self.assertRaises(WorktreeError):
            await worktree.write_files({"new/test_b.py": "two\n"})
        self.assertEqual((worktree.path / "new" / "test_b.py").read_bytes(), b"one\n")
        with self.assertRaises(WorktreeError):  # and a folder is not replaced by a file
            await worktree.write_files({"src": "x"})
        self.assertTrue((worktree.path / "src").is_dir())

    async def test_an_unsafe_path_raises_and_writes_nothing(self) -> None:
        worktree = await self.create()
        for path in UNSAFE_PATHS:
            with self.subTest(path), self.assertRaises(WorktreeError):
                await worktree.write_files({"fine.txt": "x", path: "y"})
        self.assertFalse((worktree.path / "fine.txt").exists())
        self.assertFalse((worktree.path.parent / "escape.txt").exists())
        self.assertEqual(await worktree.diff(), "")

    async def test_windows_device_names_are_refused_on_every_platform(self) -> None:
        worktree = await self.create()
        for path in DEVICE_PATHS:
            with self.subTest(path), self.assertRaises(WorktreeError):
                await worktree.write_files({"fine.txt": "x", path: "y"})
        self.assertFalse((worktree.path / "fine.txt").exists())
        self.assertEqual(await worktree.diff(), "")  # `git add -A` still works: nothing odd was written
        await worktree.write_files({path: "ok\n" for path in NOT_DEVICE_PATHS})
        self.assertTrue(all((worktree.path / path).is_file() for path in NOT_DEVICE_PATHS))

    async def test_a_path_through_a_link_is_refused(self) -> None:
        worktree = await self.create()
        outside = self.link_outside(worktree)
        with self.assertRaises(WorktreeError):
            await worktree.write_files({"link/evil.txt": "x"})
        with self.assertRaises(WorktreeError):
            await worktree.write_files({"link": "x"})
        self.assertEqual(sorted(path.name for path in outside.iterdir()), ["secret.txt"])

    async def test_a_write_that_fails_is_a_worktree_error(self) -> None:
        worktree = await self.create()
        with self.assertRaises(WorktreeError) as raised:
            await worktree.write_files({"README.md/inner.txt": "a folder where a file is"})
        self.assertIn("cannot write", str(raised.exception))


class GuardTest(WorktreeTestCase):
    async def test_a_clean_round_is_ok(self) -> None:
        worktree = await self.create()
        worktree.lock(["tests/test_a.py"])
        overwrite(worktree, "src/app.py", "x = 2\n")
        report = await worktree.guard()
        self.assertEqual(report, GuardReport((), (), False))
        self.assertTrue(report.ok)

    async def test_a_changed_locked_file_is_restored_and_reported(self) -> None:
        worktree = await self.create()
        worktree.lock(["tests/test_a.py"])
        overwrite(worktree, "tests/test_a.py", "assert False\n")
        report = await worktree.guard()
        self.assertEqual(report.reverted, ("tests/test_a.py",))
        self.assertFalse(report.ok)
        self.assertEqual((worktree.path / "tests" / "test_a.py").read_text(encoding="utf-8"), "assert True\n")
        self.assertTrue((await worktree.guard()).ok)

    async def test_a_deleted_locked_file_is_restored(self) -> None:
        worktree = await self.create()
        worktree.lock(["tests/test_a.py"])
        (worktree.path / "tests" / "test_a.py").unlink()
        report = await worktree.guard()
        self.assertEqual(report.reverted, ("tests/test_a.py",))
        self.assertEqual((worktree.path / "tests" / "test_a.py").read_text(encoding="utf-8"), "assert True\n")

    async def test_an_untracked_locked_file_is_restored_without_git(self) -> None:
        worktree = await self.create()
        await worktree.write_files({"tests/test_new.py": "assert 1\n"})
        worktree.lock(["tests/test_new.py"])
        overwrite(worktree, "tests/test_new.py", "assert 2\n")
        self.assertEqual((await worktree.guard()).reverted, ("tests/test_new.py",))
        self.assertEqual((worktree.path / "tests" / "test_new.py").read_text(encoding="utf-8"), "assert 1\n")

    async def test_a_locked_file_replaced_by_a_folder_is_restored(self) -> None:
        worktree = await self.create()
        worktree.lock(["tests/test_a.py"])
        (worktree.path / "tests" / "test_a.py").unlink()
        (worktree.path / "tests" / "test_a.py").mkdir()
        (worktree.path / "tests" / "test_a.py" / "inner.txt").write_text("x", encoding="utf-8")
        self.assertEqual((await worktree.guard()).reverted, ("tests/test_a.py",))
        self.assertEqual((worktree.path / "tests" / "test_a.py").read_text(encoding="utf-8"), "assert True\n")

    async def test_a_locked_folder_replaced_by_a_link_is_restored_without_writing_outside(self) -> None:
        worktree = await self.create()
        worktree.lock(["tests/test_a.py"])
        outside = self.outside_folder()
        for child in (worktree.path / "tests").iterdir():
            child.unlink()
        (worktree.path / "tests").rmdir()
        if symlinks_supported(self.tmp):
            (worktree.path / "tests").symlink_to(outside, target_is_directory=True)
        elif not make_junction(worktree.path / "tests", outside):
            self.skipTest("no symlink or junction available")
        report = await worktree.guard()
        self.assertEqual(report.reverted, ("tests/test_a.py",))
        self.assertEqual(sorted(path.name for path in outside.iterdir()), ["secret.txt"])
        self.assertFalse((worktree.path / "tests").is_symlink() or (worktree.path / "tests").is_junction())
        self.assertEqual((worktree.path / "tests" / "test_a.py").read_text(encoding="utf-8"), "assert True\n")

    async def test_an_unlocked_change_is_not_reverted(self) -> None:
        worktree = await self.create()
        worktree.lock(["tests/test_a.py"])
        overwrite(worktree, "src/app.py", "x = 99\n")
        report = await worktree.guard()
        self.assertTrue(report.ok)
        self.assertEqual((worktree.path / "src" / "app.py").read_text(encoding="utf-8"), "x = 99\n")

    async def test_lock_refuses_a_missing_file_and_an_unsafe_path(self) -> None:
        worktree = await self.create()
        with self.assertRaises(WorktreeError):
            worktree.lock(["tests/missing.py"])
        with self.assertRaises(WorktreeError):
            worktree.lock(["../outside.py"])

    async def test_a_path_that_resolves_outside_is_reported_as_escaped(self) -> None:
        worktree = await self.create()
        self.link_outside(worktree, name="link")
        report = await worktree.guard()
        self.assertTrue(report.escaped)
        self.assertTrue(all(path.split("/")[0] == "link" for path in report.escaped))
        self.assertFalse(report.ok)

    async def test_a_link_inside_the_worktree_is_not_escaped(self) -> None:
        worktree = await self.create()
        if not symlinks_supported(self.tmp):
            self.skipTest("this platform or account cannot create symlinks")
        (worktree.path / "alias.py").symlink_to(worktree.path / "src" / "app.py")
        self.assertEqual((await worktree.guard()).escaped, ())

    async def test_renames_and_unusual_names_are_read_correctly(self) -> None:
        worktree = await self.create()
        git(worktree.path, "mv", "README.md", "renamed file.md")
        await worktree.write_files({"my dir/é file.txt": "x\n"})
        self.assertEqual((await worktree.guard()).escaped, ())
        text = await worktree.diff()
        self.assertIn("diff --git a/README.md b/README.md", text)
        self.assertIn("diff --git a/renamed file.md b/renamed file.md", text)
        self.assertIn("diff --git a/my dir/é file.txt b/my dir/é file.txt", text)

    async def test_a_change_to_the_main_tree_is_reported_and_left_alone(self) -> None:
        worktree = await self.create()
        (self.repo / "from-the-user.txt").write_text("mine\n", encoding="utf-8")
        report = await worktree.guard()
        self.assertTrue(report.main_changed)
        self.assertFalse(report.ok)
        self.assertEqual((self.repo / "from-the-user.txt").read_text(encoding="utf-8"), "mine\n")
        self.assertIn("from-the-user.txt", git(self.repo, "status", "--porcelain"))

    async def test_a_moved_main_head_is_reported(self) -> None:
        worktree = await self.create()
        git(self.repo, "commit", "--allow-empty", "-q", "-m", "user work")
        self.assertTrue((await worktree.guard()).main_changed)

    async def test_the_main_tree_state_before_the_run_is_the_baseline(self) -> None:
        (self.repo / "scratch.txt").write_text("already there\n", encoding="utf-8")
        worktree = await self.create()
        overwrite(worktree, "src/app.py", "x = 3\n")
        await worktree.commit("round one")
        self.assertFalse((await worktree.guard()).main_changed)

    async def test_a_worktree_folder_inside_the_main_tree_does_not_count_as_a_change(self) -> None:
        self.root = self.repo / ".batonworks" / "worktrees"
        worktree = await self.create()
        await worktree.write_files({"src/deep/new.py": "x = 4\n"})
        report = await worktree.guard()
        self.assertFalse(report.main_changed)
        self.assertTrue(report.ok)

    async def test_guard_needs_a_snapshot(self) -> None:
        worktree = Worktree.open(self.repo, (await self.create()).path, "baton/ABC-1", "main")
        with self.assertRaises(WorktreeError):
            await worktree.guard()


class DiffTest(WorktreeTestCase):
    async def test_diff_lists_new_changed_and_deleted_files(self) -> None:
        worktree = await self.create()
        self.assertEqual(await worktree.diff(), "")
        await worktree.write_files({"added.txt": "new\n"})
        overwrite(worktree, "README.md", "changed\n")
        (worktree.path / "src" / "app.py").unlink()
        text = await worktree.diff()
        self.assertIn("diff --git a/added.txt b/added.txt", text)
        self.assertIn("new file mode", text)
        self.assertIn("+new", text)
        self.assertEqual(
            sorted(part.splitlines()[0] for part in split_diff(text)),
            ["diff --git a/README.md b/README.md", "diff --git a/added.txt b/added.txt", "diff --git a/src/app.py b/src/app.py"],
        )

    async def test_diff_stays_against_the_base_after_a_commit_and_a_moving_main(self) -> None:
        worktree = await self.create()
        await worktree.write_files({"added.txt": "new\n"})
        await worktree.commit("add a file")
        git(self.repo, "commit", "--allow-empty", "-q", "-m", "user work")
        self.assertEqual(
            [part.splitlines()[0] for part in split_diff(await worktree.diff())], ["diff --git a/added.txt b/added.txt"],
        )

    async def test_a_locked_test_survives_a_gitignore_the_writer_changed(self) -> None:
        worktree = await self.create()
        await worktree.write_files({"tests/test_new.py": "assert 1\n"})
        worktree.lock(["tests/test_new.py"])
        overwrite(worktree, ".gitignore", "tests/\n")  # the Writer hides the locked test from `git add -A`
        overwrite(worktree, "src/app.py", "x = 2\n")
        text = await worktree.diff()
        self.assertIn("diff --git a/tests/test_new.py b/tests/test_new.py", text)
        self.assertIn("diff --git a/.gitignore b/.gitignore", text)
        sha = await worktree.commit("change with tests")
        self.assertIn("tests/test_new.py", git(worktree.path, "ls-tree", "-r", "--name-only", sha).splitlines())
        self.assertEqual(git(worktree.path, "status", "--porcelain"), "")

    async def test_a_locked_path_with_glob_characters_is_staged_as_a_literal_name(self) -> None:
        worktree = await self.create()
        await worktree.write_files({"tests/test_[b].py": "assert 1\n", "tests/test_b.py": "assert 2\n"})
        worktree.lock(["tests/test_[b].py"])
        overwrite(worktree, ".gitignore", "tests/\n")
        text = await worktree.diff()
        self.assertIn("tests/test_[b].py", text)
        self.assertNotIn("tests/test_b.py", text)  # as a glob, `test_[b].py` would also force this unlocked file in

    async def test_a_locked_file_that_was_deleted_does_not_break_staging(self) -> None:
        worktree = await self.create()
        worktree.lock(["tests/test_a.py"])
        (worktree.path / "tests" / "test_a.py").unlink()
        self.assertIn("deleted file mode", await worktree.diff())


class SplitDiffTest(unittest.TestCase):
    def test_splits_at_each_file_and_keeps_every_byte(self) -> None:
        text = (
            "diff --git a/one.txt b/one.txt\nindex 1..2 100644\n--- a/one.txt\n+++ b/one.txt\n@@ -1 +1 @@\n-a\r\n+b\r\n"
            "diff --git a/two words.txt b/two words.txt\nnew file mode 100644\n--- /dev/null\n+++ b/two words.txt\n@@ -0,0 +1 @@\n+x\n"
        )
        parts = split_diff(text)
        self.assertEqual([part.splitlines()[0] for part in parts], [
            "diff --git a/one.txt b/one.txt", "diff --git a/two words.txt b/two words.txt",
        ])
        self.assertEqual("".join(parts), text)
        self.assertTrue(parts[0].endswith("+b\r\n"))

    def test_renamed_quoted_and_binary_entries_are_parts_of_their_own(self) -> None:
        text = (
            "diff --git a/old name.txt b/new name.txt\nsimilarity index 90%\nrename from old name.txt\nrename to new name.txt\n"
            'diff --git "a/tab\\there.txt" "b/tab\\there.txt"\nindex 1..2 100644\n'
            'diff --git "a/caf\\303\\251.bin" "b/caf\\303\\251.bin"\nBinary files a/x and b/y differ\n'
            "diff --git a/dir/-b/file b/dir/-b/file\nindex 1..2 100644\n"
        )
        parts = split_diff(text)
        self.assertEqual(len(parts), 4)
        self.assertTrue(all(isinstance(part, str) and part.startswith("diff --git ") for part in parts))
        self.assertEqual("".join(parts), text)

    def test_an_added_line_that_looks_like_a_header_does_not_split(self) -> None:
        text = "diff --git a/x b/x\n@@ -0,0 +1 @@\n+diff --git a/fake b/fake\n"
        self.assertEqual(len(split_diff(text)), 1)

    def test_text_without_a_diff_has_no_parts(self) -> None:
        self.assertEqual(split_diff(""), [])
        self.assertEqual(split_diff("warning: something\n"), [])


class CommitTest(WorktreeTestCase):
    async def test_commit_uses_the_repository_identity(self) -> None:
        worktree = await self.create()
        await worktree.write_files({"added.txt": "new\n"})
        main_head = git(self.repo, "rev-parse", "HEAD")
        sha = await worktree.commit("add a file")
        self.assertEqual(sha, git(worktree.path, "rev-parse", "HEAD"))
        self.assertEqual(sha, git(self.repo, "rev-parse", "baton/ABC-1"))
        self.assertEqual(git(worktree.path, "log", "-1", "--format=%ae|%s"), f"{AUTHOR_EMAIL}|add a file")
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), main_head)
        self.assertEqual(git(worktree.path, "status", "--porcelain"), "")

    async def test_commit_falls_back_to_the_batonworks_identity(self) -> None:
        bare = init_repo(self.tmp / "no-identity", FILES, identity=False)
        worktree = await Worktree.create(bare, self.root, "run9", "NOID-1", "main")
        await worktree.write_files({"added.txt": "new\n"})
        await worktree.commit("add a file")
        self.assertEqual(git(worktree.path, "log", "-1", "--format=%an|%ae"), "batonworks|batonworks@example.com")

    async def test_commit_fills_only_the_missing_half_of_the_identity(self) -> None:
        half = init_repo(self.tmp / "half-identity", FILES, identity=False)
        git(half, "config", "user.name", "Only Name")
        worktree = await Worktree.create(half, self.root, "run8", "HALF-1", "main")
        await worktree.write_files({"added.txt": "new\n"})
        await worktree.commit("add a file")
        self.assertEqual(git(worktree.path, "log", "-1", "--format=%an|%ae"), "Only Name|batonworks@example.com")

    async def test_commit_with_nothing_to_commit_raises(self) -> None:
        worktree = await self.create()
        with self.assertRaises(WorktreeError) as raised:
            await worktree.commit("nothing")
        self.assertIn("nothing to commit", str(raised.exception))
        await worktree.write_files({"added.txt": "new\n"})
        await worktree.commit("first")
        with self.assertRaises(WorktreeError):
            await worktree.commit("again")


class CommitHooksTest(WorktreeTestCase):
    """A tracked `core.hooksPath` (husky, `.githooks`) holds code the Writer could have changed: it must not run."""

    def setUp(self) -> None:
        super().setUp()
        self.markers = self.tmp / "markers"
        install_marker_hooks(self.repo, self.markers)
        # The control: with the hooks installed git itself runs them. Without this the test below proves nothing.
        git(self.repo, "commit", "--allow-empty", "-q", "-m", "control")
        if not (self.markers / "pre-commit").exists():
            self.skipTest("git does not run shell hooks on this machine")
        clear_markers(self.markers)

    async def test_commit_runs_no_hook_of_the_repository(self) -> None:
        worktree = await self.create()
        await worktree.write_files({"added.txt": "new\n"})
        sha = await worktree.commit("add a file")
        self.assertEqual(sha, git(worktree.path, "rev-parse", "HEAD"))
        self.assertEqual(sorted(marker.name for marker in self.markers.iterdir()), [])

    async def test_commit_asks_git_to_skip_hooks_in_two_ways(self) -> None:
        worktree = await self.create()
        await worktree.write_files({"added.txt": "new\n"})
        with mock.patch.object(worktree_module, "_git", wraps=worktree_module._git) as spy:
            await worktree.commit("add a file")
        (commit,) = (call.args[0] for call in spy.call_args_list if "commit" in call.args[0])
        self.assertIn("--no-verify", commit)
        hooks_option = f"core.hooksPath={os.devnull}"
        self.assertEqual(commit[commit.index(hooks_option) - 1], "-c")
        self.assertLess(commit.index(hooks_option), commit.index("commit"))  # a global option, before the verb


class RemoveAndOpenTest(WorktreeTestCase):
    async def test_remove_twice_keeps_the_branch(self) -> None:
        worktree = await self.create()
        await worktree.write_files({"added.txt": "new\n"})
        await worktree.commit("add a file")
        await worktree.write_files({"untracked.txt": "left over\n"})
        await worktree.remove()
        await worktree.remove()
        self.assertFalse(worktree.path.exists())
        self.assertIn("baton/ABC-1", git(self.repo, "branch", "--list"))
        self.assertNotIn("run1", git(self.repo, "worktree", "list"))

    async def test_remove_can_delete_a_branch_that_holds_nothing_new(self) -> None:
        worktree = await self.create()
        await worktree.write_files({"untracked.txt": "left over\n"})  # never committed, so the branch holds nothing
        await worktree.remove(delete_branch=True)
        self.assertFalse(worktree.path.exists())
        self.assertEqual(git(self.repo, "branch", "--list", "baton/*"), "")
        await worktree.remove(delete_branch=True)  # a second call, with the branch already gone, is fine
        again = await self.create()  # and the name is free for a new run
        self.assertEqual(again.branch, "baton/ABC-1")

    async def test_remove_keeps_a_branch_with_a_commit_even_when_asked_to_delete_it(self) -> None:
        worktree = await self.create()
        await worktree.write_files({"added.txt": "new\n"})
        sha = await worktree.commit("add a file")
        await worktree.remove(delete_branch=True)
        self.assertFalse(worktree.path.exists())
        self.assertEqual(git(self.repo, "rev-parse", "baton/ABC-1"), sha)

    async def test_remove_after_the_folder_was_deleted_by_hand(self) -> None:
        worktree = await self.create()
        shutil.rmtree(worktree.path)
        await worktree.remove()
        self.assertEqual(git(self.repo, "worktree", "list").count("\n"), 0)

    async def test_remove_never_follows_a_link_out_of_the_worktree(self) -> None:
        worktree = await self.create()
        outside = self.link_outside(worktree)
        await worktree.remove()
        self.assertFalse(worktree.path.exists())
        self.assertEqual((outside / "secret.txt").read_text(encoding="utf-8"), "secret")

    async def test_open_a_worktree_that_create_made_then_diff_commit_and_remove(self) -> None:
        created = await self.create()
        await created.write_files({"added.txt": "new\n"})
        reopened = Worktree.open(self.repo, created.path, created.branch, created.base)
        self.assertEqual((reopened.path, reopened.branch, reopened.base), (created.path, "baton/ABC-1", created.base))
        self.assertEqual(reopened.locked, {})
        self.assertIsNone(reopened.main_state)
        self.assertEqual(await reopened.diff(), await created.diff())
        sha = await reopened.commit("add a file")
        self.assertEqual(sha, git(self.repo, "rev-parse", "baton/ABC-1"))
        await reopened.snapshot()
        self.assertTrue((await reopened.guard()).ok)
        await reopened.remove()
        self.assertFalse(created.path.exists())

    async def test_open_on_a_missing_folder_raises(self) -> None:
        with self.assertRaises(WorktreeError):
            Worktree.open(self.repo, self.root / "gone", "baton/ABC-1", "main")
        (self.tmp / "a-file").write_text("x", encoding="utf-8")
        with self.assertRaises(WorktreeError):
            Worktree.open(self.repo, self.tmp / "a-file", "baton/ABC-1", "main")


class CommandRunnerTest(unittest.IsolatedAsyncioTestCase):
    async def test_a_command_past_its_timeout_is_killed(self) -> None:
        started = time.monotonic()
        result = await run_command([sys.executable, "-c", "import time; time.sleep(60)"], timeout=0.5)
        self.assertTrue(result.timed_out)
        self.assertFalse(result.ok)
        self.assertLess(time.monotonic() - started, 30)

    async def test_output_is_bounded_and_the_command_still_finishes(self) -> None:
        result = await run_command([sys.executable, "-c", "print('x' * 200000)"], limit=1000)
        self.assertTrue(result.ok)
        self.assertTrue(result.truncated)
        self.assertEqual(len(result.stdout), 1000)

    async def test_a_command_that_cannot_start_is_a_failure_not_an_exception(self) -> None:
        result = await run_command(["definitely-not-a-command-xyz"])
        self.assertEqual(result.code, -1)
        self.assertIn("cannot start", result.stderr)

    async def test_the_command_runs_without_a_prompt_environment(self) -> None:
        code = "import os; print(os.environ['GIT_TERMINAL_PROMPT'], os.environ['GCM_INTERACTIVE'])"
        result = await run_command([sys.executable, "-c", code])
        self.assertEqual(result.stdout.strip(), "0 never")


class SafeLineTest(unittest.TestCase):
    def test_prefers_the_fatal_line_and_drops_credentials(self) -> None:
        text = "hint: something\nfatal: unable to access 'https://user:s3cret@example.com/r.git/': boom\nhint: more\n"
        line = safe_line(text)
        self.assertTrue(line.startswith("fatal: unable to access"))
        self.assertNotIn("s3cret", line)
        self.assertNotIn("user", line)

    def test_is_one_bounded_line(self) -> None:
        self.assertEqual(safe_line(""), "no details from git")
        self.assertEqual(len(safe_line("e" * 1000)), 200)
        self.assertNotIn("\n", safe_line("first\nsecond\n"))


if __name__ == "__main__":
    unittest.main()
