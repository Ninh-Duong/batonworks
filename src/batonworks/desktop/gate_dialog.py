"""The review dialog of an approval gate: the plan or the diff one page at a time, then the user's decision.

The dialog never decides by itself: Approve and Reject only open a confirmation that says what will happen, and
the request goes out on the user's click on that confirmation. It talks to the Hub through two callbacks, so it
holds no network code.
"""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontDatabase, QTextCursor
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from . import gates, theme
from .i18n import Translator
from .widgets import button, label, set_props

DIALOG_SIZE = (640, 520)
DIALOG_MIN_SIZE = (480, 360)


def plain(widget: QLabel) -> QLabel:
    """Show the label's text as plain text: the Hub's words are never read as markup."""
    widget.setTextFormat(Qt.TextFormat.PlainText)
    return widget


def dialog_stylesheet(palette: dict[str, str]) -> str:
    return (
        f"QDialog {{ background: {palette['canvas']}; }}"
        f"QPlainTextEdit {{ background: {palette['surface']}; color: {palette['ink']};"
        f" border: 1px solid {palette['line']}; border-radius: {theme.CARD_RADIUS}px; padding: {theme.SPACE_S}px; }}"
    )


class GateDialog(QDialog):
    def __init__(
        self,
        run: gates.GateRun,
        t: Translator,
        palette: dict[str, str],
        *,
        load_page: Callable[[int], None],
        decide: Callable[[str, str], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.run, self.key, self.t = run, (run.run_id, run.gate), t
        self.review = gates.GateReview(run)
        self._load_page, self._decide = load_page, decide
        self._busy = False
        self._asking: str | None = None  # the action that waits for the user's confirmation
        self._finished = False  # decided, or refused by the Hub: no further decision from this dialog
        self.setWindowTitle(self._line())
        self.resize(*DIALOG_SIZE)
        self.setMinimumSize(*DIALOG_MIN_SIZE)
        self.setStyleSheet(dialog_stylesheet(palette))
        self._build()
        for pressable in self.findChildren(QPushButton):
            pressable.setAutoDefault(False)  # Enter never presses a button
        self._sync()
        self._request_page()

    def _line(self) -> str:
        return self.t("desktop.gates.line", pipeline=self.run.pipeline, gate=self.t(gates.GATE_NAME_KEYS[self.run.gate]))

    def _build(self) -> None:
        column = QVBoxLayout(self)
        column.setContentsMargins(*(theme.SPACE_L,) * 4)
        column.setSpacing(theme.SPACE_S)
        column.addWidget(plain(label(self._line(), role="headline")))
        summary = plain(label(self.run.summary, role="caption", wrap=True))
        summary.setVisible(bool(self.run.summary))
        column.addWidget(summary)
        column.addWidget(self._build_view(), 1)
        self.progress = label(role="caption")
        self.message = plain(label(role="error", wrap=True))
        column.addWidget(self.progress)
        column.addWidget(self.message)
        column.addWidget(self._build_confirm())
        column.addLayout(self._build_actions())

    def _build_view(self) -> QPlainTextEdit:
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        if self.run.gate == "diff":  # a diff reads best with fixed-width characters and without wrapping
            mono = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
            mono.setStyleHint(QFont.StyleHint.Monospace)  # a fixed-width fallback even when the system names none
            mono.setFixedPitch(True)
            self.view.setFont(mono)
            self.view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        return self.view

    def _build_confirm(self) -> QWidget:
        self.confirm_panel = QWidget()
        column = QVBoxLayout(self.confirm_panel)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(theme.SPACE_XS)
        self.confirm_text = plain(label(wrap=True))
        row = QHBoxLayout()
        self.confirm_button = button(self._confirmed, primary=True)
        self.back_button = button(self._cancelled)
        self.back_button.setText(self.t("desktop.gates.back"))
        row.addStretch(1)
        row.addWidget(self.back_button)
        row.addWidget(self.confirm_button)
        column.addWidget(self.confirm_text)
        column.addLayout(row)
        return self.confirm_panel

    def _build_actions(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(theme.SPACE_S)
        self.next_button = button(self._next_clicked)
        self.reject_button = button(lambda: self._ask("reject"))
        self.approve_button = button(lambda: self._ask("approve"), primary=True)
        self.close_button = button(self.accept)
        for widget, key in ((self.next_button, "desktop.gates.next"), (self.reject_button, "desktop.approvals.reject"),
                            (self.approve_button, "desktop.approvals.approve"), (self.close_button, "desktop.gates.close")):
            widget.setText(self.t(key))
        row.addWidget(self.next_button)
        row.addStretch(1)
        for widget in (self.reject_button, self.approve_button, self.close_button):
            row.addWidget(widget)
        return row

    # Reading

    def _request_page(self) -> None:
        offset = self.review.next_offset
        if offset is None or self._busy:
            return
        self._busy = True
        self._sync()
        self._load_page(offset)

    def _next_clicked(self) -> None:
        self._set_message("")
        self._request_page()

    def page_loaded(self, page: gates.GatePage) -> None:
        self._busy = False
        if not self.review.add(page):
            # The text changed under the reader: nothing shown stays, and the first page is read again.
            self.view.clear()
            self._asking = None
            self._set_message(self.t("desktop.gates.changed"))
            self._request_page()
            return
        self._append(page.subject)
        self._sync()

    def _append(self, text: str) -> None:
        document = self.view.document()
        start = document.characterCount() - 1
        end = QTextCursor(document)
        end.movePosition(QTextCursor.MoveOperation.End)
        end.insertText(text)
        here = self.view.textCursor()
        here.setPosition(start)  # the new page starts mid-view, after the end of the one before
        self.view.setTextCursor(here)
        self.view.centerCursor()

    # Deciding

    def _ask(self, action: str) -> None:
        if self._busy or self._finished or not self.review.can_decide(action):
            return
        self._asking = action
        self.confirm_text.setText(self.t(gates.CONSEQUENCE_KEYS[(self.run.gate, action)]))
        self.confirm_button.setText(self.t(f"desktop.gates.confirm.{action}"))
        self._set_message("")
        self._sync()

    def _cancelled(self) -> None:
        self._asking = None
        self._sync()

    def _confirmed(self) -> None:
        action = self._asking
        if action is None or self._busy or self._finished:
            return
        try:
            body = self.review.decision(action)
        except ValueError:
            self._asking = None
            self._sync()
            return
        self._busy = True
        self._sync()
        self._decide(body["action"], body["digest"])

    def decided(self, state: str) -> None:
        self._busy, self._asking, self._finished = False, None, True
        self._set_message(self.t("desktop.gates.done", state=state), role="caption")
        self._sync()

    def failed(self, what: str, message: str) -> None:
        """A page or a decision did not go through: show the Hub's own sentence, or ours when it gave none."""
        self._busy, self._asking = False, None
        if what == "decision":
            self._finished = True  # the run changed or the digest went stale: reopen the review to decide
        self._set_message(message or self.t(f"desktop.gates.error.{what}"))
        self._sync()

    # What shows

    def _set_message(self, text: str, role: str = "error") -> None:
        self.message.setText(text)
        set_props(self.message, role=role)
        self.message.setVisible(bool(text))

    def _progress_text(self) -> str:
        if self._busy:
            return self.t("desktop.gates.loading")
        if not self.review.pages:
            return ""
        key = "desktop.gates.end" if self.review.complete else "desktop.gates.more"
        return self.t(key, page=self.review.pages)

    def _sync(self) -> None:
        free = not self._busy and self._asking is None and not self._finished
        self.progress.setText(self._progress_text())
        self.next_button.setVisible(self.review.next_offset is not None and not self._finished)
        self.next_button.setEnabled(free)
        for action, widget in (("approve", self.approve_button), ("reject", self.reject_button)):
            widget.setVisible(not self._finished)
            widget.setEnabled(free and self.review.can_decide(action))
        self.close_button.setVisible(self._finished)
        self.confirm_panel.setVisible(self._asking is not None)
        self.confirm_button.setEnabled(not self._busy)
        self.back_button.setEnabled(not self._busy)
