"""Agent accounts: finding profiles, reading and writing the VS Code setting and the user environment, switching."""
from __future__ import annotations

import codecs
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from batonworks.desktop import accounts, win32
from tests.helpers.desktop import FakeRegistry

CLAUDE = accounts.CLAUDE
KEY = CLAUDE.vscode_key


def make_profile(home: Path, folder: str, marker: str = ".credentials.json") -> Path:
    path = home / folder
    path.mkdir()
    (path / marker).write_text("{}", encoding="utf-8")
    return path


class AccountsTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.settings = self.root / "settings.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()


class DiscoverTest(AccountsTestCase):
    def test_profile_names_come_from_the_folder_suffix(self) -> None:
        self.assertEqual(accounts.profile_name(CLAUDE, ".claude"), "default")
        self.assertEqual(accounts.profile_name(CLAUDE, ".claude-acc2"), "acc2")
        self.assertEqual(accounts.profile_name(CLAUDE, ".claude_work"), "work")
        self.assertEqual(accounts.profile_name(CLAUDE, ".claude.home"), "home")
        for other in (".claudex", ".claude-", "claude", ".codex"):
            self.assertIsNone(accounts.profile_name(CLAUDE, other), other)

    def test_only_folders_with_the_sign_in_file_are_profiles(self) -> None:
        make_profile(self.home, ".claude-zeta")
        make_profile(self.home, ".claude")
        make_profile(self.home, ".claude-Acc2")
        (self.home / ".claude-empty").mkdir()
        (self.home / ".claude-file.json").write_text("{}", encoding="utf-8")
        (self.home / ".claude.json").write_text("{}", encoding="utf-8")
        found = accounts.discover(CLAUDE, self.home)
        self.assertEqual([profile.name for profile in found], ["default", "Acc2", "zeta"])
        self.assertEqual(found[0].path, self.home / ".claude")

    def test_a_missing_home_has_no_profiles(self) -> None:
        self.assertEqual(accounts.discover(CLAUDE, self.root / "absent"), ())

    def test_a_path_value_names_its_profile(self) -> None:
        profiles = (accounts.Profile("default", self.home / ".claude"), accounts.Profile("acc2", self.home / ".claude-acc2"))
        self.assertEqual(accounts.name_for(profiles, None), "default")
        self.assertEqual(accounts.name_for(profiles, ""), "default")
        self.assertEqual(accounts.name_for(profiles, str(self.home / ".claude-acc2") + "/"), "acc2")
        self.assertEqual(accounts.name_for(profiles, str(self.root / "elsewhere")), "other")


class ScanTest(unittest.TestCase):
    def test_comments_and_escapes_are_read(self) -> None:
        text = '// head\n{ /* a } */ "a\\"b": "x//y", "n": [1, true,], }'
        self.assertEqual(accounts.parse_settings(text), {'a"b': "x//y", "n": [1, True]})

    def test_broken_text_is_refused(self) -> None:
        for text in ('{"a": "open', '{"a": 1 /* open', '{"a": 1', "[1, 2]", '{"a" 1}', "{/}", '{"a": 1 2}'):
            with self.assertRaises(ValueError, msg=text):
                accounts.parse_settings(text)

    def test_empty_text_is_an_empty_object(self) -> None:
        self.assertEqual(accounts.parse_settings("  // nothing\n"), {})


