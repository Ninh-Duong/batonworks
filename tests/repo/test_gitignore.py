"""Run data stays out of git (spec 011 FR-003, NFR-003): private knowledge-base notes and the worktrees of write runs."""
from __future__ import annotations

import unittest
from pathlib import Path

GITIGNORE = Path(__file__).resolve().parents[2] / ".gitignore"
RUN_DATA = ("kb/private/", ".batonworks/")


def ignored_patterns(text: str) -> set[str]:
    """The pattern lines of a `.gitignore`: comments and blank lines dropped."""
    lines = (line.strip() for line in text.splitlines())
    return {line for line in lines if line and not line.startswith("#")}


class GitignoreTest(unittest.TestCase):
    def test_private_notes_and_worktrees_are_ignored(self) -> None:
        patterns = ignored_patterns(GITIGNORE.read_text(encoding="utf-8"))
        for path in RUN_DATA:
            with self.subTest(path=path):
                self.assertIn(path, patterns)

    def test_a_comment_or_a_longer_pattern_does_not_count(self) -> None:
        patterns = ignored_patterns("# kb/private/\n  \nkb/private/notes\nbuild/\n")
        self.assertEqual(patterns, {"kb/private/notes", "build/"})


if __name__ == "__main__":
    unittest.main()
