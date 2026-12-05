"""private_templates: which private files exist, and the create-only copy that provisions them."""
from __future__ import annotations

import builtins
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from batonworks.core import private_templates
from batonworks.core.private_templates import copy_if_missing, manifest


class PrivateTemplatesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.parent = Path(self.tmp.name).resolve()
        self.root = self.parent / "batonworks"
        (self.root / "config" / "mcps").mkdir(parents=True)
        hub = {"version": 1, "servers": {"mcp-jira-sync": {}, "mcp-no-template": {}}}
        (self.root / "config" / "hub.example.json").write_text(json.dumps(hub), encoding="utf-8")
        for name in ("projects", "agents"):
            (self.root / "config" / f"{name}.example.json").write_text(f'{{"from": "{name}"}}', encoding="utf-8")
        (self.root / "config" / "mcps" / "mcp-jira-sync.example.json").write_text('{"from": "jira"}', encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def labels(self, **kwargs: object) -> list[str]:
        return [item.label for item in manifest(self.root, **kwargs)]

    def test_manifest_lists_hub_files_in_fill_order(self) -> None:
        self.assertEqual(self.labels(), [
            "config/private/mcps/mcp-jira-sync.json",
            "config/private/mcps/mcp-no-template.json",
            "config/private/projects.json",
            "config/private/agents.json",
        ])
        jira = manifest(self.root)[0]
        self.assertEqual(jira.target, self.root / "config" / "private" / "mcps" / "mcp-jira-sync.json")
        self.assertEqual(jira.template, self.root / "config" / "mcps" / "mcp-jira-sync.example.json")
        self.assertTrue(all(item.fill_hint for item in manifest(self.root)))

    def test_manifest_adds_the_source_childs_projects_only_when_its_folder_exists(self) -> None:
        self.assertNotIn("../mcp-read-source/config/private/projects.json", self.labels())
        child = self.parent / "mcp-read-source"
        (child / "config").mkdir(parents=True)
        (child / "config" / "projects.example.json").write_text("{}", encoding="utf-8")
        entry = manifest(self.root)[-1]
        self.assertEqual(entry.label, "../mcp-read-source/config/private/projects.json")
        self.assertEqual(entry.target, child / "config" / "private" / "projects.json")

    def test_manifest_can_be_narrowed_to_one_server(self) -> None:
        self.assertEqual(self.labels(server="mcp-jira-sync"), ["config/private/mcps/mcp-jira-sync.json"])
        self.assertEqual(self.labels(server="not-a-child"), [])

    def test_private_root_can_be_redirected(self) -> None:
        private = self.parent / "elsewhere"
        entry = manifest(self.root, private_root=private)[2]
        self.assertEqual(entry.target, private / "projects.json")

    def test_copy_creates_once_and_never_overwrites(self) -> None:
        entry = manifest(self.root)[2]
        self.assertEqual(copy_if_missing(entry), "created")
        self.assertEqual(entry.target.read_text(encoding="utf-8"), '{"from": "projects"}')
        entry.target.write_text("user values", encoding="utf-8")
        self.assertEqual(copy_if_missing(entry), "exists")
        self.assertEqual(entry.target.read_text(encoding="utf-8"), "user values")

    def test_an_existing_target_is_never_opened(self) -> None:
        entry = manifest(self.root)[2]
        entry.target.parent.mkdir(parents=True)
        entry.target.write_text("user values", encoding="utf-8")
        real_open = builtins.open
        opened: list[str] = []

        def spy(file, *args, **kwargs):  # noqa: ANN001
            opened.append(str(file))
            return real_open(file, *args, **kwargs)

        with patch.object(builtins, "open", spy), patch.object(private_templates.os, "open", side_effect=FileExistsError) as low:
            self.assertEqual(copy_if_missing(entry), "exists")
        self.assertFalse([name for name in opened if name == str(entry.target)])
        self.assertEqual(low.call_args.args[0], entry.target)

    def test_a_missing_template_is_reported_and_creates_nothing(self) -> None:
        entry = manifest(self.root)[1]
        self.assertEqual(copy_if_missing(entry), "no_template")
        self.assertFalse(entry.target.exists())

    def test_an_unreadable_hub_template_list_is_an_error(self) -> None:
        (self.root / "config" / "hub.example.json").write_text("not json", encoding="utf-8")
        with self.assertRaises(OSError):
            manifest(self.root)

    def test_a_target_on_another_drive_is_labelled_by_its_full_path(self) -> None:
        target = self.parent / "elsewhere" / "projects.json"
        with patch("batonworks.core.private_templates.os.path.relpath", side_effect=ValueError("different drive")):
            self.assertEqual(private_templates._label(self.root, target), target.as_posix())


if __name__ == "__main__":
    unittest.main()
