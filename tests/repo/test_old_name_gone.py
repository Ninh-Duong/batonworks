"""The old name (mcp-hub, MCP_HUB_*, hubctl) survives only in the former-name note, the installer cleanup and history (spec 011 AC-10, spec 018)."""
from __future__ import annotations

import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OLD_NAME = re.compile(r"mcp[-_]hub|hubctl", re.IGNORECASE)
HISTORY_PREFIXES = ("specs/", "docs/history/")
ALLOWED = {
    "README.md": "the former-name note",
    "packaging/desktop/installer.iss": "removes what the old status app left",
    "tests/repo/test_old_name_gone.py": "this test",
}


def listed_files() -> list[str]:
    git = ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"]
    raw = subprocess.run(git, capture_output=True, check=True, cwd=ROOT).stdout
    return sorted({name for name in raw.decode("utf-8").split("\0") if name})


class OldNameGoneTest(unittest.TestCase):
    def test_the_old_name_is_only_where_the_move_is_implemented_or_explained(self) -> None:
        found: list[str] = []
        for name in listed_files():
            path = ROOT / name
            if name.startswith(HISTORY_PREFIXES) or not path.is_file():
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            if OLD_NAME.search(text) or OLD_NAME.search(name):
                found.append(name)
        self.assertEqual(sorted(set(found) - set(ALLOWED)), [], "a file other than the migration still uses the old name")

    def test_every_allowed_file_still_needs_the_old_name(self) -> None:
        for name, why in ALLOWED.items():
            with self.subTest(name=name, why=why):
                self.assertRegex((ROOT / name).read_text(encoding="utf-8"), OLD_NAME)


if __name__ == "__main__":
    unittest.main()
