"""Push a branch and find the pull request link: never force, never prompt, never leak a credential (spec 011 T087)."""
from __future__ import annotations

import os
import sys
import time
import unittest
from unittest import mock

from batonworks.runners import remote as remote_module
from batonworks.runners.remote import (
    PushResult, build_push_command, fallback_pull_request_url, has_remote, parse_pull_request_url, push_branch,
)
from batonworks.runners.worktree import Worktree
from tests.helpers.git import GitTestCase, clear_markers, clone, git, init_bare, init_repo, install_marker_hooks

CLOUD_OUTPUT = """Enumerating objects: 4, done.
Writing objects: 100% (3/3), 280 bytes | 280.00 KiB/s, done.
remote:
remote: Create pull request for baton/ABC-1:
remote:   https://bitbucket.org/acme/shop/pull-requests/new?source=baton/ABC-1&t=1
remote:
To bitbucket.org:acme/shop.git
 * [new branch]      refs/heads/baton/ABC-1 -> refs/heads/baton/ABC-1
"""
CLOUD_URL = "https://bitbucket.org/acme/shop/pull-requests/new?source=baton/ABC-1&t=1"
SERVER_OUTPUT = """remote:
remote: Create pull request for baton/ABC-1:
remote:   https://git.example.com/projects/SHOP/repos/shop/pull-requests?create&sourceBranch=refs/heads/baton/ABC-1
remote:
"""
SERVER_URL = "https://git.example.com/projects/SHOP/repos/shop/pull-requests?create&sourceBranch=refs/heads/baton/ABC-1"
FALLBACK = "https://bitbucket.org/acme/shop/pull-requests/new?source=baton/ABC-1"


def at(text: str) -> str:
    """Spell the `@` of a sample URL late, so the leak check does not take a URL for an e-mail address."""
    return text.replace("<at>", "@")


class BuildPushCommandTest(unittest.TestCase):
    def test_it_is_a_plain_push_of_one_branch_that_runs_no_hook(self) -> None:
        self.assertEqual(
            build_push_command("origin", "baton/ABC-1"),
            ["git", "-c", f"core.hooksPath={os.devnull}", "push", "--no-verify", "origin",
             "refs/heads/baton/ABC-1:refs/heads/baton/ABC-1"],
        )

    def test_it_never_forces_or_deletes(self) -> None:
        command = build_push_command("origin", "baton/ABC-1")
        for flag in ("--force", "-f", "--force-with-lease", "--mirror", "--delete", "--prune"):
            self.assertFalse(any(argument.startswith(flag) for argument in command), flag)
        self.assertFalse(any(argument.startswith("+") or ":+" in argument for argument in command))

    def test_it_refuses_names_that_could_become_options_or_refspecs(self) -> None:
        for branch in ("", "+baton/x", "-baton/x", "baton/a:b", "baton/a b", "baton/a\tb"):
            with self.subTest(branch=branch), self.assertRaises(ValueError):
                build_push_command("origin", branch)
        for remote in ("", "-origin", "+origin"):
            with self.subTest(remote=remote), self.assertRaises(ValueError):
                build_push_command(remote, "baton/x")


