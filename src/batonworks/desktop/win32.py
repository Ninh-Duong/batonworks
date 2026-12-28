"""Windows integration of the desktop app: window styling (DWM, acrylic), single instance, theme, screen capture, environment broadcast.

Every function degrades to a harmless default off Windows or on older builds, so the app still runs.
"""
from __future__ import annotations

import ctypes
from collections.abc import Callable
from ctypes import wintypes
from typing import Any

from .constants import APP_USER_MODEL_ID, MUTEX_NAME

ERROR_ALREADY_EXISTS = 183
_PERSONALIZE_KEY = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"

# DwmSetWindowAttribute ids and values.
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWCP_ROUND = 2
# SetWindowCompositionAttribute accent policy: a tinted acrylic blur of what is behind the window.
# Unlike the documented DWMWA_SYSTEMBACKDROP_TYPE backdrop, it stays blurred while the window is
# inactive, which is most of the time for a status window (see docs/desktop-app.md → Glass).
WCA_ACCENT_POLICY = 19
ACCENT_DISABLED = 0
# A light blur without the acrylic luminosity and noise layer (the Clear glass style).
ACCENT_ENABLE_BLURBEHIND = 3
ACCENT_ENABLE_ACRYLICBLURBEHIND = 4
ACCENT_FLAG_GRADIENT_COLOR = 2
SRCCOPY = 0x00CC0020
# Tells running programs (Explorer, which starts new terminals) that the user environment changed.
HWND_BROADCAST = 0xFFFF
WM_SETTINGCHANGE = 0x001A
SMTO_ABORTIFHUNG = 0x0002
BROADCAST_TIMEOUT_MS = 5000


def acquire_single_instance(kernel32: Any = None, last_error: Callable[[], int] | None = None) -> Any:
    """A named mutex held for the app's lifetime; None when another copy already holds it."""
    if kernel32 is None:
        if not hasattr(ctypes, "WinDLL"):
            return True
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        last_error = ctypes.get_last_error
    handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if not handle:
        return True
    return None if last_error() == ERROR_ALREADY_EXISTS else handle


def set_app_id(shell32: Any = None) -> bool:
    """Give the process the installed shortcut's AppUserModelID; False where Windows offers none."""
    if shell32 is None:
        if not hasattr(ctypes, "WinDLL"):
            return False
        shell32 = ctypes.WinDLL("shell32")
    return shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID) == 0


def broadcast_environment_change(user32: Any = None) -> bool:
    """Announce a changed user environment, so programs started afterwards see it; False off Windows or on failure.

    A program that hangs is skipped (SMTO_ABORTIFHUNG), and each one has at most BROADCAST_TIMEOUT_MS to answer.
    """
    if user32 is None:
        if not hasattr(ctypes, "WinDLL"):
            return False
        user32 = ctypes.WinDLL("user32")
        user32.SendMessageTimeoutW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPCWSTR,
                                               wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t))
        user32.SendMessageTimeoutW.restype = ctypes.c_size_t
    result = ctypes.c_size_t()
    sent = user32.SendMessageTimeoutW(HWND_BROADCAST, WM_SETTINGCHANGE, 0, "Environment", SMTO_ABORTIFHUNG,
                                      BROADCAST_TIMEOUT_MS, ctypes.byref(result))
    return bool(sent)


def system_theme(read_value: Callable[[], int] | None = None) -> str:
    """`dark` when Windows apps use the dark theme, else `light` (also off Windows)."""
    if read_value is None:
        read_value = _apps_use_light_theme
    try:
        return "light" if read_value() else "dark"
    except (OSError, ImportError):  # no such key, or no winreg off Windows
        return "light"


def _apps_use_light_theme() -> int:
    import winreg  # Windows only; system_theme answers `light` for the ImportError off Windows

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _PERSONALIZE_KEY) as key:
        return int(winreg.QueryValueEx(key, "AppsUseLightTheme")[0])


def _dwm() -> Any:
    dwm = ctypes.WinDLL("dwmapi")
    dwm.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    dwm.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    return dwm


def set_window_attribute(hwnd: int, attribute: int, value: int, dwm: Any = None) -> bool:
    try:
        dwm = dwm or _dwm()
    except (AttributeError, OSError):
        return False
    data = ctypes.c_int(value)
    return dwm.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(data), ctypes.sizeof(data)) == 0


class _AccentPolicy(ctypes.Structure):
    _fields_ = [("state", ctypes.c_int), ("flags", ctypes.c_int), ("gradient_color", ctypes.c_uint), ("animation_id", ctypes.c_int)]


class _CompositionData(ctypes.Structure):
    _fields_ = [("attribute", ctypes.c_int), ("data", ctypes.c_void_p), ("size", ctypes.c_size_t)]


def set_acrylic(hwnd: int, tint: int, state: int = ACCENT_ENABLE_ACRYLICBLURBEHIND, user32: Any = None) -> bool:
    """Blur what is behind the window under an AABBGGRR tint (or remove the blur with ACCENT_DISABLED).

    False when Windows does not offer it.
    """
    try:
        user32 = user32 or ctypes.WinDLL("user32")
        apply = user32.SetWindowCompositionAttribute
    except (AttributeError, OSError):
        return False
    accent = _AccentPolicy(state, ACCENT_FLAG_GRADIENT_COLOR, tint, 0)
    data = _CompositionData(WCA_ACCENT_POLICY, ctypes.cast(ctypes.pointer(accent), ctypes.c_void_p), ctypes.sizeof(accent))
    return bool(apply(wintypes.HWND(hwnd), ctypes.byref(data)))


