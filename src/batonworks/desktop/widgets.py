"""Building blocks of the desktop app: frosted cards, status rows, Settings pages, rolling logs, and icons.

Text and buttons come from qfluentwidgets (Fluent 2 look); the frosted cards and their colors come from the window
stylesheet (theme.stylesheet) through object names and the `role` / `tone` properties.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QPropertyAnimation, QRectF, QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget,
)
from qfluentwidgets import (
    InfoBarIcon, PrimaryPushButton, PushButton, SegmentedWidget, Slider, SwitchButton, ToolButton, TransparentToggleToolButton,
    TransparentToolButton, isDarkTheme, setCustomStyleSheet,
)

from . import theme

# The tone icons: a shape per tone, drawn by qfluentwidgets. `off` is painted (see tone_pixmap).
TONE_ICONS = {"ok": InfoBarIcon.SUCCESS, "wait": InfoBarIcon.WARNING, "error": InfoBarIcon.ERROR}
# A destructive button after its first click (Restart, Stop), same red in both themes.
ARMED_RED = "#c42b1c"


def current_palette() -> dict[str, str]:
    """The palette of the theme Fluent is using now, so painted icons match the widgets around them."""
    return theme.PALETTES["dark" if isDarkTheme() else "light"]


def set_props(widget: QWidget, **properties: object) -> None:
    """Set dynamic properties and re-apply the style so the matching stylesheet rules take effect."""
    for name, value in properties.items():
        widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def borderless(edit: Any) -> None:
    """Take the frame, the fill, and the focus line off a Fluent text widget, so it does not look like an input."""
    name = type(edit).__name__
    rule = f"{name}, {name}:hover, {name}:focus {{ background: transparent; border: none; padding: 0; }}"
    setCustomStyleSheet(edit, rule, rule)
    edit.layer.hide()


def label(text: str = "", *, role: str | None = None, wrap: bool = False) -> QLabel:
    """A label whose type and color come from its `role` in the window stylesheet.

    Labels stay plain QLabel: qfluentwidgets restyles every label it owns on each role change, which made
    the window's status updates several times slower.
    """
    widget = QLabel(text)
    if role:
        widget.setProperty("role", role)
    widget.setWordWrap(wrap)
    return widget


def button(command: Callable[[], None], *, primary: bool = False) -> PushButton:
    """A Fluent push button; `primary` is the one blue action of a view (system accent)."""
    widget = PrimaryPushButton() if primary else PushButton()
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    widget.clicked.connect(lambda _checked=False: command())
    return widget


def icon_button(icon: Any, command: Callable[[], None], tooltip: str = "", *, toggle: bool = False) -> ToolButton:
    """A Fluent icon-only button; `tooltip` is the text of its locale key. A `toggle` one shows that it is checked."""
    widget = TransparentToggleToolButton() if toggle else TransparentToolButton()
    widget.setIcon(icon)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    widget.setToolTip(tooltip)
    widget.clicked.connect(lambda _checked=False: command())
    return widget


class ConfirmButton(PushButton):
    """Runs its command on a second click within theme.CONFIRM_MS; for actions that disconnect AI clients."""

    def __init__(self, command: Callable[[], None]) -> None:
        super().__init__()
        self.command = command
        self.armed = False
        self.label_text = self.confirm_text = ""
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.timer = QTimer(self, singleShot=True, interval=theme.CONFIRM_MS, timeout=self.disarm)
        self.clicked.connect(lambda _checked=False: self.press())

    def set_texts(self, text: str, confirm_text: str) -> None:
        self.label_text, self.confirm_text = text, confirm_text
        self.setText(confirm_text if self.armed else text)

    def press(self) -> None:
        if self.armed:
            self.disarm()
            self.command()
            return
        self.armed = True
        self.setText(self.confirm_text)
        self.setProperty("armed", True)
        self.setStyleSheet(f"PushButton {{ background: {ARMED_RED}; color: #ffffff; }}")
        self.timer.start()

    def disarm(self) -> None:
        self.timer.stop()
        self.armed = False
        self.setText(self.label_text)
        self.setProperty("armed", False)
        self.setStyleSheet("")


class Card(QFrame):
    """A rounded panel styled by the `QFrame#card` rule; frosted when the window has glass.

    Not qfluentwidgets' SimpleCardWidget: that paints an opaque background, which would hide the glass.
    """

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("card")
        self.content = QVBoxLayout(self)
        self.content.setContentsMargins(theme.SPACE_M, theme.SPACE_M, theme.SPACE_M, theme.SPACE_M)
        self.content.setSpacing(theme.SPACE_XS)


def segments(values: tuple[Any, ...], choose: Callable[[Any], None]) -> SegmentedWidget:
    """A Fluent segmented control with one segment per value (its route key is `str(value)`); `choose` gets the value."""
    segmented = SegmentedWidget()
    for value in values:
        segmented.addItem(str(value), "", onClick=lambda _checked=False, chosen=value: choose(chosen))
    return segmented


class PageSlider(Slider):
    """A slider that reports only what the user chooses; the mouse wheel over it scrolls the page instead."""

    def __init__(self, choose: Callable[[int], None]) -> None:
        super().__init__(Qt.Orientation.Horizontal)
        self._showing = False
        self.valueChanged.connect(lambda value: None if self._showing else choose(value))

    def show_value(self, value: int) -> None:
        """Show `value` without reporting it. Signals stay on: Fluent moves the handle by them."""
        self._showing = True
        self.setValue(value)
        self._showing = False

    def wheelEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        event.ignore()


class Page(QWidget):
    """One tab of the Settings card: a column of rows, each a caption on the left and a control on the right."""

    def __init__(self) -> None:
        super().__init__()
        self.content = QVBoxLayout(self)
        self.content.setContentsMargins(0, 0, 0, 0)
        self.content.setSpacing(theme.SPACE_XS)

    def retranslate(self, t: Callable[..., str]) -> None:
        """Set every text in the current language; pages override it."""

    def segment_row(self, values: tuple[Any, ...], choose: Callable[[Any], None],
                    caption: QLabel | None = None) -> tuple[QLabel, SegmentedWidget]:
        """A label on the left (a caption by default) and `segments` on the right."""
        row = QHBoxLayout()
        row.setSpacing(theme.SPACE_XS)
        caption = caption or label(role="caption")
        row.addWidget(caption)
        row.addStretch(1)
        segmented = segments(values, choose)
        row.addWidget(segmented)
        self.content.addLayout(row)
        return caption, segmented

    def switch_row(self, on_toggle: Callable[[bool], None]) -> tuple[QLabel, SwitchButton]:
        """A caption on the left and a Fluent switch on the right; `on_toggle` gets the new value on a user change."""
        row = QHBoxLayout()
        row.setSpacing(theme.SPACE_XS)
        caption = label(role="caption")
        switch = SwitchButton(self)
        switch.setCursor(Qt.CursorShape.PointingHandCursor)
        switch.checkedChanged.connect(on_toggle)
        row.addWidget(caption)
        row.addStretch(1)
        row.addWidget(switch)
        self.content.addLayout(row)
        return caption, switch

    def slider_row(self, bounds: tuple[int, int], choose: Callable[[int], None]) -> tuple[QLabel, QLabel, PageSlider]:
        header = QHBoxLayout()
        caption, value = label(role="caption"), label(role="caption")
        header.addWidget(caption)
        header.addStretch(1)
        header.addWidget(value)
        slider = PageSlider(choose)
        slider.setRange(*bounds)
        slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.content.addLayout(header)
        self.content.addWidget(slider)
        return caption, value, slider


def segment(segmented: SegmentedWidget, value: Any) -> Any:
    """The segment item of one value: set its text, enable it, or hover it."""
    return segmented.widget(str(value))


def select_segment(segmented: SegmentedWidget, value: Any) -> None:
    segmented.setCurrentItem(str(value))


def set_switch(switch: SwitchButton, value: bool | None, enabled: bool) -> None:
    """Show `value` on a switch without reporting it back; `None` (unknown) shows it off and disabled."""
    with QSignalBlocker(switch):
        switch.setChecked(bool(value))
    switch.setEnabled(enabled and value is not None)


def tone_pixmap(tone: str, size: int = theme.GLYPH_COLUMN_WIDTH) -> QPixmap:
    """The shape of a tone: a Fluent icon, or for `off` an outlined ring in the muted color."""
    if tone in TONE_ICONS:
        return TONE_ICONS[tone].icon().pixmap(size, size)
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor(current_palette()["muted"]), 1.5))
    painter.drawEllipse(QRectF(2, 2, size - 4, size - 4))
    painter.end()
    return pixmap


class Row(QWidget):
    """A tone icon in a fixed column, a name, and a detail (right-aligned, or right after the name).

    Both texts are cut with an ellipsis to the width the row really has, again on every resize; tooltips hold the full
    text. Until its first layout the row has no width of its own, so it keeps the whole text.
    """

    def __init__(self, *, role: str | None = None, detail_right: bool = True) -> None:
        super().__init__()
        self.layout_ = QHBoxLayout(self)
        self.layout_.setContentsMargins(0, 0, 0, 0)
        self.layout_.setSpacing(theme.SPACE_S)
        self.glyph = QLabel()
        self.glyph.setFixedWidth(theme.GLYPH_COLUMN_WIDTH)
        self.glyph.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.text = label(role=role)
        self.detail = label(role="caption")
        self._full = ("", "")
        self._laid_out = False
        for cut in (self.text, self.detail):
            cut.setMinimumWidth(1)  # the text never keeps the window from getting narrower
        self.layout_.addWidget(self.glyph)
        self.layout_.addWidget(self.text)
        if detail_right:
            self.layout_.addStretch(1)
            self.layout_.addWidget(self.detail)
        else:
            self.layout_.addWidget(self.detail)
            self.layout_.addStretch(1)
        self._action: Callable[[], None] | None = None

    def set_action(self, action: Callable[[], None] | None) -> None:
        """Make the whole row a button: a left click, Enter or Space runs `action`, and Tab reaches it."""
        self._action = action
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus if action else Qt.FocusPolicy.NoFocus)
        self.setAccessibleName(" ".join(filter(None, self._full)) if action else "")
        self.setCursor(Qt.CursorShape.PointingHandCursor if action else Qt.CursorShape.ArrowCursor)

    def mousePressEvent(self, event: Any) -> None:
        if self._action is not None and event.button() == Qt.MouseButton.LeftButton:
            self._action()
            event.accept()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        if self._action is not None and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self._action()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().paintEvent(event)
        if self.hasFocus():
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor(current_palette()["blue"]), theme.FOCUS_WIDTH))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), theme.SPACE_XS, theme.SPACE_XS)
            painter.end()

    def show_state(self, tone: str, text: str, detail: str = "") -> None:
        """Show a tone, its state word, and a detail."""
        self.glyph.setPixmap(tone_pixmap(tone))
        self.glyph.setProperty("tone", tone)
        self.glyph.setAccessibleName(text)
        self._full = (text, detail)
        self.fit()

    def show_detail(self, detail: str) -> None:
        self._full = (self._full[0], detail)
        self.fit()

    def resizeEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        self._laid_out = True
        super().resizeEvent(event)
        self.fit()

    def fit(self) -> None:
        """Cut the texts to the room: the state word comes first, so the detail gets what the state leaves."""
        text, detail = self._full
        room = self.room() if self._laid_out else theme.NO_LIMIT
        show_elided(self.text, text, room - self._detail_reserve(detail, room))
        shown = self.text.fontMetrics().horizontalAdvance(self.text.text())
        show_elided(self.detail, detail, room - shown - theme.SPACE_S)

    def room(self) -> int:
        """The width the text and the detail share: the row less its glyph column and the buttons added to it."""
        items = (self.layout_.itemAt(index).widget() for index in range(self.layout_.count()))
        used = sum(item.sizeHint().width() + theme.SPACE_S for item in items
                   if item is not None and item not in (self.glyph, self.text, self.detail) and not item.isHidden())
        return self.width() - theme.GLYPH_COLUMN_WIDTH - theme.SPACE_S - used

    def _detail_reserve(self, detail: str, room: int) -> int:
        """The room a non-empty detail keeps back from a long name: its own width, at most half the row."""
        if not detail:
            return 0
        natural = self.detail.fontMetrics().horizontalAdvance(detail)
        return min(natural, room // 2) + theme.SPACE_S


class Spinner:
    """Turns the `wait` icon a quarter each frame while something runs; a hidden label is left alone."""

    def __init__(self, glyph: QLabel) -> None:
        self.glyph = glyph
        self.frame = 0
        self.timer = QTimer(glyph, interval=theme.SPINNER_MS, timeout=self.tick)

    @property
    def running(self) -> bool:
        return self.timer.isActive()

    def start(self) -> None:
        if not self.timer.isActive():
            self.timer.start()
        self.tick()

    def stop(self) -> None:
        self.timer.stop()

    def tick(self) -> None:
        if not self.glyph.isVisible() and self.frame:  # hidden after it has run: leave it alone
            return
        self.glyph.setPixmap(arc_pixmap(self.frame))
        self.frame += 1


def arc_pixmap(frame: int, size: int = theme.GLYPH_COLUMN_WIDTH) -> QPixmap:
    """A quarter arc turned to the frame's quarter turn: the busy indicator in the `wait` color."""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor(current_palette()["amber"]), 2))
    painter.drawArc(QRectF(2, 2, size - 4, size - 4), (frame % 4) * 90 * 16, 90 * 16)
    painter.end()
    return pixmap


