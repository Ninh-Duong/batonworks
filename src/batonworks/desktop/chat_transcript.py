"""The conversation of the Chat page: one document without a frame, read like the chat of a code editor.

A question stands on a panel, the answer under it is plain text, and code has a panel of its own. Answers are words from
outside: Markdown is read without HTML, nothing is loaded, and a link of an answer only shows where it leads.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QPoint, QRectF, Qt, QUrl
from PySide6.QtGui import (
    QColor, QCursor, QGuiApplication, QPainter, QPen, QTextBlock, QTextBlockFormat, QTextCharFormat, QTextCursor,
    QTextDocument, QTextFormat, QTextTable,
)
from PySide6.QtWidgets import QToolTip
from qfluentwidgets import TextBrowser

from . import theme
from .chat_store import Message
from .i18n import Translator
from .widgets import borderless, current_palette

EXAMPLES = ("desktop.chat.example.data", "desktop.chat.example.code", "desktop.chat.example.ticket")
_MARKDOWN = QTextDocument.MarkdownFeature.MarkdownDialectGitHub | QTextDocument.MarkdownFeature.MarkdownNoHTML
_PANEL = QTextFormat.Property.UserProperty.value + 1  # of a block: the panel it stands on, _QUESTION or _CODE
_QUESTION, _CODE = 1, 2
_IS_CODE = QTextFormat.Property.BlockCodeLanguage.value
_SIZE_STEP = QTextFormat.Property.FontSizeAdjustment.value
_PROPORTIONAL = QTextBlockFormat.LineHeightTypes.ProportionalHeight.value


def without_images(markdown: str) -> str:
    """Every image becomes a link: Qt would open its file, or reach the computer it names, just to draw it."""
    return markdown.replace("![", "!\u200b[")


def tools_line(tools: list[str]) -> str:
    """Every tool once, in the order of the first calls, with how often it was called."""
    return f"{theme.USAGE_GLYPH} " + " · ".join(name if count == 1 else f"{name} ×{count}" for name, count in Counter(tools).items())


def _style(color: str, *, points: float | None = None, bold: bool = False) -> QTextCharFormat:
    style = QTextCharFormat()
    style.setForeground(QColor(color))
    if points:
        style.setFontPointSize(points)
    if bold:
        style.setFontWeight(600)
    return style


class Transcript(TextBrowser):
    """The messages as one document, so a selection can span them; a streaming answer replaces only itself."""

    def __init__(self, use_example: Callable[[str], None]) -> None:
        super().__init__()
        borderless(self)
        self.setMinimumHeight(1)  # the parts under it keep their height in a small window
        self.document().setDocumentMargin(theme.SPACE_S)
        self.document().setIndentWidth(theme.SPACE_L)
        self.setOpenLinks(False)
        self.anchorClicked.connect(self._run_link)
        self._use_example = use_example
        self._messages: list[Message] = []
        self._t: Translator | None = None
        self._last = 0  # where the last message starts
        self._follow = True  # until the user scrolls up
        self._ring = False  # Tab came here: without a frame, the focus needs a ring
        bar = self.verticalScrollBar()
        bar.valueChanged.connect(self._scrolled)
        bar.rangeChanged.connect(lambda _low, _high: self._to_end() if self._follow else None)

    # The messages

    def show_all(self, messages: list[Message], t: Translator) -> None:
        self._messages, self._t = list(messages), t
        self.clear()
        for index in range(len(messages)):
            self._append(index)
        if not messages:
            self._welcome()
        self._follow = bool(messages)
        self.verticalScrollBar().setValue(self.verticalScrollBar().maximum() if messages else 0)

    def show_last(self, message: Message) -> None:
        """Draw the last message again; the view follows it only when it was already at the end."""
        bar = self.verticalScrollBar()
        follow, place = self._follow, bar.value()
        cursor = QTextCursor(self.document())
        cursor.setPosition(self._last)
        cursor.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        self._messages[-1] = message
        self._append(len(self._messages) - 1)
        self._follow = follow
        bar.setValue(bar.maximum() if follow else place)

    def _scrolled(self, value: int) -> None:
        self._follow = value >= self.verticalScrollBar().maximum() - theme.SPACE_L

    def _to_end(self) -> None:
        self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())

    def _append(self, index: int) -> None:
        message, palette = self._messages[index], current_palette()
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self._last = cursor.position()
        caption = _style(palette["muted"], points=theme.FONT_POINTS["caption"])
        if message.role == "user":
            # One block, whatever its lines are: a panel is as high as its block.
            self._block(cursor, top=theme.SPACE_L + theme.SPACE_S, bottom=theme.SPACE_L, left=theme.QUESTION_INDENT, panel=_QUESTION)
            cursor.insertText(message.text.replace("\n", "\u2028"), _style(palette["ink"]))
            return
        if message.tools:
            self._block(cursor, bottom=theme.SPACE_S)
            cursor.insertText(tools_line(message.tools), caption)
        if message.text:
            self._answer(cursor, message.text)
        if message.note:
            self._block(cursor, top=theme.SPACE_XS)
            cursor.insertText(message.note, caption)
            if message.text:
                cursor.insertText(" · ", caption)
                self._link(cursor, self._t("desktop.chat.copy"), f"copy:{index}", points=theme.FONT_POINTS["caption"])

    def _welcome(self) -> None:
        """An empty chat says what it is for, and offers questions to start from."""
        palette, cursor = current_palette(), QTextCursor(self.document())
        self._block(cursor)
        cursor.insertText(self._t("desktop.chat.welcome"), _style(palette["ink"], points=theme.FONT_POINTS["headline"], bold=True))
        for key in ("desktop.chat.welcome.tools", "desktop.chat.welcome.keys"):
            self._block(cursor, top=theme.SPACE_XS)
            cursor.insertText(self._t(key), _style(palette["muted"], points=theme.FONT_POINTS["caption"]))
        for index, key in enumerate(EXAMPLES):
            self._block(cursor, top=theme.SPACE_L if index == 0 else theme.SPACE_S)
            self._link(cursor, self._t(key), f"example:{index}")

    # Text

    @staticmethod
    def _block(cursor: QTextCursor, *, top: int = 0, bottom: int = 0, left: int = 0, panel: int | None = None) -> None:
        block = QTextBlockFormat()
        block.setTopMargin(top)
        block.setBottomMargin(bottom)
        block.setLeftMargin(left)
        block.setLineHeight(theme.LINE_HEIGHT, _PROPORTIONAL)
        if panel:
            block.setProperty(_PANEL, panel)
        if cursor.position():
            cursor.insertBlock(block, QTextCharFormat())
        else:
            cursor.setBlockFormat(block)

    @staticmethod
    def _link(cursor: QTextCursor, text: str, target: str, *, points: float | None = None) -> None:
        style = _style(current_palette()["blue"], points=points)
        style.setAnchor(True)
        style.setAnchorHref(target)
        cursor.insertText(text, style)

    def _answer(self, cursor: QTextCursor, markdown: str) -> None:
        """Insert Markdown and give it the app's look.

        Qt merges its first block into the one at the cursor, so a list, a heading or code there would lose its format:
        the first block is a placeholder, deleted afterwards.
        """
        self._block(cursor)
        start = cursor.position()
        cursor.insertMarkdown("x\n\n" + without_images(markdown), _MARKDOWN)
        cursor.beginEditBlock()
        cursor.setPosition(start)
        cursor.deleteChar()
        cursor.deleteChar()
        block = self.document().findBlock(start)
        while block.isValid():
            self._dress(block)
            block = block.next()
        cursor.endEditBlock()
        cursor.movePosition(QTextCursor.MoveOperation.End)

    def _dress(self, block: QTextBlock) -> None:
        """Qt reads Markdown with fonts, sizes and colors of its own."""
        palette, cursor, style = current_palette(), QTextCursor(block), block.blockFormat()
        table = cursor.currentTable()
        if table is not None and table.firstPosition() == block.position():
            self._dress_table(table)
        style.setLineHeight(theme.LINE_HEIGHT, _PROPORTIONAL)
        code = style.hasProperty(_IS_CODE)
        if code:
            first, last = (not other.blockFormat().hasProperty(_IS_CODE) for other in (block.previous(), block.next()))
            style.setTopMargin(theme.SPACE_L if first else 0)
            style.setBottomMargin(theme.SPACE_L if last else 0)
            style.setLeftMargin(theme.SPACE_S)
            style.setNonBreakableLines(False)  # else one long line scrolls the whole conversation sideways
            style.setProperty(_PANEL, _CODE)
        cursor.setBlockFormat(style)
        pieces = [item.fragment() for item in block]  # runs of one format, read before the first of them changes
        for start, length, old in [(piece.position(), piece.length(), piece.charFormat()) for piece in pieces]:
            new = QTextCharFormat()
            if code or old.fontFixedPitch():
                new.setFontFamilies(theme.CODE_FAMILIES)
            if old.hasProperty(_SIZE_STEP):
                new.setProperty(_SIZE_STEP, max(0, min(old.intProperty(_SIZE_STEP), 1)))
            if old.anchorHref():
                new.setToolTip(old.anchorHref())
                new.setAnchor(False)  # it cannot be opened, Tab passes it by, and it never runs one of the page's own links
                new.setAnchorHref("")
                new.setForeground(QColor(palette["ink"]))
                new.setUnderlineStyle(QTextCharFormat.UnderlineStyle.DotLine)
            if new.propertyCount():
                cursor.setPosition(start)
                cursor.setPosition(start + length, QTextCursor.MoveMode.KeepAnchor)
                cursor.mergeCharFormat(new)

    @staticmethod
    def _dress_table(table: QTextTable) -> None:
        style, line = table.format(), QColor(current_palette()["muted"])
        line.setAlphaF(.35)
        style.setBorderBrush(line)
        style.setCellPadding(theme.SPACE_XS)
        style.setTopMargin(theme.SPACE_S)
        style.setBottomMargin(theme.SPACE_S)
        table.setFormat(style)

    # Links

    def _run_link(self, url: QUrl) -> None:
        """The page's own links; the links of an answer have lost their targets."""
        index = int(url.path())
        if url.scheme() == "example":
            self._use_example(self._t(EXAMPLES[index]))
        else:
            QGuiApplication.clipboard().setText(self._messages[index].text)
            QToolTip.showText(QCursor.pos(), self._t("desktop.chat.copied"), self)

    # Drawing

    def paintEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        """The panels under the text, of the blocks that show only: a long chat scrolls as fast as a short one."""
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        fills = {_QUESTION: QColor(current_palette()["line"]), _CODE: QColor(current_palette()["surface"])}
        block = self.cursorForPosition(QPoint(0, 0)).block()
        while block.isValid():
            panel, first, last = self._run(block)
            rect = self._panel_rect(first, last)
            if rect.top() > self.viewport().height():
                break
            if panel:
                painter.setBrush(fills[panel])
                painter.drawRoundedRect(rect, theme.CARD_RADIUS, theme.CARD_RADIUS)
            block = last.next()
        if self._ring:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(current_palette()["blue"]), theme.FOCUS_WIDTH))
            painter.drawRoundedRect(QRectF(self.viewport().rect()).adjusted(1, 1, -1, -1), theme.SPACE_XS, theme.SPACE_XS)
        painter.end()
        super().paintEvent(event)

    @staticmethod
    def _run(block: QTextBlock) -> tuple[int | None, QTextBlock, QTextBlock]:
        """The panel a block stands on, and its first and last block: every line of code is a block, a question is one."""
        panel = block.blockFormat().property(_PANEL)
        first = last = block
        if panel == _CODE:
            while first.previous().blockFormat().property(_PANEL) == panel:
                first = first.previous()
            while last.next().blockFormat().property(_PANEL) == panel:
                last = last.next()
        return panel, first, last

    def _panel_rect(self, first: QTextBlock, last: QTextBlock) -> QRectF:
        """The panel's place in the viewport: its text and SPACE_S around it."""
        layout, style = self.document().documentLayout(), first.blockFormat()
        left = style.leftMargin() + style.indent() * self.document().indentWidth()  # the document's margin is the padding
        top = layout.blockBoundingRect(first).top() - theme.SPACE_S
        bottom = layout.blockBoundingRect(last).bottom() + theme.SPACE_S
        return QRectF(left, top - self.verticalScrollBar().value(), self.viewport().width() - left, bottom - top)

    def focusInEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        self._ring = event.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason)
        super().focusInEvent(event)
        self.viewport().update()

    def focusOutEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        self._ring = False
        super().focusOutEvent(event)
        self.viewport().update()