def style_window(
    hwnd: int,
    dark: bool,
    tint: int,
    glass: bool = True,
    set_attribute: Callable[[int, int, int], bool] = set_window_attribute,
    set_backdrop: Callable[[int, int, int], bool] = set_acrylic,
    clear: bool = False,
) -> bool:
    """Dark or light title bar, rounded corners, and the blurred backdrop. True when the backdrop is on.

    `clear` uses the light blur instead of acrylic. With `glass` False, a blur applied earlier is
    removed and the result is False.
    """
    set_attribute(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, 1 if dark else 0)
    set_attribute(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND)
    if not glass:
        set_backdrop(hwnd, tint, ACCENT_DISABLED)
        return False
    return set_backdrop(hwnd, tint, ACCENT_ENABLE_BLURBEHIND if clear else ACCENT_ENABLE_ACRYLICBLURBEHIND)


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    """The visible window bounds on screen (without the invisible resize border)."""
    rect = wintypes.RECT()
    dwm = _dwm()
    if dwm.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(rect), ctypes.sizeof(rect)) != 0:
        ctypes.WinDLL("user32").GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect))
    return rect.left, rect.top, rect.right, rect.bottom


class _BitmapInfoHeader(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
    ]


def _gdi() -> tuple[Any, Any]:
    user32, gdi32 = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
    handle = ctypes.c_void_p
    user32.GetDC.restype, user32.GetDC.argtypes = handle, [handle]
    user32.ReleaseDC.argtypes = [handle, handle]
    gdi32.CreateCompatibleDC.restype, gdi32.CreateCompatibleDC.argtypes = handle, [handle]
    gdi32.CreateCompatibleBitmap.restype = handle
    gdi32.CreateCompatibleBitmap.argtypes = [handle, ctypes.c_int, ctypes.c_int]
    gdi32.SelectObject.restype, gdi32.SelectObject.argtypes = handle, [handle, handle]
    gdi32.BitBlt.argtypes = [handle, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, handle, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
    gdi32.GetDIBits.argtypes = [handle, handle, wintypes.UINT, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
    gdi32.DeleteObject.argtypes = [handle]
    gdi32.DeleteDC.argtypes = [handle]
    return user32, gdi32


def capture_screen(rect: tuple[int, int, int, int]) -> tuple[int, int, bytes]:
    """Top-down BGRA pixels of a screen area, as composed by DWM (so the backdrop blur is included)."""
    left, top, right, bottom = rect
    width, height = right - left, bottom - top
    user32, gdi32 = _gdi()
    screen = user32.GetDC(None)
    memory = gdi32.CreateCompatibleDC(screen)
    bitmap = gdi32.CreateCompatibleBitmap(screen, width, height)
    previous = gdi32.SelectObject(memory, bitmap)
    try:
        gdi32.BitBlt(memory, 0, 0, width, height, screen, left, top, SRCCOPY)
        header = _BitmapInfoHeader(ctypes.sizeof(_BitmapInfoHeader), width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        pixels = ctypes.create_string_buffer(width * height * 4)
        gdi32.GetDIBits(memory, bitmap, 0, height, pixels, ctypes.byref(header), 0)
        return width, height, pixels.raw
    finally:
        gdi32.SelectObject(memory, previous)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(memory)
        user32.ReleaseDC(None, screen)


# The system-wide key of the Chat page
WM_HOTKEY, CHAT_HOTKEY_ID = 0x0312, 1
_MOD_ALT, _MOD_CONTROL, _MOD_NOREPEAT = 0x1, 0x2, 0x4000


def register_chat_hotkey(user32: Any = None) -> bool:
    """Ctrl+Alt+B for this thread, wherever the user is; False when another program holds it, or off Windows."""
    if user32 is None:
        if not hasattr(ctypes, "WinDLL"):
            return False
        user32 = ctypes.WinDLL("user32")
    # No window: the mini bar and the full window are different native windows. Windows frees the key with the thread.
    return bool(user32.RegisterHotKey(None, CHAT_HOTKEY_ID, _MOD_CONTROL | _MOD_ALT | _MOD_NOREPEAT, ord("B")))


# Encryption for the Windows user (DPAPI). The Hub has its own copy (core/security/dpapi.py), which the app cannot import.


class _DataBlob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]


def _dpapi(name: str, data: bytes) -> bytes:
    if not hasattr(ctypes, "WinDLL"):
        raise OSError("DPAPI requires Windows")
    call = getattr(ctypes.WinDLL("crypt32", use_last_error=True), name)
    blob = ctypes.POINTER(_DataBlob)
    call.argtypes = [blob, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, blob]
    free = ctypes.WinDLL("kernel32").LocalFree
    free.argtypes = [ctypes.c_void_p]
    source, result = _DataBlob(len(data), ctypes.create_string_buffer(data, len(data))), _DataBlob()
    if not call(ctypes.byref(source), None, None, None, None, 0, ctypes.byref(result)):
        raise OSError(f"{name} failed ({ctypes.get_last_error()})")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        free(result.data)


def protect_data(data: bytes) -> bytes:
    """Encrypt so that only this Windows user can read it. Raises OSError off Windows or on failure."""
    return _dpapi("CryptProtectData", data)


def unprotect_data(data: bytes) -> bytes:
    return _dpapi("CryptUnprotectData", data)
