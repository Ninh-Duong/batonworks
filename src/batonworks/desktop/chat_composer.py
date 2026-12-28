"""The one input of the Chat page: the question, how it is asked, and Send, or Stop while the agent works."""
from __future__ import annotations

from collections.abc import Callable
from math import ceil
from typing import Any

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QSizePolicy, QStyleOptionButton, QVBoxLayout
from qfluentwidgets import ComboBox, FluentIcon, PlainTextEdit, PrimaryToolButton, ToolButton, setCustomStyleSheet

from . import theme
from .chat_view import ChatActions, ChatView
from .i18n import Translator
from .widgets import borderless, current_palette, dot_icon, set_props

INPUT_LINES = 8  # the box grows to this many, then scrolls
# Flat until the mouse or Tab is on it; `--ThemeColorPrimary` is Fluent's name for the accent.
_PICKER_STYLE = f"""
Picker {{ background: transparent; border: 1px solid transparent; border-radius: {theme.SPACE_XS}px;
 padding: {theme.SPACE_XS}px {theme.ARROW_WIDTH}px {theme.SPACE_XS}px {theme.SPACE_S - 1}px; }}
Picker:hover {{ background: {theme.HOVER_FILL}; }}
Picker:focus {{ border: 1px solid --ThemeColorPrimary; }}
Picker:disabled {{ background: transparent; border: 1px solid transparent; }}
"""


