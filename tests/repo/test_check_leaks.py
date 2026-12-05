import contextlib
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts import check_leaks


class CheckLeaksTest(unittest.TestCase):
    def run_check(self, root: Path, files: list[str]) -> tuple[int, str]:
        output = io.StringIO()
        original_cwd = Path.cwd()
        os.chdir(root)
        try:
            with patch.object(check_leaks.subprocess, "run", return_value=SimpleNamespace(stdout=("\0".join(files) + "\0").encode("utf-8"))):
                with contextlib.redirect_stdout(output):
                    code = check_leaks.main()
        finally:
            os.chdir(original_cwd)
        return code, output.getvalue()

    def test_only_exact_example_com_domain_is_allowlisted(self) -> None:
        root = Path(tempfile.mkdtemp())
        try:
            spoofed = "person@example.com" + ".evil"
            org_email = "person@corp" + ".example"
            (root / "emails.md").write_text("person@example.com\nperson@EXAMPLE.COM\n" + spoofed + "\n" + org_email + "\n", encoding="utf-8")
            code, output = self.run_check(root, ["emails.md"])
            self.assertEqual(code, 1)
            self.assertNotIn("emails.md:1: email", output)
            self.assertNotIn("emails.md:2: email", output)
            self.assertIn("emails.md:3: email", output)
            self.assertIn("emails.md:4: email", output)
            self.assertNotIn(spoofed, output)
            self.assertNotIn(org_email, output)
        finally:
            (root / "emails.md").unlink(missing_ok=True)
            root.rmdir()

    def test_nested_private_directories_are_detected(self) -> None:
        root = Path(tempfile.mkdtemp())
        try:
            paths = (
                "nested/config/private/child.json",
                "nested/.local/cache.json",
                "nested/logs/run.jsonl",
                "nested/.env.production",
            )
            for name in paths:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("{}\n", encoding="utf-8")
            code, output = self.run_check(root, list(paths))
            self.assertEqual(code, 1)
            for path in paths:
                with self.subTest(path=path):
                    self.assertIn(f"{path}: private file is tracked", output)
        finally:
            for path in sorted(root.rglob("*"), reverse=True):
                if path.is_file():
                    path.unlink()
                elif path.is_dir():
                    path.rmdir()
            root.rmdir()

    def test_uv_lock_is_scanned(self) -> None:
        root = Path(tempfile.mkdtemp())
        try:
            external = "person@corp" + ".example"
            (root / "uv.lock").write_text(external + "\n", encoding="utf-8")
            code, output = self.run_check(root, ["uv.lock"])
            self.assertEqual(code, 1)
            self.assertIn("uv.lock:1: email", output)
        finally:
            (root / "uv.lock").unlink(missing_ok=True)
            root.rmdir()


    def test_spec_kit_tooling_may_quote_drive_letters_but_not_emails(self) -> None:
        root = Path(tempfile.mkdtemp())
        try:
            drive = "C:" + "\\" + "Users"
            external = "person@corp" + ".example"
            (root / ".specify" / "scripts").mkdir(parents=True)
            (root / ".specify" / "scripts" / "common.ps1").write_text("# keeps " + drive + "\n", encoding="utf-8")
            (root / ".specify" / "notes.md").write_text(external + "\n", encoding="utf-8")
            (root / "docs.md").write_text("# keeps " + drive + "\n", encoding="utf-8")
            code, output = self.run_check(root, [".specify/scripts/common.ps1", ".specify/notes.md", "docs.md"])
            self.assertEqual(code, 1)
            self.assertNotIn(".specify/scripts/common.ps1:1: absolute path", output)
            self.assertIn(".specify/notes.md:1: email", output)
            self.assertIn("docs.md:1: absolute path", output)
        finally:
            for path in sorted(root.rglob("*"), reverse=True):
                if path.is_file():
                    path.unlink()
                elif path.is_dir():
                    path.rmdir()
            root.rmdir()

    def test_non_ascii_untracked_file_name_is_scanned(self) -> None:
        # Without -z, git quotes such a name as octal escapes inside quotes, and open() of that text fails.
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            root = Path(folder)
            subprocess.run(["git", "init", "-q", "--template="], cwd=root, check=True, timeout=30)
            name = "H" + chr(0x1EC7) + " th" + chr(0x1ED1) + "ng.md"  # non-ASCII, written without literal characters
            (root / name).write_text("person@corp" + ".example\n", encoding="utf-8")
            output = io.StringIO()
            original_cwd = Path.cwd()
            os.chdir(root)
            try:
                with contextlib.redirect_stdout(output):
                    code = check_leaks.main()
            finally:
                os.chdir(original_cwd)
            self.assertEqual(code, 1)
            self.assertIn(f"{name}:1: email", output.getvalue())


if __name__ == "__main__":
    unittest.main()
