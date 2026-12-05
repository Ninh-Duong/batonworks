"""The move from the old name (mcp-hub) to batonworks on a fake profile (spec 011 T034, contracts/migration.md)."""
from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from batonworks.ops import migrate
from batonworks.ops.migrate import CHANGED, DONE, MANUAL
from tests.helpers.profile import OLD_ROOT, SECRET, build_old_profile

NEW_ROOT = OLD_ROOT.replace("mcp-hub", "batonworks")


def statuses(items: list[migrate.MigrationItem]) -> set[str]:
    return {item.status for item in items}


class MigrateTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.profile = build_old_profile(self.root)
        self.home = self.profile.home

    def read_json(self, path: Path) -> dict:
        return json.loads(path.read_text(encoding="utf-8"))

    def test_first_run_changes_every_item_and_backs_up_each_edited_file(self) -> None:
        items = migrate.migrate(self.profile)
        self.assertEqual(statuses(items), {CHANGED})
        self.assertEqual(len(items), 19)
        for backup in (".claude.json", ".claude/settings.json", ".claude/CLAUDE.md", ".codex/config.toml",
                       ".codex/AGENTS.md", ".cursor/mcp.json", ".copilot/copilot-instructions.md", ".gemini/settings.json",
                       ".gemini/config/mcp_config.json", ".gemini/antigravity/mcp_config.json"):
            self.assertTrue((self.home / (backup + ".mcp-hub.bak")).is_file(), backup)

    def test_second_run_reports_everything_already_done(self) -> None:
        first = migrate.migrate(self.profile)
        second = migrate.migrate(self.profile)
        self.assertEqual(statuses(second), {DONE})
        self.assertEqual([item.item for item in second], [item.item for item in first])

    def test_a_json_edit_renames_the_entry_and_keeps_the_rest(self) -> None:
        migrate.migrate(self.profile)
        config = self.home / ".claude.json"
        data = self.read_json(config)
        self.assertEqual(list(data["mcpServers"]), ["other", "batonworks"])
        self.assertEqual(data["mcpServers"]["other"]["env"], {"API_KEY": SECRET})
        self.assertIn(f"{NEW_ROOT}/scripts/http_headers.ps1", data["mcpServers"]["batonworks"]["headersHelper"])
        project = data["projects"]["work/app"]
        self.assertEqual(project["enabledMcpjsonServers"], ["batonworks"])
        bridge = project["mcpServers"]["batonworks"]
        self.assertEqual(bridge["env"], {"BATONWORKS_CLIENT_NAME": "Claude Code"})
        self.assertIn(f"{NEW_ROOT}/scripts/start.ps1", bridge["args"])
        self.assertTrue(config.read_text(encoding="utf-8").startswith('{\n  "numStartups": 3,'))  # indent and key order kept
        self.assertEqual(self.read_json(self.home / ".claude" / "settings.json")["permissions"]["allow"],
                         ["mcp__batonworks__hub__plan", "mcp__batonworks", "Bash(git status)"])
        vscode = self.read_json(self.profile.appdata / "Code" / "User" / "mcp.json")
        self.assertEqual((list(vscode["servers"]), vscode["inputs"]), (["batonworks"], []))

    def test_the_codex_table_is_renamed_and_nothing_else_in_the_file(self) -> None:
        migrate.migrate(self.profile)
        text = (self.home / ".codex" / "config.toml").read_text(encoding="utf-8")
        self.assertIn("[mcp_servers.batonworks]", text)
        self.assertIn("[mcp_servers.batonworks.env]", text)
        self.assertIn(f"'{NEW_ROOT}/scripts/start.ps1'", text)
        self.assertIn('BATONWORKS_CLIENT_NAME = "Codex"', text)
        self.assertIn("[mcp_servers.other]", text)
        self.assertIn("[projects.'work\\mcp-hub']", text)  # a trust entry for the old folder is not a server

    def test_corrupt_json_is_manual_with_the_exact_change_and_the_file_is_left_alone(self) -> None:
        cursor = self.home / ".cursor" / "mcp.json"
        cursor.write_text("{ not json", encoding="utf-8")
        items = [item for item in migrate.migrate(self.profile) if item.item == "client:Cursor:config"]
        self.assertEqual([item.status for item in items], [MANUAL])
        self.assertIn('rename the "mcp-hub" server to "batonworks"', items[0].detail)
        self.assertEqual(cursor.read_text(encoding="utf-8"), "{ not json")
        self.assertFalse(cursor.with_name("mcp.json.mcp-hub.bak").exists())

    def test_an_unknown_toml_shape_is_manual(self) -> None:
        config = self.home / ".codex" / "config.toml"
        original = '[mcp_servers]\nmcp-hub = { command = "powershell" }\n'
        config.write_text(original, encoding="utf-8")
        item = next(item for item in migrate.migrate(self.profile) if item.item == "client:Codex:config")
        self.assertEqual(item.status, MANUAL)
        self.assertIn("[mcp_servers.mcp-hub]", item.detail)
        self.assertIn("[mcp_servers.batonworks]", item.detail)
        self.assertEqual(config.read_text(encoding="utf-8"), original)

    def test_an_invalid_toml_file_is_manual(self) -> None:
        config = self.home / ".codex" / "config.toml"
        config.write_text("[mcp_servers.mcp-hub\n", encoding="utf-8")
        item = next(item for item in migrate.migrate(self.profile) if item.item == "client:Codex:config")
        self.assertEqual(item.status, MANUAL)

    def test_a_file_with_both_names_is_manual_and_not_edited(self) -> None:
        cursor = self.home / ".cursor" / "mcp.json"
        cursor.write_text(json.dumps({"mcpServers": {"mcp-hub": {}, "batonworks": {}}}), encoding="utf-8")
        before = cursor.read_text(encoding="utf-8")
        item = next(item for item in migrate.migrate(self.profile) if item.item == "client:Cursor:config")
        self.assertEqual(item.status, MANUAL)
        self.assertEqual(cursor.read_text(encoding="utf-8"), before)

    def test_data_folders_are_copied_checked_and_renamed_never_deleted(self) -> None:
        migrate.migrate(self.profile)
        local, roaming = self.profile.local_appdata, self.profile.appdata
        self.assertEqual(self.read_json(local / "batonworks" / "connection.json")["token"], SECRET)
        self.assertTrue((local / "mcp-hub.migrated" / "connection.json").is_file())
        self.assertFalse((local / "mcp-hub").exists())
        self.assertTrue((roaming / "batonworks-status" / "logs" / "app.log").is_file())
        self.assertTrue((roaming / "mcp-hub-status.migrated" / "logs" / "app.log").is_file())
        self.assertTrue((local / "mcp-hub-status.migrated" / "update.json").is_file())

    def test_a_file_already_in_the_new_folder_is_kept(self) -> None:
        new = self.profile.local_appdata / "batonworks"
        new.mkdir()
        (new / "connection.json").write_text('{"fresh": true}', encoding="utf-8")
        migrate.migrate(self.profile)
        self.assertEqual(self.read_json(new / "connection.json"), {"fresh": True})

    def test_a_copy_that_fails_its_check_leaves_the_old_folder_in_place(self) -> None:
        def truncated(source: Path, target: Path) -> None:
            Path(target).write_bytes(b"")

        with patch.object(migrate.shutil, "copy2", truncated):
            items = migrate.migrate(self.profile)
        item = next(item for item in items if item.item == "data-folder:local/batonworks")
        self.assertEqual(item.status, MANUAL)
        self.assertTrue((self.profile.local_appdata / "mcp-hub" / "connection.json").is_file())
        self.assertFalse((self.profile.local_appdata / "mcp-hub.migrated").exists())

    def test_an_old_folder_that_comes_back_never_overwrites_an_earlier_migrated_one(self) -> None:
        migrate.migrate(self.profile)
        (self.profile.local_appdata / "mcp-hub").mkdir()
        (self.profile.local_appdata / "mcp-hub" / "late.json").write_text("{}", encoding="utf-8")
        migrate.migrate(self.profile)
        self.assertTrue((self.profile.local_appdata / "mcp-hub.migrated" / "connection.json").is_file())
        self.assertTrue((self.profile.local_appdata / "mcp-hub.migrated.1" / "late.json").is_file())

    def test_rules_are_replaced_up_to_the_next_heading_only(self) -> None:
        migrate.migrate(self.profile)
        rules = (self.profile.repo_root / "docs" / "client-rules.md").read_text(encoding="utf-8").strip()
        agents = (self.home / ".codex" / "AGENTS.md").read_text(encoding="utf-8")
        self.assertTrue(agents.startswith("# My rules\n\nBe brief.\n\n# batonworks\n\n# Rules for agents using batonworks"))
        self.assertIn(rules, agents)
        self.assertTrue(agents.endswith("# Other section\n\nKeep this.\n"))
        self.assertNotIn("Old copy of the rules", agents)
        copilot = (self.home / ".copilot" / "copilot-instructions.md").read_text(encoding="utf-8")
        self.assertTrue(copilot.startswith("Be kind.\n\n# Rules for agents using batonworks"))
        self.assertNotIn("# batonworks\n", copilot.split("\n\n", 1)[0])  # no heading was there, none is added

    def test_the_import_line_follows_the_new_folder(self) -> None:
        migrate.migrate(self.profile)
        text = (self.home / ".claude" / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertEqual(text, f"Global notes\n@{NEW_ROOT}/docs/client-rules.md\nMore notes\n")

    def test_skills_commands_and_rule_files_come_from_the_new_templates(self) -> None:
        migrate.migrate(self.profile)
        templates = self.profile.repo_root / "docs" / "clients" / "templates"
        skill = (templates / "batonworks" / "SKILL.md").read_text(encoding="utf-8")
        for folder in (self.home / ".claude" / "skills", self.home / ".agents" / "skills", self.home / ".gemini" / "config" / "skills"):
            self.assertEqual((folder / "batonworks" / "SKILL.md").read_text(encoding="utf-8"), skill)
            self.assertFalse((folder / "mcp-hub" / "SKILL.md").exists())  # it would load as a second skill
            self.assertEqual((folder / "mcp-hub" / "SKILL.md.mcp-hub.bak").read_text(encoding="utf-8"), "old skill\n")
        commands = self.home / ".gemini" / "commands"
        self.assertEqual((commands / "batonworks.toml").read_text(encoding="utf-8"), (templates / "batonworks.toml").read_text(encoding="utf-8"))
        self.assertTrue((commands / "mcp-hub.toml.mcp-hub.bak").is_file())
        rule = (self.home / ".gemini" / "config" / "rules" / "batonworks.md").read_text(encoding="utf-8")
        self.assertTrue(rule.startswith("---\ntrigger: always_on\n---\n"))
        self.assertIn("# Rules for agents using batonworks", rule)
        self.assertTrue((self.home / ".gemini" / "config" / "rules" / "mcp-hub.md.mcp-hub.bak").is_file())

    def test_an_existing_backup_is_never_overwritten(self) -> None:
        backup = self.home / ".cursor" / "mcp.json.mcp-hub.bak"
        backup.write_text("first backup", encoding="utf-8")
        migrate.migrate(self.profile)
        self.assertEqual(backup.read_text(encoding="utf-8"), "first backup")

    def test_a_profile_with_nothing_old_has_nothing_to_move(self) -> None:
        empty = migrate.Profile(self.root / "nobody", None, None, self.profile.repo_root)
        self.assertEqual(migrate.migrate(empty), [])

    def test_no_report_line_holds_a_value_a_token_or_a_full_path(self) -> None:
        first = migrate.migrate(self.profile)
        (self.home / ".cursor" / "mcp.json").write_text("{ not json", encoding="utf-8")
        for item in first + migrate.migrate(self.profile):
            for banned in (SECRET, str(self.root), self.root.name, OLD_ROOT, NEW_ROOT, "127.0.0.1"):
                self.assertNotIn(banned, item.line())

    def test_main_prints_the_table_and_the_counts(self) -> None:
        out = io.StringIO()
        with patch.object(migrate.Profile, "current", return_value=self.profile), contextlib.redirect_stdout(out):
            self.assertEqual(migrate.main([str(self.profile.repo_root)]), 0)
        lines = out.getvalue().splitlines()
        self.assertEqual(lines[0], "Move from mcp-hub: 19 items")
        self.assertEqual(lines[-1], "migration: changed=19 already-done=0 manual=0")
        self.assertTrue(any(line.startswith("  changed       client:Claude Code:config") for line in lines))


if __name__ == "__main__":
    unittest.main()
