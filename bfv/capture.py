from __future__ import annotations

import ctypes
import ctypes.wintypes
import logging
import threading
from dataclasses import dataclass, field

import cv2
import mss
import numpy as np
import win32gui

_log = logging.getLogger(__name__)
_u32 = ctypes.WinDLL("user32", use_last_error=True)


def _window_pid(hwnd: int) -> int:
    pid = ctypes.wintypes.DWORD(0)
    try:
        _u32.GetWindowThreadProcessId(int(hwnd), ctypes.byref(pid))
    except (OSError, ValueError, TypeError):
        return 0
    return int(pid.value)


@dataclass
class CaptureRegion:
    left: int
    top: int
    width: int
    height: int
    window_title: str = ""
    is_roblox: bool = False
    hwnd: int = 0
    pid: int = 0
    all_roblox_pids: list[int] = field(default_factory=list)


def find_roblox_window(preferred_hwnd: int = 0) -> CaptureRegion | None:
    """
    Locate the active visible Roblox client window on Windows.
    Multi-Account Ready:
      1) If a Roblox window is currently focused (GetForegroundWindow), snap to it immediately!
      2) Else if `preferred_hwnd` (the last Roblox window you interacted with) is still visible, stay pinned to it!
      3) Else pick the primary visible Roblox window.
    """
    found: list[tuple[int, int, CaptureRegion]] = []
    try:
        fg_hwnd = int(win32gui.GetForegroundWindow() or 0)
    except Exception as exc:
        _log.debug("GetForegroundWindow failed: %s", exc)
        fg_hwnd = 0

    def enum_cb(hwnd: int, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        if win32gui.IsIconic(hwnd):
            return
        title = win32gui.GetWindowText(hwnd) or ""
        t_low = title.strip().lower()
        if "roblox" not in t_low:
            return
        # Ignore browser tabs or studio/account-manager titles when exact 'Roblox' client is open,
        # while still supporting Bloxstrap/RAM renamed RobloxPlayerBeta windows
        try:
            cls_name = (win32gui.GetClassName(hwnd) or "").lower()
        except Exception:
            cls_name = ""
        is_game_cls = cls_name in {"windowsforms10.window.8.app.0.141b42a_r9_ad1", "robloxwindow", "applicationframewindow"} or "chrome" not in cls_name
        if not is_game_cls and t_low != "roblox":
            return
        try:
            rect = win32gui.GetClientRect(hwnd)
            pt = win32gui.ClientToScreen(hwnd, (0, 0))
            left, top = pt[0], pt[1]
            width, height = rect[2] - rect[0], rect[3] - rect[1]
        except Exception:
            return
        if width < 250 or height < 200:
            return
        pid = _window_pid(hwnd)
        if int(hwnd) == fg_hwnd:
            focus_rank = 0
        elif preferred_hwnd and int(hwnd) == int(preferred_hwnd):
            focus_rank = 1
        else:
            focus_rank = 2
        title_rank = 0 if t_low == "roblox" else 1
        found.append(
            (
                focus_rank,
                title_rank,
                CaptureRegion(left, top, width, height, title, True, hwnd=int(hwnd), pid=pid),
            )
        )

    try:
        win32gui.EnumWindows(enum_cb, None)
    except Exception:
        return None

    if not found:
        return None
    all_pids = sorted({item[2].pid for item in found if item[2].pid > 0})
    found.sort(key=lambda x: (x[0], x[1], -(x[2].width * x[2].height)))
    winner = found[0][2]
    winner.all_roblox_pids = all_pids
    return winner


def primary_screen_region(sct=None) -> CaptureRegion:
    if sct is not None:
        mon = sct.monitors[1]
        return CaptureRegion(
            left=int(mon["left"]),
            top=int(mon["top"]),
            width=int(mon["width"]),
            height=int(mon["height"]),
            window_title="Primary Screen",
            is_roblox=False,
        )
    with mss.MSS() as tmp_sct:
        mon = tmp_sct.monitors[1]
        return CaptureRegion(
            left=int(mon["left"]),
            top=int(mon["top"]),
            width=int(mon["width"]),
            height=int(mon["height"]),
            window_title="Primary Screen",
            is_roblox=False,
        )


class LiveScreenCapturer:
    """High-speed Windows screen capturer (DirectX dxcam primary, persistent mss fallback)."""

    def __init__(self, target_fps: int = 15) -> None:
        self.target_fps = max(5, min(60, target_fps))
        self.roblox_only = True
        self._dxcam = None
        self.dxcam_ok = False
        self._tls = threading.local()
        self.last_error: str = ""
        self._last_roblox_hwnd: int = 0
        self._init_dxcam()

    def _init_dxcam(self) -> None:
        try:
            import dxcam  # type: ignore

            # Use native BGRA (skips dxcam's slow 40ms 4K BGRA->BGR conversion!)
            cam = dxcam.create(output_color="BGRA")
            if cam is not None:
                self._dxcam = cam
                self.dxcam_ok = True
        except Exception as e:
            self._dxcam = None
            self.dxcam_ok = False
            self.last_error = f"dxcam_init:{e}"

    @staticmethod
    def _compact_bgra_to_bgr(arr: np.ndarray, max_width: int = 1920) -> np.ndarray:
        """Ultra-fast SIMD 4K->1080p downscale BEFORE BGRA->BGR (~4.5ms instead of 43ms!)."""
        h, w = arr.shape[:2]
        if w > max_width:
            scale = max_width / float(w)
            nh = max(1, int(round(h * scale)))
            resized = cv2.resize(arr, (max_width, nh), interpolation=cv2.INTER_AREA)
            return cv2.cvtColor(resized, cv2.COLOR_BGRA2BGR)
        return cv2.cvtColor(arr, cv2.COLOR_BGRA2BGR)

    def _get_mss(self):
        sct = getattr(self._tls, "sct", None)
        if sct is None:
            sct = mss.MSS()
            self._tls.sct = sct
        return sct

    def get_region(self) -> CaptureRegion | None:
        r_win = find_roblox_window(preferred_hwnd=self._last_roblox_hwnd)
        if r_win is not None and r_win.hwnd:
            self._last_roblox_hwnd = r_win.hwnd
        if self.roblox_only:
            return r_win
        scr = primary_screen_region(self._get_mss())
        if r_win is not None:
            scr.hwnd = r_win.hwnd
            scr.pid = r_win.pid
            scr.all_roblox_pids = r_win.all_roblox_pids
        return scr

    def grab_with_info(
        self, region: CaptureRegion, allow_mss_on_unchanged: bool = False
    ) -> tuple[np.ndarray | None, str]:
        """Grab frame and return (frame_bgr_or_None, backend_tag)."""
        if region.width <= 0 or region.height <= 0:
            return None, "invalid_region"

        # 1. Fast DirectX GPU capture (Desktop Duplication)
        # Note: dxcam.grab() returns None when GPU screen pixels didn't change at all!
        if self.dxcam_ok and self._dxcam is not None and region.left >= 0 and region.top >= 0:
            try:
                box = (
                    region.left,
                    region.top,
                    region.left + region.width,
                    region.top + region.height,
                )
                frame = self._dxcam.grab(region=box)
                if frame is not None and frame.size > 0:
                    return self._compact_bgra_to_bgr(frame), "dxcam"
                if not allow_mss_on_unchanged:
                    return None, "dxcam_unchanged"
            except Exception as e:
                self.last_error = f"dxcam_grab:{e}"

        # 2. Persistent mss fallback
        try:
            sct = self._get_mss()
            mon = {
                "left": region.left,
                "top": region.top,
                "width": region.width,
                "height": region.height,
            }
            raw = sct.grab(mon)
            arr = np.asarray(raw, dtype=np.uint8)
            return self._compact_bgra_to_bgr(arr), "mss"
        except Exception as e:
            self.last_error = f"mss_grab:{e}"
            # Reset thread-local mss handle so next attempt gets a fresh DC
            try:
                old = getattr(self._tls, "sct", None)
                if old is not None:
                    old.close()
            except OSError as exc:
                _log.debug("MSS close on reset failed: %s", exc)
            self._tls.sct = None
            return None, "mss_error"

    def grab(self, region: CaptureRegion) -> np.ndarray | None:
        frame, _ = self.grab_with_info(region)
        return frame

    def close(self) -> None:
        if self._dxcam is not None:
            try:
                del self._dxcam
            except (AttributeError, OSError) as exc:
                _log.debug("DXCam cleanup error: %s", exc)
            self._dxcam = None
            self.dxcam_ok = False
        try:
            old = getattr(self._tls, "sct", None)
            if old is not None:
                old.close()
        except OSError as exc:
            _log.debug("MSS close failed: %s", exc)
        self._tls.sct = None