class VscodeTest(AccountsTestCase):
    def write(self, text: str) -> None:
        self.settings.write_bytes(text.encode("utf-8"))

    def switch_to(self, folder: str) -> str:
        accounts.write_vscode(CLAUDE, self.settings, self.home / folder)
        return self.settings.read_bytes().decode("utf-8-sig")

    def test_only_the_value_changes(self) -> None:
        old = str(self.home / ".claude")
        before = ('{\n    // keep me\n    "editor.fontSize": 14,\n    "' + KEY + '": [\n'
                  '        { "name": "OTHER", "value": "1" },\n'
                  '        { "name": "CLAUDE_CONFIG_DIR",  \n        "value": ' + json.dumps(old) + ' }\n    ],\n}\n')
        self.write(before)
        after = self.switch_to(".claude-acc2")
        self.assertEqual(after, before.replace(json.dumps(old), json.dumps(str(self.home / ".claude-acc2"))))
        self.assertEqual(accounts.read_vscode(CLAUDE, self.settings), str(self.home / ".claude-acc2"))
        backup = self.settings.with_name("settings.json" + accounts.BACKUP_SUFFIX)
        self.assertEqual(backup.read_text(encoding="utf-8"), before)

    def test_a_missing_entry_is_added_to_the_list(self) -> None:
        for before in ('{"' + KEY + '": [{"name": "OTHER", "value": "1"}]}',
                       '{"' + KEY + '": [{"name": "OTHER", "value": "1"},]}',
                       '{"' + KEY + '": []}'):
            self.write(before)
            self.switch_to(".claude-acc2")
            entries = accounts.parse_settings(self.settings.read_text(encoding="utf-8"))[KEY]
            self.assertEqual(entries[-1], {"name": "CLAUDE_CONFIG_DIR", "value": str(self.home / ".claude-acc2")})
            self.assertEqual(len(entries), 2 if "OTHER" in before else 1)

    def test_a_missing_setting_is_added_on_a_line_of_its_own(self) -> None:
        for before in ('{\n  "a": 1\n}\n', '{\n\t"a": 1,\n}', "{}"):
            self.write(before)
            after = self.switch_to(".claude")
            self.assertIn('\n    "' + KEY, after)
            settings = accounts.parse_settings(after)
            self.assertEqual(settings[KEY], [{"name": "CLAUDE_CONFIG_DIR", "value": str(self.home / ".claude")}])
            self.assertEqual(settings.get("a"), None if before == "{}" else 1)

    def test_a_missing_or_empty_file_is_created(self) -> None:
        self.assertIsNone(accounts.read_vscode(CLAUDE, self.settings))
        self.switch_to(".claude")
        self.assertEqual(accounts.read_vscode(CLAUDE, self.settings), str(self.home / ".claude"))
        self.assertFalse(self.settings.with_name("settings.json" + accounts.BACKUP_SUFFIX).exists())
        self.write("\n")
        self.switch_to(".claude-acc2")
        self.assertEqual(accounts.read_vscode(CLAUDE, self.settings), str(self.home / ".claude-acc2"))

    def test_a_byte_order_mark_is_kept(self) -> None:
        self.settings.write_bytes(codecs.BOM_UTF8 + b'{"a": 1}')
        accounts.write_vscode(CLAUDE, self.settings, self.home / ".claude")
        self.assertTrue(self.settings.read_bytes().startswith(codecs.BOM_UTF8))

    def test_an_unexpected_shape_is_refused_and_the_file_kept(self) -> None:
        for before in ('{"' + KEY + '": {"CLAUDE_CONFIG_DIR": "x"}}',
                       '{"' + KEY + '": ["CLAUDE_CONFIG_DIR"]}',
                       '{"' + KEY + '": [{"name": "CLAUDE_CONFIG_DIR"}]}',
                       '{"' + KEY + '": [{"name": "CLAUDE_CONFIG_DIR", "value": 3}]}',
                       '{"' + KEY + '": [{"name": ["x"], "value": "y"}]}',
                       '{"a": 1', "[]"):
            self.write(before)
            with self.assertRaises(ValueError, msg=before):
                accounts.write_vscode(CLAUDE, self.settings, self.home / ".claude")
            self.assertEqual(self.settings.read_text(encoding="utf-8"), before)

    def test_reading_ignores_other_entries(self) -> None:
        self.write('{"' + KEY + '": [{"name": "OTHER", "value": "1"}, "odd"]}')
        self.assertIsNone(accounts.read_vscode(CLAUDE, self.settings))
        self.write('{"' + KEY + '": "odd"}')
        with self.assertRaises(ValueError):
            accounts.read_vscode(CLAUDE, self.settings)

    def test_the_settings_path_is_the_vscode_user_file(self) -> None:
        path = accounts.vscode_settings_path({"APPDATA": str(self.root)})
        self.assertEqual(path, self.root / "Code" / "User" / "settings.json")


class TerminalTest(unittest.TestCase):
    def test_set_read_and_remove_the_user_variable(self) -> None:
        registry, broadcast = FakeRegistry(), MagicMock(return_value=True)
        self.assertIsNone(accounts.read_terminal(CLAUDE, registry))
        accounts.write_terminal(CLAUDE, "folder", registry, broadcast)
        self.assertEqual(registry.values, {"CLAUDE_CONFIG_DIR": "folder"})
        self.assertEqual(accounts.read_terminal(CLAUDE, registry), "folder")
        accounts.write_terminal(CLAUDE, None, registry, broadcast)
        accounts.write_terminal(CLAUDE, None, registry, broadcast)  # already absent: no error
        self.assertEqual(registry.values, {})
        self.assertEqual(broadcast.call_count, 3)

    def test_the_change_is_broadcast_to_running_programs(self) -> None:
        user32 = MagicMock()
        user32.SendMessageTimeoutW.return_value = 1
        self.assertTrue(win32.broadcast_environment_change(user32))
        args = user32.SendMessageTimeoutW.call_args.args
        self.assertEqual(args[:4], (win32.HWND_BROADCAST, win32.WM_SETTINGCHANGE, 0, "Environment"))
        user32.SendMessageTimeoutW.return_value = 0
        self.assertFalse(win32.broadcast_environment_change(user32))