class Picker(ComboBox):
    """A flat drop-down that cuts its text to the room it has; its tooltip names the choice and holds the whole text."""

    def __init__(self, choose: Callable[[Any], None]) -> None:
        super().__init__()
        self._name = ""
        setCustomStyleSheet(self, _PICKER_STYLE, _PICKER_STYLE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(1)  # a long name never keeps the window from getting narrower
        self.currentIndexChanged.connect(lambda _index: choose(self.currentData()))

    def initStyleOption(self, option: QStyleOptionButton) -> None:  # noqa: N802 - Qt override
        super().initStyleOption(option)
        option.text = self.fontMetrics().elidedText(option.text, Qt.TextElideMode.ElideRight, self.width() - theme.ARROW_WIDTH - theme.SPACE_S)

    def set_name(self, name: str) -> None:
        self._name = name
        self._show_name()

    def _show_name(self) -> None:
        text = ": ".join(filter(None, (self._name, self.currentText())))
        self.setToolTip(text)
        self.setAccessibleName(text)

    def show_items(self, items: list[tuple[Any, str]], chosen: Any, enabled: bool) -> None:
        """Show the choices without reporting one back."""
        with QSignalBlocker(self):
            if items != [(self.itemData(index), self.itemText(index)) for index in range(self.count())]:
                self.clear()
                for data, text in items:
                    self.addItem(text, userData=data)
                self.updateGeometry()
            self.setCurrentIndex(self.findData(chosen))
        self.setEnabled(enabled and bool(items))
        self._show_name()


class QuestionBox(PlainTextEdit):
    """Enter sends; Shift+Enter starts a new line. As high as its text, up to INPUT_LINES."""

    focused = Signal(bool)

    def __init__(self, send: Callable[[], None]) -> None:
        super().__init__()
        self._send = send
        borderless(self)
        self.document().setDocumentMargin(theme.SPACE_S)
        self.setTabChangesFocus(True)
        self.textChanged.connect(self.fit)

    def fit(self) -> None:
        """Each line counts as high as it is drawn: a font can need more than its own line spacing, and so can an emoji."""
        lines: list[float] = []
        block = self.document().firstBlock()
        while block.isValid() and len(lines) < INPUT_LINES:
            self.blockBoundingRect(block)  # lays out a block that was just written
            layout = block.layout()
            lines += [layout.lineAt(index).height() for index in range(layout.lineCount())]
            block = block.next()
        self.setFixedHeight(ceil(sum(lines[:INPUT_LINES])) + 2 * theme.SPACE_S + 1)  # one pixel less scrolls

    def resizeEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().resizeEvent(event)
        self.fit()

    def keyPressEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self._send()
            return
        super().keyPressEvent(event)

    def focusInEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().focusInEvent(event)
        self.focused.emit(True)

    def focusOutEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().focusOutEvent(event)
        self.focused.emit(False)


class Composer(QFrame):
    """The box at the bottom of the page; its edge turns blue while the question has the focus."""

    def __init__(self, actions: ChatActions) -> None:
        super().__init__()
        self.setObjectName("composer")
        self._send, self._ready = actions.send, False
        self.question = QuestionBox(self.send)
        self.question.focused.connect(self._show_focus)
        self.question.textChanged.connect(self._fit_send)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)  # a click beside the text is a click in the box
        self.setFocusProxy(self.question)  # after the policy, which would pass on to the question and keep Tab out of it
        self.model_box, self.effort_box, self.mode_box = (
            Picker(lambda value, name=name: actions.choose(**{name: value})) for name in ("model", "effort", "auto"))
        self.send_button, self.stop_button = PrimaryToolButton(FluentIcon.SEND_FILL), ToolButton()
        for button, command in ((self.send_button, self.send), (self.stop_button, actions.stop)):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, run=command: run())
        self._lay_out()

    def _lay_out(self) -> None:
        column, row = QVBoxLayout(self), QHBoxLayout()
        column.setContentsMargins(theme.SPACE_XS, theme.SPACE_XS, theme.SPACE_XS, theme.SPACE_XS)
        column.setSpacing(0)
        row.setSpacing(theme.SPACE_XS)
        column.addWidget(self.question)
        column.addLayout(row)
        for picker in (self.model_box, self.effort_box, self.mode_box):
            picker.activated.connect(lambda _index: self.question.setFocus())  # choose, and go on typing
            row.addWidget(picker, 1 if picker is self.model_box else 0)  # only the model's name is cut
        row.addStretch(0)
        row.addWidget(self.send_button)
        row.addWidget(self.stop_button)

    def send(self) -> None:
        text = self.question.toPlainText().strip()
        if text and self._send(text):
            self.question.clear()

    def write(self, text: str) -> None:
        """Put a question in the box, for the user to change or send."""
        self.question.setPlainText(text)
        self.question.moveCursor(self.question.textCursor().MoveOperation.End)
        self.question.setFocus()

    def _show_focus(self, on: bool) -> None:
        set_props(self, active=on)

    def _fit_send(self) -> None:
        self.send_button.setEnabled(self._ready and bool(self.question.toPlainText().strip()))

    def retranslate(self, t: Translator) -> None:
        for picker, key in ((self.model_box, "desktop.chat.model"), (self.effort_box, "desktop.chat.effort"),
                            (self.mode_box, "desktop.chat.mode")):
            picker.set_name(t(key))
        for button, key in ((self.send_button, "desktop.chat.send"), (self.stop_button, "desktop.chat.stop")):
            button.setToolTip(t(key))
            button.setAccessibleName(t(key))
        self.question.setPlaceholderText(t("desktop.chat.ask"))
        self.question.setAccessibleName(t("desktop.chat.ask"))

    def sync(self, view: ChatView, t: Translator) -> None:
        models = view.models or ()
        efforts = next((model.efforts for model in models if model.id == view.model), ())
        self.model_box.show_items([(model.id, model.title) for model in models], view.model, not view.busy)
        self.effort_box.show_items([(effort, effort) for effort in efforts], view.effort, not view.busy)
        self.effort_box.setVisible(bool(efforts))  # some models have none
        self.mode_box.show_items([(True, t("desktop.chat.mode.auto")), (False, t("desktop.chat.mode.plan"))], view.auto, not view.busy)
        self._ready = view.ready
        self._fit_send()
        self.send_button.setVisible(not view.busy)
        self.stop_button.setIcon(dot_icon(current_palette()["ink"], theme.GLYPH_COLUMN_WIDTH, square=True))
        self.stop_button.setVisible(view.busy)
