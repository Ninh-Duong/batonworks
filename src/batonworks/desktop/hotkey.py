"""The system-wide key that opens the Chat page (Ctrl+Alt+B). It works only while the app runs."""
from __future__ import annotations

from collections.abc import Callable
from ctypes import wintypes
from typing import Any

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication

from . import win32


class Hotkey(QAbstractNativeEventFilter):
    """Calls `pressed` on the Qt thread; `active` is False when another program already uses the key."""

    def __init__(self, pressed: Callable[[], None]) -> None:
        super().__init__()
        self._pressed = pressed
        self.active = win32.register_chat_hotkey()
        if self.active:
            QCoreApplication.instance().installNativeEventFilter(self)

    def nativeEventFilter(self, _kind: Any, message: Any) -> tuple[bool, int]:  # noqa: N802 - Qt override
        event = wintypes.MSG.from_address(int(message))
        if event.message == win32.WM_HOTKEY and event.wParam == win32.CHAT_HOTKEY_ID:
            self._pressed()
            return True, 0
        return False, 0