class StoreTest(AccountsTestCase):
    def setUp(self) -> None:
        super().setUp()
        make_profile(self.home, ".claude")
        make_profile(self.home, ".claude-acc2")
        self.registry, self.broadcast = FakeRegistry(), MagicMock(return_value=True)
        self.store = accounts.AccountStore(home=self.home, settings_path=self.settings, registry=self.registry,
                                           broadcast=self.broadcast)

    def test_states_name_the_profile_of_each_target(self) -> None:
        (state,) = self.store.read_states()
        self.assertEqual([profile.name for profile in state.profiles], ["default", "acc2"])
        self.assertEqual((state.vscode, state.terminal, state.vscode_error), ("default", "default", False))
        self.registry.values["CLAUDE_CONFIG_DIR"] = str(self.root / "gone")
        self.assertEqual(self.store.read_states()[0].terminal, "other")

    def test_switch_writes_both_targets(self) -> None:
        result = self.store.switch("claude", "acc2", frozenset(accounts.TARGETS))
        self.assertEqual(result.failed, ())
        self.assertEqual((result.states[0].vscode, result.states[0].terminal), ("acc2", "acc2"))
        self.assertEqual(self.registry.values["CLAUDE_CONFIG_DIR"], str(self.home / ".claude-acc2"))
        result = self.store.switch("claude", "default", frozenset(accounts.TARGETS))
        self.assertEqual(self.registry.values, {})  # default: the variable is removed
        self.assertEqual(result.states[0].vscode, "default")
        self.assertEqual(accounts.read_vscode(CLAUDE, self.settings), str(self.home / ".claude"))

    def test_switch_writes_only_the_chosen_targets(self) -> None:
        self.store.switch("claude", "acc2", frozenset({"terminal"}))
        self.assertFalse(self.settings.exists())
        self.assertIn("CLAUDE_CONFIG_DIR", self.registry.values)

    def test_a_failing_target_does_not_stop_the_other(self) -> None:
        self.settings.write_text('{"' + KEY + '": "odd"}', encoding="utf-8")
        result = self.store.switch("claude", "acc2", frozenset(accounts.TARGETS))
        self.assertEqual(result.failed, ("vscode",))
        self.assertTrue(result.states[0].vscode_error)
        self.assertEqual(result.states[0].terminal, "acc2")

    def test_unknown_agents_and_profiles_are_refused(self) -> None:
        with self.assertRaises(ValueError):
            self.store.switch("claude", "nobody", frozenset(accounts.TARGETS))
        with self.assertRaises(ValueError):
            self.store.switch("nobody", "acc2", frozenset(accounts.TARGETS))

    def test_without_a_registry_the_terminal_target_is_unavailable(self) -> None:
        store = accounts.AccountStore(home=self.home, settings_path=self.settings, registry=False)
        (state,) = store.read_states()
        self.assertIsNone(state.terminal)
        self.assertEqual(store.switch("claude", "acc2", frozenset(accounts.TARGETS)).failed, ("terminal",))

    def test_agents_without_profiles_are_left_out(self) -> None:
        empty = self.root / "empty"
        empty.mkdir()
        self.assertEqual(accounts.AccountStore(home=empty, settings_path=self.settings, registry=self.registry).read_states(), ())


class CodexTest(AccountsTestCase):
    def setUp(self) -> None:
        super().setUp()
        make_profile(self.home, ".codex", marker="auth.json")
        make_profile(self.home, ".codex-work", marker="auth.json")
        make_profile(self.home, ".claude")
        (self.home / ".codex-global-state.json").write_text("{}", encoding="utf-8")
        self.registry = FakeRegistry()
        self.store = accounts.AccountStore(home=self.home, settings_path=self.settings, registry=self.registry,
                                           broadcast=MagicMock(return_value=True))

    def test_codex_profiles_are_found_by_their_sign_in_file(self) -> None:
        self.assertIn(accounts.CODEX, accounts.AGENTS)
        claude, codex = self.store.read_states()
        self.assertEqual((claude.agent, codex.agent), (accounts.CLAUDE, accounts.CODEX))
        self.assertEqual([profile.name for profile in codex.profiles], ["default", "work"])
        self.assertEqual((codex.vscode, codex.vscode_error, codex.terminal), (None, False, "default"))

    def test_a_codex_switch_writes_only_the_terminal_target(self) -> None:
        result = self.store.switch("codex", "work", frozenset(accounts.TARGETS))
        self.assertEqual(result.failed, ())
        self.assertFalse(self.settings.exists())  # the Codex extension has no environment setting
        self.assertEqual(self.registry.values, {"CODEX_HOME": str(self.home / ".codex-work")})
        self.assertEqual(result.states[1].terminal, "work")
        self.assertFalse(accounts.supports(accounts.CODEX, "vscode"))