def show_elided(widget: QLabel, text: str, width: int, tooltip: str = "") -> None:
    """One line of at most `width` px, cut with an ellipsis; the tooltip holds the full detail."""
    widget.setText(widget.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, width))
    widget.setToolTip(tooltip or (text if widget.text() != text else ""))


class ElidedLabel(QLabel):
    """A caption that fills its line and is cut to it, again on every resize; the tooltip holds the full detail."""

    def __init__(self) -> None:
        super().__init__()
        self.setProperty("role", "caption")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._full = ("", "")
        self._laid_out = False

    def show_text(self, text: str, tooltip: str = "") -> None:
        self._full = (text, tooltip)
        show_elided(self, text, self.contentsRect().width() if self._laid_out else theme.NO_LIMIT, tooltip)

    def resizeEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        self._laid_out = True
        super().resizeEvent(event)
        self.show_text(*self._full)


class UsageRow(QWidget):
    """A child's status Row with a short line under its name, shown only while an AI client uses it."""

    def __init__(self) -> None:
        super().__init__()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.row = Row()
        self.usage = ElidedLabel()
        # Starts under the name, past the glyph column and the row spacing.
        self.usage.setContentsMargins(theme.GLYPH_COLUMN_WIDTH + theme.SPACE_S, 0, 0, 0)
        self.usage.hide()
        column.addWidget(self.row)
        column.addWidget(self.usage)

    def show_usage(self, text: str, tooltip: str, role: str) -> None:
        """Show `text` on one line with `tooltip` as the detail; an empty text hides the line and its space."""
        if not text:
            self.usage.hide()
            return
        set_props(self.usage, role=role)
        self.usage.show_text(text, tooltip)
        self.usage.show()


