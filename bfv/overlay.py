from __future__ import annotations

import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFont, QFontMetrics, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from .advisor import TradeAdvice, TradeVerdict
from .capture import CaptureRegion
from .config import DEFAULT_HOTKEYS, format_hotkey_spec, parse_hotkey_spec
from .models import CashBenchmark, DetectedFruit, FrameAnalysis
from .overlay_recorder import OverlayRecorder
from .platform_win32 import (
    GWL_EXSTYLE,
    LWA_COLORKEY,
    VK_0,
    VK_1,
    VK_2,
    VK_3,
    VK_4,
    VK_A,
    VK_CONTROL,
    VK_F1,
    VK_F2,
    VK_F3,
    VK_F4,
    VK_F5,
    VK_F6,
    VK_F7,
    VK_F8,
    VK_F9,
    VK_F10,
    VK_F11,
    VK_F12,
    VK_LWIN,
    VK_MENU,
    VK_RWIN,
    VK_S,
    VK_SHIFT,
    VK_SNAPSHOT,
    VK_X,
    WDA_EXCLUDEFROMCAPTURE,
    WDA_NONE,
    WS_EX_LAYERED,
    WS_EX_NOACTIVATE,
    WS_EX_TOPMOST,
    WS_EX_TRANSPARENT,
    _SCREENSHOT_FG_KEYWORDS,
    _user32,
    apply_overlay_win32_styles,
    is_screenshot_foreground_window,
    is_screenshot_hotkey_down,
    set_window_capture_excluded,
)
from .search_helper import FillQueueSnapshot
from .ui.overlay_panels import (
    COLORKEY_B,
    COLORKEY_G,
    COLORKEY_QCOLOR,
    COLORKEY_R,
    COLORKEY_REF,
    OverlayPanelsMixin,
    _value_color,
    resolve_badge_rect,
)

if TYPE_CHECKING:
    from .trade_ledger import QuotaStatus, ShieldAlert

__all__ = [
    "COLORKEY_B",
    "COLORKEY_G",
    "COLORKEY_QCOLOR",
    "COLORKEY_R",
    "COLORKEY_REF",
    "GWL_EXSTYLE",
    "LWA_COLORKEY",
    "VK_0",
    "VK_1",
    "VK_2",
    "VK_3",
    "VK_4",
    "VK_A",
    "VK_CONTROL",
    "VK_F1",
    "VK_F2",
    "VK_F3",
    "VK_F4",
    "VK_F5",
    "VK_F6",
    "VK_F7",
    "VK_F8",
    "VK_F9",
    "VK_F10",
    "VK_F11",
    "VK_F12",
    "VK_LWIN",
    "VK_MENU",
    "VK_RWIN",
    "VK_S",
    "VK_SHIFT",
    "VK_SNAPSHOT",
    "VK_X",
    "WDA_EXCLUDEFROMCAPTURE",
    "WDA_NONE",
    "WS_EX_LAYERED",
    "WS_EX_NOACTIVATE",
    "WS_EX_TOPMOST",
    "WS_EX_TRANSPARENT",
    "LiveOverlayWindow",
    "OverlayState",
    "_SCREENSHOT_FG_KEYWORDS",
    "_user32",
    "_value_color",
    "resolve_badge_rect",
]


