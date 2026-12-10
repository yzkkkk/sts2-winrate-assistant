"""Win32 helpers for window tracking, topmost layering, and click-through HUD."""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
dwmapi = ctypes.windll.dwmapi

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080

HWND_TOPMOST = -1
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010

DWMWA_CLOAKED = 14
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_ROUND = 2

VK_F8 = 0x77
VK_F9 = 0x78

_PREV_KEY_DOWN: dict[int, bool] = {}

GAME_EXACT_TITLES = {
    "Slay the Spire 2",
    "Slay the Spire II",
    "杀戮尖塔2",
    "杀戮尖塔 2",
    "Slay the Spire",
}


def _is_window_cloaked(hwnd: int) -> bool:
    cloaked = ctypes.c_int(0)
    res = dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
    return res == 0 and cloaked.value != 0


def find_sts_window_info(exclude_pid: int | None = None) -> tuple[int, tuple[int, int, int, int]] | None:
    """Return (hwnd, (left, top, right, bottom)) of Slay the Spire 2 window if visible, else None."""
    if exclude_pid is None:
        exclude_pid = os.getpid()

    found: list[tuple[int, tuple[int, int, int, int]]] = []
    EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True

        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == exclude_pid:
            return True

        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()

        if title in GAME_EXACT_TITLES or title.startswith("Slay the Spire 2"):
            if _is_window_cloaked(hwnd):
                return True
            rect = wintypes.RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                w = rect.right - rect.left
                h = rect.bottom - rect.top
                if w >= 640 and h >= 400 and rect.left > -10000 and rect.top > -10000:
                    found.append((hwnd, (rect.left, rect.top, rect.right, rect.bottom)))
                    return False
        return True

    user32.EnumWindows(EnumWindowsProc(_cb), 0)
    return found[0] if found else None


def find_sts_window_rect(exclude_pid: int | None = None) -> tuple[int, int, int, int] | None:
    """Return (left, top, right, bottom) of Slay the Spire 2 window if visible, else None."""
    info = find_sts_window_info(exclude_pid=exclude_pid)
    return info[1] if info else None


def set_click_through(hwnd: int, enabled: bool) -> None:
    """Toggle WS_EX_TRANSPARENT so mouse clicks pass through to the game underneath."""
    if not hwnd:
        return
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    new_style = style | WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW
    if enabled:
        new_style |= WS_EX_TRANSPARENT
    else:
        new_style &= ~WS_EX_TRANSPARENT
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_style)
    user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)


def apply_apple_window_style(hwnd: int, width: int, height: int, radius: int = 20) -> None:
    """Apply rounded outer corners (DWM + GDI region) for an Apple-style floating HUD."""
    if not hwnd or width <= 0 or height <= 0:
        return
    try:
        pref = ctypes.c_int(DWMWCP_ROUND)
        dwmapi.DwmSetWindowAttribute(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(pref), ctypes.sizeof(pref))
    except Exception:
        pass
    try:
        rgn = gdi32.CreateRoundRectRgn(0, 0, width + 1, height + 1, radius, radius)
        if rgn:
            user32.SetWindowRgn(hwnd, rgn, True)
    except Exception:
        pass


def is_key_newly_pressed(vk_code: int) -> bool:
    """Detect rising edge of physical key press using high-order bit of GetAsyncKeyState."""
    is_down = bool(user32.GetAsyncKeyState(vk_code) & 0x8000)
    was_down = _PREV_KEY_DOWN.get(vk_code, False)
    _PREV_KEY_DOWN[vk_code] = is_down
    return is_down and not was_down
