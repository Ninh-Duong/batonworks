"""The frame of the status window: its pages, the side rail, the breakpoints, full screen, and the remembered place.

One page shows at a time. A narrow window is one column with icon navigation in the Hub card; a wide one has a side
rail. A resize moves cards only when it crosses a breakpoint (theme.WIDE_WIDTH, theme.TWO_COLUMN_WIDTH).
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QEvent, QRect, QSize, Qt
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QListWidgetItem, QVBoxLayout, QWidget
from qfluentwidgets import FluentIcon, ListWidget, ScrollArea, TransparentTogglePushButton, setCustomStyleSheet

from . import theme
from .widgets import Card, label

PAGES = ("overview", "chat", "accounts", "settings")
PAGE_ICONS = {"overview": FluentIcon.HOME, "chat": FluentIcon.CHAT, "accounts": FluentIcon.PEOPLE, "settings": FluentIcon.SETTING}
_NAV_STYLE = f"NavButton {{ text-align: left; padding-left: {theme.SPACE_M + theme.GLYPH_COLUMN_WIDTH + theme.SPACE_M}px; }}"


class NavButton(TransparentTogglePushButton):
    """An entry of the side rail: icon and text from the left edge."""

    def __init__(self, icon: FluentIcon, command: Callable[[], None], *, checkable: bool = True) -> None:
        super().__init__()
        self.setIcon(icon)
        self.setCheckable(checkable)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(lambda _checked=False: command())
        setCustomStyleSheet(self, _NAV_STYLE, _NAV_STYLE)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt override
        return QSize(0, super().minimumSizeHint().height())  # Fluent draws the icon at the left edge for width 0


class RecentChats(QWidget):
    """The chats under the rail's pages while the Chat page shows; a click, or Enter, opens one."""

    def __init__(self, on_chat: Callable[[str], None]) -> None:
        super().__init__()
        self._chats: tuple[tuple[str, str], ...] = ()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, theme.SPACE_M, 0, theme.SPACE_S)
        column.setSpacing(theme.SPACE_XS)
        self.title = label(role="section")
        self.title.setContentsMargins(theme.SPACE_M, 0, 0, 0)
        self.rows = ListWidget()
        self.rows.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for opened in (self.rows.itemClicked, self.rows.itemActivated):
            opened.connect(lambda row: on_chat(row.data(Qt.ItemDataRole.UserRole)))
        column.addWidget(self.title)
        column.addWidget(self.rows, 1)

    def show_chats(self, chats: tuple[tuple[str, str], ...], current: str, enabled: bool) -> None:
        """`chats` are (ID, title), newest first; the list keeps its place while they stay the same."""
        if chats != self._chats:
            self._chats = chats
            self.rows.clear()
            for chat_id, title in chats:
                row = QListWidgetItem(title)
                row.setData(Qt.ItemDataRole.UserRole, chat_id)
                row.setToolTip(title)
                row.setSizeHint(QSize(1, theme.CHAT_ROW_HEIGHT))  # no wider than the list, so a long title is cut
                self.rows.addItem(row)
        self.title.setVisible(bool(chats))
        self.rows.setCurrentRow(next((index for index, (chat_id, _title) in enumerate(chats) if chat_id == current), -1))
        self.rows.setEnabled(enabled)


class NavCard(Card):
    """The side rail's navigation: the pages at the top, the window's own actions at the bottom."""

    def __init__(self, *, on_page: Callable[[str], None], on_compact: Callable[[], None],
                 on_full_screen: Callable[[], None], on_chat: Callable[[str], None]) -> None:
        super().__init__()
        self.content.setContentsMargins(theme.SPACE_XS, theme.SPACE_S, theme.SPACE_XS, theme.SPACE_S)
        self.pages = {name: NavButton(PAGE_ICONS[name], lambda chosen=name: on_page(chosen)) for name in PAGES}
        self.compact_button = NavButton(FluentIcon.MINIMIZE, on_compact, checkable=False)
        self.full_screen_button = NavButton(FluentIcon.FULL_SCREEN, on_full_screen, checkable=False)
        for entry in self.pages.values():
            self.content.addWidget(entry)
        self.chats = RecentChats(on_chat)
        self.content.addWidget(self.chats, 1000)
        self.content.addStretch(1)
        self.content.addWidget(self.compact_button)
        self.content.addWidget(self.full_screen_button)