@dataclass
class OverlayState:
    region: CaptureRegion | None = None
    analysis: FrameAnalysis | None = None
    price_mode: str = "physical"      # "physical" or "perm"
    trade_split: bool = False         # Manual F6 Trade Mode
    auto_trade: bool = False          # Auto-detected Trade layout (Left vs Right)
    trade_split_x: float = 0.0        # X split coordinate in frame pixels
    trade_box: tuple[int, int, int, int] | None = None  # Exact TREASURE TRADE window rect
    active_tab: str = ""              # "", "trade", "treasure", "wardrobe", "backpack", "stash", "build"
    roblox_only: bool = True
    visible: bool = True
    sync_status: str = "Syncing..."
    trace_on: bool = False
    inventory_count: int = 0
    inventory_units: int = 0
    inventory_bfv: int = 0
    inventory_unpriced: int = 0
    treasure_scan_status: str = "Partial"
    trade_verdict: TradeVerdict | None = None
    trade_advice: TradeAdvice | None = None
    fill_queue: FillQueueSnapshot | None = None
    shield_alert: ShieldAlert | None = None
    quota_status: QuotaStatus | None = None
    your_ready: bool = False
    their_ready: bool = False
    their_offer_uncertain: bool = False
    upgrade_planner_on: bool = False  # [F2] Standalone Upgrade Planner outside Trade
    account_label: str = ""           # Active Roblox account tag (e.g. '@PlayerOne')
    market_alert: str = ""            # Temporary alert banner when prices move!
    kitsune_bfv: int = 0              # Live Kitsune BFV anchor from PriceCatalog (never hardcoded!)
    anchor_price_egp: float = 95.0    # User-editable Kitsune price in EGP
    usdt_to_egp: float = 55.0         # User-editable USDT -> EGP rate
    show_cash_on_overlay: bool = True
    avoid_roblox_chat: bool = True
    allow_overlay_screenshots: bool = False
    auto_reveal_for_screenshots: bool = True
    overlay_font_scale: float = 1.0   # In-game overlay text multiplier (0.75 .. 1.50)
    goal_step_text: str = ""          # Short live goal step tag (e.g. "Goal: Kitsune • Step 1/3")
    awareness_status: str = ""        # Short TradeAwarenessEngine status line