class FadingLog(QWidget):
    """A rolling log of at most theme.LOG_ROWS one-line rows: newest on top, older rows slide down and fade.

    Rows are positioned by hand, so native movement cannot fight a layout. The height stays that of
    LOG_ROWS rows, so a card does not grow or shrink as lines arrive.
    """

    def __init__(self, indent: int = 0) -> None:
        super().__init__()
        self.indent = indent
        self.keys: tuple = ()
        self.rows: list[ElidedLabel] = []
        self.animations: list[QPropertyAnimation] = []
        self._shown: tuple | None = None
        self.setFixedHeight(self.row_height() * theme.LOG_ROWS)
        self.hide()

    def row_height(self) -> int:
        return self.fontMetrics().height() + theme.SPACE_XS

    def show_lines(self, lines: tuple[tuple[Any, str], ...]) -> None:
        """`lines` are `(key, text)`, newest first; a key that moves keeps its row and slides it."""
        lines = tuple(lines)[:theme.LOG_ROWS]
        if lines == self._shown:
            return
        self._shown = lines
        positions = dict(zip(self.keys, (row.pos() for row in self.rows), strict=False))
        self._clear()
        self.keys = tuple(key for key, _text in lines)
        height = self.row_height()
        for index, (key, text) in enumerate(lines):
            row = self._row(text, index, height)
            if key in positions and positions[key] != row.pos():
                self._slide(row, positions[key])
            self.rows.append(row)
        self.setVisible(bool(lines))

    def _clear(self) -> None:
        for animation in self.animations:
            animation.stop()
            animation.deleteLater()
        self.animations = []
        for row in self.rows:
            row.hide()
            row.deleteLater()
        self.rows = []

    def _slide(self, row: QLabel, start: Any) -> None:
        animation = QPropertyAnimation(row, b"pos", self)
        animation.setDuration(theme.SPINNER_MS)
        animation.setStartValue(start)
        animation.setEndValue(row.pos())
        animation.start()
        self.animations.append(animation)

    def resizeEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().resizeEvent(event)
        for row in self.rows:  # the width only: a row may be sliding
            row.resize(self.width() - self.indent, row.height())

    def _row(self, text: str, index: int, height: int) -> ElidedLabel:
        row = ElidedLabel()
        row.setParent(self)
        row.setGeometry(self.indent, index * height, self.width() - self.indent, height)
        row.show_text(text)
        opacity = QGraphicsOpacityEffect(row)
        opacity.setOpacity(theme.LOG_FADE[index])
        row.setGraphicsEffect(opacity)
        row.show()
        return row


