"""The Chat page: who answers, the conversation, a write that waits for the user, and the composer.

The page only shows a ChatView and reports choices through callbacks (chat_controller.py holds the state). It is laid out
like the chat of a code editor: one column, and one thing that looks like an input.
"""
from __future__ import annotations

import json
from collections.abc import Callable

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPlainTextEdit, QVBoxLayout, QWidget
from qfluentwidgets import Action, FluentIcon, MessageBox, RoundMenu, setFont

from . import theme
from .chat_composer import Composer, Picker
from .chat_runner import plain_word
from .chat_store import Message
from .chat_transcript import Transcript
from .chat_view import ChatActions, ChatView, limits_text, short_count
from .hub_api import WriteRequest
from .i18n import Translator
from .widgets import Card, ElidedLabel, Row, Spinner, button, icon_button, label, set_props

ARGUMENT_LINES = 5
HISTORY_ITEMS = 12  # the menu scrolls past this many


class ApprovalPanel(QFrame):
    """A write the agent wants to run: the tool, its child, every argument, and the user's two answers."""

    def __init__(self, decide: Callable[[WriteRequest, bool], None]) -> None:
        super().__init__()
        self.setObjectName("panel")
        self.request: WriteRequest | None = None
        column = QVBoxLayout(self)
        column.setContentsMargins(theme.SPACE_S, theme.SPACE_S, theme.SPACE_S, theme.SPACE_S)
        column.setSpacing(theme.SPACE_XS)
        self.title = Row()
        self.arguments = QPlainTextEdit()
        self.arguments.setObjectName("arguments")
        self.arguments.setReadOnly(True)
        self.arguments.setMinimumHeight(2 * self.arguments.fontMetrics().lineSpacing())  # a small window shows less of them at once
        row = QHBoxLayout()
        self.reject_button = button(lambda: decide(self.request, False))
        self.approve_button = button(lambda: decide(self.request, True), primary=True)
        row.addStretch(1)
        row.addWidget(self.reject_button)
        row.addWidget(self.approve_button)
        column.addWidget(self.title)
        column.addWidget(self.arguments)
        column.addLayout(row)

    def show_request(self, request: WriteRequest | None, enabled: bool, t: Translator) -> None:
        self.setVisible(request is not None)
        if request is None:
            return
        if request != self.request:  # another one: its arguments show from the first line
            self.arguments.setPlainText(json.dumps(request.arguments, indent=2, ensure_ascii=False))
            lines = min(self.arguments.blockCount(), ARGUMENT_LINES)
            self.arguments.setMaximumHeight(self.arguments.fontMetrics().lineSpacing() * lines + theme.SPACE_L)
        self.request = request
        env = request.arguments.get("env")
        self.title.show_state("wait", t("desktop.chat.approval.title", tool=request.tool),
                              " · ".join(part for part in (request.server, plain_word(str(env or ""))) if part))
        self.approve_button.setText(t("desktop.approvals.approve"))
        self.reject_button.setText(t("desktop.approvals.reject"))
        self.approve_button.setEnabled(enabled)
        self.reject_button.setEnabled(enabled)


