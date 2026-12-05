"""The move from the old name (mcp-hub) to batonworks on a fake profile (spec 011 T034, contracts/migration.md)."""
from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from batonworks.ops import migrate
from batonworks.ops.migrate import CHANGED, DONE, MANUAL
from tests.helpers.profile import OLD_CHILD_CONFIG, OLD_ROOT, SECRET, build_old_profile, snapshot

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

    def child_config(self, name: str = "mcp-jira-sync", root: Path | None = None) -> Path:
        return (root or self.profile.repo_root) / "config" / "private" / "mcps" / f"{name}.json"

    def test_first_run_changes_every_item_and_backs_up_each_edited_file(self) -> None:
        items = migrate.migrate(self.profile)
        self.assertEqual(statuses(items), {CHANGED})
        self.assertEqual(len(items), 20)
        for backup in (".claude.json", ".claude/settings.json", ".claude/CLAUDE.md", ".codex/config.toml",
                       ".codex/AGENTS.md", ".cursor/mcp.json", ".copilot/copilot-instructions.md", ".gemini/settings.json",
                       ".gemini/config/mcp_config.json", ".gemini/antigravity/mcp_config.json"):
            self.assertTrue((self.home / (backup + ".mcp-hub.bak")).is_file(), backup)

    def test_second_run_reports_everything_already_done_and_changes_nothing(self) -> None:
        first = migrate.migrate(self.profile)
        after_first = snapshot(self.root)
        second = migrate.migrate(self.profile)
        self.assertEqual(statuses(second), {DONE})
        self.assertEqual([item.item for item in second], [item.item for item in first])
        self.assertEqual(snapshot(self.root), after_first)  # every name, size and content hash, the backups included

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

    def test_a_rerun_after_a_copy_that_stopped_halfway_copies_the_file_again(self) -> None:
        old, new = self.profile.local_appdata / "mcp-hub", self.profile.local_appdata / "batonworks"

        def interrupted(source: Path, target: Path) -> None:
            Path(target).write_bytes(Path(source).read_bytes()[:5])
            raise OSError("the copy stopped")

        with patch.object(migrate.shutil, "copy2", interrupted):
            first = migrate.move_data_folder("data", old, new)
        self.assertEqual(first.status, MANUAL)
        self.assertFalse((new / "connection.json").exists())  # the half copy never has the real name
        self.assertTrue((new / "connection.json.part").is_file())
        self.assertTrue((old / "connection.json").is_file())

        second = migrate.move_data_folder("data", old, new)
        self.assertEqual(second.status, CHANGED)
        self.assertEqual(self.read_json(new / "connection.json")["token"], SECRET)
        self.assertEqual(list(new.rglob("*.part")), [])  # the leftover was replaced, not kept
        self.assertTrue((self.profile.local_appdata / "mcp-hub.migrated" / "connection.json").is_file())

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

    def test_a_skill_folder_that_cannot_be_written_is_manual_and_the_old_skill_stays(self) -> None:
        (self.home / ".claude" / "skills" / "batonworks").write_text("a file where the folder belongs", encoding="utf-8")
        items = migrate.migrate(self.profile)
        item = next(item for item in items if item.item == "client:Claude Code:skill")
        self.assertEqual(item.status, MANUAL)
        self.assertIn("docs/connecting-a-client.md", item.detail)
        self.assertEqual((self.home / ".claude" / "skills" / "mcp-hub" / "SKILL.md").read_text(encoding="utf-8"), "old skill\n")
        self.assertFalse((self.home / ".claude" / "skills" / "mcp-hub" / "SKILL.md.mcp-hub.bak").exists())
        self.assertEqual(statuses([other for other in items if other is not item]), {CHANGED})  # the run went on

    def test_a_missing_template_is_manual_for_each_file_it_feeds_and_nothing_is_retired(self) -> None:
        shutil.rmtree(self.profile.repo_root / "docs" / "clients" / "templates")
        items = migrate.migrate(self.profile)
        manual = [item for item in items if item.status == MANUAL]
        self.assertEqual(sorted(item.item for item in manual), [
            "client:Agent skills:skill", "client:Antigravity:skill", "client:Claude Code:skill", "client:Gemini CLI:command"])
        for folder in (self.home / ".claude" / "skills", self.home / ".agents" / "skills", self.home / ".gemini" / "config" / "skills"):
            self.assertEqual((folder / "mcp-hub" / "SKILL.md").read_text(encoding="utf-8"), "old skill\n")
        self.assertTrue((self.home / ".gemini" / "commands" / "mcp-hub.toml").is_file())
        self.assertFalse((self.home / ".gemini" / "commands" / "batonworks.toml").exists())
        for item in manual:
            for banned in (str(self.root), self.root.name, "templates"):
                self.assertNotIn(banned, item.line())

    def test_client_files_with_old_paths_wait_until_the_repository_folder_is_renamed(self) -> None:
        waiting = (".claude.json", ".cursor/mcp.json", ".codex/config.toml", ".claude/CLAUDE.md", ".gemini/settings.json",
                   ".gemini/config/mcp_config.json", ".gemini/antigravity/mcp_config.json")
        before = {name: (self.home / name).read_bytes() for name in waiting}
        vscode = self.profile.appdata / "Code" / "User" / "mcp.json"
        before_vscode = vscode.read_bytes()
        before_child = self.child_config().read_bytes()
        profile = dataclasses.replace(self.profile, repo_root=self.profile.repo_root.rename(self.root / "mcp-hub"))

        first = migrate.migrate(profile)
        held = [item for item in first if item.status == MANUAL]
        self.assertEqual(len(held), 9)
        for item in held:
            self.assertIn("rename the repository folder to batonworks first, then run Setup again", item.detail)
        self.assertEqual(statuses([item for item in first if item.status != MANUAL]), {CHANGED})  # what needs no path moves on
        for name in waiting:
            self.assertEqual((self.home / name).read_bytes(), before[name], name)
            self.assertFalse((self.home / (name + ".mcp-hub.bak")).exists(), name)
        self.assertEqual(vscode.read_bytes(), before_vscode)
        self.assertEqual(self.child_config(root=profile.repo_root).read_bytes(), before_child)
        self.assertFalse(self.child_config(root=profile.repo_root).with_suffix(".json.mcp-hub.bak").exists())

        renamed = dataclasses.replace(profile, repo_root=profile.repo_root.rename(self.root / "batonworks"))
        second = migrate.migrate(renamed)
        self.assertEqual(sorted(item.item for item in second if item.status == CHANGED), sorted(item.item for item in held))
        self.assertEqual(statuses([item for item in second if item.status != CHANGED]), {DONE})
        self.assertIn("batonworks", self.read_json(self.home / ".claude.json")["mcpServers"])
        self.assertEqual(statuses(migrate.migrate(renamed)), {DONE})
        self.assertEqual(self.read_json(self.child_config(root=renamed.repo_root))["command"], "../batonworks/.venv/Scripts/python.exe")

    def test_a_child_config_path_through_the_old_folder_is_renamed_and_the_account_values_stay(self) -> None:
        path = self.child_config()
        original = path.read_bytes()
        item = next(item for item in migrate.migrate(self.profile) if item.item == "child-config:mcp-jira-sync")
        self.assertEqual(item.status, CHANGED)
        data = self.read_json(path)
        self.assertEqual(data["command"], "../batonworks/.venv/Scripts/python.exe")
        self.assertEqual(data["args"], ["server.py", "--hub", "../batonworks/config"])
        self.assertEqual(data["cwd"], "../mcp-jira-sync")  # a path that never went through the old folder name
        self.assertEqual(data["env"], {"CENTRAL_CONFIG_PATH": r"..\batonworks", "HUB_FILE": r"work\batonworks\config\hub.json"})
        self.assertEqual(data["jira"], OLD_CHILD_CONFIG["jira"])  # the token and a URL with the same word are not paths
        self.assertTrue(path.read_text(encoding="utf-8").startswith('{\n  "transport": "stdio",'))  # indent and key order kept
        self.assertEqual(path.with_name(path.name + ".mcp-hub.bak").read_bytes(), original)

    def test_a_child_config_that_needs_nothing_has_no_item_and_no_backup(self) -> None:
        items = migrate.migrate(self.profile)
        self.assertNotIn("child-config:mcp-server-logs", [item.item for item in items])
        self.assertEqual(list(self.child_config().parent.glob("mcp-server-logs.json.*")), [])

    def test_a_corrupt_child_config_is_manual_with_the_exact_change_and_left_alone(self) -> None:
        path = self.child_config()
        path.write_text("{ not json", encoding="utf-8")
        item = next(item for item in migrate.migrate(self.profile) if item.item == "child-config:mcp-jira-sync")
        self.assertEqual(item.status, MANUAL)
        self.assertIn("replace /mcp-hub/ with /batonworks/ in its command, cwd, args and env paths", item.detail)
        self.assertEqual(path.read_text(encoding="utf-8"), "{ not json")
        self.assertFalse(path.with_name(path.name + ".mcp-hub.bak").exists())

    def test_a_child_path_that_ends_with_the_old_folder_name_is_held_and_then_renamed(self) -> None:
        self.child_config("mcp-server-logs").write_text(json.dumps({"command": "node", "cwd": "../mcp-hub"}), encoding="utf-8")
        profile = dataclasses.replace(self.profile, repo_root=self.profile.repo_root.rename(self.root / "mcp-hub"))
        path = self.child_config("mcp-server-logs", profile.repo_root)
        before = path.read_bytes()
        held = next(item for item in migrate.migrate(profile) if item.item == "child-config:mcp-server-logs")
        self.assertEqual(held.status, MANUAL)
        self.assertEqual(path.read_bytes(), before)
        renamed = dataclasses.replace(profile, repo_root=profile.repo_root.rename(self.root / "batonworks"))
        after = next(item for item in migrate.migrate(renamed) if item.item == "child-config:mcp-server-logs")
        self.assertEqual(after.status, CHANGED)
        self.assertEqual(self.read_json(self.child_config("mcp-server-logs", renamed.repo_root))["cwd"], "../batonworks")

    def test_the_old_word_in_an_account_value_is_not_a_path_and_holds_nothing(self) -> None:
        account = {"command": "node", "jira": {"base_url": "https://example.com/mcp-hub/"}}
        self.child_config("mcp-server-logs").write_text(json.dumps(account), encoding="utf-8")
        profile = dataclasses.replace(self.profile, repo_root=self.profile.repo_root.rename(self.root / "mcp-hub"))
        items = migrate.migrate(profile)
        self.assertNotIn("child-config:mcp-server-logs", [item.item for item in items])
        self.assertEqual(self.read_json(self.child_config("mcp-server-logs", profile.repo_root)), account)

    def test_a_moved_file_is_done_and_not_held_when_the_folder_has_another_name(self) -> None:
        migrate.migrate(self.profile)
        elsewhere = dataclasses.replace(self.profile, repo_root=self.profile.repo_root.rename(self.root / "my-copy"))
        self.assertEqual(statuses(migrate.migrate(elsewhere)), {DONE})

    def test_an_existing_backup_is_never_overwritten(self) -> None:
        backup = self.home / ".cursor" / "mcp.json.mcp-hub.bak"
        backup.write_text("first backup", encoding="utf-8")
        migrate.migrate(self.profile)
        self.assertEqual(backup.read_text(encoding="utf-8"), "first backup")

    def test_a_profile_with_nothing_old_has_nothing_to_move(self) -> None:
        empty = migrate.Profile(self.root / "nobody", None, None, self.root / "empty-repo")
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
        self.assertEqual(lines[0], "Move from mcp-hub: 20 items")
        self.assertEqual(lines[-1], "migration: changed=20 already-done=0 manual=0")
        self.assertTrue(any(line.startswith("  changed       client:Claude Code:config") for line in lines))


if __name__ == "__main__":
    unittest.main()
