"""Desktop window tests: the Accounts tab, its wiring in the status window, and the mini bar account button."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from batonworks.desktop import accounts, accounts_controller, i18n, prefs
from tests.helpers.window import WindowFakeStore, HubSnapshot, QT_MISSING, app, mini, qt_app

PROFILES = (accounts.Profile("default", Path("h") / ".claude"), accounts.Profile("acc2", Path("h") / ".claude-acc2"))


def state(vscode: str | None = "default", terminal: str | None = "default", **changes) -> accounts.AgentState:
    return accounts.AgentState(accounts.CLAUDE, changes.pop("profiles", PROFILES), vscode, terminal, **changes)


class FakeAccounts:
    """AccountStore stand-in: the states it returns, and the switches asked of it."""

    def __init__(self) -> None:
        self.states = (state(),)
        self.switches: list[tuple[str, str, frozenset[str]]] = []
        self.failed: tuple[str, ...] = ()
        self.error: Exception | None = None

    def read_states(self) -> tuple[accounts.AgentState, ...]:
        return self.states

    def switch(self, agent_id: str, name: str, targets) -> accounts.SwitchResult:
        if self.error is not None:
            raise self.error
        self.switches.append((agent_id, name, frozenset(targets)))
        self.states = (state(name, name),)
        return accounts.SwitchResult(agent_id, name, self.states, self.failed)


def setUpModule() -> None:
    qt_app()


class ActiveTextTest(unittest.TestCase):
    def test_the_caption_names_each_target_and_a_mismatch(self) -> None:
        from batonworks.desktop.accounts_page import active_profile, active_text
        t = i18n.Translator("en")
        self.assertEqual(active_text(state(), t), "VS Code: default · Terminal: default")
        self.assertEqual(active_text(state("acc2", "default"), t), "VS Code: acc2 · Terminal: default (different profiles)")
        self.assertEqual(active_text(state(None, None, vscode_error=True), t),
                         "VS Code: settings unreadable · Terminal: not available")
        self.assertEqual(active_text(state("other", "acc2"), t), "VS Code: another folder · Terminal: acc2 (different profiles)")
        self.assertEqual(active_profile(state("other", "acc2")), "acc2")
        self.assertIsNone(active_profile(state("other", None)))


class CodexTextTest(unittest.TestCase):
    def test_an_agent_without_a_vscode_target_shows_only_the_terminal(self) -> None:
        from batonworks.desktop.accounts_page import active_text
        codex = accounts.AgentState(accounts.CODEX, PROFILES, None, "acc2")
        self.assertEqual(active_text(codex, i18n.Translator("en")), "Terminal: acc2")


@unittest.skipIf(QT_MISSING, QT_MISSING or "")
class AccountsPageTest(unittest.TestCase):
    def setUp(self) -> None:
        from batonworks.desktop.accounts_page import AccountsPage
        self.switches, self.targets, self.refreshes = [], [], []
        self.page = AccountsPage(on_switch=lambda agent, name: self.switches.append((agent, name)),
                                 on_target=lambda target, on: self.targets.append((target, on)),
                                 on_refresh=lambda: self.refreshes.append(True))
        self.page.retranslate(i18n.Translator("en"))

    def tearDown(self) -> None:
        self.page.deleteLater()

    def test_profiles_show_with_the_active_one_selected(self) -> None:
        self.page.sync((state("acc2", "acc2"),), accounts.TARGETS, False, None)
        section = self.page.sections["claude"]
        self.assertEqual([section.profiles.itemText(i) for i in range(section.profiles.count())], ["default", "acc2"])
        self.assertEqual(section.profiles.currentText(), "acc2")
        self.assertEqual(section.title.text(), "Claude Code")
        self.assertTrue(section.switch_button.isEnabled())
        self.assertTrue(self.page.note.isHidden())
        self.assertEqual((self.switches, self.targets), ([], []))  # sync reports nothing back

    def test_controls_report_through_the_callbacks(self) -> None:
        self.page.sync((state(),), accounts.TARGETS, False, None)
        section = self.page.sections["claude"]
        section.profiles.setCurrentText("acc2")
        section.switch_button.click()
        self.page.target_switches["terminal"].setChecked(False)
        self.page.refresh_button.click()
        self.assertEqual(self.switches, [("claude", "acc2")])
        self.assertEqual(self.targets, [("terminal", False)])
        self.assertEqual(self.refreshes, [True])

    def test_notes_for_loading_empty_no_targets_busy_and_feedback(self) -> None:
        self.page.sync(None, accounts.TARGETS, False, None)
        self.assertEqual(self.page.note.text(), i18n.Translator("en")("desktop.settings.loading"))
        self.page.sync((), accounts.TARGETS, False, None)
        self.assertEqual(self.page.note.text(), "No signed-in agent profile found in your home folder.")
        self.assertEqual(self.page.sections, {})
        self.page.sync((state(),), (), False, None)
        self.assertIn("Turn on", self.page.note.text())
        self.assertFalse(self.page.sections["claude"].switch_button.isEnabled())
        self.page.sync((state(),), accounts.TARGETS, True, None)
        self.assertFalse(self.page.sections["claude"].switch_button.isEnabled())
        self.page.sync((state(),), accounts.TARGETS, False, ("error", "desktop.accounts.error.switch", ()))
        self.assertEqual((self.page.note.text(), self.page.note.property("role")), ("Could not switch the profile.", "error"))

    def test_the_language_is_applied_to_the_last_state(self) -> None:
        self.page.sync((state(),), accounts.TARGETS, False, None)
        vi = i18n.Translator("vi")
        self.page.retranslate(vi)
        self.assertEqual(self.page.sections["claude"].switch_button.text(), vi("desktop.accounts.switch"))
        self.assertEqual(self.page.target_labels["terminal"].text(), vi("desktop.accounts.target.terminal"))
        self.assertNotEqual(vi("desktop.accounts.switch"), i18n.Translator("en")("desktop.accounts.switch"))


@unittest.skipIf(QT_MISSING, QT_MISSING or "")
class AccountsWindowTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.prefs_path = Path(self.tmp.name) / "desktop.json"
        self.store = FakeAccounts()
        self.window = self.make_window(self.store)

    def make_window(self, store, targets=accounts.TARGETS):
        return app.StatusWindow(
            i18n.Translator("en"), fetch=lambda: HubSnapshot(hub="stopped"), launch=lambda _arguments: None,
            style=lambda *_a, **_k: False, prefs_path=self.prefs_path, hub_store=WindowFakeStore(),
            read_autostart=lambda: {"hub": True, "app": True}, write_autostart=lambda _t, _e: {"hub": True, "app": True},
            run_worker=lambda job: job(), stream=lambda _put, _stop: None, processing_stream=lambda _put, _stop: None,
            accounts_store=store, account_targets=targets,
        )

    def tearDown(self) -> None:
        self.window.close()
        self.window.deleteLater()
        self.tmp.cleanup()

    def test_the_button_opens_the_card_and_reads_the_profiles_without_the_hub(self) -> None:
        self.assertIsInstance(self.window, accounts_controller.AccountsMixin)
        self.assertTrue(self.window.accounts_card.isHidden())
        self.window.accounts_button.click()
        self.window.process_results()
        self.assertFalse(self.window.accounts_card.isHidden())
        self.assertTrue(self.window.accounts_button.isChecked())
        self.assertEqual(self.window.account_states, self.store.states)
        self.assertIn("claude", self.window.accounts_page.sections)
        self.assertEqual(self.window.accounts_button.toolTip(), "AI agent accounts")
        self.window.accounts_button.click()
        self.assertTrue(self.window.accounts_card.isHidden())

    def test_the_mini_bar_hides_the_card_and_the_full_window_brings_it_back(self) -> None:
        self.window.show()
        self.window.show_accounts(True)
        self.window.set_compact(True)
        self.assertTrue(self.window.accounts_card.isHidden())
        self.window.set_compact(False)
        self.assertFalse(self.window.accounts_card.isHidden())

    def test_a_switch_updates_the_states_and_says_what_to_do_next(self) -> None:
        self.window.load_accounts()
        self.window.process_results()
        self.window.switch_account("claude", "acc2")
        self.window.process_results()
        self.assertEqual(self.store.switches, [("claude", "acc2", frozenset(accounts.TARGETS))])
        self.assertFalse(self.window.account_busy)
        self.assertIn("Switched to acc2", self.window.accounts_page.note.text())
        self.assertEqual(self.window.mini.account_button.text(), "C: acc2")

    def test_a_failed_target_and_a_failed_switch_are_reported(self) -> None:
        self.store.failed = ("terminal",)
        self.window.switch_account("claude", "acc2")
        self.window.process_results()
        self.assertIn("except: New terminals", self.window.accounts_page.note.text())
        self.store.error = OSError("locked")
        self.window.switch_account("claude", "default")
        self.window.process_results()
        self.assertEqual(self.window.account_feedback[1], "desktop.accounts.error.switch")
        self.assertFalse(self.window.account_busy)

    def test_a_codex_switch_says_to_restart_vscode(self) -> None:
        self.store.switch = lambda agent_id, name, _targets: accounts.SwitchResult(agent_id, name, self.store.states, ())
        self.window.switch_account("codex", "work")
        self.window.process_results()
        self.assertIn("restart VS Code", self.window.accounts_page.note.text())

    def test_targets_are_remembered(self) -> None:
        self.window.set_account_target("vscode", False)
        self.window.set_account_target("vscode", False)  # no change
        self.window.flush_prefs()
        self.assertEqual(prefs.load_prefs(self.prefs_path)["account_targets"], ["terminal"])
        self.window.switch_account("claude", "acc2")
        self.assertEqual(self.store.switches[-1][2], frozenset({"terminal"}))

    def test_without_a_store_nothing_is_read_or_switched(self) -> None:
        window = self.make_window(None, targets=["vscode"])
        try:
            self.assertEqual(window.account_targets, frozenset({"vscode"}))
            window.load_accounts()
            window.switch_account("claude", "acc2")
            self.assertEqual(window.account_states, ())
            self.assertTrue(window.mini.account_button.isHidden())
        finally:
            window.close()
            window.deleteLater()

    def test_the_mini_bar_menu_switches_the_claude_profile(self) -> None:
        self.window.load_accounts()
        self.window.process_results()
        self.assertEqual(self.window.mini.account_button.toolTip(), "Claude Code account: default. Click to switch.")
        menu = self.window.mini.account_menu()
        actions = {action.text(): action for action in menu.actions()}
        self.assertTrue(actions["default"].isChecked())
        actions["default"].trigger()  # already in use: nothing happens
        actions["acc2"].trigger()
        self.window.process_results()
        self.assertEqual([switch[:2] for switch in self.store.switches], [("claude", "acc2")])


@unittest.skipIf(QT_MISSING, QT_MISSING or "")
class MiniBarAccountTest(unittest.TestCase):
    def test_the_button_hides_without_profiles(self) -> None:
        bar = mini.MiniBar(on_expand=lambda: None)
        try:
            bar.show_account("C: acc2", ("default", "acc2"), "acc2", "tip")
            self.assertFalse(bar.account_button.isHidden())
            bar.show_account(None, (), None, "")
            self.assertTrue(bar.account_button.isHidden())
            self.assertEqual(bar.account_menu().actions(), [])
        finally:
            bar.deleteLater()