class ChatPage(Card):
    def __init__(self, actions: ChatActions) -> None:
        super().__init__()
        self.setProperty("solid", True)  # text is read here, so nothing shines through, whatever the glass is
        self.actions = actions
        self.t: Translator | None = None
        self.view = ChatView()
        self.composer = Composer(actions)
        self.transcript = Transcript(self.composer.write)
        self.approval = ApprovalPanel(actions.decide)
        self.status = Row()
        self.spinner = Spinner(self.status.glyph)
        self.notice = label(role="error", wrap=True)
        self.usage = ElidedLabel()
        self._lay_out()
        QShortcut(QKeySequence("Ctrl+N"), self, actions.new, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.sync(self.view)

    def _lay_out(self) -> None:
        """One column, centered when the page is wider than a line should be. Its texts start at the same left edge."""
        row, column = QHBoxLayout(), QVBoxLayout()
        body = QWidget()
        body.setMaximumWidth(theme.READING_WIDTH)
        body.setLayout(column)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(theme.SPACE_S)
        row.addStretch(1)
        row.addWidget(body, 1000)
        row.addStretch(1)
        self.content.addLayout(row)
        column.addLayout(self._header())
        column.addWidget(self.transcript, 1)
        column.addLayout(self._inset(self.status))
        column.addWidget(self.approval)
        column.addLayout(self._inset(self.notice))
        column.addWidget(self.composer)
        column.addLayout(self._inset(self.usage))

    @staticmethod
    def _inset(widget: QWidget) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(theme.SPACE_S, 0, theme.SPACE_S, 0)
        row.addWidget(widget)
        return row

    def _header(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(theme.SPACE_XS)
        self.agent_box = Picker(lambda key: self.actions.choose(agent=key))
        setFont(self.agent_box, 14, self.agent_box.font().Weight.DemiBold)
        self.new_button = icon_button(FluentIcon.ADD, self.actions.new)
        self.history_button = icon_button(FluentIcon.HISTORY, self.open_history)
        row.addWidget(self.agent_box, 1)
        row.addStretch(0)
        row.addWidget(self.new_button)
        row.addWidget(self.history_button)
        return row

    # History

    def history_menu(self) -> RoundMenu:
        menu = RoundMenu(parent=self)
        conversations = self.actions.history()
        for item in conversations:
            menu.addAction(Action(item.title, menu, triggered=lambda _checked=False, chosen=item: self.actions.open(chosen)))
        if not conversations:
            menu.addAction(Action(self.t("desktop.chat.history.empty"), menu, enabled=False))
        menu.addSeparator()
        for icon, key, action, enabled in (
            (FluentIcon.DELETE, "desktop.chat.delete", self.actions.delete, self.view.begun),
            (FluentIcon.DELETE, "desktop.chat.clear", self.actions.clear, bool(conversations)),
        ):
            menu.addAction(Action(icon, self.t(key), menu, enabled=enabled,
                                  triggered=lambda _checked=False, chosen=(key, action): self._confirm_delete(*chosen)))
        menu.setMaxVisibleItems(HISTORY_ITEMS)
        return menu

    def open_history(self) -> None:
        self.history_menu().exec(self.history_button.mapToGlobal(QPoint(0, self.history_button.height())))

    def _confirm_delete(self, key: str, action: Callable[[], None]) -> None:
        if self.confirm(self.t(key), self.t("desktop.chat.delete.text")):
            action()

    def confirm(self, title: str, text: str) -> bool:
        box = MessageBox(title, text, self.window())
        box.yesButton.setText(self.t("desktop.chat.delete.yes"))
        box.cancelButton.setText(self.t("desktop.chat.delete.no"))
        return bool(box.exec())

    # Showing

    def retranslate(self, t: Translator) -> None:
        self.t = t
        for widget, key in ((self.new_button, "desktop.chat.new"), (self.history_button, "desktop.chat.history")):
            widget.setToolTip(t(key))
            widget.setAccessibleName(t(key))
        self.agent_box.set_name(t("desktop.chat.agentTip"))
        self.transcript.setAccessibleName(t("desktop.chat.conversation"))
        self.composer.retranslate(t)

    def sync(self, view: ChatView) -> None:
        """Show the state without reporting it back as a choice."""
        self.view = view
        if self.t is None:
            return
        many = {agent.id for agent in view.agents or () if agent.profile != "default"}
        agents = [(agent.key, f"{agent.title} · {agent.profile}" if agent.id in many else agent.title) for agent in view.agents or ()]
        self.agent_box.show_items(agents, view.agent, not view.busy)
        self.composer.sync(view, self.t)
        self.new_button.setEnabled(not view.busy)
        self.history_button.setEnabled(not view.busy)
        self.approval.show_request(view.approval, not view.busy and view.hub_running, self.t)
        self.status.setVisible(view.busy)
        if view.busy:
            self.status.show_state("wait", self.t("desktop.chat.working"), view.activity)
            self.spinner.start()
        else:
            self.spinner.stop()
        key, role = self._notice(view)
        self.notice.setText(self.t(key) if key else "")
        self.notice.setVisible(bool(key))
        set_props(self.notice, role=role)
        self._show_usage(view)

    def _notice(self, view: ChatView) -> tuple[str, str]:
        """The one thing that keeps the user from asking, else what went wrong, else that the key is taken."""
        if view.agents and view.agent and view.agent not in {agent.key for agent in view.agents}:
            return "desktop.chat.agentMissing", "caption"
        if view.agents is None or (view.agent and view.models is None and not view.notice):
            return "desktop.settings.loading", "caption"
        if not view.agents:
            return "desktop.chat.noAgents", "caption"
        if view.notice:
            return view.notice, "error"
        if not view.hub_running:
            return "desktop.chat.hubStopped", "caption"
        return ("desktop.chat.hotkeyTaken", "caption") if view.hotkey_taken else ("", "caption")

    def _show_usage(self, view: ChatView) -> None:
        text, tooltip = limits_text(view.limits, self.t)
        if view.used.input or view.used.output:
            text += " · " + self.t("desktop.chat.used", input=short_count(view.used.input), output=short_count(view.used.output))
        self.usage.show_text(text, tooltip)

    def show_messages(self, messages: list[Message]) -> None:
        self.transcript.show_all(messages, self.t)

    def show_last(self, message: Message) -> None:
        self.transcript.show_last(message)
