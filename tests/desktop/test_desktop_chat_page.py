"""Desktop window tests: the Chat page, a question from Enter to the saved answer, approvals, and the system-wide key."""
from __future__ import annotations

import ctypes
import tempfile
import unittest
from ctypes import wintypes
from http.client import HTTPException
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from batonworks.desktop import i18n, prefs
from batonworks.desktop.chat_agents import CLAUDE, CODEX, ChatAgent, Limit, Model
from batonworks.desktop.chat_runner import Event, Usage
from batonworks.desktop.chat_store import ChatStore, Conversation, Message
from batonworks.desktop.hub_api import HubClient, WriteRequest
from tests.helpers.window import QT_MISSING, HubSnapshot, QApplication, QTest, Qt, WindowFakeStore, app, qt_app, running

if QT_MISSING is None:
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QColor, QTextCharFormat

    from batonworks.desktop import chat_composer, chat_controller, chat_page, chat_view, hotkey, theme
    from batonworks.desktop.chat_transcript import tools_line

AGENTS = (ChatAgent(CLAUDE, "Claude Code", Path("claude.exe")), ChatAgent(CLAUDE, "Claude Code", Path("claude.exe"), "acc2"),
          ChatAgent(CODEX, "Codex", Path("codex.exe")))
MODELS = {CLAUDE: (Model("sonnet", "Sonnet", ("low", "high")), Model("haiku", "Haiku", ("low",))), CODEX: (Model("luna", "Luna"),)}
WRITE = WriteRequest("w1", "jira__sync_ticket", "mcp-jira-sync", {"issue_key": "ABC-1", "env": "dev"})
ANSWER = (Event("session", "s1"), Event("tool", "sql__describe_table (dev)"), Event("text", "**14** columns"),
          Event("usage", Usage(1200, 30)), Event("limits", (Limit(300, 0.5),)))


def setUpModule() -> None:
    qt_app()


class FakeProcess:
    def __init__(self) -> None:
        self.stopped = self.timed_out = False

    def stop(self) -> None:
        self.stopped = True


class FakeChat:
    """ChatService stand-in: `events` is what the agent says to every question."""

    process = FakeProcess

    def __init__(self, folder: Path) -> None:
        self.store = ChatStore(folder, protect=bytes, unprotect=bytes)
        self.events, self.code, self.turns = ANSWER, 0, []
        self.error: Exception | None = None

    def agents(self):
        return AGENTS

    def models(self, agent):
        if self.error is not None:
            raise self.error
        return MODELS[agent.id]

    def limits(self, _agent, _title):
        return (Limit(43200, 0.25, 1_800_000_000),)

    def run(self, _process, agent, turn, put) -> int:
        self.turns.append((agent.key, turn))
        for event in self.events:
            put(event)
        return self.code


class ChatHub(WindowFakeStore):
    def __init__(self) -> None:
        super().__init__()
        self.modes, self.pending, self.decided = [], (), []

    def start_chat_turn(self, mode: str, new_question: bool) -> None:
        if self.fail:
            raise OSError("old Hub")
        self.modes.append((mode, new_question))

    def read_chat_approvals(self):
        return self.pending

    def decide_chat_write(self, request_id: str, approve: bool) -> None:
        if self.fail:
            raise OSError("expired")
        self.decided.append((request_id, approve))
        self.pending = tuple(item for item in self.pending if item.id != request_id)


