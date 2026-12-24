"""hub_settings: the child switches and the saved activity-UI mode the desktop app writes to hub.json."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from batonworks.core import config
from batonworks.hub import hub_settings
from batonworks.core.config import ServerSwitch
from batonworks.core.extensions import ACTIVITY_UI, saved_extensions


class HubSettingsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.parent = Path(self.tmp.name).resolve()
        self.root = self.parent / "batonworks"
        (self.root / "config" / "mcps").mkdir(parents=True)
        self.private = self.root / "config" / "private"
        (self.private / "mcps").mkdir(parents=True)
        source = config.HUB_ROOT / "config"
        shutil.copy2(source / "hub.example.json", self.root / "config" / "hub.example.json")
        for path in (source / "mcps").glob("mcp-*.example.json"):
            shutil.copy2(path, self.root / "config" / "mcps" / path.name)
        for name in ("mcp-server-logs", "mcp-jira-sync"):
            (self.parent / name).mkdir()
        self.hub_json = self.private / "hub.json"
        self.patches = [
            patch.object(config, "HUB_ROOT", self.root),
            patch.object(config, "PRIVATE_ROOT", self.private),
            patch.object(config, "_DEFAULT_CONFIG", self.hub_json),
            patch.dict(os.environ, {}, clear=False),
        ]
        for item in self.patches:
            item.start()
        os.environ.pop("BATONWORKS_CONFIG", None)

    def tearDown(self) -> None:
        for item in reversed(self.patches):
            item.stop()
        self.tmp.cleanup()

    def write_hub_json(self, value: dict) -> None:
        self.hub_json.write_text(json.dumps(value), encoding="utf-8")

    def test_without_a_private_config_detected_children_are_on_and_fast_mode_is_saved(self) -> None:
        settings = hub_settings.read_settings()
        self.assertEqual(settings.servers, (ServerSwitch("mcp-server-logs", True), ServerSwitch("mcp-jira-sync", True)))
        self.assertFalse(settings.activity_ui)
        self.assertTrue(settings.editable)

    def test_switching_a_child_keeps_every_other_key(self) -> None:
        self.write_hub_json({"version": 1, "servers": {"mcp-server-logs": {"enabled": True, "note": "kept"}},
                             "features": {"logs": {"enabled": True}}})
        hub_settings.set_server_enabled("mcp-server-logs", False)
        saved = json.loads(self.hub_json.read_text(encoding="utf-8"))
        self.assertEqual(saved["servers"]["mcp-server-logs"], {"enabled": False, "note": "kept"})
        self.assertEqual(saved["features"], {"logs": {"enabled": True}})
        self.assertIn(ServerSwitch("mcp-server-logs", False), hub_settings.read_settings().servers)
        self.assertNotIn("mcp-server-logs", config.load_config().servers)
        self.assertEqual(list(self.private.glob(".hub-*")), [])

    def test_an_access_switch_saves_only_what_was_clicked_and_loads_back(self) -> None:
        self.write_hub_json({"version": 1, "servers": {"mcp-server-logs": {"enabled": True, "note": "kept"}}, "features": {}})
        hub_settings.set_access("mcp-server-logs", "read", "prod", False)
        saved = hub_settings.set_access("mcp-server-logs", "sync", None, False)
        entry = json.loads(self.hub_json.read_text(encoding="utf-8"))["servers"]["mcp-server-logs"]
        self.assertEqual(entry, {"enabled": True, "note": "kept", "access": {"read": {"prod": False}, "sync": False}})
        self.assertEqual(config.load_config().servers["mcp-server-logs"].access, saved)

    def test_a_malformed_access_is_refused_and_left_as_it_is(self) -> None:
        self.write_hub_json({"version": 1, "servers": {"mcp-server-logs": {"access": {"read": "off"}}}, "features": {}})
        with self.assertRaisesRegex(config.ConfigError, "mcp-server-logs access.read"):
            hub_settings.set_access("mcp-server-logs", "read", "prod", True)
        self.assertIn('"off"', self.hub_json.read_text(encoding="utf-8"))

    def test_two_switches_clicked_at_once_are_both_saved(self) -> None:
        with ThreadPoolExecutor(6) as pool:
            for env in ("dev", "stg", "prod"):
                pool.submit(hub_settings.set_access, "mcp-server-logs", "read", env, False)
                pool.submit(hub_settings.set_access, "mcp-jira-sync", "read", env, False)
        servers = json.loads(self.hub_json.read_text(encoding="utf-8"))["servers"]
        off = {"access": {"read": {"dev": False, "stg": False, "prod": False}}}
        self.assertEqual(servers, {"mcp-server-logs": off, "mcp-jira-sync": off})

    def test_a_missing_config_is_created_with_only_the_change(self) -> None:
        hub_settings.set_server_enabled("mcp-jira-sync", False)
        self.assertEqual(json.loads(self.hub_json.read_text(encoding="utf-8")),
                         {"version": 1, "servers": {"mcp-jira-sync": {"enabled": False}}, "features": {}})

    def test_unknown_or_missing_children_are_refused(self) -> None:
        for server_id in ("mcp-read-source", "not-a-child"):
            with self.subTest(server_id=server_id), self.assertRaises(config.ConfigError):
                hub_settings.set_server_enabled(server_id, True)
        self.assertFalse(self.hub_json.exists())

    def test_opening_a_child_file_uses_the_shared_create_only_copy(self) -> None:
        with patch.object(hub_settings.private_templates, "copy_if_missing", return_value="created") as copy:
            target = hub_settings.prepare_child_config("mcp-jira-sync")
        self.assertEqual(copy.call_args.args[0].target, target)
        self.assertEqual(copy.call_args.args[0].template, self.root / "config" / "mcps" / "mcp-jira-sync.example.json")

    def test_private_files_are_created_from_their_templates_and_never_overwritten(self) -> None:
        for name in hub_settings.PRIVATE_FILES:
            (self.root / "config" / f"{name}.example.json").write_text(f'{{"template": "{name}"}}', encoding="utf-8")
            target = hub_settings.prepare_private_file(name)
            self.assertEqual(target, self.private / f"{name}.json")
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"template": name})
            target.write_text('{"kept": true}', encoding="utf-8")
            hub_settings.prepare_private_file(name)
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"kept": True})

    def test_other_private_files_and_missing_templates_are_refused(self) -> None:
        with self.assertRaises(KeyError):
            hub_settings.prepare_private_file("service")
        with self.assertRaisesRegex(config.ConfigError, "No template"):
            hub_settings.prepare_private_file("projects")
        self.assertFalse((self.private / "projects.json").exists())

    def test_tracking_is_saved_for_every_start_and_removed_when_off(self) -> None:
        self.write_hub_json({"version": 1, "servers": {}, "features": {}})
        hub_settings.set_extension(ACTIVITY_UI, True)
        self.assertTrue(hub_settings.read_settings().activity_ui)
        self.assertEqual(saved_extensions(self.hub_json), frozenset({ACTIVITY_UI}))
        config.load_config()  # the saved mode never breaks the config schema
        hub_settings.set_extension(ACTIVITY_UI, False)
        self.assertNotIn("extensions", json.loads(self.hub_json.read_text(encoding="utf-8")))

    def test_set_extension_manages_extensions_list_and_validates(self) -> None:
        self.write_hub_json({"version": 1, "servers": {}, "features": {}, "extensions": ["activity-ui"]})
        hub_settings.set_extension("bitnet", True)
        self.assertEqual(json.loads(self.hub_json.read_text(encoding="utf-8"))["extensions"], ["activity-ui", "bitnet"])
        settings = hub_settings.read_settings()
        self.assertTrue(settings.activity_ui)
        self.assertTrue(settings.bitnet)

        hub_settings.set_extension("activity-ui", False)
        self.assertEqual(json.loads(self.hub_json.read_text(encoding="utf-8"))["extensions"], ["bitnet"])
        hub_settings.set_extension("bitnet", False)
        self.assertNotIn("extensions", json.loads(self.hub_json.read_text(encoding="utf-8")))

        with self.assertRaises(config.ConfigError):
            hub_settings.set_extension("unknown-ext", True)

    def test_credentials_placeholder_is_reported_without_reading_out_values(self) -> None:
        child = {"transport": "stdio", "command": "node", "cwd": "../mcp-server-logs", "env": {"TOKEN": config.SECRET_PLACEHOLDER}}
        (self.private / "mcps" / "mcp-server-logs.json").write_text(json.dumps(child), encoding="utf-8")
        switches = {switch.server_id: switch for switch in hub_settings.read_settings().servers}
        self.assertEqual(switches["mcp-server-logs"].reason, "credentials required")
        self.assertIsNone(switches["mcp-jira-sync"].reason)
        (self.private / "mcps" / "mcp-server-logs.json").write_text("not json", encoding="utf-8")
        self.assertIsNone(hub_settings.read_settings().servers[0].reason)

    def test_an_explicit_config_is_read_only(self) -> None:
        custom = self.private / "custom.json"
        custom.write_text(json.dumps({"version": 1, "servers": {"mcp-server-logs": {"enabled": False}}, "features": {},
                                      "extensions": [ACTIVITY_UI]}), encoding="utf-8")
        with patch.dict(os.environ, {"BATONWORKS_CONFIG": str(custom)}):
            settings = hub_settings.read_settings()
            self.assertFalse(settings.editable)
            self.assertTrue(settings.activity_ui)
            self.assertEqual(settings.servers, (ServerSwitch("mcp-server-logs", False),))
            for change in (lambda: hub_settings.set_extension(ACTIVITY_UI, False),
                           lambda: hub_settings.set_server_enabled("mcp-server-logs", True),
                           lambda: hub_settings.set_access("mcp-server-logs", "read", None, True)):
                with self.assertRaises(config.ConfigError):
                    change()

    def test_unreadable_or_malformed_configs_are_refused(self) -> None:
        for content, error in (("not json", "Could not read"), ("[]", "must be an object")):
            self.hub_json.write_text(content, encoding="utf-8")
            with self.subTest(content=content), self.assertRaisesRegex(config.ConfigError, error):
                hub_settings.set_extension(ACTIVITY_UI, True)
        self.write_hub_json({"version": 1, "servers": {"mcp-server-logs": "on"}, "features": {}})
        with self.assertRaises(config.ConfigError):
            hub_settings.set_server_enabled("mcp-server-logs", False)

    def test_a_failed_write_leaves_the_old_file_and_no_temporary_file(self) -> None:
        self.write_hub_json({"version": 1, "servers": {}, "features": {}})
        with patch("batonworks.core.jsonio.os.replace", side_effect=OSError("locked")), self.assertRaises(OSError):
            hub_settings.set_extension(ACTIVITY_UI, True)
        self.assertNotIn("extensions", json.loads(self.hub_json.read_text(encoding="utf-8")))
        self.assertEqual(list(self.private.glob(".hub-*")), [])


if __name__ == "__main__":
    unittest.main()