class ProcessingLog(FadingLog):
    """BitNet's processing events as a FadingLog, indented under the BitNet row."""

    def __init__(self) -> None:
        super().__init__(indent=theme.GLYPH_COLUMN_WIDTH + theme.SPACE_S)
        self.events: tuple = ()

    def show_events(self, events: tuple, t: Callable[..., str]) -> None:
        self.events = tuple(events)[:theme.LOG_ROWS]
        self.show_lines(tuple((event.sequence, self._event_text(event, t)) for event in self.events))

    @staticmethod
    def _event_text(event: Any, t: Callable[..., str]) -> str:
        text = t("desktop.processing.line", operation=t(f"desktop.processing.operation.{event.operation}"),
                 state=t(f"desktop.processing.state.{event.state}"))
        if event.source:
            text = t("desktop.processing.sourceLine", text=text, source=t(f"desktop.processing.source.{event.source}"))
        if event.server_id:
            text += " · " + event.server_id
        if event.tool_name:
            text += " · " + event.tool_name
        return text


def dot_icon(color: str, size: int = theme.ICON_SIZE, *, square: bool = False) -> QIcon:
    """An antialiased filled circle on a transparent square; `square` is the smaller, square sign of a Stop button."""
    inset, radius = (size / 5, size / 8) if square else (1, size / 2)
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    painter.drawRoundedRect(QRectF(inset, inset, size - 2 * inset, size - 2 * inset), radius, radius)
    painter.end()
    return QIcon(pixmap)