class ScrollPage(ScrollArea):
    """A page that scrolls on its own; `card` is as wide as the page, up to theme.FORM_WIDTH."""

    def __init__(self, card: QWidget | None = None) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("page")
        self.row = QHBoxLayout(body)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(theme.SPACE_M)
        self.setWidget(body)
        # Not enableTransparentBackground(): its rule for the body also takes the fill of every card in it.
        self.setStyleSheet("QScrollArea, QWidget#page { background: transparent; border: none; }")
        if card is not None:
            card.setMaximumWidth(theme.FORM_WIDTH)
            self.add_column(1000).insertWidget(0, card)
            self.row.addStretch(1)  # takes what the card may not use; a narrow page is all card

    def add_column(self, stretch: int) -> QVBoxLayout:
        column = QVBoxLayout()
        column.setSpacing(theme.SPACE_M)
        column.addStretch(1)
        self.row.addLayout(column, stretch)
        return column


class OverviewPage(ScrollPage):
    """The overview cards in one column, or in two of the same width."""

    def __init__(self, left: tuple[Card, ...], right: tuple[Card, ...], stacked: tuple[Card, ...]) -> None:
        super().__init__()
        self.arrangements = {1: (stacked, ()), 2: (left, right)}
        self.columns = (self.add_column(1), self.add_column(0))

    def set_columns(self, count: int) -> None:
        for card in self.arrangements[1][0]:
            for column in self.columns:
                column.removeWidget(card)
        for column, cards in zip(self.columns, self.arrangements[count], strict=True):
            for card in cards:
                column.insertWidget(column.count() - 1, card)  # before the stretch at the bottom
        self.row.setStretch(1, count - 1)


def fit_rect(saved: QRect | None, screens: list[QRect]) -> QRect:
    """Where the window opens: `saved` moved and shrunk onto the screen it overlaps most, else centered on the first.

    Rects are the window without its frame, so the title bar's height is kept free above it.
    """
    def overlap(screen: QRect) -> int:
        common = screen.intersected(saved)
        return common.width() * common.height() if common.isValid() else 0

    screen = max(screens, key=overlap) if saved is not None else screens[0]
    found = saved is not None and overlap(screen) > 0
    area = (screen if found else screens[0]).adjusted(0, theme.TITLE_BAR_HEIGHT, 0, 0)
    rect = QRect(saved) if found else QRect(0, 0, *theme.FIRST_SIZE)
    rect.setSize(rect.size().expandedTo(QSize(*theme.MINIMUM_SIZE)).boundedTo(area.size()))
    if not found:
        rect.moveCenter(area.center())
    rect.moveLeft(max(area.left(), min(rect.left(), area.right() + 1 - rect.width())))
    rect.moveTop(max(area.top(), min(rect.top(), area.bottom() + 1 - rect.height())))
    return rect