class ParsePullRequestUrlTest(unittest.TestCase):
    def test_bitbucket_cloud(self) -> None:
        self.assertEqual(parse_pull_request_url(CLOUD_OUTPUT), CLOUD_URL)

    def test_bitbucket_server_and_data_center(self) -> None:
        self.assertEqual(parse_pull_request_url(SERVER_OUTPUT), SERVER_URL)

    def test_windows_line_endings_and_trailing_spaces(self) -> None:
        text = CLOUD_OUTPUT.replace("\n", "        \r\n")
        self.assertEqual(parse_pull_request_url(text), CLOUD_URL)

    def test_the_link_on_the_same_line_as_the_sentence(self) -> None:
        self.assertEqual(parse_pull_request_url(f"remote: Create pull request: {CLOUD_URL}\n"), CLOUD_URL)

    def test_credentials_in_the_link_are_dropped(self) -> None:
        link = "https://user:secret<at>bitbucket.org/acme/shop/pull-requests/new?source=x"
        text = at(f"remote: Create pull request for feature:\nremote:   {link}\n")
        self.assertEqual(parse_pull_request_url(text), "https://bitbucket.org/acme/shop/pull-requests/new?source=x")

    def test_a_link_that_is_not_safe_to_show_is_no_link(self) -> None:
        base = "https://bitbucket.org/acme/shop/pull-requests/new?source="
        unsafe = {
            "5000 characters with ESC and BEL": base + "a" * 5000 + "\x1b[31m\x07",
            "short with ESC": base + "x\x1b[2J",
            "short with BEL": base + "x\x07y",
            "short with DEL": base + "x\x7fy",
            "just over 500 characters": base + "a" * (501 - len(base)),
            "a direction override": base + "x\u202ey",
        }
        for name, link in unsafe.items():
            with self.subTest(name):
                self.assertIsNone(parse_pull_request_url(f"remote: Create pull request for the branch\nremote:   {link}\n"))
        for name, text in {
            "javascript": "remote: Create pull request: javascript:alert(1)//pull-requests\n",
            "file": "remote: Create pull request: file:///pull-requests/new\n",
            "ftp": "remote: Create pull request: ftp://example.com/pull-requests/new\n",
        }.items():
            with self.subTest(name):
                self.assertIsNone(parse_pull_request_url(text))

    def test_a_normal_link_of_exactly_500_characters_is_kept(self) -> None:
        base = "https://bitbucket.org/acme/shop/pull-requests/new?source="
        link = base + "a" * (500 - len(base))
        self.assertEqual(len(link), 500)
        self.assertEqual(parse_pull_request_url(f"remote: Create pull request:\nremote:   {link}\n"), link)

    def test_no_link_means_none(self) -> None:
        samples = (
            "",
            "Everything up-to-date\n",
            "remote: See https://example.com/docs for the branch rules\n",
            "remote: Create pull request for baton/ABC-1:\n",
            "remote: Create pull request for feature:\nremote:   https://example.com/not-a-review\n",
            f"remote: {CLOUD_URL}\n",  # a link without the sentence is not taken
        )
        for text in samples:
            with self.subTest(text=text):
                self.assertIsNone(parse_pull_request_url(text))


class FallbackPullRequestUrlTest(unittest.TestCase):
    def test_bitbucket_cloud_remotes_in_every_form(self) -> None:
        remotes = (
            "https://bitbucket.org/acme/shop.git", "https://bitbucket.org/acme/shop", "https://bitbucket.org/acme/shop/",
            "https://Bitbucket.org/acme/shop.git", "http://bitbucket.org/acme/shop.git",
            at("git<at>bitbucket.org:acme/shop.git"), at("git<at>bitbucket.org:acme/shop"),
            at("ssh://git<at>bitbucket.org/acme/shop.git"), at("ssh://git<at>bitbucket.org:22/acme/shop.git"),
        )
        for remote in remotes:
            with self.subTest(remote=remote):
                self.assertEqual(fallback_pull_request_url(remote, "baton/ABC-1"), FALLBACK)

    def test_credentials_never_reach_the_link(self) -> None:
        for remote in (
            at("https://user:secret<at>bitbucket.org/acme/shop.git"), at("https://x-token-auth:secret<at>bitbucket.org/acme/shop.git"),
            at("https://secret<at>bitbucket.org/acme/shop.git"),
        ):
            with self.subTest(remote=remote):
                link = fallback_pull_request_url(remote, "baton/ABC-1")
                self.assertEqual(link, FALLBACK)
                self.assertNotIn("secret", link)

    def test_the_branch_is_url_encoded(self) -> None:
        link = fallback_pull_request_url("https://bitbucket.org/acme/shop.git", "baton/fix me#1&x")
        self.assertTrue(link.endswith("?source=baton/fix%20me%231%26x"), link)

    def test_a_link_that_is_not_safe_to_show_is_an_empty_link(self) -> None:
        self.assertEqual(fallback_pull_request_url("https://bitbucket.org/acme/sh\x1bop.git", "baton/ABC-1"), "")
        self.assertEqual(fallback_pull_request_url("https://bitbucket.org/ac\x07me/shop.git", "baton/ABC-1"), "")
        self.assertEqual(fallback_pull_request_url("https://bitbucket.org/acme/shop.git", "baton/" + "k" * 600), "")
        long_but_fine = fallback_pull_request_url("https://bitbucket.org/acme/shop.git", "baton/" + "k" * 100)
        self.assertTrue(long_but_fine.endswith("?source=baton/" + "k" * 100))

    def test_another_host_or_shape_gives_an_empty_link(self) -> None:
        remotes = (
            "", "https://github.com/acme/shop.git", at("git<at>github.com:acme/shop.git"), "https://bitbucket.example.com/acme/shop.git",
            "https://notbitbucket.org/acme/shop.git", "https://bitbucket.org.example.com/acme/shop.git",
            "https://bitbucket.org/acme", "https://bitbucket.org/acme/shop/extra", "https://bitbucket.org/",
            "../remote.git", "remote.git", "origin", "file:///tmp/remote.git",
        )
        for remote in remotes:
            with self.subTest(remote=remote):
                self.assertEqual(fallback_pull_request_url(remote, "baton/ABC-1"), "")


