"""The Chat page: who answers, the conversation, a write that waits for the user, and the question box.

The page only shows a ChatView and reports choices through callbacks (chat_controller.py holds the state). Answers and
tool arguments are words from outside: Markdown is read without HTML, nothing is loaded, and no link opens.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from PySide6.QtCore import QPoint, QSignalBlocker, Qt
from PySide6.QtGui import QColor, QTextBlockFormat, QTextCharFormat, QTextCursor, QTextDocument
from PySide6.QtWidgets import QHBoxLayout, QPlainTextEdit, QVBoxLayout, QWidget
from qfluentwidgets import Action, ComboBox, FluentIcon, MessageBox, PlainTextEdit, RoundMenu, SwitchButton, TextBrowser

from . import theme
from .chat_agents import ChatAgent, Limit, Model
from .chat_runner import Usage, plain_word
from .chat_store import Conversation, Message
from .hub_api import WriteRequest
from .i18n import Translator
from .widgets import Card, ElidedLabel, Row, Spinner, button, current_palette, icon_button, label, set_props, set_switch

INPUT_LINES, ARGUMENT_LINES = 3, 5
HISTORY_ITEMS = 12  # the menu scrolls past this many
_MARKDOWN = QTextDocument.MarkdownFeature.MarkdownDialectGitHub | QTextDocument.MarkdownFeature.MarkdownNoHTML


@dataclass(frozen=True)
class ChatView:
    """Everything the page shows but the messages."""

    agents: tuple[ChatAgent, ...] | None = None  # None while they are being found
    agent: str = ""  # ChatAgent.key
    locked: bool = False  # the conversation has begun, and its session belongs to this agent
    models: tuple[Model, ...] | None = None  # None while they are being read
    model: str = ""
    effort: str = ""
    auto: bool = True
    limits: tuple[Limit, ...] | None = None
    used: Usage = Usage()
    hub_running: bool = False
    busy: bool = False
    activity: str = ""  # the tool called last
    approval: WriteRequest | None = None
    notice: str = ""  # a locale key
    hotkey_taken: bool = False

    @property
    def ready(self) -> bool:
        return self.hub_running and not self.busy and bool(self.models) and bool(self.model)


@dataclass(frozen=True)
class ChatActions:
    """What the user can do on the page."""

    choose: Callable[..., None]  # agent=, model=, effort=, or auto=
    send: Callable[[str], bool]  # False: not sent, so the text stays in the box
    stop: Callable[[], None]
    new: Callable[[], None]
    history: Callable[[], list[Conversation]]
    open: Callable[[Conversation], None]
    delete: Callable[[], None]
    clear: Callable[[], None]
    decide: Callable[[WriteRequest, bool], None]


def short_count(value: int) -> str:
    return f"{value / 1000:.1f}k" if value >= 1000 else str(value)


def window_name(minutes: int | None) -> str:
    if minutes is None:
        return ""
    return f"{minutes // 1440}d " if minutes % 1440 == 0 else f"{round(minutes / 60)}h "


def limits_text(limits: tuple[Limit, ...] | None, t: Translator) -> tuple[str, str]:
    """`5h 32% · 7d 12%` and when each resets; only what the agent itself reports."""
    if not limits:
        return t("desktop.chat.limits.none"), t("desktop.chat.limits.noneTip")
    shown = " · ".join(f"{window_name(limit.minutes)}{limit.used:.0%}" for limit in limits)
    resets = [t("desktop.chat.limits.reset", window=window_name(limit.minutes).strip(),
                time=datetime.fromtimestamp(limit.resets_at).strftime("%d/%m %H:%M"))
              for limit in limits if limit.resets_at is not None]
    return t("desktop.chat.limits.used", limits=shown), "\n".join(resets)


def without_images(markdown: str) -> str:
    """Every image becomes a link: Qt would open its file, or reach the computer it names, just to draw it."""
    return markdown.replace("![", "!\u200b[")


class Transcript(TextBrowser):
    """The messages as one document, so a selection can span them; a streaming answer replaces only itself."""

    def __init__(self) -> None:
        super().__init__()
        self.setOpenLinks(False)
        self._last = 0  # where the last message starts
        self._follow = True  # until the user scrolls up
        bar = self.verticalScrollBar()
        bar.valueChanged.connect(self._scrolled)
        bar.rangeChanged.connect(lambda _low, _high: self._to_end() if self._follow else None)

    def show_all(self, messages: list[Message], t: Translator) -> None:
        self.clear()
        for message in messages:
            self._append(message, t)
        self._follow = True
        self._to_end()

    def show_last(self, message: Message, t: Translator) -> None:
        """Draw the last message again; the view follows it only when it was already at the end."""
        bar = self.verticalScrollBar()
        follow, place = self._follow, bar.value()
        cursor = QTextCursor(self.document())
        cursor.setPosition(self._last)
        cursor.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        self._append(message, t)
        self._follow = follow
        bar.setValue(bar.maximum() if follow else place)

    def _scrolled(self, value: int) -> None:
        self._follow = value >= self.verticalScrollBar().maximum() - theme.SPACE_L

    def _to_end(self) -> None:
        self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())

    def _append(self, message: Message, t: Translator) -> None:
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self._last = cursor.position()
        palette, user = current_palette(), message.role == "user"
        self._line(cursor, t("desktop.chat.you") if user else t("desktop.chat.agent"), palette["blue" if user else "green"], bold=True)
        for tool in message.tools:
            self._line(cursor, f"{theme.USAGE_GLYPH} {tool}", palette["muted"])
        if user:
            self._line(cursor, message.text, palette["ink"])
        elif message.text:
            self._start_block(cursor)
            cursor.insertMarkdown(without_images(message.text), _MARKDOWN)
            cursor.movePosition(QTextCursor.MoveOperation.End)
        if message.note:
            self._line(cursor, message.note, palette["muted"])

    def _start_block(self, cursor: QTextCursor, top: int = 0) -> None:
        block = QTextBlockFormat()
        block.setTopMargin(top)
        if cursor.position():
            cursor.insertBlock(block, QTextCharFormat())
        else:
            cursor.setBlockFormat(block)

    def _line(self, cursor: QTextCursor, text: str, color: str, *, bold: bool = False) -> None:
        self._start_block(cursor, theme.SPACE_M if bold else 0)
        style = QTextCharFormat()
        style.setForeground(QColor(color))
        if bold:
            style.setFontWeight(600)
        cursor.insertText(text, style)


class QuestionBox(PlainTextEdit):
    """Enter sends; Shift+Enter starts a new line."""

    def __init__(self, send: Callable[[], None]) -> None:
        super().__init__()
        self._send = send
        self.setTabChangesFocus(True)
        self.setFixedHeight(self.fontMetrics().lineSpacing() * INPUT_LINES + theme.SPACE_L)

    def keyPressEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self._send()
            return
        super().keyPressEvent(event)


class ApprovalPanel(QWidget):
    """A write the agent wants to run: the tool, its child, every argument, and the user's two answers."""

    def __init__(self, decide: Callable[[WriteRequest, bool], None]) -> None:
        super().__init__()
        self.request: WriteRequest | None = None
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(theme.SPACE_XS)
        self.title = Row()
        self.arguments = QPlainTextEdit()
        self.arguments.setObjectName("arguments")
        self.arguments.setReadOnly(True)
        self.arguments.setFixedHeight(self.arguments.fontMetrics().lineSpacing() * ARGUMENT_LINES + theme.SPACE_L)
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
        self.actions = actions
        self.t: Translator | None = None
        self.view = ChatView()
        self.content.setSpacing(theme.SPACE_S)
        self._build_choices()
        self.transcript = Transcript()
        self.content.addWidget(self.transcript, 1)
        self.approval = ApprovalPanel(actions.decide)
        self.content.addWidget(self.approval)
        self.status = Row()
        self.spinner = Spinner(self.status.glyph)
        self.notice = label(role="error", wrap=True)
        self.content.addWidget(self.status)
        self.content.addWidget(self.notice)
        self._build_question()
        self.sync(self.view)

    def _build_choices(self) -> None:
        """Two rows, so the page also fits the narrowest window."""
        first, second = QHBoxLayout(), QHBoxLayout()
        self.agent_box, self.model_box, self.effort_box = (self._box(name) for name in ("agent", "model", "effort"))
        self.new_button = icon_button(FluentIcon.ADD, self.actions.new)
        self.history_button = icon_button(FluentIcon.HISTORY, self.open_history)
        for widget, stretch in ((self.agent_box, 1), (self.new_button, 0), (self.history_button, 0)):
            first.addWidget(widget, stretch)
        second.addWidget(self.model_box, 3)
        second.addWidget(self.effort_box, 2)
        for row in (first, second):
            row.setSpacing(theme.SPACE_XS)
            self.content.addLayout(row)

    def _box(self, name: str) -> ComboBox:
        box = ComboBox(self)
        box.setMinimumWidth(1)  # a long name never keeps the window from getting narrower
        box.currentIndexChanged.connect(lambda _index: self.actions.choose(**{name: box.currentData()}))
        return box

    def _build_question(self) -> None:
        row, footer = QHBoxLayout(), QHBoxLayout()
        self.question = QuestionBox(self.send)
        self.send_button = button(self.send, primary=True)
        self.stop_button = button(self.actions.stop)
        row.addWidget(self.question, 1)
        for control in (self.send_button, self.stop_button):
            row.addWidget(control, 0, Qt.AlignmentFlag.AlignBottom)
        self.usage = ElidedLabel()
        self.auto_label = label(role="caption")
        self.auto_switch = SwitchButton(self)
        self.auto_switch.setCursor(Qt.CursorShape.PointingHandCursor)
        self.auto_switch.checkedChanged.connect(lambda on: self.actions.choose(auto=on))
        footer.addWidget(self.usage, 1)
        footer.addWidget(self.auto_label)
        footer.addWidget(self.auto_switch)
        self.content.addLayout(row)
        self.content.addLayout(footer)

    # Actions

    def send(self) -> None:
        text = self.question.toPlainText().strip()
        if text and self.actions.send(text):
            self.question.clear()

    def history_menu(self) -> RoundMenu:
        menu = RoundMenu(parent=self)
        conversations = self.actions.history()
        for item in conversations:
            menu.addAction(Action(item.title, menu, triggered=lambda _checked=False, chosen=item: self.actions.open(chosen)))
        if not conversations:
            menu.addAction(Action(self.t("desktop.chat.history.empty"), menu, enabled=False))
        menu.addSeparator()
        for icon, key, action, enabled in (
            (FluentIcon.DELETE, "desktop.chat.delete", self.actions.delete, self.view.locked),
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
        for widget, key in ((self.new_button, "desktop.chat.new"), (self.history_button, "desktop.chat.history"),
                            (self.agent_box, "desktop.chat.agentTip"), (self.model_box, "desktop.chat.model"),
                            (self.effort_box, "desktop.chat.effort")):
            widget.setToolTip(t(key))
            widget.setAccessibleName(t(key))
        self.question.setPlaceholderText(t("desktop.chat.ask"))
        self.question.setAccessibleName(t("desktop.chat.ask"))
        self.send_button.setText(t("desktop.chat.send"))
        self.stop_button.setText(t("desktop.chat.stop"))
        self.auto_label.setText(t("desktop.chat.auto"))
        self.auto_label.setToolTip(t("desktop.chat.autoTip"))
        self.auto_switch.setOnText("")
        self.auto_switch.setOffText("")

    def sync(self, view: ChatView) -> None:
        """Show the state without reporting it back as a choice."""
        self.view = view
        if self.t is None:
            return
        self._show_choices(view)
        self.send_button.setVisible(not view.busy)
        self.send_button.setEnabled(view.ready)
        self.stop_button.setVisible(view.busy)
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

    def _show_choices(self, view: ChatView) -> None:
        many = {agent.id for agent in view.agents or () if agent.profile != "default"}
        agents = [(agent.key, f"{agent.title} · {agent.profile}" if agent.id in many else agent.title) for agent in view.agents or ()]
        models = view.models or ()
        model = next((item for item in models if item.id == view.model), None)
        efforts = [(effort, self.t("desktop.chat.effortItem", effort=effort)) for effort in (model.efforts if model else ())]
        for box, items, chosen, enabled in (
            (self.agent_box, agents, view.agent, not view.locked),
            (self.model_box, [(item.id, item.title) for item in models], view.model, True),
            (self.effort_box, efforts, view.effort, True),
        ):
            with QSignalBlocker(box):
                if items != [(box.itemData(index), box.itemText(index)) for index in range(box.count())]:
                    box.clear()
                    for data, text in items:
                        box.addItem(text, userData=data)
                box.setCurrentIndex(box.findData(chosen))
            box.setEnabled(enabled and bool(items) and not view.busy)
        set_switch(self.auto_switch, view.auto, not view.busy)

    def _show_usage(self, view: ChatView) -> None:
        text, tooltip = limits_text(view.limits, self.t)
        if view.used.input or view.used.output:
            text += " · " + self.t("desktop.chat.used", input=short_count(view.used.input), output=short_count(view.used.output))
        self.usage.show_text(text, tooltip)

    def show_messages(self, messages: list[Message]) -> None:
        self.transcript.show_all(messages, self.t)

    def show_last(self, message: Message) -> None:
        self.transcript.show_last(message, self.t)
