from __future__ import annotations

import ctypes

# Windows Extended Style flags for click-through transparent overlay
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOPMOST = 0x00000008

LWA_COLORKEY = 0x00000001
WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011

VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12   # Alt modifier
VK_SNAPSHOT = 0x2C
VK_0 = 0x30
VK_1 = 0x31
VK_2 = 0x32
VK_3 = 0x33
VK_4 = 0x34
VK_A = 0x41
VK_S = 0x53
VK_X = 0x58
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_F1 = 0x70
VK_F2 = 0x71
VK_F3 = 0x72
VK_F4 = 0x73
VK_F5 = 0x74
VK_F6 = 0x75
VK_F7 = 0x76
VK_F8 = 0x77
VK_F9 = 0x78
VK_F10 = 0x79
VK_F11 = 0x7A
VK_F12 = 0x7B

_SCREENSHOT_FG_KEYWORDS = (
    "snipping tool",
    "screenclipping",
    "sharex",
    "lightshot",
    "greenshot",
    "screen sketch",
)

_user32 = ctypes.WinDLL("user32", use_last_error=True)


def is_key_down(vk: int) -> bool:
    """Return True if the specified Win32 virtual key is currently pressed."""
    return bool(_user32.GetAsyncKeyState(vk) & 0x8000)


def is_screenshot_hotkey_down() -> bool:
    """Return True if PrtSc or Win+Shift+S is currently pressed."""
    if is_key_down(VK_SNAPSHOT):
        return True
    win_down = is_key_down(VK_LWIN) or is_key_down(VK_RWIN)
    return win_down and is_key_down(VK_SHIFT) and is_key_down(VK_S)


def is_screenshot_foreground_window() -> bool:
    """Return True when the active foreground window belongs to a screenshot/snipping tool."""
    fg = _user32.GetForegroundWindow()
    if not fg:
        return False
    buf = ctypes.create_unicode_buffer(128)
    _user32.GetWindowTextW(fg, buf, 128)
    cls_buf = ctypes.create_unicode_buffer(128)
    _user32.GetClassNameW(fg, cls_buf, 128)
    hay = f"{buf.value.lower()} {cls_buf.value.lower()}"
    return any(kw in hay for kw in _SCREENSHOT_FG_KEYWORDS)


def set_window_capture_excluded(hwnd: int, exclude: bool) -> int:
    """Set Win32 display affinity (`WDA_EXCLUDEFROMCAPTURE` vs `WDA_NONE`). Returns non-zero on success."""
    mode = WDA_EXCLUDEFROMCAPTURE if exclude else WDA_NONE
    return int(_user32.SetWindowDisplayAffinity(hwnd, mode))


def apply_overlay_win32_styles(hwnd: int, colorkey_ref: int) -> int:
    """Configure click-through topmost chroma-keyed extended window styles. Returns LWA result."""
    ex_style = _user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    ex_style |= WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOPMOST
    _user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex_style)
    return int(_user32.SetLayeredWindowAttributes(hwnd, colorkey_ref, 0, LWA_COLORKEY))
