"""Desktop window tests: pages, breakpoints, full screen, and the remembered place (desktop/shell.py)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from batonworks.desktop import i18n, prefs, theme
from batonworks.desktop.status import ChildRow, HubSnapshot
from tests.helpers.window import QT_MISSING, QApplication, QTest, Qt, WindowFakeStore, app, qt_app, running

if QT_MISSING is None:
    from PySide6.QtCore import QPoint, QPointF, QRect
    from PySide6.QtGui import QWheelEvent

    from batonworks.desktop import shell

SCREEN = (0, 0, 1920, 1032)


def setUpModule() -> None:
    qt_app()


@unittest.skipIf(QT_MISSING, QT_MISSING or "")
class FitRectTest(unittest.TestCase):
    def fit(self, saved, *screens) -> tuple:
        return shell.fit_rect(QRect(*saved) if saved else None, [QRect(*screen) for screen in screens or (SCREEN,)]).getRect()

    def test_a_first_start_is_centered_and_never_larger_than_the_screen(self) -> None:
        x, y, width, height = self.fit(None)
        self.assertEqual((width, height), theme.FIRST_SIZE)
        self.assertAlmostEqual(x + width / 2, 960, delta=1)
        self.assertGreaterEqual(y, theme.TITLE_BAR_HEIGHT)
        self.assertEqual(self.fit(None, (0, 0, 800, 600)), (0, 32, 800, 568))

    def test_a_place_that_fits_is_kept_on_its_own_screen(self) -> None:
        self.assertEqual(self.fit((100, 90, 700, 500)), (100, 90, 700, 500))
        self.assertEqual(self.fit((-1500, 90, 700, 500), SCREEN, (-1920, 0, 1920, 1080)), (-1500, 90, 700, 500))

    def test_a_place_over_the_edge_moves_in_and_one_on_a_lost_screen_is_centered_with_the_first_size(self) -> None:
        self.assertEqual(self.fit((1800, 1000, 700, 500)), (1220, 532, 700, 500))
        self.assertEqual(self.fit((100, 0, 9000, 9000)), (0, 32, 1920, 1000))
        self.assertEqual(self.fit((100, 90, 10, 10))[2:], theme.MINIMUM_SIZE)
        self.assertEqual(self.fit((5000, 90, 700, 500)), self.fit(None))


@unittest.skipIf(QT_MISSING, QT_MISSING or "")
class ShellTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.prefs_path = Path(self.tmp.name) / "desktop.json"
        self.store = WindowFakeStore()
        self.window = app.StatusWindow(
            i18n.Translator("en"), fetch=lambda: HubSnapshot(hub="stopped"), launch=lambda _arguments: None,
            style=lambda *_a, **_k: False, prefs_path=self.prefs_path, hub_store=self.store,
            read_autostart=lambda: {"hub": True, "app": True}, write_autostart=lambda _t, _e: {"hub": True, "app": True},
            run_worker=lambda job: job(), stream=lambda _put, _stop: None, processing_stream=lambda _put, _stop: None,
        )
        self.window.apply(running(ChildRow("mcp-jira-sync", "connected", "ok")))
        self.window.process_results()

    def tearDown(self) -> None:
        self.window.close()
        self.window.deleteLater()
        self.tmp.cleanup()

    def show(self, width: int = 1040, height: int = 680) -> None:
        self.window.resize(width, height)
        self.window.show()
        QApplication.processEvents()

    def visible_pages(self) -> list[str]:
        parts = {"overview": self.window.children_list.itemAt(0).widget(), "accounts": self.window.accounts_page,
                 "chat": self.window.chat_page, "settings": self.window.settings, "updates": self.window.update_card}
        return [name for name, widget in parts.items() if widget.isVisible()]

    def test_one_page_shows_at_every_size_also_after_new_data(self) -> None:
        for width in (400, 800, 1040):
            self.show(width)
            for page, parts in (("settings", ["settings"]), ("accounts", ["accounts"]), ("chat", ["chat"]), ("overview", ["overview", "updates"])):
                with self.subTest(width=width, page=page):
                    self.window.nav.pages[page].click()
                    self.window.apply(running(ChildRow(f"mcp-{page}-{width}", "connected", "ok")))
                    self.window.process_results()
                    QApplication.processEvents()  # Qt shows new rows from its event loop
                    self.assertEqual(self.visible_pages(), parts)
                    checked = [name for name in shell.PAGES if self.window.nav.pages[name].isChecked()]
                    self.assertEqual(checked, [page])
                    self.assertEqual([name for name in shell.PAGES if self.window.page_buttons[name].isChecked()], [page])

    def test_the_layout_changes_only_at_the_breakpoints(self) -> None:
        self.show(theme.WIDE_WIDTH - 1)
        self.assertEqual(self.window._arranged, (False, 1))
        self.assertTrue(self.window.settings_button.isVisible())
        self.assertFalse(self.window.nav.isVisible())
        self.assertEqual(self.window.stack.width(), theme.WIDE_WIDTH - 1 - 2 * theme.SPACE_S)
        self.show(theme.WIDE_WIDTH)
        self.assertEqual((self.window._arranged, self.window.hub_card.width()), ((True, 1), theme.RAIL_WIDTH))
        self.assertFalse(self.window.settings_button.isVisible())
        overview = self.window.pages["overview"]
        with patch.object(overview, "set_columns", wraps=overview.set_columns) as move:
            self.show(theme.TWO_COLUMN_WIDTH - 1)
            move.assert_not_called()
            self.show(theme.TWO_COLUMN_WIDTH)
            move.assert_called_once_with(2)
        clients, children = self.window.clients_count.parentWidget(), self.window.children_count.parentWidget()
        self.assertGreater(clients.x(), children.x())
        self.assertAlmostEqual(clients.width(), children.width(), delta=1)
        self.show(400)
        self.assertEqual((clients.x(), clients.width()), (children.x(), children.width()))
        self.assertGreater(clients.y(), children.y())

    def test_settings_is_a_form_of_limited_width(self) -> None:
        self.window.show_page("settings")
        self.show(1600)
        self.assertEqual((self.window.settings.x(), self.window.settings.width()), (0, theme.FORM_WIDTH))

    def test_shortcuts_open_pages_and_full_screen(self) -> None:
        self.show()
        self.window.activateWindow()
        for key, page in ((Qt.Key.Key_4, "settings"), (Qt.Key.Key_3, "accounts"), (Qt.Key.Key_2, "chat"), (Qt.Key.Key_1, "overview")):
            QTest.keyClick(self.window, key, Qt.KeyboardModifier.ControlModifier)
            self.assertEqual(self.window.page, page)
        QTest.keyClick(self.window, Qt.Key.Key_F11)
        self.assertTrue(self.window.isFullScreen())
        self.assertEqual(self.window.nav.full_screen_button.text(), "Exit full screen")
        QTest.keyClick(self.window, Qt.Key.Key_Escape)
        self.assertFalse(self.window.isFullScreen())
        self.assertEqual(self.window.nav.full_screen_button.text(), "Full screen")
        QTest.keyClick(self.window, Qt.Key.Key_Escape)  # nothing to leave
        self.assertFalse(self.window.isFullScreen())

    def test_the_mini_bar_gives_back_the_size_the_maximized_state_and_the_page(self) -> None:
        self.show(700, 500)
        self.window.show_page("settings")
        for maximized in (False, True):
            with self.subTest(maximized=maximized):
                if maximized:
                    self.window.showMaximized()
                QApplication.processEvents()
                self.window.set_compact(True)
                QApplication.processEvents()
                self.assertLess(self.window.height(), 100)
                self.window.toggle_full_screen()
                self.assertFalse(self.window.isFullScreen())
                reads = self.store.reads
                self.window.apply(running())
                self.assertEqual(self.store.reads, reads)  # a hidden Settings page reads nothing
                self.window.set_compact(False)
                QApplication.processEvents()
                self.assertEqual((self.window.isMaximized(), self.window.page), (maximized, "settings"))
                self.assertTrue(self.window.settings.isVisible())
        self.window.showNormal()
        QApplication.processEvents()
        self.assertEqual((self.window.width(), self.window.height()), (700, 500))
        self.window.resize(900, 600)  # the bar's fixed size is gone
        self.assertEqual((self.window.width(), self.window.height()), (900, 600))

    def test_the_place_is_saved_and_restored_but_full_screen_is_not(self) -> None:
        self.window.restore_place({"window_rect": [60, 70, 700, 500], "maximized": True}, [QRect(*SCREEN)])
        self.window.show()
        QApplication.processEvents()
        self.assertTrue(self.window.isMaximized())
        self.window.toggle_full_screen()
        self.window.flush_prefs()
        saved = prefs.load_prefs(self.prefs_path)
        self.assertEqual((saved["window_rect"], saved["maximized"]), ([60, 70, 700, 500], True))
        self.window.set_compact(True)
        self.assertEqual((self.window.x(), self.window.y()), (60, 70))  # a bar never placed starts at the normal window
        self.window.flush_prefs()
        saved = prefs.load_prefs(self.prefs_path)
        self.assertEqual((saved["window_rect"], saved["maximized"]), ([60, 70, 700, 500], True))
        self.window.set_compact(False)
        self.window.restore_place({})  # the real screens, and nothing saved
        self.assertGreaterEqual(self.window.width(), theme.MINIMUM_SIZE[0])

    def test_bad_places_are_dropped(self) -> None:
        for value in ([1, 2, 3], [1, 2, 0, 5], [1, 2, 3.5, 4], "wide"):
            with self.subTest(value=value):
                self.assertEqual(prefs.valid_prefs({"window_rect": value, "maximized": 1}), {})

    def test_a_theme_switch_moves_the_slider_handles_and_reports_no_choice(self) -> None:
        self.window.show_page("settings")
        self.show()
        slider = self.window.appearance_page.opacity
        before = slider.handle.x()
        self.window.set_theme("dark")
        self.assertGreater(slider.handle.x(), before)
        self.assertIsNone(self.window.appearance.card_opacity)

    def test_the_wheel_over_a_slider_scrolls_the_page_instead(self) -> None:
        slider = self.window.appearance_page.opacity
        before = slider.value()
        event = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(), QPoint(0, -120), Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        slider.wheelEvent(event)
        self.assertEqual((slider.value(), event.isAccepted()), (before, False))


if __name__ == "__main__":
    unittest.main()