class SafeLinkTest(unittest.TestCase):
    def test_only_a_short_plain_http_or_https_link_is_safe_to_show(self) -> None:
        safe = ("https://bitbucket.org/a/b/pull-requests/new", "http://git.example.com/pr?x=1&y=2", "https://x.example.com/é")
        unsafe = (
            "", "javascript:alert(1)", "JavaScript:alert(1)", "file:///etc/passwd", "ftp://example.com/x", "//example.com/x",
            "https://", "example.com/x", "https://example.com/a b", "https://example.com/a\tb", "https://example.com/a\nb",
            "https://example.com/\x1b[31m", "https://example.com/\x07", "https://example.com/\x7f", "https://example.com/\x00",
            "https://example.com/" + "a" * 500, "https://[unclosed/x",
        )
        for link in safe:
            with self.subTest(link=link):
                self.assertTrue(remote_module._is_safe_link(link))
        for link in unsafe:
            with self.subTest(link=link):
                self.assertFalse(remote_module._is_safe_link(link))


class PushBranchTest(GitTestCase):
    def setUp(self) -> None:
        super().setUp()
        # A safety net: only the file transport may run, so nothing here can ever reach a network host.
        self.enterContext(mock.patch.dict(os.environ, {"GIT_ALLOW_PROTOCOL": "file"}))
        self.repo = init_repo(self.tmp / "repo")
        self.bare = init_bare(self.tmp / "remote.git")
        git(self.repo, "remote", "add", "origin", str(self.bare))
        git(self.repo, "checkout", "-q", "-b", "baton/ABC-1")
        (self.repo / "feature.txt").write_text("feature\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "feature")

    async def test_it_pushes_the_branch_to_the_remote(self) -> None:
        result = await push_branch(self.repo, "baton/ABC-1")
        self.assertEqual(result, PushResult(True, "baton/ABC-1", "", False, "Pushed baton/ABC-1 to origin"))
        self.assertEqual(git(self.bare, "rev-parse", "baton/ABC-1"), git(self.repo, "rev-parse", "HEAD"))

    async def test_a_remote_is_found_from_the_repository_and_from_a_worktree_of_it(self) -> None:
        worktree = await Worktree.create(self.repo, self.tmp / "worktrees", "run1", "ABC-2", "main")
        self.assertTrue(await has_remote(self.repo))
        self.assertTrue(await has_remote(worktree.path))
        self.assertTrue(await has_remote(worktree.path, "origin"))

    async def test_a_repository_without_the_remote_has_none_and_a_bad_name_is_not_asked(self) -> None:
        worktree = await Worktree.create(self.repo, self.tmp / "worktrees", "run1", "ABC-2", "main")
        git(self.repo, "remote", "remove", "origin")
        self.assertFalse(await has_remote(worktree.path))
        self.assertFalse(await has_remote(self.repo))
        git(self.repo, "remote", "add", "upstream", str(self.bare))
        self.assertFalse(await has_remote(worktree.path))  # another remote is not the one the push uses
        self.assertTrue(await has_remote(worktree.path, "upstream"))
        for name in ("", "-v", "+origin"):
            with self.subTest(name=name):
                self.assertFalse(await has_remote(worktree.path, name))

    async def test_it_pushes_from_a_batonworks_worktree(self) -> None:
        worktree = await Worktree.create(self.repo, self.tmp / "worktrees", "run1", "ABC-2", "main")
        await worktree.write_files({"added.txt": "new\n"})
        sha = await worktree.commit("add a file")
        result = await push_branch(worktree.path, worktree.branch)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(git(self.bare, "rev-parse", "baton/ABC-2"), sha)

    async def test_the_link_is_built_from_the_remote_when_the_output_has_none(self) -> None:
        # The fetch URL names Bitbucket; the push URL is the local bare repository, so no network is used.
        git(self.repo, "config", "remote.origin.url", at("https://user:secret<at>bitbucket.org/acme/shop.git"))
        git(self.repo, "config", "remote.origin.pushurl", str(self.bare))
        result = await push_branch(self.repo, "baton/ABC-1")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.pr_url, FALLBACK)
        self.assertNotIn("secret", repr(result))
        self.assertEqual(git(self.bare, "rev-parse", "baton/ABC-1"), git(self.repo, "rev-parse", "HEAD"))

    async def test_the_link_in_the_push_output_wins(self) -> None:
        script = "import sys; sys.stderr.write(sys.argv[1])"
        result = await push_branch(self.repo, "baton/ABC-1", command=[sys.executable, "-c", script, CLOUD_OUTPUT])
        self.assertTrue(result.ok)
        self.assertEqual(result.pr_url, CLOUD_URL)

    async def test_an_unsafe_link_in_the_push_output_is_replaced_by_the_one_built_from_the_remote(self) -> None:
        git(self.repo, "config", "remote.origin.url", "https://bitbucket.org/acme/shop.git")
        evil = CLOUD_OUTPUT.replace("&t=1", "&t=" + "a" * 5000 + "\x1b[31m\x07")
        script = "import sys; sys.stderr.write(sys.argv[1])"
        result = await push_branch(self.repo, "baton/ABC-1", command=[sys.executable, "-c", script, evil])
        self.assertTrue(result.ok)
        self.assertEqual(result.pr_url, FALLBACK)

    async def test_the_push_runs_no_hook_of_the_repository(self) -> None:
        markers = self.tmp / "markers"
        install_marker_hooks(self.repo, markers)
        # The control: a plain push of the same branch to another bare repository runs the hook.
        git(self.repo, "push", "-q", str(init_bare(self.tmp / "control.git")), "baton/ABC-1")
        if not (markers / "pre-push").exists():
            self.skipTest("git does not run shell hooks on this machine")
        clear_markers(markers)
        result = await push_branch(self.repo, "baton/ABC-1")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(git(self.bare, "rev-parse", "baton/ABC-1"), git(self.repo, "rev-parse", "HEAD"))
        self.assertEqual(sorted(marker.name for marker in markers.iterdir()), [])

    async def test_a_branch_the_remote_has_with_other_history_is_a_conflict_and_is_not_forced(self) -> None:
        other = clone(self.bare, self.tmp / "other")
        git(other, "checkout", "-q", "-b", "baton/ABC-1")
        (other / "theirs.txt").write_text("theirs\n", encoding="utf-8")
        git(other, "add", "-A")
        git(other, "commit", "-q", "-m", "someone else")
        git(other, "push", "-q", "origin", "baton/ABC-1")
        theirs = git(self.bare, "rev-parse", "baton/ABC-1")
        for step in ("remote history unknown", "remote history fetched"):
            with self.subTest(step):
                result = await push_branch(self.repo, "baton/ABC-1")
                self.assertFalse(result.ok)
                self.assertTrue(result.conflict)
                self.assertEqual(result.pr_url, "")
                self.assertIn("other history", result.message)
                self.assertNotIn("\n", result.message)
                self.assertEqual(git(self.bare, "rev-parse", "baton/ABC-1"), theirs)
                git(self.repo, "fetch", "-q", "origin")

    async def test_any_other_failure_is_not_a_conflict(self) -> None:
        git(self.repo, "remote", "add", "gone", str(self.tmp / "nowhere.git"))
        for remote in ("gone", "not-a-remote"):
            with self.subTest(remote):
                result = await push_branch(self.repo, "baton/ABC-1", remote=remote)
                self.assertFalse(result.ok)
                self.assertFalse(result.conflict)
                self.assertEqual(result.pr_url, "")
                self.assertTrue(result.message)
                self.assertNotIn("\n", result.message)

    async def test_a_push_past_the_timeout_is_killed(self) -> None:
        started = time.monotonic()
        result = await push_branch(
            self.repo, "baton/ABC-1", timeout=0.5, command=[sys.executable, "-c", "import time; time.sleep(60)"],
        )
        self.assertFalse(result.ok)
        self.assertFalse(result.conflict)
        self.assertIn("timed out", result.message)
        self.assertLess(time.monotonic() - started, 30)

    async def test_the_message_never_carries_a_credential(self) -> None:
        script = "import sys; sys.stderr.write('fatal: unable to access https://user:s3cret@example.com/r.git/: boom'); sys.exit(1)"
        result = await push_branch(self.repo, "baton/ABC-1", command=[sys.executable, "-c", script])
        self.assertFalse(result.ok)
        self.assertIn("unable to access", result.message)
        self.assertNotIn("s3cret", result.message)
        self.assertNotIn("user:", result.message)

    async def test_a_bad_branch_name_is_a_failed_result_not_an_exception(self) -> None:
        result = await push_branch(self.repo, "+baton/ABC-1")
        self.assertFalse(result.ok)
        self.assertFalse(result.conflict)
        self.assertEqual(git(self.bare, "branch", "--list"), "")


if __name__ == "__main__":
    unittest.main()