class ShellMixin:
    """Pages, breakpoints, full screen, and the remembered place of StatusWindow."""

    def _add_shortcuts(self) -> None:
        QShortcut(QKeySequence("F11"), self, self.toggle_full_screen)
        QShortcut(QKeySequence("Esc"), self, self.leave_full_screen)
        for number, name in enumerate(PAGES, 1):
            QShortcut(QKeySequence(f"Ctrl+{number}"), self, lambda chosen=name: self.show_page(chosen))

    # Pages

    def show_page(self, name: str) -> None:
        """Show one page and mark its entry; a page that reads something reads it again."""
        self.page = name
        self.stack.setCurrentWidget(self.pages[name])
        for key in PAGES:
            self.nav.pages[key].setChecked(key == name)
            self.page_buttons[key].setChecked(key == name)
        self._fit_frame()
        if name == "settings":
            self.load_tab(self.settings.tab)
        elif name == "accounts":
            self.load_accounts()
        elif name == "chat":
            self.load_chat()

    def show_tab(self, name: str) -> None:
        self.show_page("settings")
        self.settings.show_tab(name)

    def _settings_open(self) -> bool:
        return self.page == "settings" and not self.compact

    # Layout

    def _arrange(self, width: int) -> None:
        """Lay the window out for `width`; nothing moves while it stays between two breakpoints."""
        wide, columns = width >= theme.WIDE_WIDTH, 2 if width >= theme.TWO_COLUMN_WIDTH else 1
        if self._arranged == (wide, columns):
            return
        self._arranged = (wide, columns)
        self.grid.removeWidget(self.stack)
        self.grid.addWidget(self.stack, *((0, 1, 3, 1) if wide else (1, 0)))
        self.grid.setColumnStretch(0, 0 if wide else 1)
        self.grid.setColumnStretch(1, 1 if wide else 0)
        for card in (self.hub_card, self.nav, self.action_card):
            card.setMinimumWidth(theme.RAIL_WIDTH if wide else 0)
            card.setMaximumWidth(theme.RAIL_WIDTH if wide else theme.NO_LIMIT)
        self.nav.setVisible(wide)
        for control in (*self.page_buttons.values(), self.compact_button):
            control.setVisible(not wide)
        self._show_waiting()
        self.pages["overview"].set_columns(columns)
        self.hub_row.fit()  # the row lost or gained its buttons

    def _fit_frame(self) -> None:
        """Beside the Chat page a rail that is high enough lists the chats; in one column, what only says that all is well makes
        room for the messages."""
        chat = self.page == "chat"
        quiet = chat and not self._arranged[0] and self._hub_running() and not self.message_key
        self.nav.chats.setVisible(chat and self.height() >= theme.RECENT_CHATS_HEIGHT)
        self.action_card.setVisible(not quiet)
        self.mode_label.setVisible(bool(self.mode_label.text()) and not quiet)

    def _show_waiting(self) -> None:
        """How many runs wait for the user, on the Overview entry."""
        waiting = self.gates_count.text()
        text = self.t("desktop.nav.waiting", count=waiting) if waiting else self.t("desktop.nav.overview")
        self.nav.pages["overview"].setText(text)
        self.page_buttons["overview"].setToolTip(text)
        self.page_buttons["overview"].setAccessibleName(text)
        self.waiting_badge.setText(waiting)
        self.waiting_badge.setVisible(bool(waiting) and not self._arranged[0])
        self.hub_row.fit()

    def resizeEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().resizeEvent(event)
        if not self.compact:
            self._arrange(self.width())
            self._fit_frame()  # not from a card's own resize: a part hidden while the layout runs misplaces the others
            self.save_timer.start()

    # Full screen

    def toggle_full_screen(self) -> None:
        if not self.compact:
            self.setWindowState(self.windowState() ^ Qt.WindowState.WindowFullScreen)

    def leave_full_screen(self) -> None:
        if self.isFullScreen():
            self.toggle_full_screen()

    def changeEvent(self, event: Any) -> None:  # noqa: N802 - Qt override
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self._show_full_screen_button()

    def _show_full_screen_button(self) -> None:
        full = self.isFullScreen()
        self.nav.full_screen_button.setIcon(FluentIcon.BACK_TO_WINDOW if full else FluentIcon.FULL_SCREEN)
        self.nav.full_screen_button.setText(self.t("desktop.fullScreen.off" if full else "desktop.fullScreen.on"))

    # The remembered place

    def _place(self) -> tuple[QRect, bool]:
        """The full window's normal rect and whether it is maximized, also while the mini bar shows."""
        if self.compact:
            return self._full_place
        normal = self.windowState() & (Qt.WindowState.WindowMaximized | Qt.WindowState.WindowFullScreen)
        return self.normalGeometry() if normal else self.geometry(), self.isMaximized()

    def restore_place(self, saved: dict[str, Any], screens: list[QRect] | None = None) -> None:
        """Before the first show: the last size and position on a connected screen, maximized if it was."""
        if screens is None:
            primary = QGuiApplication.primaryScreen()
            others = [screen for screen in QGuiApplication.screens() if screen != primary]
            screens = [screen.availableGeometry() for screen in (primary, *others)]
        rect = saved.get("window_rect")
        self._set_place(fit_rect(QRect(*rect) if rect else None, screens), bool(saved.get("maximized")))

    def _set_place(self, rect: QRect, maximized: bool) -> None:
        self.setGeometry(rect)
        self.setWindowState(Qt.WindowState.WindowMaximized if maximized else Qt.WindowState.WindowNoState)