@unittest.skipIf(QT_MISSING, QT_MISSING or "")
class ChatPageTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.chat, self.hub, self.jobs = FakeChat(self.folder / "chats"), ChatHub(), None
        self.window = self.open_window()

    def open_window(self, **choice: str):
        window = app.StatusWindow(
            i18n.Translator("en"), fetch=lambda: HubSnapshot(hub="stopped"), launch=lambda _arguments: None,
            style=lambda *_a, **_k: False, prefs_path=self.folder / "desktop.json", hub_store=self.hub,
            read_autostart=dict, write_autostart=lambda _t, _e: {}, run_worker=self.work, stream=lambda _put, _stop: None,
            processing_stream=lambda _put, _stop: None, chat_service=self.chat, chat_choice=choice,
        )
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        window.apply(running())
        window.show_page("chat")
        window.process_results()
        return window

    def work(self, job) -> None:
        """Workers run at once, or are held in `jobs` while a test looks at the page in between."""
        job() if self.jobs is None else self.jobs.append(job)

    @property
    def page(self):
        return self.window.chat_page

    @property
    def box(self):
        return self.window.chat_page.composer

    def shown(self) -> str:
        return self.window.chat_page.transcript.toPlainText()

    def ask(self, text: str = "How many columns?") -> None:
        self.box.question.setPlainText(text)
        QTest.keyClick(self.box.question, Qt.Key.Key_Return)
        self.window.process_results()

    def test_the_first_agent_model_and_fastest_effort_are_chosen_and_a_saved_choice_wins(self) -> None:
        page, box = self.page, self.box
        self.assertEqual([page.agent_box.itemText(i) for i in range(3)], ["Claude Code · default", "Claude Code · acc2", "Codex"])
        self.assertEqual((box.model_box.currentText(), box.effort_box.currentText()), ("Sonnet", "low"))
        self.assertEqual((box.effort_box.toolTip(), box.effort_box.accessibleName()), ("Effort: low", "Effort: low"))
        box.effort_box.setCurrentIndex(1)
        page.agent_box.setCurrentIndex(2)
        self.window.process_results()
        self.assertEqual((box.model_box.currentText(), box.effort_box.isHidden()), ("Luna", True))
        self.assertIn("30d 25%", page.usage._full[0])
        box.mode_box.setCurrentIndex(1)
        self.window.flush_prefs()
        saved = prefs.load_prefs(self.folder / "desktop.json")["chat"]
        self.assertEqual(saved, {"agent": "codex:default", "model": "luna", "effort": "", "mode": "plan"})
        again = self.open_window(agent="claude:acc2", model="haiku", effort="low", mode="plan")
        self.assertEqual((again.chat_page.agent_box.currentIndex(), again.chat_page.composer.model_box.currentText()), (1, "Haiku"))
        self.assertEqual(again.chat_page.composer.mode_box.currentText(), "Confirm plans")

    def test_enter_asks_and_the_answer_shows_and_is_saved(self) -> None:
        self.ask()
        for part in ("How many columns?", "sql__describe_table (dev)", "14 columns", "1.2k in · 30 out", "Copy"):
            self.assertIn(part, self.shown())
        self.assertEqual(self.box.question.toPlainText(), "")
        self.assertIn("5h 50%", self.page.usage._full[0])
        self.assertEqual(self.hub.modes, [("auto", True)])
        self.ask("And in stg?")
        first, second = (turn for _key, turn in self.chat.turns)
        self.assertEqual((first.session_id, second.session_id, second.used), (None, "s1", Usage(1200, 30)))
        saved = self.chat.store.load_all()
        self.assertEqual([(len(item.messages), item.session_id, item.input_tokens) for item in saved], [(4, "s1", 2400)])

    def test_shift_enter_starts_a_line_and_nothing_is_sent_while_the_hub_is_stopped(self) -> None:
        self.box.question.setPlainText("a")
        QTest.keyClick(self.box.question, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
        self.assertIn("\n", self.box.question.toPlainText())
        self.window.apply(HubSnapshot(hub="stopped"))
        self.ask("kept")
        self.assertEqual((self.chat.turns, self.box.question.toPlainText()), ([], "kept"))
        self.assertFalse(self.box.send_button.isEnabled())
        self.assertEqual(self.page.notice.text(), "Start the Hub to ask a question.")

    def test_stop_ends_the_turn_and_keeps_what_was_said(self) -> None:
        self.jobs = []
        self.ask()
        self.assertFalse(self.box.stop_button.isHidden())
        self.assertFalse(self.page.new_button.isEnabled())
        self.ask("second")  # one at a time
        turn, = self.jobs
        self.jobs = None
        self.box.stop_button.click()
        turn()
        self.window.process_results()
        self.assertIn("Stopped.", self.shown())
        self.assertEqual(self.box.question.toPlainText(), "second")
        self.assertTrue(self.box.stop_button.isHidden())

    def test_closing_the_app_stops_the_agent_and_saves(self) -> None:
        self.jobs = []
        self.ask()
        process = self.window.chat_process
        self.window.close()
        self.assertTrue(process.stopped)
        self.assertEqual(self.chat.store.load_all()[0].messages[0].text, "How many columns?")

    def test_every_way_to_fail_says_why(self) -> None:
        self.chat.code, self.chat.events = 3, ()
        self.ask()
        self.assertIn("ended with code 3", self.shown())
        self.chat.events = (Event("error", "Not signed in"),)
        self.ask()
        self.assertIn("Not signed in", self.shown())
        with patch.object(self.chat, "run", side_effect=OSError("no program")):
            self.ask()
        self.assertEqual(self.page.notice.text(), "The agent's program could not start.")
        self.hub.fail = True
        self.ask()
        self.assertIn("Restart it", self.page.notice.text())
        self.assertEqual(len(self.chat.turns), 2)

    def test_an_agent_that_cannot_list_its_models_is_asked_again_on_the_next_visit(self) -> None:
        self.chat.error = OSError("offline")
        self.page.agent_box.setCurrentIndex(2)
        self.window.process_results()
        self.assertIn("did not list its models", self.page.notice.text())
        self.chat.error = None
        self.window.show_page("chat")
        self.window.process_results()
        self.assertTrue(self.page.view.ready)

    def test_an_approved_write_is_repeated_once_and_a_rejected_one_never(self) -> None:
        self.hub.pending = (WRITE,)
        self.ask("Sync ABC-1")
        self.assertFalse(self.page.approval.isHidden())
        self.assertIn('"issue_key": "ABC-1"', self.page.approval.arguments.toPlainText())
        self.page.approval.reject_button.click()
        self.window.process_results()
        self.assertEqual((self.hub.decided, len(self.chat.turns)), ([("w1", False)], 1))
        self.assertTrue(self.page.approval.isHidden())
        self.hub.pending = (WRITE, WriteRequest("w2", "logs__export", "mcp-server-logs", {}))
        self.ask("Sync it, and export")
        self.page.approval.approve_button.click()
        self.window.process_results()
        self.assertEqual(len(self.chat.turns), 2)  # another one still waits
        self.page.approval.reject_button.click()
        self.window.process_results()
        self.assertEqual([turn.prompt for _key, turn in self.chat.turns[2:]],
                         ["I approved: jira__sync_ticket. Repeat the same call now."])
        self.assertEqual(self.hub.modes[-1], ("auto", False))  # the message after an approval keeps it

    def test_long_arguments_scroll_and_leave_room_for_the_conversation(self) -> None:
        self.window.chat_approvals = (WriteRequest("w1", WRITE.tool, WRITE.server, {f"key{index}": index for index in range(40)}),)
        self.window.render()
        arguments = self.page.approval.arguments
        self.assertLess(arguments.maximumHeight(), (chat_page.ARGUMENT_LINES + 2) * arguments.fontMetrics().lineSpacing())

    def test_an_expired_request_is_said_and_a_left_chat_shows_no_request(self) -> None:
        self.hub.pending = (WRITE,)
        self.ask()
        self.hub.fail = True
        self.page.approval.approve_button.click()
        self.window.process_results()
        self.assertIn("may have expired", self.page.notice.text())
        self.assertEqual(len(self.chat.turns), 1)
        self.hub.fail = False
        self.ask()
        self.assertFalse(self.page.approval.isHidden())
        self.page.new_button.click()
        self.assertTrue(self.page.approval.isHidden())

    def test_answers_about_a_write_that_come_after_the_chat_was_left_change_nothing(self) -> None:
        self.hub.pending = (WRITE,)
        self.ask()
        self.page.approval.approve_button.click()
        self.window.new_chat()  # before the Hub's answer is read
        self.window.process_results()
        self.assertEqual(len(self.chat.turns), 1)
        self.assertIn("Summarize ticket ABC-123", self.shown())  # an empty chat offers examples
        self.window._chat_result("chat_approvals", ("another chat", (WRITE,)))
        self.assertTrue(self.page.approval.isHidden())

    def test_a_write_approved_before_another_one_expired_is_still_repeated(self) -> None:
        self.hub.pending = (WRITE, WriteRequest("w2", "logs__export", "mcp-server-logs", {}))
        self.ask()
        self.page.approval.approve_button.click()
        self.window.process_results()
        self.hub.fail = True
        self.page.approval.approve_button.click()
        self.hub.fail = False
        self.window.process_results()
        self.assertEqual(self.chat.turns[-1][1].prompt, "I approved: jira__sync_ticket. Repeat the same call now.")

    def test_a_broken_answer_of_the_hub_never_leaves_the_page_busy(self) -> None:
        for error in (HTTPException("cut off"), RuntimeError("unexpected")):
            with patch.object(self.hub, "start_chat_turn", side_effect=error):
                try:
                    self.ask()
                except RuntimeError:  # the worker's own thread ends with it
                    self.window.process_results()
            self.assertTrue(self.page.view.ready)

    def test_a_long_answer_is_drawn_once_for_all_pieces_read_together(self) -> None:
        self.chat.events = tuple(Event("text", f"{number} ") for number in range(50))
        with patch.object(self.page, "show_last", wraps=self.page.show_last) as draw:
            self.ask()
        self.assertLessEqual(draw.call_count, 2)
        self.assertIn("49", self.shown())

    def test_a_failure_of_another_agent_is_not_shown_here(self) -> None:
        self.window._chat_result("chat_failed", ("codex:default", "models"))
        self.assertTrue(self.page.notice.isHidden())

    def test_a_first_turn_stopped_before_an_answer_starts_over(self) -> None:
        self.chat.events = (Event("session", "s1"),)
        with patch.object(self.chat, "process", lambda: SimpleNamespace(stopped=True, timed_out=False)):
            self.ask()
        self.assertIsNone(self.window.chat.session_id)

    def test_history_opens_and_deletes_after_a_confirmation(self) -> None:
        self.ask("First question")
        self.page.new_button.click()
        self.assertNotIn("First question", self.shown())
        again = self.open_window()
        page = again.chat_page
        menu = page.history_menu()
        first, delete, clear = menu.actions()
        self.assertEqual((first.text(), delete.isEnabled(), clear.isEnabled()), ("First question", False, True))
        first.trigger()
        again.process_results()
        self.assertIn("14 columns", page.transcript.toPlainText())
        with patch.object(page, "confirm", return_value=False):
            page.history_menu().actions()[1].trigger()
        self.assertEqual(len(self.chat.store.load_all()), 1)
        with patch.object(page, "confirm", return_value=True):
            page.history_menu().actions()[1].trigger()
        self.assertEqual(self.chat.store.load_all(), [])
        self.assertNotIn("14 columns", page.transcript.toPlainText())

    def test_a_chat_of_a_missing_agent_can_be_read_but_not_continued(self) -> None:
        self.window.open_conversation(Conversation("antigravity:default", "x", messages=[Message("user", "old")]))
        self.window.process_results()
        self.assertIn("no longer on this PC", self.page.notice.text())
        self.assertFalse(self.page.view.ready)

    def test_an_answer_loads_nothing_and_its_html_stays_text(self) -> None:
        picture = self.folder / "a.png"
        self.page.grab().save(str(picture))
        self.page.show_messages([Message("agent", f"<b>x</b> ![a]({picture.as_posix()}) ![b][r]\n\n[r]: {picture.as_uri()}")])
        self.assertNotIn("font-weight:700", self.page.transcript.toHtml())
        self.assertNotIn("<img", self.page.transcript.toHtml())
        self.assertFalse(self.page.transcript.openLinks())

    def test_the_links_of_an_answer_only_say_where_they_lead(self) -> None:
        self.page.show_messages([Message("agent", "[one](https://example.com/x) [two](example:1)")])
        html = self.page.transcript.toHtml()
        self.assertNotIn('href="http', html)
        self.assertNotIn('href="example', html)
        self.assertIn('title="https://example.com/x"', html)

    def test_an_answer_keeps_its_format_from_the_first_block_on(self) -> None:
        for markdown, sign in (("- one\n- two", "<ul"), ("```sql\nSELECT 1\n```", "Consolas"), ("## Title", "<h2")):
            with self.subTest(markdown=markdown):
                self.page.show_messages([Message("user", "q"), Message("agent", markdown)])
                self.assertIn(sign, self.page.transcript.toHtml())
                self.assertNotIn("x", self.shown())  # the placeholder is gone
                self.assertEqual(self.page.transcript.document().blockCount(), 1 + len([1 for line in markdown.split("\n") if "```" not in line]))

    def test_only_the_composer_looks_like_an_input(self) -> None:
        self.window.show()
        self.page.show_messages([Message("user", "q"), Message("agent", "```\n" + "a long line of code " * 20 + "\n```")])
        QApplication.processEvents()
        view = self.page.transcript
        plain = view.grab().toImage()
        view.setFocus(Qt.FocusReason.MouseFocusReason)
        self.assertEqual(view.grab().toImage(), plain)  # a click draws no frame and no focus line
        self.box.question.setFocus()
        view.setFocus(Qt.FocusReason.TabFocusReason)
        self.assertNotEqual(view.grab().toImage(), plain)
        self.assertEqual(view.horizontalScrollBar().maximum(), 0)  # code wraps
        colors = {plain.pixelColor(plain.width() // 2, y).name() for y in range(plain.height())}
        for token in ("line", "surface"):  # the panels of the question and of the code
            self.assertIn(QColor(theme.LIGHT[token]).name(), colors)

    def test_the_composer_grows_with_the_question_and_sends_only_one(self) -> None:
        self.window.show()
        box, heights = self.box.question, []
        for lines in (0, 1, 3, chat_composer.INPUT_LINES, 30):
            box.setPlainText("\n".join("x" * lines))
            QApplication.processEvents()
            heights.append(box.height())
            self.assertEqual(self.box.send_button.isEnabled(), lines > 0)
            self.assertEqual(box.verticalScrollBar().maximum() > 0, lines > chat_composer.INPUT_LINES)
        self.assertEqual((heights[0], heights[3]), (heights[1], heights[4]))
        self.assertLess(heights[1], heights[2])
        high = QTextCharFormat()  # as a sign that another font draws: its line is higher than the box's own font says
        high.setFontPointSize(30)
        box.clear()
        box.textCursor().insertText("x", high)
        QApplication.processEvents()
        self.assertEqual(box.verticalScrollBar().maximum(), 0)

    def test_an_example_is_written_in_the_box_and_not_sent(self) -> None:
        self.page.transcript.anchorClicked.emit(QUrl("example:0"))
        self.assertEqual((self.box.question.toPlainText(), self.chat.turns), ("How many columns does the Orders table have in dev?", []))

    def test_copy_takes_the_markdown_of_its_own_answer(self) -> None:
        self.ask("one")
        self.chat.events = (Event("text", "other"), Event("usage", Usage(1, 1)))
        self.ask("two")
        self.page.transcript.anchorClicked.emit(QUrl("copy:1"))
        self.assertEqual(QApplication.clipboard().text(), "**14** columns")

    def test_another_agent_in_a_started_chat_starts_a_new_chat(self) -> None:
        self.ask("First question")
        self.box.effort_box.setCurrentIndex(1)
        self.page.agent_box.setCurrentIndex(1)
        self.window.process_results()
        self.assertNotIn("First question", self.shown())
        self.assertEqual(self.box.effort_box.currentText(), "high")  # what the new agent has too is kept
        self.ask("Second question")
        key, turn = self.chat.turns[-1]
        self.assertEqual((key, turn.session_id, len(self.chat.store.load_all())), ("claude:acc2", None, 2))

    def activate(self) -> None:
        self.window.show()
        self.window.activateWindow()
        self.assertTrue(QTest.qWaitForWindowActive(self.window))

    def test_tab_goes_through_the_page_from_top_to_bottom(self) -> None:
        self.activate()
        self.box.question.setPlainText("a long question\n" * 2 * chat_composer.INPUT_LINES)
        order = [self.page.agent_box, self.page.new_button, self.page.history_button, self.page.transcript, self.box.question,
                 self.box.model_box, self.box.effort_box, self.box.mode_box, self.box.send_button]
        self.page.show_messages([Message("agent", "[a link](https://example.com)\n\n" * 100)])
        order[0].setFocus()
        for here, following in zip(order, order[1:], strict=False):
            QTest.keyClick(here, Qt.Key.Key_Tab)
            self.assertIs(QApplication.focusWidget(), following)

    def test_ctrl_n_starts_a_new_chat(self) -> None:
        self.ask("First question")
        self.activate()
        QTest.keyClick(self.box.question, Qt.Key.Key_N, Qt.KeyboardModifier.ControlModifier)
        self.assertNotIn("First question", self.shown())

    def test_the_side_rail_opens_a_recent_chat_but_not_while_the_agent_works(self) -> None:
        self.window.resize(1040, 680)
        self.window.show()
        self.ask("First question")
        self.page.new_button.click()
        self.ask("Second question")
        chats = self.window.nav.chats
        self.assertEqual([chats.rows.item(row).text() for row in range(chats.rows.count())], ["Second question", "First question"])
        QTest.mouseClick(chats.rows.viewport(), Qt.MouseButton.LeftButton, pos=chats.rows.visualItemRect(chats.rows.item(1)).center())
        self.assertIn("First question", self.shown())
        self.assertEqual((chats.rows.currentRow(), chats.isVisible()), (1, True))
        self.window.chat_approvals = (WRITE,)
        chats.rows.itemActivated.emit(chats.rows.item(1))  # the chat that is open: its write still waits
        self.window.render()
        self.assertTrue(self.page.approval.isVisible())
        self.jobs = []
        self.ask("Third question")
        self.assertFalse(chats.rows.isEnabled())
        for size, room in (((640, 420), False), ((1040, 680), True)):
            self.window.resize(*size)
            QApplication.processEvents()
            self.assertEqual(chats.isVisible(), room, size)
        self.window.set_compact(True)
        self.window.render()
        self.window.set_compact(False)
        QApplication.processEvents()
        self.assertTrue(chats.isVisible())
        self.window.show_page("overview")
        self.assertFalse(chats.isVisible())

    def test_a_narrow_page_hides_what_only_says_that_all_is_well(self) -> None:
        self.window.resize(400, 493)
        self.window.show()
        frame = (self.window.action_card, self.window.mode_label)

        def shown() -> list[bool]:
            QApplication.processEvents()
            return [part.isVisible() for part in frame]

        self.assertEqual(shown(), [False, False])
        self.assertGreater(self.page.transcript.height(), 2 * 100)
        self.window.message_key = "desktop.error.controlUnavailable"
        self.window.render()
        self.assertEqual(shown(), [True, True])
        self.window.message_key = None
        self.window.show_page("overview")
        self.assertEqual(shown(), [True, True])
        self.window.show_page("chat")
        self.assertEqual(shown(), [False, False])
        self.window.apply(HubSnapshot(hub="stopped"))
        self.assertEqual(shown(), [True, False])
        self.assertTrue(self.window.start_button.isVisible())
        self.window.apply(running())
        self.window.resize(1040, 680)
        self.assertEqual(shown(), [True, True])

    def test_the_view_follows_the_answer_until_the_user_scrolls_up(self) -> None:
        self.window.show()
        view, long = self.page.transcript, "\n\n".join(f"line {i}" for i in range(200))
        self.page.show_messages([Message("agent", long)])
        self.assertEqual(view.verticalScrollBar().value(), view.verticalScrollBar().maximum())
        view.verticalScrollBar().setValue(40)
        self.page.show_last(Message("agent", long + "\n\nmore"))
        self.assertEqual(view.verticalScrollBar().value(), 40)

    def test_the_key_opens_the_page_from_the_mini_bar(self) -> None:
        self.window.show_page("overview")
        self.window.set_compact(True)
        with patch.object(hotkey.win32, "register_chat_hotkey", return_value=True):
            key = hotkey.Hotkey(self.window.open_chat)
        message = wintypes.MSG(message=hotkey.win32.WM_HOTKEY, wParam=hotkey.win32.CHAT_HOTKEY_ID)
        self.assertEqual(key.nativeEventFilter(b"", ctypes.addressof(message)), (True, 0))
        self.assertEqual((self.window.compact, self.window.page), (False, "chat"))
        self.assertEqual(key.nativeEventFilter(b"", ctypes.addressof(wintypes.MSG())), (False, 0))
        self.window.show_chat_hotkey(False)
        self.assertIn("Another program uses Ctrl+Alt+B", self.page.notice.text())


@unittest.skipIf(QT_MISSING, QT_MISSING or "")
class ChatPartsTest(unittest.TestCase):
    def test_every_tool_is_named_once(self) -> None:
        self.assertEqual(tools_line(["hub__plan", "sql__a (dev)", "sql__a (dev)"]), "↳ hub__plan · sql__a (dev) ×2")

    def test_limits_show_only_what_the_agent_reports(self) -> None:
        t = i18n.Translator("en")
        self.assertEqual(chat_view.limits_text(None, t)[0], "Limits: not reported")
        shown, tooltip = chat_view.limits_text((Limit(300, 0.32, 1_800_000_000), Limit(None, 1.0)), t)
        self.assertEqual(shown, "Limits: 5h 32% · 100%")
        self.assertIn("5h resets", tooltip)

    def test_the_key_is_asked_for_without_a_window(self) -> None:
        calls = []
        user32 = SimpleNamespace(RegisterHotKey=lambda *args: calls.append(args) or 0)
        self.assertFalse(hotkey.win32.register_chat_hotkey(user32))
        self.assertEqual(calls, [(None, 1, 0x4003, ord("B"))])

    def test_the_service_starts_nothing_before_the_hub_recorded_its_folder(self) -> None:
        with tempfile.TemporaryDirectory() as folder, patch.object(chat_controller, "hub_root", return_value=None):
            service = chat_controller.ChatService(Path(folder))
            with self.assertRaises(OSError):
                service.run(None, AGENTS[0], None, None)

    def test_the_hub_client_uses_the_chat_routes(self) -> None:
        client, calls = HubClient(), []
        answers = [{}, {"approvals": [{"id": "w1", "tool": WRITE.tool, "server": WRITE.server, "arguments": WRITE.arguments}]}, {}]
        with patch.object(client, "_call", side_effect=lambda *args: calls.append(args) or answers[len(calls) - 1]):
            client.start_chat_turn("plan", True)
            self.assertEqual(client.read_chat_approvals(), (WRITE,))
            client.decide_chat_write("w/1", True)
        self.assertEqual(calls, [("/dashboard/api/chat/mode", {"mode": "plan", "new_question": True}), ("/dashboard/api/chat/approvals",),
                                 ("/dashboard/api/chat/approvals/w%2F1", {"action": "approve"})])