class LiveOverlayWindow(OverlayPanelsMixin, QWidget):
    """Overlay window with optional system tray support handled by LiveOverlayApp."""
    """Frameless, chroma-key transparent, click-through, capture-excluded overlay."""

    # Default hotkey mapping (key name -> list of (vk, modifiers) tuples)
    DEFAULT_HOTKEY_MAPPING = {
        "select_pattern_1": [(0x31, [])],          # Ctrl+1 would need Ctrl modifier
        "select_pattern_2": [(0x32, [])],
        "select_pattern_3": [(0x33, [])],
        "select_pattern_4": [(0x34, [])],
        "cancel_queue": [(0x30, [VK_CONTROL])],             # Ctrl+0
        "skip_blocked": [(0x58, [VK_CONTROL, VK_SHIFT])],   # Ctrl+Shift+X
        "log_trade": [(0x53, [VK_CONTROL, VK_SHIFT])],      # Ctrl+Shift+S
        "account_menu": [(0x41, [0x12])],          # Alt+A
        "type_next": [(0x70, [])],                 # F1
        "upgrade_plan": [(0x71, [])],              # F2
        "debug_snap": [(0x72, [])],                # F3
        "train_ml": [(0x73, [])],                  # F4
        "reset_inventory": [(0x74, [])],           # F5
        "trade_split": [(0x75, [])],               # F6
        "toggle_source": [(0x76, [])],             # F7
        "toggle_visible": [(0x77, [])],            # F8
        "refresh_prices": [(0x78, [])],            # F9
        "toggle_mode": [(0x79, [])],               # F10
        "toggle_trace": [(0x7A, [])],              # F11
        "quit": [(0x7B, [])],                      # F12
    }

    hotkey_type_next = Signal()
    hotkey_select_pattern = Signal(int)
    hotkey_cancel_queue = Signal()
    hotkey_skip_blocked = Signal()
    hotkey_log_trade = Signal()
    hotkey_account_menu = Signal()
    hotkey_copy_negotiation = Signal()
    hotkey_upgrade_plan = Signal()
    hotkey_debug_snap = Signal()
    hotkey_train_ml = Signal()
    hotkey_reset_inventory = Signal()
    hotkey_trade_split = Signal()
    hotkey_toggle_source = Signal()
    hotkey_toggle_visible = Signal()
    hotkey_refresh_prices = Signal()
    hotkey_toggle_mode = Signal()
    hotkey_toggle_trace = Signal()
    hotkey_quit = Signal()

    def __init__(
        self,
        recorder: OverlayRecorder | None = None,
        frame_provider: Callable[[], np.ndarray | None] | None = None,
    ) -> None:
        super().__init__(None)
        self.state = OverlayState()
        self.recorder = recorder
        self._frame_provider = frame_provider
        self._last_key_state: dict[int, bool] = {}
        self._last_render_sig: tuple | None = None
        self._hide_streak: int = 0
        self._drawn_hud_rect: tuple[int, int, int, int] | None = None
        self._drawn_advisor_rect: tuple[int, int, int, int] | None = None
        self._drawn_badge_rects: list[tuple[int, int, int, int]] = []
        self._snap_scheduled: bool = False
        self.lwa_ok: int = 0
        self.wda_ok: int = 0

        self.setWindowTitle("Blox Fruits Live Values Overlay")
        # IMPORTANT: Do NOT set WA_TranslucentBackground!
        # Windows DWM rejects SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE) on
        # UpdateLayeredWindow (WA_TranslucentBackground) windows with error 8,
        # which would cause our own overlay to be captured and create on/off flicker.
        # Using LWA_COLORKEY gives BOTH 100% transparency AND WDA_EXCLUDEFROMCAPTURE=1!
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)

        # Fonts (scaled dynamically via config overlay_font_scale)
        self._font_scale: float = 1.0
        self._font_badge = QFont("Segoe UI", 10, QFont.Weight.Bold)
        self._font_hud_big = QFont("Segoe UI", 12, QFont.Weight.Bold)
        self._font_hud_small = QFont("Segoe UI", 8, QFont.Weight.Medium)
        self._font_tiny = QFont("Segoe UI", 7, QFont.Weight.Bold)
        self._fm_badge = QFontMetrics(self._font_badge)
        self._fm_hud_big = QFontMetrics(self._font_hud_big)
        self._fm_hud_small = QFontMetrics(self._font_hud_small)
        self._fm_tiny = QFontMetrics(self._font_tiny)
        self._capture_excluded: bool | None = None
        self._screenshot_reveal_until: float = 0.0
        self._last_fg_snap_check: float = 0.0
        self._fg_snap_active: bool = False

        # Initialize hotkey mapping from config (with defaults fallback)
        self._hotkeys_paused: bool = False
        self._hotkey_specs: dict[str, tuple[int, bool, bool, bool]] = {}
        self._hotkey_labels: dict[str, str] = dict(DEFAULT_HOTKEYS)
        self.update_hotkeys(DEFAULT_HOTKEYS)

        # Cached pre-composited fruit icon tiles (safe for LWA_COLORKEY transparency!)
        _root = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
        self._icons_dir = _root / "cache" / "icons"
        self._icon_cache: dict[tuple[str, int], QPixmap | None] = {}

        # Global hotkey poller (non-blocking, works while Roblox is focused)
        self._key_timer = QTimer(self)
        self._key_timer.timeout.connect(self._poll_hotkeys)
        self._key_timer.start(45)

    def set_hotkeys_paused(self, paused: bool) -> None:
        self._hotkeys_paused = bool(paused)
        if not self._hotkeys_paused:
            self._last_key_state.clear()

    def update_hotkeys(self, hotkeys_map: dict[str, str] | None = None) -> None:
        """Update global hotkey bindings dynamically without restarting the overlay."""
        src = dict(DEFAULT_HOTKEYS)
        if isinstance(hotkeys_map, dict):
            for k, v in hotkeys_map.items():
                if k in DEFAULT_HOTKEYS:
                    src[k] = "" if v is None else str(v).strip()
        new_specs: dict[str, tuple[int, bool, bool, bool]] = {}
        new_labels: dict[str, str] = {}
        for action, raw_spec in src.items():
            ok, mods, canon_key, vk, _ = parse_hotkey_spec(raw_spec)
            if not ok:
                ok, mods, canon_key, vk, _ = parse_hotkey_spec(DEFAULT_HOTKEYS[action])
            canon_str = format_hotkey_spec(mods, canon_key)
            new_labels[action] = canon_str or "OFF"
            if vk is not None:
                new_specs[action] = (vk, "Ctrl" in mods, "Alt" in mods, "Shift" in mods)
        self._hotkey_specs = new_specs
        self._hotkey_labels = new_labels
        self._last_key_state.clear()

    def set_hotkeys(self, mapping: dict[str, str] | None = None) -> None:
        """Alias for update_hotkeys()."""
        self.update_hotkeys(mapping)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._apply_win32_styles()

    def _set_capture_excluded(self, exclude: bool) -> None:
        """Toggle Win32 display affinity (`WDA_EXCLUDEFROMCAPTURE` vs `WDA_NONE`) only when changed."""
        if self._capture_excluded is exclude and (self.wda_ok != 0 or not exclude):
            return
        try:
            ok = set_window_capture_excluded(int(self.winId()), exclude)
            if ok:
                self._capture_excluded = exclude
            self.wda_ok = ok if exclude else 1
        except Exception:
            self.wda_ok = 0

    def _is_screenshot_tool_active(self) -> bool:
        """Detect PrtSc, Win+Shift+S, or active Windows snipping/screenshot windows."""
        try:
            if is_screenshot_hotkey_down():
                return True
            now = time.monotonic()
            if (now - self._last_fg_snap_check) >= 0.18:
                self._last_fg_snap_check = now
                self._fg_snap_active = is_screenshot_foreground_window()
            return self._fg_snap_active
        except Exception:
            return False

    def is_screenshot_reveal_active(self) -> bool:
        """True whenever overlay is intentionally visible to capture/screenshot tools (`WDA_NONE`)."""
        return bool(self.state.allow_overlay_screenshots) or (time.monotonic() < self._screenshot_reveal_until)

    def _sync_capture_affinity(self) -> None:
        want_exclude = not self.is_screenshot_reveal_active()
        if self.isVisible():
            self._set_capture_excluded(want_exclude)

    def _apply_win32_styles(self) -> None:
        try:
            hwnd = int(self.winId())
            self.lwa_ok = apply_overlay_win32_styles(hwnd, COLORKEY_REF)
            self._capture_excluded = None
            self._set_capture_excluded(not self.is_screenshot_reveal_active())
        except Exception:
            self.lwa_ok = 0
            self.wda_ok = 0

    def _poll_hotkeys(self) -> None:
        """Poll global hotkeys with exact Ctrl/Alt/Shift modifier matching & screenshot auto-reveal."""
        if self.state.auto_reveal_for_screenshots and self._is_screenshot_tool_active():
            self._screenshot_reveal_until = time.monotonic() + 3.5
        self._sync_capture_affinity()

        if self._hotkeys_paused:
            return
        alt_down = bool(_user32.GetAsyncKeyState(VK_MENU) & 0x8000)
        ctrl_down = bool(_user32.GetAsyncKeyState(VK_CONTROL) & 0x8000)
        shift_down = bool(_user32.GetAsyncKeyState(VK_SHIFT) & 0x8000)

        sig_map = {
            "type_next": self.hotkey_type_next,
            "upgrade_plan": self.hotkey_upgrade_plan,
            "debug_snap": self.hotkey_debug_snap,
            "train_ml": self.hotkey_train_ml,
            "reset_inventory": self.hotkey_reset_inventory,
            "trade_split": self.hotkey_trade_split,
            "toggle_source": self.hotkey_toggle_source,
            "toggle_visible": self.hotkey_toggle_visible,
            "refresh_prices": self.hotkey_refresh_prices,
            "toggle_mode": self.hotkey_toggle_mode,
            "toggle_trace": self.hotkey_toggle_trace,
            "quit": self.hotkey_quit,
            "cancel_queue": self.hotkey_cancel_queue,
            "skip_blocked": self.hotkey_skip_blocked,
            "log_trade": self.hotkey_log_trade,
            "account_menu": self.hotkey_account_menu,
            "copy_negotiation": self.hotkey_copy_negotiation,
        }
        select_idx = {f"select_{i}": i - 1 for i in range(1, 10)}
        in_trade_ctx = bool(
            self.state.trade_split
            or self.state.auto_trade
            or self.state.active_tab == "trade"
            or self.state.upgrade_planner_on
        )
        typing_search = bool(
            self.state.analysis is not None and self.state.analysis.left_picker_open
        )

        for action, (vk, need_ctrl, need_alt, need_shift) in self._hotkey_specs.items():
            # Bare number keys (1..9) only swap trade suggestions while in a trade and not typing in +Search
            if (
                action in select_idx
                and not (need_ctrl or need_alt or need_shift)
                and (not in_trade_ctx or typing_search)
            ):
                self._last_key_state[action] = False
                continue
            mods_ok = (
                ctrl_down == need_ctrl
                and alt_down == need_alt
                and shift_down == need_shift
            )
            pressed = mods_ok and bool(_user32.GetAsyncKeyState(vk) & 0x8000)
            prev = self._last_key_state.get(action, False)
            self._last_key_state[action] = pressed
            if pressed and not prev:
                if action in select_idx:
                    self.hotkey_select_pattern.emit(select_idx[action])
                else:
                    sig = sig_map.get(action)
                    if sig is not None:
                        sig.emit()

    def _build_render_signature(self, state: OverlayState, geom: tuple[int, int, int, int]) -> tuple:
        dets = state.analysis.detections if state.analysis else []
        det_sig = tuple((d.bbox, d.item.slug, d.quantity) for d in dets)
        in_trade = state.trade_split or state.auto_trade
        adv_sig = None
        if (in_trade or state.upgrade_planner_on) and state.trade_advice is not None:
            adv = state.trade_advice
            adv_sig = (
                adv.your_total,
                adv.their_total,
                adv.status_headline,
                adv.live_ai_verdict,
                adv.take_recommendation,
                adv.opponent_intent,
                adv.negotiation_plan,
                tuple(adv.trap_warnings),
                tuple(adv.blocked_fruits),
                adv.receiver_capacity,
                adv.worth_warning,
                adv.opponent_mood,
                adv.cross_account_tip,
                tuple(
                    (
                        p.tag,
                        p.direction,
                        p.add_value,
                        p.beli_ok,
                        int(p.beli_limit_pct),
                        round(p.accept_prob, 2),
                        p.items_text(),
                        p.target_item.slug if p.target_item else "",
                    )
                    for p in adv.patterns
                ),
            )
        verd_sig = None
        if in_trade and state.trade_verdict is not None:
            v = state.trade_verdict
            verd_sig = (
                v.code,
                v.your_total,
                v.their_total,
                v.beli_ok,
                int(v.beli_limit_pct),
                round(v.beli_diff_pct, 1),
            )
        fq_sig = None
        if state.fill_queue is not None:
            fq = state.fill_queue
            fq_sig = (
                fq.active,
                fq.pattern_index,
                fq.done,
                fq.action_state,
                fq.status_title,
                fq.status_sub,
                tuple(fq.rejected_fruits),
                fq.receiver_cap,
                tuple((s.item.slug, s.placed) for s in fq.steps),
            )
        sh_sig = (
            (state.shield_alert.active, state.shield_alert.level, state.shield_alert.headline)
            if state.shield_alert is not None
            else None
        )
        q_sig = (
            (state.quota_status.trades_left, state.quota_status.today_profit)
            if state.quota_status is not None
            else None
        )
        return (
            geom,
            state.price_mode,
            state.trade_split,
            state.auto_trade,
            state.upgrade_planner_on,
            round(state.trade_split_x, 1),
            state.trade_box,
            state.active_tab,
            state.roblox_only,
            state.sync_status,
            state.trace_on,
            state.inventory_count,
            state.inventory_units,
            state.inventory_bfv,
            state.inventory_unpriced,
            state.treasure_scan_status,
            state.your_ready,
            state.their_ready,
            state.their_offer_uncertain,
            state.market_alert,
            state.kitsune_bfv,
            round(state.anchor_price_egp, 2),
            round(state.usdt_to_egp, 2),
            state.show_cash_on_overlay,
            state.avoid_roblox_chat,
            state.allow_overlay_screenshots,
            state.auto_reveal_for_screenshots,
            round(state.overlay_font_scale, 2),
            det_sig,
            verd_sig,
            adv_sig,
            fq_sig,
            sh_sig,
            q_sig,
        )

    def _apply_font_scale(self, scale: float) -> None:
        s = max(0.75, min(1.5, float(scale)))
        if abs(s - self._font_scale) <= 0.01:
            return
        self._font_scale = s
        self._font_badge = QFont("Segoe UI", max(7, round(10 * s)), QFont.Weight.Bold)
        self._font_hud_big = QFont("Segoe UI", max(8, round(12 * s)), QFont.Weight.Bold)
        self._font_hud_small = QFont("Segoe UI", max(6, round(8 * s)), QFont.Weight.Medium)
        self._font_tiny = QFont("Segoe UI", max(5, round(7 * s)), QFont.Weight.Bold)
        self._fm_badge = QFontMetrics(self._font_badge)
        self._fm_hud_big = QFontMetrics(self._font_hud_big)
        self._fm_hud_small = QFontMetrics(self._font_hud_small)
        self._fm_tiny = QFontMetrics(self._font_tiny)

    def update_state(self, state: OverlayState) -> None:
        self.state = state
        self._apply_font_scale(state.overlay_font_scale)
        dets = state.analysis.detections if state.analysis else []

        # AUTO-HIDE: Hide the entire 4K overlay window when user toggled hide (F8)
        # OR when no fruit cards are on screen (normal gameplay / Inventory closed),
        # unless Trade Mode (F6) or a Market Alert banner is active!
        should_show = state.visible and (
            len(dets) > 0
            or state.trade_split
            or state.auto_trade
            or state.upgrade_planner_on
            or state.active_tab == "wardrobe"
            or bool(state.market_alert)
        )
        if not should_show:
            self._hide_streak += 1
            if self.isVisible() and (not state.visible or self._hide_streak >= 2):
                if self.recorder:
                    self.recorder.log_action(
                        "HIDE",
                        visible_flag=state.visible,
                        dets=len(dets),
                        tab=state.active_tab,
                        trade=state.trade_split or state.auto_trade,
                    )
                self.hide()
                self._last_render_sig = None
            return
        self._hide_streak = 0

        reg = state.region
        dpr = 1.0
        if reg is not None and reg.width > 0 and reg.height > 0:
            dpr = self._dpr_for_point(reg.left + reg.width // 2, reg.top + reg.height // 2)
            lx = int(round(reg.left / dpr))
            ly = int(round(reg.top / dpr))
            lw = int(round(reg.width / dpr))
            lh = int(round(reg.height / dpr))
        else:
            scr = QApplication.primaryScreen()
            g = scr.geometry() if scr else self.geometry()
            lx, ly, lw, lh = g.x(), g.y(), g.width(), max(160, g.height() if state.trade_split else 120)

        geom = (lx, ly, lw, lh)
        if not self.isVisible():
            self.setGeometry(lx, ly, lw, lh)
            self.show()
            self._apply_win32_styles()
            self._last_render_sig = None
            if self.recorder:
                self.recorder.log_action(
                    "SHOW",
                    req_geom=list(geom),
                    actual_geom=[self.x(), self.y(), self.width(), self.height()],
                    dpr=round(dpr, 3),
                    lwa_ok=self.lwa_ok,
                    wda_ok=self.wda_ok,
                    tab=state.active_tab,
                    dets=len(dets),
                )
        else:
            # 2px tolerance prevents infinite 4K fractional-DPI 1px setGeometry resize flicker!
            ax, ay, aw, ah = self.x(), self.y(), self.width(), self.height()
            if (
                abs(ax - lx) > 2
                or abs(ay - ly) > 2
                or abs(aw - lw) > 2
                or abs(ah - lh) > 2
            ):
                if self.recorder:
                    self.recorder.log_action(
                        "GEOM_CHANGE",
                        old=[ax, ay, aw, ah],
                        req=list(geom),
                        dpr=round(dpr, 3),
                    )
                self.setGeometry(lx, ly, lw, lh)
                if self.wda_ok == 0:
                    self._apply_win32_styles()

        # DIRTY CHECK: Skip expensive full-screen 4K software repaint when nothing changed!
        sig = self._build_render_signature(state, geom)
        if sig != self._last_render_sig:
            if self.recorder and self._last_render_sig is not None:
                sig_names = [
                    "geom", "price_mode", "trade_split", "auto_trade", "upgrade_planner_on",
                    "split_x", "trade_box", "active_tab", "roblox_only", "sync_status",
                    "trace_on", "inv_count", "inv_units", "inv_bfv", "inv_unpriced", "treasure_scan_status",
                    "your_ready", "their_ready", "their_offer_uncertain", "market_alert",
                    "kitsune_bfv", "anchor_price_egp", "usdt_to_egp", "show_cash",
                    "avoid_roblox_chat", "allow_screenshots", "auto_reveal_screenshots",
                    "overlay_font_scale", "dets", "verdict", "advice", "fill_queue",
                    "shield_alert", "quota_status",
                ]
                changed = [
                    sig_names[i]
                    for i in range(min(len(sig_names), len(sig), len(self._last_render_sig)))
                    if sig[i] != self._last_render_sig[i]
                ]
                if changed:
                    self.recorder.log_action(
                        "REPAINT",
                        changed=changed,
                        tab=state.active_tab,
                        dets=len(dets),
                    )
            self._last_render_sig = sig
            self.update()

    def _dpr_for_point(self, px: int, py: int) -> float:
        for scr in QApplication.screens():
            g = scr.geometry()
            dpr = scr.devicePixelRatio() or 1.0
            if (
                g.x() * dpr <= px <= (g.x() + g.width()) * dpr
                and g.y() * dpr <= py <= (g.y() + g.height()) * dpr
            ):
                return dpr
        scr = QApplication.primaryScreen()
        return (scr.devicePixelRatio() if scr else 1.0) or 1.0

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        # Fill full window with exact color-key (becomes 100% transparent via LWA_COLORKEY)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.fillRect(self.rect(), COLORKEY_QCOLOR)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        if not self.state.visible:
            self._draw_hidden_pill(painter)
            painter.end()
            return

        reg = self.state.region
        analysis = self.state.analysis
        mode = self.state.price_mode

        sx = 1.0
        sy = 1.0
        if analysis and analysis.frame_size[0] > 0 and analysis.frame_size[1] > 0:
            sx = self.width() / float(analysis.frame_size[0])
            sy = self.height() / float(analysis.frame_size[1])

        detections: list[DetectedFruit] = analysis.detections if analysis else []
        in_trade = self.state.trade_split or self.state.auto_trade
        split_x = self.state.trade_split_x
        if split_x <= 0.0:
            split_x = (analysis.frame_size[0] / 2.0) if (analysis and analysis.frame_size[0] > 0) else (self.width() / 2.0)

        self._drawn_hud_rect = None
        self._drawn_advisor_rect = None
        self._drawn_badge_rects = []

        # Map trade_box to screen coordinates if available (enables clean docked Trade HUD!)
        tb_screen: tuple[float, float, float, float] | None = None
        if self.state.trade_box is not None:
            tbx, tby, tbw, tbh = self.state.trade_box
            tb_screen = (tbx * sx, tby * sy, tbw * sx, tbh * sy)

        # Identify if we are actively sniping a specific TARGET fruit on THEIR side!
        sniped_target_slug = ""
        if in_trade and self.state.trade_advice is not None and self.state.trade_advice.patterns:
            pats = self.state.trade_advice.patterns
            sel_idx = (
                self.state.fill_queue.pattern_index
                if (self.state.fill_queue is not None and self.state.fill_queue.active and 0 <= self.state.fill_queue.pattern_index < len(pats))
                else 0
            )
            chosen_p = pats[sel_idx]
            if chosen_p.tag == "TARGET" and chosen_p.target_item is not None:
                sniped_target_slug = chosen_p.target_item.slug

        only_alert = (
            not in_trade
            and not self.state.upgrade_planner_on
            and len(detections) == 0
            and self.state.active_tab != "wardrobe"
            and bool(self.state.market_alert)
        )

        # Draw HUD first so self._drawn_hud_rect is known before placing fruit badges!
        if in_trade and self.state.trade_verdict is not None:
            self._draw_trade_calculator_hud(
                painter, self.state.trade_verdict, detections, analysis, trade_rect=tb_screen
            )
        elif not only_alert and (len(detections) > 0 or self.state.active_tab == "wardrobe" or reg is None):
            self._draw_top_hud(painter, detections, analysis, reg)

        for det in detections:
            side_tag = ""
            is_target_card = False
            if in_trade:
                cx = det.bbox[0] + det.bbox[2] / 2.0
                side_tag = "YOU" if cx < split_x else "THEM"
                if side_tag == "THEM" and sniped_target_slug and det.item.slug == sniped_target_slug:
                    is_target_card = True
            self._draw_fruit_badge(painter, det, sx, sy, mode, side_tag=side_tag, is_target=is_target_card)

        if self.state.market_alert:
            alert_y = (
                10.0
                if only_alert
                else (12.0 if (in_trade and tb_screen is not None and tb_screen[1] > 125.0) else 66.0)
            )
            self._draw_market_alert_banner(painter, self.state.market_alert, top_y=alert_y)
        # Draw right-side Advisor before Ctrl+V Monitor so short-window fallback can stack below Advisor
        if (in_trade or self.state.upgrade_planner_on) and self.state.trade_advice is not None:
            self._draw_trade_advisor_panel(painter, self.state.trade_advice, trade_rect=tb_screen)
        if in_trade and self.state.fill_queue is not None:
            self._draw_ctrlv_space_monitor(
                painter,
                self.state.fill_queue,
                self.state.trade_advice,
                trade_rect=tb_screen,
            )
        if in_trade and self.state.shield_alert is not None and self.state.shield_alert.active:
            self._draw_shield_banner(painter, self.state.shield_alert, trade_rect=tb_screen)
        painter.end()

        if self.recorder is not None:
            tb_int = (
                (int(tb_screen[0]), int(tb_screen[1]), int(tb_screen[2]), int(tb_screen[3]))
                if tb_screen is not None
                else None
            )
            snap_reason = self.recorder.inspect_paint_layout(
                win_size=(self.width(), self.height()),
                active_tab=self.state.active_tab,
                in_trade=in_trade,
                hud_rect=self._drawn_hud_rect,
                advisor_rect=self._drawn_advisor_rect,
                badge_rects=self._drawn_badge_rects,
                trade_box=tb_int,
            )
            if snap_reason and not self._snap_scheduled:
                self._snap_scheduled = True
                QTimer.singleShot(0, lambda r=snap_reason: self._capture_debug_snapshot(r))

    def _capture_debug_snapshot(self, reason: str) -> None:
        self._snap_scheduled = False
        if self.recorder is None or not self.isVisible():
            return
        try:
            pix = self.grab()
            qimg = pix.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
            w, h = qimg.width(), qimg.height()
            if w <= 0 or h <= 0:
                return
            arr = np.frombuffer(qimg.constBits(), dtype=np.uint8).reshape((h, w, 4)).copy()
            roblox_bgr = self._frame_provider() if self._frame_provider else None
            self.recorder.save_composite_snapshot(
                roblox_bgr=roblox_bgr,
                overlay_rgba=arr,
                colorkey_rgb=(COLORKEY_R, COLORKEY_G, COLORKEY_B),
                reason=reason,
            )
        except Exception:
            pass

    def _cash_benchmark(self) -> CashBenchmark:
        if not self.state.show_cash_on_overlay or self.state.kitsune_bfv <= 0:
            return CashBenchmark(kitsune_bfv=0, anchor_price_egp=0.0, usdt_to_egp=0.0)
        return CashBenchmark(
            kitsune_bfv=self.state.kitsune_bfv,
            anchor_price_egp=self.state.anchor_price_egp,
            usdt_to_egp=self.state.usdt_to_egp,
        )

    def _roblox_chat_rect(self) -> tuple[float, float, float, float]:
        """Protected top-left Roblox chat & menu toggle zone (never covered when avoid_roblox_chat is ON)."""
        cw = min(max(300.0, self.width() * 0.29), 390.0)
        ch = min(max(260.0, self.height() * 0.44), 390.0)
        return (0.0, 0.0, cw, ch)
