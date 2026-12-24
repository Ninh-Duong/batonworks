"""The access switches of a child on the MCPs page (spec 021, FR-008)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from batonworks.desktop import i18n
from batonworks.desktop.hub_api import AccessGroup
from batonworks.desktop.status import HubSnapshot
from tests.helpers.window import QT_MISSING, WindowFakeStore, app, qt_app, running

if not QT_MISSING:
    from batonworks.desktop import access_panel

LOGS = "mcp-server-logs"


@unittest.skipIf(QT_MISSING, QT_MISSING or "")
class AccessSwitchesTest(unittest.TestCase):
    def setUp(self) -> None:
        qt_app()
        self.store = WindowFakeStore()
        self.store.access = {LOGS: (
            AccessGroup("data", {"dev": True, "stg": True, "prod": False}), AccessGroup("sync", {"all": True}),
            AccessGroup("execute", None))}
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.window = app.StatusWindow(
            i18n.Translator("en"), fetch=lambda: HubSnapshot(hub="stopped"), launch=lambda _arguments: None,
            style=lambda *_a, **_k: False, prefs_path=Path(folder.name) / "desktop.json", hub_store=self.store,
            read_autostart=lambda: {}, write_autostart=lambda _target, _enabled: {}, run_worker=lambda job: job(),
            stream=lambda _put, _stop: None,
        )
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.close)
        self.window.apply(running())
        self.window.show_tab("mcps")
        self.window.process_results()
        self.opener, self.panel = self.window.mcps_page.panels[LOGS]

    def test_the_panel_opens_and_shows_what_the_hub_says(self) -> None:
        self.assertIsInstance(self.panel, access_panel.AccessPanel)
        self.assertTrue(self.panel.isHidden())
        self.opener.click()
        self.assertFalse(self.panel.isHidden())
        self.assertIn("Hide", self.opener.accessibleName())
        self.assertEqual({key: switch.isChecked() for key, switch in self.panel.switches.items()},
                         {("data", "dev"): True, ("data", "stg"): True, ("data", "prod"): False, ("sync", "all"): True})
        self.assertEqual([note.text() for note in self.panel.unsupported], ["Not supported"])
        self.assertEqual(self.panel.switches["data", "prod"].indicator.accessibleName(), f"{LOGS}: Read data PROD")

    def test_a_click_is_saved_and_needs_no_restart(self) -> None:
        before = self.panel.switches["data", "prod"]
        before.toggleChecked()
        self.window.process_results()
        self.assertTrue(self.store.access[LOGS][0].switches["prod"])
        self.assertIs(self.panel.switches["data", "prod"], before)  # changed in place, so the keyboard focus stays
        self.assertTrue(before.isChecked())
        self.assertFalse(self.window.restart_needed)

    def test_a_click_that_could_not_be_saved_goes_back_and_says_so(self) -> None:
        self.store.access_error = OSError("locked")
        self.panel.switches["data", "dev"].toggleChecked()
        self.window.process_results()
        self.assertTrue(self.panel.switches["data", "dev"].isChecked())
        self.assertIn("Hub settings", self.window.footer.text())

    def test_a_child_that_is_not_connected_says_how_to_see_its_switches_and_gets_them_when_it_connects(self) -> None:
        panel = self.window.mcps_page.panels["mcp-jira-sync"][1]
        self.assertEqual(panel.switches, {})
        self.assertIn("Turn this MCP on", panel.hint.text())
        self.store.access["mcp-jira-sync"] = (AccessGroup("read", {"all": True}),)
        self.window.apply(running())  # the next poll reads the settings again
        self.window.process_results()
        self.assertEqual(list(panel.switches), [("read", "all")])
        self.assertIsNone(panel.hint)

    def test_a_custom_config_is_read_only_and_the_language_follows(self) -> None:
        self.store.editable = False
        self.window.apply(running())
        self.window.process_results()
        self.assertFalse(any(switch.isEnabled() for switch in self.panel.switches.values()))
        self.window.set_language("vi")
        self.assertEqual(self.panel.captions["data"].text(), i18n.Translator("vi")("desktop.settings.access.data"))
        self.window.apply(HubSnapshot(hub="stopped"))
        self.assertEqual(self.window.mcps_page.panels, {})


if __name__ == "__main__":
    unittest.main()
