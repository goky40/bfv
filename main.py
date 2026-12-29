from __future__ import annotations

import argparse
import ctypes
from dataclasses import replace
from difflib import SequenceMatcher
import os
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

os.environ.setdefault("QT_LOGGING_RULES", "qt.qpa.fonts=false")

import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication, QSystemTrayIcon, QMenu, QTabWidget
from PySide6.QtGui import QAction

from bfv.account_menu import AccountControlMenu
from bfv.accounts import RobloxAccountManager
from bfv.advisor import (
    InventoryTracker,
    TradeAdvice,
    TradeAdvisor,
    TradeVerdict,
    _trade_beli_price,
    build_negotiation_message,
    detect_trade_layout,
    evaluate_trade,
)
from bfv.auto_trainer import AutoMLTrainer
from bfv.behavior_ai import TradeBehaviorAI
from bfv.capture import LiveScreenCapturer
from bfv.config import AppConfig, load_config, parse_schedule_seconds
from bfv.detector import DetectionStabilizer, FruitDetector
from bfv.diagnostics import HealthMonitor
from bfv.logic_auditor import LogicAuditor
from bfv.market_feed_learner import LiveMarketFeedLearner
from bfv.models import DetectedFruit, FrameAnalysis, format_value, select_live_trade_offer
from bfv.overlay import LiveOverlayWindow, OverlayState
from bfv.overlay_recorder import OverlayRecorder
from bfv.scraper import PriceCatalog
from bfv.search_helper import PickerSearchAI, TradeFillQueue, copy_to_clipboard, stock_excluding_offer
from bfv.smart_audio import SmartAudioCue
from bfv.trade_awareness import TradeAwarenessEngine
from bfv.trade_hunter import AITradeHunter
from bfv.web_sync import WebSyncClient
from bfv.trade_flight_recorder import TradeFlightRecorder
from bfv.trade_ledger import (
    AntiSwapGuard,
    ShieldAlert,
    TradeCompletionTracker,
    TradeLedger,
)
from bfv.economy import EconomyProfileStore


def _get_base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


class _Bridge(QObject):
    state_ready = Signal(object)


class TraceLogger:
    """Writes concise live diagnostic traces to trace.log (and stdout on key transitions)."""

    def __init__(self, log_path: Path, enabled: bool = True) -> None:
        self.log_path = log_path
        self.enabled = enabled
        self._lock = threading.Lock()
        self._last_heartbeat = 0.0
        self._last_summary = ""
        if enabled:
            self.write_header()

    def write_header(self) -> None:
        with self._lock:
            ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            with self.log_path.open("w", encoding="utf-8") as f:
                f.write(f"=== BFV Live Trace started {ts} ===\n")

    def log(self, msg: str, console: bool = False) -> None:
        if not self.enabled:
            return
        ts = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        line = f"[{ts}] {msg}"
        with self._lock:
            try:
                with self.log_path.open("a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except Exception:
                pass
        if console and sys.stdout is not None:
            print(line)

    def log_frame(
        self,
        backend: str,
        region_str: str,
        raw_boxes: int,
        raw_dets: int,
        stable_dets: int,
        total_str: str,
        elapsed_ms: float,
        frame_diff: float,
        note: str = "",
    ) -> None:
        if not self.enabled:
            return
        now = time.time()
        summary = f"backend={backend} boxes={raw_boxes} raw={raw_dets} stable={stable_dets} total={total_str} {note}"
        changed = summary != self._last_summary
        # Log immediately on any drop/change, or once per second as heartbeat
        if changed or (now - self._last_heartbeat >= 1.0):
            self._last_summary = summary
            self._last_heartbeat = now
            self.log(
                f"{summary} ms={elapsed_ms:.1f} diff={frame_diff:.1f} reg={region_str}",
                console=changed and ("raw=0" in summary or raw_dets != stable_dets or "error" in backend),
            )


class LiveOverlayApp:
    """Connects live price sync, GPU screen capture, stabilized vision detector, and overlay UI."""

    def __init__(self, cfg: AppConfig) -> None:
        self.base_dir = _get_base_dir()
        self.cfg = cfg
        self.fps = cfg.fps
        self.roblox_only = cfg.roblox_only
        self.price_mode = cfg.default_price_mode
        self.trade_split = cfg.trade_split_default
        self.account_menu_enabled = cfg.account_menu_enabled
        self.ai_autopilot = cfg.ai_autopilot
        self.anchor_price_egp = cfg.anchor_price_egp
        self.usdt_to_egp = cfg.usdt_to_egp
        self.show_cash_on_overlay = cfg.show_cash_on_overlay
        self.show_goal_step_hud = cfg.show_goal_step_hud
        self.avoid_roblox_chat = cfg.avoid_roblox_chat
        self.allow_overlay_screenshots = cfg.allow_overlay_screenshots
        self.auto_reveal_for_screenshots = cfg.auto_reveal_for_screenshots
        self._goal_step_cache_key: tuple | None = None
        self._goal_step_cache_val: str = ""
        self.overlay_font_scale = cfg.overlay_font_scale
        self.upgrade_planner_on = False
        self.visible = True
        self._account_menu_win: AccountControlMenu | None = None
        self._tray_icon: QSystemTrayIcon | None = None

        self._stop_event = threading.Event()
        self._bridge = _Bridge()
        self.health = HealthMonitor(self.base_dir)
        self.health.install_global_hooks()
        self.logic_auditor = LogicAuditor(self.base_dir)
        self.tracer = TraceLogger(self.base_dir / "trace.log", enabled=cfg.enable_trace)

        self._active_economy_overrides: dict[str, Any] = {}
        self._active_economy_targets: dict[str, Any] = {}

        self.catalog = PriceCatalog(
            cache_dir=self.base_dir / "cache",
            refresh_interval_sec=cfg.refresh_interval_sec,
            schedule_label=cfg.price_refresh_schedule,
            on_updated=self._on_prices_updated,
        )
        self.detector = FruitDetector(self.catalog, enable_ocr=True)
        self.stabilizer = DetectionStabilizer(grace_frames=4, jitter_px=6)
        self.account_mgr = RobloxAccountManager(self.base_dir)
        self.inventory = InventoryTracker(self.base_dir / "cache" / "my_inventory.json")
        self.web_sync = WebSyncClient(self.base_dir / "cache")
        self._last_web_sync_ts: float = 0.0
        self.market_learner = LiveMarketFeedLearner(self.base_dir / "cache")
        self.behavior_ai = TradeBehaviorAI(self.base_dir / "cache" / "trade_behavior_ai.json")
        self.behavior_ai.market_learner = self.market_learner
        self.trade_hunter = AITradeHunter(
            self.base_dir / "cache" / "ai_hunter_weights.json",
            market_learner=self.market_learner,
        )
        self.awareness = TradeAwarenessEngine()
        self.advisor = TradeAdvisor(
            catalog=self.catalog,
            inventory=self.inventory,
            max_slots=cfg.max_trade_slots,
            min_win_pct=cfg.min_win_pct,
            max_win_pct=cfg.max_win_pct,
            max_patterns=cfg.max_patterns,
            chat_enabled=cfg.chat_enabled,
            min_profit_worth=cfg.min_profit_worth,
            behavior_ai=self.behavior_ai,
            hunter_weights=self.trade_hunter.weights,
            economy_overrides=self._active_economy_overrides,
            economy_targets=self._active_economy_targets,
        )
        self.capturer = LiveScreenCapturer(target_fps=self.fps)
        self.capturer.roblox_only = self.roblox_only

        self.recorder = OverlayRecorder(self.base_dir)
        self.flight_recorder = TradeFlightRecorder(
            self.base_dir, enabled=cfg.record_trade_dataset
        )
        self.audio = SmartAudioCue(enabled=cfg.smart_audio_enabled)
        self.picker_ai = PickerSearchAI(self.base_dir / "cache" / "picker_search_ai.json")
        self.fill_queue = TradeFillQueue(picker_ai=self.picker_ai)
        self.ledger = TradeLedger(
            self.base_dir / "cache" / "trade_history.jsonl",
            max_trades_8h=cfg.max_trades_8h,
        )
        self.anti_swap = AntiSwapGuard()
        self.completion = TradeCompletionTracker()
        self.overlay = LiveOverlayWindow(
            recorder=self.recorder,
            frame_provider=lambda: self._last_frame,
        )
        self._bridge.state_ready.connect(self.overlay.update_state)

        self.auto_trainer = AutoMLTrainer(
            base_dir=self.base_dir,
            catalog=self.catalog,
            detector=self.detector,
            is_busy_fn=self._is_overlay_busy,
            on_status=self._on_ml_status,
            auto_threshold=12,
            cooldown_sec=180.0,
        )

        # Wire global hotkeys
        self.overlay.hotkey_select_pattern.connect(self._select_fill_pattern)
        self.overlay.hotkey_type_next.connect(self._type_next_search_fruit)
        self.overlay.hotkey_cancel_queue.connect(self._cancel_fill_queue)
        self.overlay.hotkey_skip_blocked.connect(self._skip_current_blocked_fruit)
        self.overlay.hotkey_log_trade.connect(self._manual_log_trade)
        self.overlay.hotkey_account_menu.connect(self._toggle_account_menu)
        self.overlay.hotkey_copy_negotiation.connect(self._copy_negotiation_message)
        self.overlay.hotkey_upgrade_plan.connect(self._toggle_upgrade_planner)
        self.overlay.hotkey_debug_snap.connect(self._capture_manual_debug_snap)
        self.overlay.hotkey_train_ml.connect(self._trigger_live_ml_train)
        self.overlay.hotkey_reset_inventory.connect(self._reset_inventory)
        self.overlay.hotkey_trade_split.connect(self._toggle_trade_split)
        self.overlay.hotkey_toggle_source.connect(self._toggle_source)
        self.overlay.hotkey_toggle_visible.connect(self._toggle_visible)
        self.overlay.hotkey_refresh_prices.connect(self._refresh_prices)
        self.overlay.hotkey_toggle_mode.connect(self._toggle_mode)
        self.overlay.hotkey_toggle_trace.connect(self._toggle_trace)
        self.overlay.hotkey_quit.connect(self.quit)

        # Load custom hotkeys from config, fallback to defaults
        self.overlay.update_hotkeys(cfg.hotkeys)

        self._worker_thread: threading.Thread | None = None
        self._last_analysis: FrameAnalysis | None = None
        self._last_frame: np.ndarray | None = None
        self._last_frame_thumb: np.ndarray | None = None
        self._last_cache_ver: int = -1
        self._market_alert_text: str = ""
        self._market_alert_until: float = 0.0
        self._last_advice: TradeAdvice | None = None
        self._last_your_offer: list = []
        self._last_their_offer: list = []
        self._ready_offer_candidate_sig: tuple = ()
        self._ready_offer_candidate_streak = 0
        self._ready_your_offer_candidate_sig: tuple = ()
        self._ready_your_offer_candidate_streak = 0
        self._was_in_trade: bool = False
        self._pending_their_sig: tuple = ()
        self._pending_their_streak: int = 0
        self._pending_your_sig: tuple = ()
        self._pending_your_streak: int = 0
        self._auto_armed_their_sig: tuple | None = None
        self._user_cancelled_sig: tuple | None = None
        self._trade_blocked_slugs: set[str] = set()
        self._trade_max_slug_qty: dict[str, int] = {}
        self._trade_receiver_cap: int | None = None
        self._red_toast_streak: int = 0
        self._sweetened_for_sig: tuple | None = None
        self._force_rearm_queue: bool = False
        self._picker_click_watch_until: float = 0.0
        self._active_hwnd: int = 0
        self._active_uid: str = "default"
        self._config_path: Path = self.base_dir / "config.json"
        try:
            self._config_mtime: float = self._config_path.stat().st_mtime
        except OSError:
            self._config_mtime = 0.0
        self._last_cfg_check: float = 0.0
        self._rescan_active: bool = False
        self._rescan_saw_treasure: bool = False
        # Phase 3B: Full top->bottom Treasure sweep auto-reconciler (no F5 needed!)
        self._treasure_sweep_seen: dict[str, int] = {}
        self._treasure_saw_top: bool = False
        self._treasure_saw_mid: bool = False
        self._treasure_saw_bottom: bool = False
        self._treasure_single_page_streak: int = 0
        self._treasure_single_page_signature: tuple[tuple[str, int], ...] = ()
        self._treasure_scan_complete: bool = False
        self._in_treasure_prev: bool = False
        self._treasure_miss_streak: int = 0

        # Initialize System Tray once and open Control Menu on startup (user minimizes it manually)
        self._init_system_tray()
        if cfg.open_menu_on_start and self.account_menu_enabled:
            QTimer.singleShot(250, self._open_account_menu)
        self._apply_active_account_economy()
        threading.Thread(target=self._startup_train_logic_ai, daemon=True).start()
        self.tracer.log(
            f"TRADE_COMPLETED_HUNTER_SYNC",
            console=False,
        )

    def _startup_train_logic_ai(self) -> None:
        """Train TradeLogicModel silently in background from recorded episodes once catalog is ready."""
        try:
            deadline = time.monotonic() + 5.0
            while not self._stop_event.is_set() and len(self.catalog.all_items()) == 0:
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.15)
            if self._stop_event.is_set():
                return
            ep_path = self.base_dir / "cache" / "trade_dataset" / "episodes.jsonl"
            res = self.behavior_ai.train_from_episodes(ep_path, self.catalog)
            if res.get("labeled_samples", 0) > 0:
                self.tracer.log(
                    f"LOGIC_AI_STARTUP_TRAINED samples={res.get('labeled_samples', 0)} "
                    f"acc={int(round(float(res.get('train_accuracy', 0.0)) * 100))}%",
                    console=False,
                )
        except Exception:
            pass

    def _record_hunter_trade_outcome(
        self, your_offer: list[DetectedFruit], their_offer: list[DetectedFruit]
    ) -> None:
        if not your_offer or not their_offer:
            return
        try:
            y_val = sum(d.total_value(self.price_mode) for d in your_offer)
            t_val = sum(d.total_value(self.price_mode) for d in their_offer)
            if t_val <= 0:
                return
            win_pct = ((t_val - y_val) / float(t_val)) * 100.0
            if win_pct <= 0:
                return
            top_their = max(their_offer, key=lambda d: d.unit_value(self.price_mode))
            self.trade_hunter.weights.record_feedback(
                top_their.item.slug, win_pct, top_their.item.trend, accepted=True
            )
        except Exception:
            pass

    def _is_overlay_busy(self, *args, **kwargs) -> bool:
        return False

    def _open_calculator_from_tray(self) -> None:
        """Open Control Menu directly onto the W/F/L Trade Calculator tab."""
        self._open_account_menu()
        win = self._account_menu_win
        if win is not None and hasattr(win, "_calculator_widget"):
            tw = win.findChild(QTabWidget)
            if tw is not None:
                idx = tw.indexOf(win._calculator_widget)
                if idx >= 0:
                    tw.setCurrentIndex(idx)

    def _open_ai_hunter_from_tray(self) -> None:
        """Open Control Menu directly onto the AI Trade Hunter tab."""
        self._open_account_menu()
        win = self._account_menu_win
        if win is not None:
            tw = win.findChild(QTabWidget)
            if tw is not None and tw.count() > 0:
                tw.setCurrentIndex(tw.count() - 1)

    def _toggle_allow_screenshots(self) -> None:
        from bfv.config import update_config_values

        self.allow_overlay_screenshots = not bool(getattr(self, "allow_overlay_screenshots", False))
        update_config_values(self._config_path, {"allow_overlay_screenshots": self.allow_overlay_screenshots})
        self._market_alert_text = (
            "📸 Overlay visible in ALL screenshots (OCR paused until turned off)"
            if self.allow_overlay_screenshots
            else "🛡️ Screenshot capture shield restored (live OCR active; Win+Shift+S/PrtSc auto-reveal ON)"
        )
        self._market_alert_until = time.time() + 4.0

    def _build_tray_menu(self) -> QMenu:
        menu = QMenu()
        status_act = QAction("🎒 Bag: 0 types / 0 fruits", menu)
        status_act.setEnabled(False)
        menu.addAction(status_act)
        menu.addSeparator()

        menu_act = QAction("🎛️ Open Control Menu (Alt+A)", menu)
        menu_act.triggered.connect(self._open_account_menu)
        menu.addAction(menu_act)

        calc_act = QAction("🧮 Open Trade Calculator (W/F/L)", menu)
        calc_act.triggered.connect(self._open_calculator_from_tray)
        menu.addAction(calc_act)

        hunter_act = QAction("🏹 Open AI Trade Hunter (Live /trades)", menu)
        hunter_act.triggered.connect(self._open_ai_hunter_from_tray)
        menu.addAction(hunter_act)

        menu.addSeparator()

        show_act = QAction("👁️ Overlay: ON (F8)", menu)
        show_act.triggered.connect(self._toggle_visible)
        menu.addAction(show_act)

        mode_act = QAction("💎 Price Mode: Physical (F10)", menu)
        mode_act.triggered.connect(self._toggle_mode)
        menu.addAction(mode_act)

        src_act = QAction("🖥️ Capture: Roblox Only (F7)", menu)
        src_act.triggered.connect(self._toggle_source)
        menu.addAction(src_act)

        snap_act = QAction("📸 Show Overlay in Screenshots: OFF", menu)
        snap_act.triggered.connect(self._toggle_allow_screenshots)
        menu.addAction(snap_act)

        menu.addSeparator()

        refresh_act = QAction("🔄 Refresh Prices (F9)", menu)
        refresh_act.triggered.connect(self._refresh_prices)
        menu.addAction(refresh_act)

        scan_act = QAction("🎒 Fresh Scan Bag (F5)", menu)
        scan_act.triggered.connect(self._reset_inventory)
        menu.addAction(scan_act)

        sync_act = QAction("🌐 Sync Bag to Web Hub", menu)
        sync_act.triggered.connect(lambda: self._schedule_web_hub_sync(force=True))
        menu.addAction(sync_act)

        menu.addSeparator()

        quit_act = QAction("✖ Quit (F12)", menu)
        quit_act.triggered.connect(self.quit)
        menu.addAction(quit_act)

        def _sync_labels() -> None:
            stock = self.inventory.snapshot_stock() if hasattr(self, "inventory") else {}
            n_types = sum(1 for v in stock.values() if int(v or 0) > 0)
            n_units = sum(max(0, int(v or 0)) for v in stock.values())
            status_act.setText(f"🎒 Bag: {n_types} types / {n_units} fruits")
            show_act.setText(f"👁️ Overlay: {'ON' if getattr(self, 'visible', True) else 'HIDDEN'} (F8)")
            pm = "Perm" if getattr(self, "price_mode", "physical") == "perm" else "Physical"
            mode_act.setText(f"💎 Price Mode: {pm} (F10)")
            src = "Roblox Window" if getattr(self, "roblox_only", True) else "Full Screen"
            src_act.setText(f"🖥️ Capture: {src} (F7)")
            snap_act.setText(
                f"📸 Show Overlay in Screenshots: {'ON' if getattr(self, 'allow_overlay_screenshots', False) else 'OFF'}"
            )

        menu.aboutToShow.connect(_sync_labels)
        _sync_labels()
        return menu

    def _init_system_tray(self) -> None:
        if self._tray_icon is not None or not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self._tray_icon = QSystemTrayIcon(QApplication.instance())
        self._tray_icon.setIcon(QApplication.style().standardIcon(QApplication.style().StandardPixmap.SP_ComputerIcon))
        self._tray_icon.setToolTip("BFV Overlay")

        menu = self._build_tray_menu()
        self._tray_icon.setContextMenu(menu)
        self._tray_icon.activated.connect(
            lambda reason: self._open_account_menu()
            if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick)
            else None
        )
        self._tray_icon.show()
    def _on_ml_status(self, msg: str) -> None:
        self._record_hunter_trade_outcome(self._last_your_offer, self._last_their_offer)
        self._market_alert_text = msg
        self._market_alert_until = time.time() + 8.0
        self.tracer.log(f"AUTO_ML {msg}", console=True)

    def _select_fill_pattern(self, idx: int) -> None:
        adv = self._last_advice
        if adv is None or not adv.patterns or idx < 0 or idx >= len(adv.patterns):
            return
        pat = adv.patterns[idx]
        if idx > 0:
            chosen_slugs = [it.slug for it, _ in pat.items]
            top_slugs = [it.slug for it, _ in adv.patterns[0].items]
            self.behavior_ai.record_user_pattern_choice(chosen_slugs, top_slugs)
        self._user_cancelled_sig = None
        self._auto_armed_their_sig = self._pending_their_sig
        msg = self.fill_queue.activate(
            idx,
            pat,
            self._last_your_offer,
            catalog_items=self.catalog.all_items(),
            owned_stock=self._available_owned_stock(self._last_your_offer),
        )
        if msg:
            self._market_alert_text = msg
            self._market_alert_until = time.time() + 6.0
            self.tracer.log(f"FILL_QUEUE_SELECT #{idx + 1} {msg}", console=True)

    def _type_next_search_fruit(self) -> None:
        # Zero-friction: if user presses F1 without pressing Alt+1 first, auto-pick suggestion #1!
        if not self.fill_queue.is_active():
            adv = self._last_advice
            if adv is not None and adv.patterns:
                self.fill_queue.activate(
                    0,
                    adv.patterns[0],
                    self._last_your_offer,
                    catalog_items=self.catalog.all_items(),
                    owned_stock=self._available_owned_stock(self._last_your_offer),
                )
        msg = self.fill_queue.trigger_f1_type()
        if msg:
            self._market_alert_text = msg
            self._market_alert_until = time.time() + 5.0
            self.tracer.log(f"FILL_QUEUE_F1 {msg}", console=True)

    def _cancel_fill_queue(self) -> None:
        if self.fill_queue.is_active():
            self._user_cancelled_sig = self._pending_their_sig
            self.fill_queue.clear()
            self._market_alert_text = "Fill Queue cleared (Alt+0)"
            self._market_alert_until = time.time() + 3.0
            self.tracer.log("FILL_QUEUE_CLEAR (Alt+0)", console=True)

    def _available_owned_stock(self, current_offer: list[DetectedFruit]) -> dict[str, int]:
        """Return saved bag stock excluding copies already consumed in the current offer."""
        return stock_excluding_offer(self.inventory.snapshot_stock(), current_offer)

    def _skip_current_blocked_fruit(self) -> None:
        """Manually mark the current queued fruit as full/blocked (Alt+X) and swap to another fruit!"""
        snap = self.fill_queue.snapshot()
        if snap.active and snap.next_step is not None:
            slug = snap.next_step.item.slug
            fname = snap.next_step.item.name
            eff_offer = list(self._last_your_offer)
            for ex in self.fill_queue.newly_placed_items_since_activate(self._last_your_offer):
                eff_offer.append(
                    DetectedFruit(item=ex, bbox=(0, 0, 8, 8), confidence=0.95, method="picker-verified")
                )
            placed_k = sum(max(1, d.quantity) for d in eff_offer if d.item.slug == slug)
            self._trade_max_slug_qty[slug] = placed_k
            if placed_k <= 0:
                self._trade_blocked_slugs.add(slug)
            self.behavior_ai.record_user_skip_preference(slug)
            self._force_rearm_queue = True
            self._pending_blocked_slug = slug
            self._user_cancelled_sig = None
            self._market_alert_text = f"⛔ Skipped {fname} (Alt+X) — Picking replacement fruit..."
            self._market_alert_until = time.time() + 5.0
            self.tracer.log(f"TRADE_BLOCKED_MANUAL slug={slug} max_allowed={placed_k}", console=True)

    def _manual_log_trade(self) -> None:
        """Manually log the active trade (Alt+S) into trade_history.jsonl & update my_inventory.json."""
        if not self._last_your_offer or not self._last_their_offer:
            self._market_alert_text = "Alt+S: Put fruits on both sides of Trade to log it!"
            self._market_alert_until = time.time() + 4.0
            return
        _, msg = self.ledger.record_trade(
            self._last_your_offer,
            self._last_their_offer,
            mode=self.price_mode,
            inventory=self.inventory,
            source="manual_AltS",
            catalog_updated_at=self.catalog.last_updated,
        )
        self._record_hunter_trade_outcome(self._last_your_offer, self._last_their_offer)
        self._record_hunter_trade_outcome(self._last_your_offer, self._last_their_offer)
        self._market_alert_text = msg
        self._market_alert_until = time.time() + 8.0
        self.tracer.log(f"TRADE_LOGGED_MANUAL {msg}", console=True)

    def _ensure_account_menu(self) -> AccountControlMenu | None:
        self._check_config_hot_reload(force=True)
        if not self.account_menu_enabled:
            return None
        if self._account_menu_win is None:
            self._account_menu_win = AccountControlMenu(
                base_dir=self.base_dir,
                actions={
                    "toggle_visible": self._toggle_visible,
                    "toggle_mode": self._toggle_mode,
                    "toggle_ladder": self._toggle_upgrade_planner,
                    "toggle_source": self._toggle_source,
                    "refresh_prices": self._refresh_prices,
                    "train_ml": self._trigger_live_ml_train,
                    "reset_bag": self._reset_inventory,
                    "reload_config": lambda: self._check_config_hot_reload(force=True),
                    "quit_overlay": self.quit,
                    "apply_economy": self._apply_active_account_economy,
                    "copy_negotiation": self._copy_negotiation_message,
                    "pause_hotkeys": lambda: self.overlay.set_hotkeys_paused(True),
                    "resume_hotkeys": lambda: self.overlay.set_hotkeys_paused(False),
                },
                state_getter=lambda: {
                    "visible": self.visible,
                    "price_mode": self.price_mode,
                    "ladder_on": self.upgrade_planner_on,
                    "roblox_only": self.roblox_only,
                    "active_uid": self.account_mgr.current.user_id,
                    "awareness_status": self.awareness.last_snapshot.short_hud_status,
                },
                catalog_getter=lambda: self.catalog,
                trade_hunter=self.trade_hunter,
                behavior_ai=self.behavior_ai,
                bug_report_getter=lambda: self.logic_auditor.build_sanitized_bug_report(self.awareness.last_snapshot),
            )
        return self._account_menu_win

    def _open_account_menu(self) -> None:
        """Explicitly open and bring the Control Menu to front (never toggles it closed)."""
        win = self._ensure_account_menu()
        if win is None:
            return
        win.refresh_ui()
        win.show()
        win.raise_()
        win.activateWindow()

    def _toggle_account_menu(self) -> None:
        """Open/close the interactive Multi-Account Launcher & Quick Control Menu (Alt+A)."""
        win = self._ensure_account_menu()
        if win is None:
            return
        if win.isVisible():
            win.hide()
        else:
            win.refresh_ui()
            win.show()
            win.raise_()
            win.activateWindow()

    def _apply_active_account_economy(self) -> None:
        """Apply the active account's economy overrides and targets to the advisor/overlay without touching config.json."""
        uid = str(getattr(self.account_mgr.current, "user_id", "") or "").strip() or "default"
        try:
            economy = EconomyProfileStore(self.base_dir / "cache" / "accounts", uid)
            overrides = economy.effective_settings(self.cfg)
            targets = economy.data.get("targets", {}) if isinstance(economy.data, dict) else {}
        except Exception as exc:
            self.tracer.log(f"APPLY_ECONOMY_ERR uid={uid} {exc}", console=True)
            overrides = {}
            targets = {}
        self._active_economy_overrides = dict(overrides)
        self.advisor.economy_overrides = dict(overrides)
        self.advisor.min_win_pct = float(overrides.get("min_win_pct", self.cfg.min_win_pct))
        self.advisor.max_win_pct = float(overrides.get("max_win_pct", self.cfg.max_win_pct))
        self.advisor.min_profit_worth = int(overrides.get("min_profit_worth", self.cfg.min_profit_worth))
        self.advisor.trade_strategy = str(overrides.get("trade_strategy", self.cfg.trade_strategy))
        self.advisor.min_demand_filter = int(overrides.get("min_demand_filter", self.cfg.min_demand_filter))
        self.advisor.reject_declining_in_win = bool(overrides.get("reject_declining_in_win", self.cfg.reject_declining_in_win))
        self.advisor.liquidity_adjusted_win = bool(overrides.get("liquidity_adjusted_win", self.cfg.liquidity_adjusted_win))
        self.advisor.smart_quota_guard = bool(overrides.get("smart_quota_guard", self.cfg.smart_quota_guard))
        self.advisor.strict_beli_safety = bool(overrides.get("strict_beli_safety", self.cfg.strict_beli_safety))
        self._active_economy_targets = dict(targets) if isinstance(targets, dict) else {}
        self.advisor.buy_targets = list(self._active_economy_targets.get("buy_targets", []))
        self.advisor.sell_targets = list(self._active_economy_targets.get("sell_targets", []))
        self.advisor.upgrade_goal_slug = str(self._active_economy_targets.get("upgrade_goal_slug", "") or "")
        self._goal_step_cache_key = None
        self.tracer.log(
            f"APPLIED_ACCOUNT_ECONOMY uid={uid} overrides={bool(overrides)} targets={bool(self._active_economy_targets)}",
            console=True,
        )
        self._schedule_web_hub_sync()

    def _schedule_web_hub_sync(self, force: bool = False, min_interval_sec: float = 15.0) -> None:
        """If the user linked their Gmail/Hub token, sync sanitized bag + Device ID on startup/switch/scan."""
        tok = self.web_sync.load_token()
        if not tok:
            return
        now = time.monotonic()
        if not force and (now - self._last_web_sync_ts) < float(min_interval_sec):
            return
        self._last_web_sync_ts = now
        stock = self.inventory.snapshot_stock()
        if not stock:
            return
        try:
            trades_cnt = int(getattr(self.ledger, "total_trades", 0) or 0)
        except Exception:
            trades_cnt = 0

        def _bg() -> None:
            ok, msg = self.web_sync.sync_bag(stock, verified_trades_count=trades_cnt)
            self.tracer.log(f"WEB_HUB_SYNC ok={ok} {msg}", console=not ok)

        threading.Thread(target=_bg, daemon=True).start()

    def _get_live_goal_step_text(self) -> str:
        """Compute concise cached Goal Step HUD label (empty if disabled or no active goal)."""
        goal_slug = str(getattr(self.advisor, "upgrade_goal_slug", "") or "").strip().lower()
        if not self.show_goal_step_hud or not goal_slug:
            return ""
        ckey = (
            self.inventory.updated_at,
            goal_slug,
            self.price_mode,
            self.advisor.trade_strategy,
        )
        if self._goal_step_cache_key == ckey:
            return self._goal_step_cache_val
        rm = self.advisor.build_goal_roadmap(
            goal_slug,
            mode=self.price_mode,
            strategy=self.advisor.trade_strategy,
            max_trades_8h=self.cfg.max_trades_8h,
        )
        if rm.goal_item is None:
            txt = ""
        elif rm.already_owned_qty > 0 and not rm.steps:
            txt = f"Goal: {rm.goal_item.name} ✓"
        elif rm.steps:
            txt = f"Goal: {rm.goal_item.name} • Step 1/{len(rm.steps)}"
        else:
            txt = f"Goal: {rm.goal_item.name}"
        self._goal_step_cache_key = ckey
        self._goal_step_cache_val = txt
        return txt

    def _copy_negotiation_message(self) -> None:
        """Manual-only Quick Negotiation Copy: disabled when Chat Mode is OFF or FillQueue is active."""
        if not self.cfg.chat_enabled:
            self._market_alert_text = "💬 Chat Mode is OFF — enable Chat 'Ask' Mode to copy negotiation replies."
            self._market_alert_until = time.time() + 4.0
            return
        if self.fill_queue.is_active():
            self._market_alert_text = "⚠ Ctrl+V queue active — finish or press Alt+0 before copying negotiation."
            self._market_alert_until = time.time() + 4.0
            return
        msg = build_negotiation_message(
            verdict=None if not (self._last_your_offer or self._last_their_offer) else evaluate_trade(
                self._last_your_offer, self._last_their_offer, self.price_mode
            ),
            advice=self._last_advice,
            your_offer=self._last_your_offer,
            their_offer=self._last_their_offer,
            mode=self.price_mode,
            chat_enabled=self.cfg.chat_enabled,
        )
        if not msg:
            self._market_alert_text = "💬 No active trade offer to generate a negotiation reply."
            self._market_alert_until = time.time() + 3.5
            return
        copy_to_clipboard(msg)
        self._market_alert_text = "💬 Negotiation reply copied to clipboard (ready to paste in chat)!"
        self._market_alert_until = time.time() + 4.5
        self.tracer.log(f"COPY_NEGOTIATION len={len(msg)}", console=True)

    def _toggle_upgrade_planner(self) -> None:
        self.upgrade_planner_on = not self.upgrade_planner_on
        self.tracer.log(f"HOTKEY upgrade_planner={self.upgrade_planner_on} (F2)", console=True)

    def _capture_manual_debug_snap(self) -> None:
        self.recorder.request_manual_snapshot()
        self.overlay.update()
        self._market_alert_text = "Debug Snapshot saved -> debug_frames/ + overlay_events.jsonl"
        self._market_alert_until = time.time() + 4.0
        self.tracer.log("HOTKEY manual overlay debug snapshot (F3)", console=True)

    def _trigger_live_ml_train(self) -> None:
        self.tracer.log("HOTKEY live background ML retrain (F4)", console=True)
        try:
            ep_path = self.base_dir / "cache" / "trade_dataset" / "episodes.jsonl"
            res = self.behavior_ai.train_from_episodes(ep_path, self.catalog)
            n_samp = int(res.get("labeled_samples", 0) or 0)
            if n_samp > 0:
                acc_pct = int(round(float(res.get("train_accuracy", 0.0)) * 100.0))
                self.tracer.log(
                    f"LOGIC_AI_TRAINED samples={n_samp} acc={acc_pct}% brier={res.get('brier_score', 0.0):.3f}",
                    console=True,
                )
                self._market_alert_text = f"🧠 Logic AI trained on {n_samp} trades ({acc_pct}% acc) • Retraining vision ML..."
                self._market_alert_until = time.time() + 5.0
        except Exception:
            pass
        self.auto_trainer.trigger_retrain_now()

    def _on_prices_updated(self, items, status: str) -> None:
        n_tpl = self.detector.rebuild_index()
        self.tracer.log(f"PRICES_UPDATED status='{status}' templates={n_tpl}", console=True)

        # Build market move alert banner (prioritizing fruits the user owns!)
        changes = list(self.catalog.recent_changes)
        if changes:
            stock = self.inventory.snapshot_stock()
            owned_changes = [c for c in changes if c.slug in stock]
            shown = owned_changes[:3] if owned_changes else changes[:3]
            prefix = "MY STOCK MOVED: " if owned_changes else "MARKET MOVED: "
            alert = prefix + "  •  ".join(c.summary() for c in shown)
            self._market_alert_text = alert
            self._market_alert_until = time.time() + 20.0
            self.tracer.log(f"MARKET_ALERT {alert}", console=True)

    def _reset_inventory(self) -> None:
        self.inventory.clear()
        self._rescan_active = True
        self._rescan_saw_treasure = False
        acc_tag = self.account_mgr.current.short_tag
        acc_s = f" ({acc_tag})" if acc_tag else ""
        self._market_alert_text = (
            f"FRESH SCAN [F5]{acc_s}: Open Items → TREASURE & scroll top→bottom slowly to learn ALL your fruits!"
        )
        self._market_alert_until = time.time() + 25.0
        self.tracer.log(f"HOTKEY reset & fresh scan inventory{acc_s} (F5)", console=True)

    def _toggle_trade_split(self) -> None:
        self.trade_split = not self.trade_split
        self.tracer.log(f"HOTKEY trade_split={self.trade_split}", console=True)

    def _toggle_source(self) -> None:
        self.roblox_only = not self.roblox_only
        self.capturer.roblox_only = self.roblox_only
        self.stabilizer.reset()
        self._last_analysis = None
        self._last_frame_thumb = None
        self.tracer.log(
            f"HOTKEY source={'Roblox' if self.roblox_only else 'FullScreen'}",
            console=True,
        )

    def _toggle_visible(self) -> None:
        self.visible = not self.visible
        self.tracer.log(f"HOTKEY visible={self.visible}", console=True)

    def _refresh_prices(self) -> None:
        self.tracer.log("HOTKEY manual price refresh (F9)", console=True)
        self.catalog.trigger_refresh()

    def _toggle_mode(self) -> None:
        self.price_mode = "perm" if self.price_mode == "physical" else "physical"
        self.tracer.log(f"HOTKEY price_mode={self.price_mode}", console=True)

    def _toggle_trace(self) -> None:
        self.tracer.enabled = not self.tracer.enabled
        if self.tracer.enabled:
            self.tracer.write_header()
            self.tracer.log(
                f"TRACE_ENABLED lwa_ok={self.overlay.lwa_ok} wda_ok={self.overlay.wda_ok} dxcam_ok={self.capturer.dxcam_ok}",
                console=True,
            )
        else:
            print("[BFV] Trace logging OFF")

    def start(self) -> None:
        self.catalog.start_background_sync()
        self.detector.start_ocr_worker()
        self.auto_trainer.start()
        # Brief show/hide to initialize HWND styles & verify WDA_EXCLUDEFROMCAPTURE at startup
        self.overlay.show()
        self.overlay.hide()
        self.tracer.log(
            f"STARTUP lwa_ok={self.overlay.lwa_ok} wda_ok={self.overlay.wda_ok} "
            f"dxcam_ok={self.capturer.dxcam_ok} cached_items={len(self.catalog.all_items())} "
            f"ml_ok={self.detector.ml_model.is_loaded} qty_ml={self.detector.qty_ml.is_loaded} "
            f"trade_ml={self.detector.trade_ml.is_loaded} mem_cards={len(self.detector._cache_entries)} "
            f"schedule={self.cfg.price_refresh_schedule} fps={self.fps}",
            console=True,
        )

        self._worker_thread = threading.Thread(
            target=self._capture_loop, daemon=True, name="LiveVisionLoop"
        )
        self._worker_thread.start()

    def _check_config_hot_reload(self, force: bool = False) -> None:
        """Hot-reload config.json edits live without restarting the overlay."""
        now = time.monotonic()
        if not force and (now - self._last_cfg_check) < 2.5:
            return
        self._last_cfg_check = now
        try:
            mt = self._config_path.stat().st_mtime
        except OSError:
            return
        if not force and mt == self._config_mtime:
            return
        self._config_mtime = mt
        try:
            new_cfg = load_config(self._config_path)
            self.cfg = new_cfg
            self.fps = new_cfg.fps
            self.capturer.target_fps = new_cfg.fps
            self.account_menu_enabled = new_cfg.account_menu_enabled
            self.ai_autopilot = new_cfg.ai_autopilot
            self.anchor_price_egp = new_cfg.anchor_price_egp
            self.usdt_to_egp = new_cfg.usdt_to_egp
            self.show_cash_on_overlay = new_cfg.show_cash_on_overlay
            self.show_goal_step_hud = new_cfg.show_goal_step_hud
            self.avoid_roblox_chat = new_cfg.avoid_roblox_chat
            self.allow_overlay_screenshots = new_cfg.allow_overlay_screenshots
            self.auto_reveal_for_screenshots = new_cfg.auto_reveal_for_screenshots
            self._goal_step_cache_key = None
            self.overlay_font_scale = new_cfg.overlay_font_scale
            self.flight_recorder.enabled = new_cfg.record_trade_dataset
            self.audio.enabled = new_cfg.smart_audio_enabled
            self.advisor.chat_enabled = new_cfg.chat_enabled
            self.advisor.min_profit_worth = new_cfg.min_profit_worth
            self.advisor.min_win_pct = new_cfg.min_win_pct
            self.advisor.max_win_pct = new_cfg.max_win_pct
            self.advisor.max_patterns = new_cfg.max_patterns
            self.ledger.max_trades_8h = new_cfg.max_trades_8h
            self.tracer.enabled = new_cfg.enable_trace
            self.overlay.update_hotkeys(new_cfg.hotkeys)
            self._apply_active_account_economy()
            if not force:
                self._market_alert_text = "⚡ Live Config Reloaded (config.json)"
                self._market_alert_until = time.time() + 4.0
            self.tracer.log("CONFIG_HOT_RELOAD applied live from config.json", console=True)
        except Exception as exc:
            self.tracer.log(f"CONFIG_HOT_RELOAD_ERR {exc}", console=True)

    def _capture_loop(self) -> None:
        idle_interval = 0.45  # ~2.2 FPS when walking/fighting (no cards open) -> ~0% CPU/GPU!
        while not self._stop_event.is_set():
            try:
                self._check_config_hot_reload()
                active_interval = 1.0 / max(1, self.fps)
                self._capture_tick(active_interval, idle_interval)
            except Exception as exc:
                consec = self.health.record_exception("capture_loop", exc)
                self.tracer.log(
                    f"CAPTURE_LOOP_ERROR consec={consec} {type(exc).__name__}: {exc}",
                    console=True,
                )
                if consec >= 3:
                    # Auto-recovery: reset stabilizer & capture caches cleanly so overlay NEVER dies!
                    self.stabilizer.reset()
                    self._last_analysis = None
                    self._last_frame = None
                    self._last_frame_thumb = None
                    self.health.record_recovery(f"Reset stabilizer after {consec} consecutive capture errors")
                    time.sleep(0.5)
                else:
                    time.sleep(0.15)

    def _capture_tick(self, active_interval: float, idle_interval: float) -> None:
        t0 = time.perf_counter()

        if not self.visible:
            self._bridge.state_ready.emit(
                OverlayState(
                    region=None,
                    analysis=None,
                    price_mode=self.price_mode,
                    trade_split=self.trade_split,
                    roblox_only=self.roblox_only,
                    visible=False,
                    sync_status=self.catalog.status_text,
                    trace_on=self.tracer.enabled,
                )
            )
            time.sleep(0.25)
            return

        tile_clicked = False
        region = self.capturer.get_region()
        if region is None:
            self.stabilizer.reset()
            self._last_analysis = None
            self._last_frame = None
            self._last_frame_thumb = None
            self.tracer.log_frame(
                backend="no_window",
                region_str="None",
                raw_boxes=0,
                raw_dets=0,
                stable_dets=0,
                total_str="0",
                elapsed_ms=0.0,
                frame_diff=0.0,
            )
            analysis = None
        else:
            # Multi-Account Window & Bag Auto-Switch:
            # 1) If user clicked onto a DIFFERENT Roblox window, clear visual stabilizer immediately
            if region.hwnd and self._active_hwnd and region.hwnd != self._active_hwnd:
                self.stabilizer.reset()
                self._last_analysis = None
                self._last_frame = None
                self._last_frame_thumb = None
            if region.hwnd:
                self._active_hwnd = region.hwnd

            # 2) Resolve exact Roblox UserId/Username for this window's PID and swap isolated Bag + Ledger!
            prof, switched_acc = self.account_mgr.resolve_for_pid(
                region.pid, region.all_roblox_pids
            )
            if self.account_mgr.pid_unresolved:
                self._market_alert_text = "Account unresolved: Roblox window PID has no matching log; account data is read-only."
                self._market_alert_until = time.time() + 2.0
                self._bridge.state_ready.emit(
                    OverlayState(
                        region=region,
                        analysis=None,
                        price_mode=self.price_mode,
                        trade_split=self.trade_split,
                        roblox_only=self.roblox_only,
                        visible=self.visible,
                        sync_status="Account unresolved; matching Roblox PID to Player log.",
                        trace_on=self.tracer.enabled,
                        account_label="Unresolved",
                        market_alert=self._market_alert_text,
                    )
                )
                time.sleep(0.25)
                return
            if prof.user_id != "default":
                self.inventory.account_meta = {
                    "user_id": prof.user_id,
                    "username": prof.username,
                    "display_name": prof.display_name,
                }
            if switched_acc:
                self._active_uid = prof.user_id
                n_types = self.inventory.switch_file(
                    prof.inventory_path,
                    account_meta={
                        "user_id": prof.user_id,
                        "username": prof.username,
                        "display_name": prof.display_name,
                    },
                )
                self.ledger.switch_file(prof.ledger_path)
                self._apply_active_account_economy()
                self.behavior_ai.finalize_session(outcome="")
                self.flight_recorder.finalize_session(outcome="")
                self.detector._last_outcome_result = ("", 0.0)
                # Reset per-session trade/sweep state so two accounts NEVER bleed into each other
                self._treasure_sweep_seen.clear()
                self._treasure_saw_top = False
                self._treasure_saw_mid = False
                self._treasure_saw_bottom = False
                self._treasure_single_page_streak = 0
                self._treasure_single_page_signature = ()
                self._treasure_scan_complete = False
                self._in_treasure_prev = False
                # Drop trade/session state before processing frames from the newly active account.
                self.completion.reset()
                self.anti_swap.reset()
                self.logic_auditor.reset_trade()
                self.audio.reset_trade()
                self._was_in_trade = False
                self._last_your_offer = []
                self._last_their_offer = []
                self._ready_offer_candidate_sig = ()
                self._ready_offer_candidate_streak = 0
                self._ready_your_offer_candidate_sig = ()
                self._ready_your_offer_candidate_streak = 0
                self._pending_their_sig = ()
                self._pending_their_streak = 0
                self._pending_your_sig = ()
                self._pending_your_streak = 0
                self._auto_armed_their_sig = None
                self._user_cancelled_sig = None
                self._pending_blocked_slug = ""
                self._trade_blocked_slugs.clear()
                self._trade_max_slug_qty.clear()
                self._trade_receiver_cap = None
                self._red_toast_streak = 0
                self._empty_picker_streak = 0
                self._sweetened_for_sig = None
                self._force_rearm_queue = False
                self._picker_click_watch_until = 0.0
                if self.fill_queue.is_active():
                    self.fill_queue.reset_trade_session()
                qs_now = self.ledger.quota_status(mode=self.price_mode)
                if n_types > 0:
                    self._market_alert_text = (
                        f"👤 Account: {prof.full_label} • Bag: {n_types} fruit types • "
                        f"Trades: {qs_now.trades_left}/{qs_now.max_trades_8h}"
                    )
                else:
                    self._market_alert_text = (
                        f"👤 Account: {prof.full_label} • New Bag (0 fruits) — "
                        f"Open Items → TREASURE once to save this account's fruits!"
                    )
                self._market_alert_until = time.time() + 7.0
                self.tracer.log(
                    f"ACCOUNT_SWITCH uid={prof.user_id} user={prof.username} bag_types={n_types}",
                    console=True,
                )

            last_a = self._last_analysis
            if last_a is not None and last_a.active_tab == "trade":
                tile_clicked = self.fill_queue.poll_picker_tile_click(
                    last_a.left_picker_open,
                    last_a.trade_box,
                    last_a.frame_size,
                    region.left,
                    region.top,
                    region.width,
                    region.height,
                    picker_scrolling=bool(getattr(last_a, "picker_scrolling", False)),
                )
                if tile_clicked:
                    self._picker_click_watch_until = time.monotonic() + 0.9
            now_mono = time.monotonic()
            post_click_watch = now_mono < self._picker_click_watch_until
            watching_outcome = self.completion.is_watching_outcome()
            picker_queue_watch = bool(
                last_a is not None and last_a.left_picker_open and self.fill_queue.is_active()
            )

            if self.overlay.is_screenshot_reveal_active():
                # Keep current clean badges/HUD visible to screenshot tools without feeding overlay back into OCR
                time.sleep(active_interval)
                return

            frame, backend = self.capturer.grab_with_info(
                region,
                allow_mss_on_unchanged=(
                    self._last_analysis is None or post_click_watch or watching_outcome
                ),
            )
            reg_str = f"({region.left},{region.top},{region.width}x{region.height})"

            if frame is not None:
                # 0.04ms strided diff check BEFORE running vision!
                # Note: while '+' Search is open, clicking a fruit only changes the small bottom-left
                # 'Value: $X' counter (~0.14 diff across 64x40 samples), so bypass coarse skip there!
                fh, fw = frame.shape[:2]
                sy = max(1, fh // 40)
                sx = max(1, fw // 64)
                small_g = frame[::sy, ::sx, 1].astype(np.float32)
                if (
                    self._last_frame_thumb is not None
                    and self._last_frame_thumb.shape == small_g.shape
                ):
                    quick_diff = float(np.abs(small_g - self._last_frame_thumb).mean())
                else:
                    quick_diff = 999.0

                cache_ver = self.detector.cache_version
                diff_gate = 0.0 if (post_click_watch or watching_outcome) else (0.02 if picker_queue_watch else 1.2)
                if (
                    quick_diff < diff_gate
                    and self._last_analysis is not None
                    and cache_ver == self._last_cache_ver
                ):
                    analysis = self._last_analysis
                    self.tracer.log_frame(
                        backend=f"{backend}_skip",
                        region_str=reg_str,
                        raw_boxes=getattr(self.detector, "last_raw_box_count", 0),
                        raw_dets=len(analysis.detections),
                        stable_dets=len(analysis.detections),
                        total_str=format_value(analysis.grand_total(self.price_mode)),
                        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                        frame_diff=quick_diff,
                    )
                else:
                    self._last_frame = frame
                    self._last_frame_thumb = small_g
                    self._last_cache_ver = cache_ver
                    raw = self.detector.analyze_frame(
                        frame, sync_ocr=False, trade_mode=self.trade_split
                    )
                    analysis = self.stabilizer.update(frame, raw)
                    self._last_analysis = analysis
                    self.tracer.log_frame(
                        backend=backend,
                        region_str=reg_str,
                        raw_boxes=getattr(self.detector, "last_raw_box_count", 0),
                        raw_dets=len(raw.detections),
                        stable_dets=len(analysis.detections),
                        total_str=format_value(analysis.grand_total(self.price_mode)),
                        elapsed_ms=analysis.elapsed_ms,
                        frame_diff=self.stabilizer.last_frame_diff,
                    )
            else:
                # Screen pixels didn't change (dxcam_unchanged), BUT background OCR may have
                # finished! Re-apply cached OCR results immediately onto the last captured frame.
                cache_ver = self.detector.cache_version
                if (
                    self._last_frame is not None
                    and cache_ver != self._last_cache_ver
                ):
                    self._last_cache_ver = cache_ver
                    raw = self.detector.analyze_frame(
                        self._last_frame, sync_ocr=False, trade_mode=self.trade_split
                    )
                    analysis = self.stabilizer.update(self._last_frame, raw)
                    self._last_analysis = analysis
                    self.tracer.log_frame(
                        backend=f"{backend}_ocr_sync",
                        region_str=reg_str,
                        raw_boxes=getattr(self.detector, "last_raw_box_count", 0),
                        raw_dets=len(raw.detections),
                        stable_dets=len(analysis.detections),
                        total_str=format_value(analysis.grand_total(self.price_mode)),
                        elapsed_ms=analysis.elapsed_ms,
                        frame_diff=0.0,
                    )
                else:
                    analysis = self._last_analysis
                    stable_n = len(analysis.detections) if analysis else 0
                    tot_s = format_value(analysis.grand_total(self.price_mode)) if analysis else "0"
                    self.tracer.log_frame(
                        backend=backend,
                        region_str=reg_str,
                        raw_boxes=-1,
                        raw_dets=-1,
                        stable_dets=stable_n,
                        total_str=tot_s,
                        elapsed_ms=0.0,
                        frame_diff=0.0,
                        note=f"held_prev err={self.capturer.last_error}" if backend.endswith("error") else "held_prev",
                    )

        trade_advice: TradeAdvice | None = None
        trade_verdict: TradeVerdict | None = None
        shield_alert: ShieldAlert | None = None
        auto_trade = False
        split_x = 0.0
        your_ready = False
        their_ready = False
        their_offer_uncertain = False
        active_tab = analysis.active_tab if analysis is not None else ""
        if analysis is not None:
            fw = float(analysis.frame_size[0]) if analysis.frame_size[0] > 0 else (
                float(region.width) if region else 1920.0
            )
            fh = float(analysis.frame_size[1]) if analysis.frame_size[1] > 0 else (
                float(region.height) if region else 1080.0
            )
            if active_tab == "trade":
                auto_trade = True
                split_x = (
                    analysis.trade_split_x
                    if analysis.trade_split_x > 0.0
                    else (fw / 2.0)
                )
            else:
                auto_trade, detected_split_x = (
                    (False, fw / 2.0)
                    if active_tab != ""
                    else detect_trade_layout(analysis.detections, fw, fh)
                )
                split_x = detected_split_x if auto_trade else (fw / 2.0)
            effective_trade = self.trade_split or auto_trade

            if not effective_trade:
                if self._was_in_trade:
                    # Open 7.5s post-trade message watch (NEVER log until 'Trade completed!' appears!)
                    self.completion.on_trade_closed()
                    self.anti_swap.reset()
                    self.audio.reset_trade()
                    self.logic_auditor.reset_trade()
                    if not self.upgrade_planner_on:
                        self.fill_queue.reset_trade_session()
                self._was_in_trade = False

                # Watch top notification band ONLY during the brief post-trade window for 'Trade completed!'
                if self.completion.is_watching_outcome() and self._last_frame is not None:
                    outcome = self.detector.detect_trade_outcome_toast(self._last_frame, sync=False)
                    confirmed = self.completion.confirm_from_message(outcome)
                    if confirmed is not None:
                        done_y, done_t = confirmed
                        _, log_msg = self.ledger.record_trade(
                            done_y,
                            done_t,
                            mode=self.price_mode,
                            inventory=self.inventory,
                            source="trade_completed_msg",
                            catalog_updated_at=self.catalog.last_updated,
                        )
                        ai_note = self.behavior_ai.finalize_session(outcome="completed")
                        self._record_hunter_trade_outcome(done_y, done_t)
                        self.flight_recorder.finalize_session(
                            outcome="completed", outcome_frame_bgr=self._last_frame
                        )
                        self._schedule_web_hub_sync(force=True)
                        self._market_alert_text = log_msg
                        self._market_alert_until = time.time() + 9.0
                        self.tracer.log(f"TRADE_COMPLETED_VERIFIED {log_msg} | {ai_note}", console=True)
                    elif outcome == "cancelled":
                        ai_note = self.behavior_ai.finalize_session(outcome="cancelled")
                        self.flight_recorder.finalize_session(
                            outcome="cancelled", outcome_frame_bgr=self._last_frame
                        )
                        self.tracer.log(f"TRADE_CANCELLED_MSG_DETECTED | {ai_note}", console=True)
                elif not self.completion.is_watching_outcome():
                    # Post-trade watch ended (or exited without mutual Ready): finalize Behavioral AI session!
                    ai_note = self.behavior_ai.finalize_session(outcome="")
                    self.flight_recorder.finalize_session(outcome="")
                    if ai_note:
                        self.tracer.log(f"BEHAVIOR_AI_LEARNED {ai_note}", console=True)
                self._last_your_offer = []
                self._last_their_offer = []
                self._ready_offer_candidate_sig = ()
                self._ready_offer_candidate_streak = 0
                self._ready_your_offer_candidate_sig = ()
                self._ready_your_offer_candidate_streak = 0
                self._pending_their_sig = ()
                self._pending_their_streak = 0
                self._pending_your_sig = ()
                self._pending_your_streak = 0
                self._auto_armed_their_sig = None
                self._user_cancelled_sig = None
                self._trade_blocked_slugs.clear()
                self._trade_max_slug_qty.clear()
                self._trade_receiver_cap = None
                self._red_toast_streak = 0
                self._empty_picker_streak = 0
                self._sweetened_for_sig = None
                self._force_rearm_queue = False
                self._picker_click_watch_until = 0.0
                # STRICTLY save owned tradable fruits ONLY when inside the Treasure tab!
                # (Never Wardrobe cosmetic skins, never Trade opponent items, never unknown screens!)
                if active_tab == "treasure":
                    self._treasure_miss_streak = 0
                    if not self._in_treasure_prev:
                        self._treasure_sweep_seen.clear()
                        self._treasure_saw_top = False
                        self._treasure_saw_mid = False
                        self._treasure_saw_bottom = False
                        self._treasure_single_page_streak = 0
                        self._treasure_single_page_signature = ()
                        self._treasure_scan_complete = False
                    self._in_treasure_prev = True
                    if analysis.treasure_scroll_pos == "top":
                        self._treasure_saw_top = True
                    elif analysis.treasure_scroll_pos == "mid":
                        self._treasure_saw_mid = True
                    elif analysis.treasure_scroll_pos == "bottom":
                        self._treasure_saw_bottom = True
                    if analysis.treasure_scroll_pos == "single_page":
                        stable_items = tuple(sorted(
                            (d.item.slug, max(1, int(d.quantity))) for d in analysis.detections
                            if d.method in {"hybrid", "ocr"} and d.confidence >= 0.78
                        ))
                        if stable_items and stable_items == self._treasure_single_page_signature:
                            self._treasure_single_page_streak += 1
                        elif stable_items:
                            self._treasure_single_page_signature = stable_items
                            self._treasure_single_page_streak = 1
                        else:
                            self._treasure_single_page_signature = ()
                            self._treasure_single_page_streak = 0
                    else:
                        self._treasure_single_page_streak = 0
                        self._treasure_single_page_signature = ()
                    async_treasure_dets = self.detector.drain_treasure_ocr_results()
                    all_treasure_dets = list(analysis.detections) + async_treasure_dets
                    for d in all_treasure_dets:
                        if d.method in {"hybrid", "ocr"} and d.confidence >= 0.78:
                            self._treasure_sweep_seen[d.item.slug] = max(1, int(d.quantity))
                    if self._rescan_active:
                        self._rescan_saw_treasure = True
                    if self.inventory.update_from_detections(all_treasure_dets):
                        n_dist = self.inventory.count_distinct()
                        n_tot = self.inventory.count_total_units()
                        self.tracer.log(
                            f"INVENTORY_SAVED distinct={n_dist} total={n_tot}"
                        )
                        self._schedule_web_hub_sync(force=False, min_interval_sec=4.0)
                        if self._account_menu_win is not None and self._account_menu_win.isVisible():
                            QTimer.singleShot(0, self._account_menu_win.refresh_ui)
                        if self._rescan_active:
                            self._market_alert_text = (
                                f"SCANNING TREASURE ✓ {n_dist} fruit types ({n_tot} total) "
                                f"— Keep scrolling down to bottom!"
                            )
                            self._market_alert_until = time.time() + 12.0
                else:
                    # Wait 3 consecutive non-treasure frames before exiting sweep (prevents reset on scroll flicker)
                    self._treasure_miss_streak += 1
                    async_tail = self.detector.drain_treasure_ocr_results()
                    if async_tail and self._in_treasure_prev:
                        for d in async_tail:
                            if d.method in {"hybrid", "ocr"} and d.confidence >= 0.78:
                                self._treasure_sweep_seen[d.item.slug] = max(1, int(d.quantity))
                        if self.inventory.update_from_detections(async_tail):
                            self._schedule_web_hub_sync(force=False, min_interval_sec=4.0)
                    if self._in_treasure_prev and self._treasure_miss_streak < 3 and not active_tab:
                        pass
                    else:
                        # Phase 3B: On leaving Treasure after a COMPLETE top->bottom sweep, auto-remove stale fruits!
                        saw_multipage_scroll = (
                            self._treasure_saw_top or self._treasure_saw_mid or self._treasure_saw_bottom
                        )
                        single_page_complete = (
                            self._treasure_single_page_streak >= 3 and not saw_multipage_scroll
                        )
                        multipage_complete = (
                            self._treasure_saw_top and self._treasure_saw_mid
                            and self._treasure_saw_bottom and len(self._treasure_sweep_seen) >= 8
                        )
                        if (
                            self._in_treasure_prev
                            and (single_page_complete or multipage_complete)
                            and not self._rescan_active
                        ):
                            removed = self.inventory.reconcile_full_sweep(
                                self._treasure_sweep_seen, min_distinct=1 if single_page_complete else 8
                            )
                            self._treasure_scan_complete = True
                            n_dist = self.inventory.count_distinct()
                            n_tot = self.inventory.count_total_units()
                            self._market_alert_text = (
                                f"✓ Treasure synced: {n_dist} types / {n_tot} fruits"
                                + (f" • removed {removed} stale type(s)" if removed else "")
                            )
                            self._market_alert_until = time.time() + 6.0
                            self.tracer.log(
                                f"INVENTORY_AUTOSYNC_COMPLETE seen={len(self._treasure_sweep_seen)} "
                                f"distinct={n_dist} total={n_tot} removed={removed}",
                                console=True,
                            )
                            self._schedule_web_hub_sync(force=True)
                            if self._account_menu_win is not None and self._account_menu_win.isVisible():
                                QTimer.singleShot(0, self._account_menu_win.refresh_ui)
                        self._in_treasure_prev = False
                        if self._rescan_active and self._rescan_saw_treasure:
                            # User finished scrolling Treasure and closed it!
                            self._rescan_active = False
                            self._rescan_saw_treasure = False
                            n_dist = self.inventory.count_distinct()
                            n_tot = self.inventory.count_total_units()
                            self._market_alert_text = (
                                f"✓ INVENTORY SYNCED: {n_dist} fruit types ({n_tot} total) saved!"
                            )
                            self._market_alert_until = time.time() + 7.0
                            self.tracer.log(
                                f"INVENTORY_RESCAN_DONE distinct={n_dist} total={n_tot}",
                                console=True,
                            )
                            self._schedule_web_hub_sync(force=True)
                            if self._account_menu_win is not None and self._account_menu_win.isVisible():
                                QTimer.singleShot(0, self._account_menu_win.refresh_ui)
            else:
                self._was_in_trade = True
                self._in_treasure_prev = False
                your_ready = analysis.your_ready
                their_ready = analysis.their_ready
                their_live_beli = analysis.their_live_beli
                raw_your_offer = [
                    d for d in analysis.detections if (d.bbox[0] + d.bbox[2] / 2.0) < split_x
                ]
                their_offer = [
                    d for d in analysis.detections if (d.bbox[0] + d.bbox[2] / 2.0) >= split_x
                ]
                last_known_their_card_count = len(self._last_their_offer)
                # Ready dims cards and the countdown can cover them. A reduced card count must
                # persist across several frames before it is trusted as a real removal; until
                # then retain the last-known offer and suspend recommendations/queued additions.
                if their_ready and self._last_their_offer and len(their_offer) < len(self._last_their_offer):
                    candidate_sig = tuple(sorted((d.item.slug, max(1, d.quantity)) for d in their_offer))
                    if candidate_sig == self._ready_offer_candidate_sig:
                        self._ready_offer_candidate_streak += 1
                    else:
                        self._ready_offer_candidate_sig = candidate_sig
                        self._ready_offer_candidate_streak = 1
                    # Empty offers remain uncertain while Ready: do not auto-generate opening adds.
                    their_offer_uncertain = not their_offer or self._ready_offer_candidate_streak < 6
                else:
                    self._ready_offer_candidate_sig = ()
                    self._ready_offer_candidate_streak = 0
                    their_offer_uncertain = False

                # Real-time Beli checksum: if their_live_beli differs from detected their_offer Beli sum by >150_000,
                # mark the offer uncertain (but don't disable completion watcher).
                if their_live_beli is not None and not their_offer_uncertain:
                    detected_beli = sum(
                        _trade_beli_price(d.item) * max(1, d.quantity)
                        for d in their_offer
                        if d.method in {"hybrid", "ocr"}
                    )
                    beli_gap = abs(their_live_beli - detected_beli)
                    if beli_gap > 150_000:
                        their_offer_uncertain = True
                        # Log via LogicAuditor without disabling completion watcher
                        from bfv.logic_auditor import LogicAuditor
                        LogicAuditor(self.base_dir)._emit_anomaly(
                            "THEIR_LIVE_BELI_GAP",
                            "SUSPICIOUS",
                            f"Roblox Value=${their_live_beli:,} != Detected Their Beli=${detected_beli:,}",
                            {"live_beli": their_live_beli, "detected_beli": detected_beli},
                        )
                if their_offer_uncertain and self.fill_queue.is_active():
                    self.fill_queue.clear(clear_clipboard=True)
                    self.tracer.log(
                        "READY_OFFER_UNCERTAIN: recognized fewer opponent cards; cleared stale fill queue",
                        console=True,
                    )
                # Track red top toast streak for fast, zero-false-positive space detection
                if analysis.red_toast_visible:
                    self._red_toast_streak += 1
                else:
                    self._red_toast_streak = 0

                has_err_now = bool(
                    analysis.blocked_trade_fruit
                    or analysis.receiver_full_toast
                    or self._red_toast_streak >= 2
                )

                # First: if '+' Search is open and no error toast fired, advance Ctrl+V immediately
                # via live bottom-left Beli BEFORE building your_offer so newly added fruits are included!
                early_q_msg: str | None = None
                if analysis.left_picker_open and not their_offer_uncertain:
                    early_q_msg = self.fill_queue.sync_with_offer(
                        list(self._last_your_offer),
                        picker_open=True,
                        live_your_beli=analysis.your_live_beli,
                        picker_tile_clicked=tile_clicked,
                        has_error_toast=has_err_now,
                        picker_scrolling=bool(getattr(analysis, "picker_scrolling", False)),
                    )
                    if self.fill_queue.last_out_of_order:
                        self.awareness.note_out_of_order()

                # Synthesize full `your_offer` EVEN WHILE '+' Search covers Left slots (using Beli-verified steps!)
                if analysis.left_picker_open:
                    your_offer = list(self._last_your_offer)
                    for extra_it in self.fill_queue.newly_placed_items_since_activate(self._last_your_offer):
                        your_offer.append(
                            DetectedFruit(
                                item=extra_it,
                                bbox=(0, 0, 8, 8),
                                confidence=0.95,
                                method="picker-verified",
                                quantity=1,
                            )
                        )
                elif your_ready and self._last_your_offer and len(raw_your_offer) < len(self._last_your_offer):
                    # Countdown/Ready can partially cover cards. Require a stable reduced offer
                    # across frames before accepting removals; otherwise retain the full snapshot.
                    candidate_sig = tuple(sorted((d.item.slug, max(1, d.quantity)) for d in raw_your_offer))
                    if candidate_sig == self._ready_your_offer_candidate_sig:
                        self._ready_your_offer_candidate_streak += 1
                    else:
                        self._ready_your_offer_candidate_sig = candidate_sig
                        self._ready_your_offer_candidate_streak = 1
                    if not raw_your_offer or self._ready_your_offer_candidate_streak < 6:
                        your_offer = list(self._last_your_offer)
                    else:
                        your_offer = raw_your_offer
                        self._last_your_offer = raw_your_offer
                else:
                    self._ready_your_offer_candidate_sig = ()
                    self._ready_your_offer_candidate_streak = 0
                    your_offer = raw_your_offer
                    self._last_your_offer = raw_your_offer
                if not analysis.left_picker_open and your_offer:
                    self.inventory.ensure_at_least_from_trade_offer(your_offer)

                # Ready/countdown can obscure the slots, but an observed live offer always wins.
                # Otherwise a player can change fruits while Ready is being toggled and the
                # calculator would keep valuing the old snapshot.
                observed_their_offer = their_offer
                if their_offer_uncertain:
                    their_offer = list(self._last_their_offer)
                else:
                    their_offer = select_live_trade_offer(
                        observed_their_offer,
                        self._last_their_offer,
                        preserve_if_empty=their_ready,
                    )
                if their_ready and (not observed_their_offer or their_offer_uncertain) and their_offer:
                    # Preserve the last offer only as explicitly last-known while Ready obscures cards.
                    # Use is_retained=True to mark offers kept across Ready obscuration;
                    # do NOT overwrite self._last_their_offer with retained offers that
                    # have confidence 0.74..0.79 to preserve their trade eligibility.
                    their_offer = [replace(d, is_retained=True) for d in their_offer
                                   if not (0.74 <= d.confidence <= 0.79)]
                if their_offer:
                    # Keep overlays and trade logic in sync with the same live offer snapshot.
                    # Filter out retained offers from _last_their_offer to preserve
                    # confidence 0.74..0.79 eligibility; only keep non-retained copies.
                    retained = [d for d in their_offer if d.is_retained]
                    non_retained = [d for d in their_offer if not d.is_retained]
                    analysis.detections = [
                        d for d in analysis.detections
                        if (d.bbox[0] + d.bbox[2] / 2.0) < split_x
                    ] + non_retained
                    # Only persist non-retained offers to _last_their_offer so that
                    # retained offers (confidence 0.74..0.79) keep their trade eligibility.
                    self._last_their_offer = list(non_retained) if non_retained else []
                else:
                    self._last_their_offer = []

                # Self-Healing Empty-Picker Bag Sync:
                # If user pasted the queued search code inside '+ Search' and 0 tiles exist in their bag,
                # immediately prune that depleted item from saved inventory & swap Ctrl+V!
                depleted_bag_slug = ""
                if analysis.picker_empty_results:
                    self._empty_picker_streak = getattr(self, "_empty_picker_streak", 0) + 1
                else:
                    self._empty_picker_streak = 0
                if self._empty_picker_streak >= 2 and self.fill_queue.is_active():
                    snap_emp = self.fill_queue.snapshot()
                    if snap_emp.next_step is not None:
                        q_al = re.sub(r"[^a-z0-9]", "", (analysis.picker_query_text or "").lower())
                        ns_al = re.sub(r"[^a-z0-9]", "", snap_emp.next_step.search_text.lower())
                        it_al = re.sub(r"[^a-z0-9]", "", snap_emp.next_step.item.name.lower())
                        matched_q = bool(
                            len(q_al) >= 2
                            and ns_al
                            and (
                                q_al[:2] == ns_al[:2]
                                or q_al[:2] == it_al[:2]
                                or SequenceMatcher(None, q_al[: max(3, len(ns_al))], ns_al).ratio() >= 0.58
                            )
                        )
                        if matched_q:
                            dep_slug = snap_emp.next_step.item.slug
                            placed_now = sum(
                                max(1, d.quantity) for d in your_offer if d.item.slug == dep_slug
                            )
                            self.inventory.sync_item_max_stock(dep_slug, placed_now)
                            self._trade_max_slug_qty[dep_slug] = placed_now
                            if placed_now <= 0:
                                self._trade_blocked_slugs.add(dep_slug)
                            depleted_bag_slug = dep_slug
                            self._force_rearm_queue = True
                            self._user_cancelled_sig = None
                            self._empty_picker_streak = -8
                            self.tracer.log(
                                f"INVENTORY_EMPTY_SEARCH_SYNC slug={dep_slug} max_owned={placed_now} q={analysis.picker_query_text!r}",
                                console=True,
                            )

                # Dual-Engine 'Opponent Has No Space' Detector:
                #   1) Exact OCR fruit slug from red toast ('Receiver cannot receive "X" ... capacity of N')
                #   2) Smart Correlation: if user JUST clicked the queued fruit inside + Search (<1.6s ago),
                #      Beli did NOT increase, and Receiver-Full / Red Error Toast appeared (<4 slots used)!
                toast_confirmed_no_space = bool(analysis.blocked_trade_fruit)
                detected_blocked_slug = analysis.blocked_trade_fruit or getattr(self, "_pending_blocked_slug", "")
                self._pending_blocked_slug = ""
                if not detected_blocked_slug and len(your_offer) < 4:
                    recent_st = self.fill_queue.recent_picker_click_step(max_age_sec=1.6)
                    if recent_st is not None and (analysis.receiver_full_toast or self._red_toast_streak >= 2):
                        detected_blocked_slug = recent_st.item.slug
                        toast_confirmed_no_space = True

                newly_blocked = ""
                newly_blocked_k = 0
                if detected_blocked_slug:
                    placed_k = sum(
                        max(1, d.quantity) for d in your_offer if d.item.slug == detected_blocked_slug
                    )
                    prev_k = self._trade_max_slug_qty.get(detected_blocked_slug)
                    if prev_k is None or placed_k < prev_k:
                        self._trade_max_slug_qty[detected_blocked_slug] = placed_k
                        if placed_k <= 0:
                            self._trade_blocked_slugs.add(detected_blocked_slug)
                        newly_blocked = detected_blocked_slug
                        newly_blocked_k = placed_k
                        if toast_confirmed_no_space:
                            self.behavior_ai.record_no_space(newly_blocked)
                        self._force_rearm_queue = True
                        self._user_cancelled_sig = None
                        self.tracer.log(
                            f"TRADE_RECEIVER_FULL fruit={newly_blocked} max_allowed={placed_k} cap={analysis.receiver_capacity}",
                            console=True,
                        )
                if (
                    analysis.receiver_capacity is not None
                    and analysis.receiver_capacity != self._trade_receiver_cap
                ):
                    self._trade_receiver_cap = analysis.receiver_capacity
                    self._force_rearm_queue = True
                    self.tracer.log(
                        f"TRADE_RECEIVER_CAP cap={self._trade_receiver_cap}",
                        console=True,
                    )

                # Clear stale fill_queue immediately when a block/depletion/cap forced a re-arm,
                # BEFORE logic_auditor.audit_trade_tick() inspects fill_queue.snapshot().
                if self._force_rearm_queue and self.fill_queue.is_active():
                    snap_pre = self.fill_queue.snapshot()
                    if snap_pre.next_step is not None:
                        ns_slug = snap_pre.next_step.item.slug
                        ns_placed = sum(max(1, d.quantity) for d in your_offer if d.item.slug == ns_slug)
                        if (
                            ns_slug in self._trade_blocked_slugs
                            or (ns_slug in self._trade_max_slug_qty and ns_placed >= self._trade_max_slug_qty[ns_slug])
                            or (self._trade_receiver_cap is not None and ns_placed >= self._trade_receiver_cap)
                        ):
                            self.fill_queue.clear()

                trade_verdict = evaluate_trade(your_offer, their_offer, self.price_mode)

                # Update live opponent psychology & Flight Recorder BEFORE advising so mood_delta applies instantly!
                if not their_offer_uncertain:
                    self.behavior_ai.observe_trade_tick(
                        your_offer=your_offer,
                        their_offer=their_offer,
                        mode=self.price_mode,
                        beli_ok=trade_verdict.beli_ok,
                        their_ready=their_ready,
                    )
                self.flight_recorder.observe_in_trade(
                    frame_bgr=self._last_frame,
                    account_label=self.account_mgr.current.short_tag,
                    your_offer=your_offer,
                    their_offer=their_offer,
                    mode=self.price_mode,
                    your_ready=your_ready,
                    their_ready=their_ready,
                    newly_blocked_slug=newly_blocked,
                    receiver_cap=self._trade_receiver_cap,
                    their_offer_uncertain=their_offer_uncertain,
                    recognized_their_cards=len(observed_their_offer),
                    last_known_their_cards=last_known_their_card_count,
                    ready_offer_stable_frames=self._ready_offer_candidate_streak,
                )

                dump_slugs, _, _ = self.flight_recorder.get_server_meta_radar()
                cross_tip = None if their_offer_uncertain else self.account_mgr.check_cross_account_rescue(
                    their_total=trade_verdict.their_total,
                    current_uid=self.account_mgr.current.user_id,
                    catalog=self.catalog,
                    mode=self.price_mode,
                    max_trades_8h=self.ledger.max_trades_8h,
                )

                self.advisor.trades_left_8h = self.ledger.quota_status(mode=self.price_mode).trades_left
                awareness_snap = self.awareness.update(
                    in_trade=True,
                    active_tab=active_tab,
                    analysis=analysis,
                    your_offer=your_offer,
                    their_offer=their_offer,
                    verdict=trade_verdict,
                    fill_snap=self.fill_queue.snapshot(),
                    their_offer_uncertain=their_offer_uncertain,
                    mode=self.price_mode,
                )
                trade_advice = self.advisor.advise(
                    your_offer,
                    their_offer,
                    self.price_mode,
                    blocked_slugs=self._trade_blocked_slugs,
                    receiver_capacity=self._trade_receiver_cap,
                    max_allowed_per_slug=self._trade_max_slug_qty,
                    server_dumping_slugs=dump_slugs,
                    cross_account_tip=cross_tip,
                    awareness_snap=awareness_snap,
                )
                if their_offer_uncertain or awareness_snap.suspend_aggressive_advice:
                    trade_advice.patterns = []
                    if their_offer_uncertain:
                        trade_advice.status_headline = (
                            "THEIR OFFER UNCLEAR — LAST KNOWN VALUE ONLY; WAIT FOR A CLEAR READ"
                        )
                # Real-time 100% Mathematical Logic Audit & Beli-Checksum Verifier!
                ooo_flag = bool(self.fill_queue.last_out_of_order)
                self.fill_queue.last_out_of_order = False
                if not their_offer_uncertain and self.logic_auditor.audit_trade_tick(
                    frame_bgr=self._last_frame,
                    analysis=analysis,
                    your_offer=your_offer,
                    their_offer=their_offer,
                    verdict=trade_verdict,
                    advice=trade_advice,
                    fill_snap=self.fill_queue.snapshot(),
                    blocked_slugs=self._trade_blocked_slugs,
                    max_slug_qty=self._trade_max_slug_qty,
                    receiver_cap=self._trade_receiver_cap,
                    mode=self.price_mode,
                    awareness_snap=awareness_snap,
                    stuck_step_age_sec=self.fill_queue.stuck_step_age(),
                    out_of_order_placed=ooo_flag,
                ):
                    self._force_rearm_queue = True

                self.fill_queue.update_space_metadata(
                    trade_advice.blocked_fruits, self._trade_receiver_cap
                )

                # Focused Scam Shield: ONLY when opponent clicks Accept (Ready!) on a way-off unequal value!
                if their_offer_uncertain:
                    shield_alert = ShieldAlert(active=False)
                else:
                    shield_alert = self.anti_swap.update(
                        your_offer=your_offer,
                        their_offer=their_offer,
                        mode=self.price_mode,
                        their_ready=their_ready,
                    )
                if shield_alert.active:
                    self.audio.notify_scam_shield()
                    if self.fill_queue.is_active():
                        self.fill_queue.clear()
                        self.tracer.log(f"SCAM_SHIELD {shield_alert.headline}", console=True)

                # Smart whisper-soft micro-audio cues (ONLY on newly blocked fruit or WIN+Ready!)
                if newly_blocked:
                    self.audio.notify_no_space_swapped()
                elif (
                    not their_offer_uncertain
                    and their_ready
                    and trade_verdict.diff > 0
                    and trade_verdict.your_total > 0
                    and trade_verdict.beli_ok
                ):
                    sig_w = (
                        tuple(sorted((d.item.slug, d.quantity) for d in your_offer)),
                        tuple(sorted((d.item.slug, d.quantity) for d in their_offer)),
                    )
                    self.audio.notify_opponent_ready_on_win(sig_w)

                # Arm post-trade watcher with latest valid offers; also check if 'Trade completed!' flashed right at end
                if not their_offer_uncertain:
                    self.completion.observe_in_trade(
                        your_offer=your_offer,
                        their_offer=their_offer,
                        beli_ok=trade_verdict.beli_ok,
                        your_ready=your_ready,
                        their_ready=their_ready,
                    )
                else:
                    self.completion.extend_watch_if_armed(your_ready, their_ready)
                if (your_ready and their_ready and not their_offer_uncertain) and self._last_frame is not None:
                    outcome_in = self.detector.detect_trade_outcome_toast(self._last_frame, sync=False)
                    confirmed_in = self.completion.confirm_from_message(outcome_in)
                    if confirmed_in is not None:
                        done_y, done_t = confirmed_in
                        _, log_msg = self.ledger.record_trade(
                            done_y,
                            done_t,
                            mode=self.price_mode,
                            inventory=self.inventory,
                            source="trade_completed_msg",
                            catalog_updated_at=self.catalog.last_updated,
                        )
                        ai_note = self.behavior_ai.finalize_session(outcome="completed")
                        self._record_hunter_trade_outcome(done_y, done_t)
                        self.flight_recorder.finalize_session(
                            outcome="completed", outcome_frame_bgr=self._last_frame
                        )
                        self._schedule_web_hub_sync(force=True)
                        self._market_alert_text = log_msg
                        self._market_alert_until = time.time() + 9.0
                        self.tracer.log(f"TRADE_COMPLETED_VERIFIED {log_msg} | {ai_note}", console=True)

                # Track stable verified opponent offer so we AUTO-COPY Suggestion #1 for Ctrl+V
                # without needing Alt+1, and IMMEDIATELY replace if Roblox reports Receiver full!
                verified_their = tuple(
                    sorted(
                        (d.item.slug, max(1, d.quantity))
                        for d in their_offer
                        if d.method in {"hybrid", "ocr"} or d.confidence >= 0.80
                    )
                )
                verified_your = tuple(
                    sorted(
                        (d.item.slug, max(1, d.quantity))
                        for d in your_offer
                        if d.method in {"hybrid", "ocr", "picker-verified"} or d.confidence >= 0.80
                    )
                )
                if verified_their == self._pending_their_sig:
                    self._pending_their_streak += 1
                else:
                    self._pending_their_sig = verified_their
                    self._pending_their_streak = 1

                if verified_your == self._pending_your_sig:
                    self._pending_your_streak += 1
                else:
                    self._pending_your_sig = verified_your
                    self._pending_your_streak = 1

                # 1) If user is ALREADY overpaying/fair or top advice is REMOVE, clear stale ADD queue!
                is_overpay_or_fair = (
                    trade_verdict is not None
                    and trade_verdict.their_total > 0
                    and trade_verdict.your_total >= trade_verdict.their_total
                )
                top_is_remove = bool(
                    trade_advice.patterns and trade_advice.patterns[0].direction == "remove_yours"
                )
                if (is_overpay_or_fair or top_is_remove) and self.fill_queue.is_active():
                    self.fill_queue.clear()
                elif (
                    self.fill_queue.is_active()
                    and bool(verified_their)
                    and verified_their != self._auto_armed_their_sig
                    and not trade_advice.patterns
                ):
                    # The opponent's offer changed but no safe recommendation exists; don't leave
                    # Ctrl+V armed with steps derived from their previous offer.
                    self.fill_queue.clear()

                # 2) If user manually placed a DIFFERENT fruit than what the queue expected,
                #    auto-resync to the NEW Suggestion #1 computed on top of their actual Left offer!
                off_script_resync = (
                    not is_overpay_or_fair
                    and not top_is_remove
                    and not analysis.left_picker_open
                    and bool(verified_their)
                    and self._pending_your_streak >= 2
                    and self.fill_queue.is_off_script(your_offer)
                )

                # Auto-arm Highest Opening Offer (#1 HIGH OFFER) on Ctrl+V when opponent hasn't started yet,
                # AND immediately override to react to THEIR offer the moment they place/change a fruit!
                # With AI Autopilot + synthesized `your_offer`, re-optimizes LIVE even while +Search stays open!
                # A confirmed no-space rejection may also replace the failed queued fruit while the picker stays open.
                can_arm_now = (
                    True
                    if self.ai_autopilot
                    or bool(newly_blocked)
                    else ((not analysis.left_picker_open) or (not your_offer and (analysis.your_live_beli or 0) == 0))
                )
                opener_ready = (
                    not verified_their
                    and not verified_your
                    and (analysis.your_live_beli or 0) == 0
                    and self._pending_their_streak >= 2
                    and self._auto_armed_their_sig != ()
                    and self._user_cancelled_sig != ()
                    and can_arm_now
                )
                opponent_ready = (
                    bool(verified_their)
                    and self._pending_their_streak >= 2
                    and verified_their != self._auto_armed_their_sig
                    and verified_their != self._user_cancelled_sig
                    and can_arm_now
                )

                # AI Autopilot Hesitation Closer: if opponent stares >=8s checking calc on our offer without Ready,
                # automatically arm a closer SAFE WIN sweetener (still 100% WIN!) into Ctrl+V to close the deal!
                hesitation_sweeten = False
                hes_pat_idx = 0
                cur_pair_sig = (verified_your, verified_their)
                snap_cur = self.fill_queue.snapshot()
                if (
                    self.ai_autopilot
                    and not is_overpay_or_fair
                    and not top_is_remove
                    and bool(verified_their)
                    and bool(verified_your)
                    and not their_ready
                    and "Checking Calc" in trade_advice.opponent_mood
                    and (not snap_cur.active or snap_cur.done)
                    and cur_pair_sig != self._sweetened_for_sig
                ):
                    for pidx, cand_p in enumerate(trade_advice.patterns):
                        if cand_p.direction == "add_yours" and cand_p.profit > 0 and cand_p.beli_ok:
                            hesitation_sweeten = True
                            hes_pat_idx = pidx
                            self._sweetened_for_sig = cur_pair_sig
                            break

                should_auto_arm = (
                    not their_offer_uncertain
                    and not is_overpay_or_fair
                    and not top_is_remove
                    and (
                        opener_ready
                        or opponent_ready
                        or self._force_rearm_queue
                        or off_script_resync
                        or hesitation_sweeten
                    )
                )
                chosen_auto_idx = hes_pat_idx if hesitation_sweeten else 0
                if (
                    should_auto_arm
                    and trade_advice.patterns
                    and chosen_auto_idx < len(trade_advice.patterns)
                    and trade_advice.patterns[chosen_auto_idx].direction in {"add_yours", "swap_yours"}
                ):
                    was_forced = self._force_rearm_queue
                    self._force_rearm_queue = False
                    self._auto_armed_their_sig = verified_their
                    auto_msg = self.fill_queue.activate(
                        chosen_auto_idx,
                        trade_advice.patterns[chosen_auto_idx],
                        your_offer,
                        preserve_no_space_flash=bool(was_forced and (newly_blocked or depleted_bag_slug)),
                        catalog_items=self.catalog.all_items(),
                        owned_stock=self._available_owned_stock(your_offer),
                    )
                    if was_forced and depleted_bag_slug:
                        d_item = self.catalog.get_by_slug(depleted_bag_slug)
                        d_name = d_item.name if d_item else depleted_bag_slug
                        snap_new = self.fill_queue.snapshot()
                        nxt_s = (
                            f"'{snap_new.next_step.search_text}' ({snap_new.next_step.item.name})"
                            if snap_new.next_step
                            else None
                        )
                        self.fill_queue.record_no_space_event(
                            f"{d_name} (0 left in Bag)", None, snap_new.next_step.search_text if snap_new.next_step else None
                        )
                        self._market_alert_text = (
                            f"✓ Bag Updated: '{d_name}' finished (0 left) → Ctrl+V now: {nxt_s}"
                            if nxt_s
                            else f"✓ Bag Updated: '{d_name}' finished (0 left) → Ctrl+V Cleared!"
                        )
                        self._market_alert_until = time.time() + 7.5
                        self.tracer.log(f"BAG_DEPLETED_SWAPPED {self._market_alert_text}", console=True)
                    elif was_forced and newly_blocked:
                        b_item = self.catalog.get_by_slug(newly_blocked)
                        b_base = b_item.name if b_item else newly_blocked
                        b_label = f"{b_base} (max {newly_blocked_k})" if newly_blocked_k > 0 else b_base
                        snap_new = self.fill_queue.snapshot()
                        nxt_s = snap_new.next_step.search_text if snap_new.next_step else None
                        self.fill_queue.record_no_space_event(
                            b_label, self._trade_receiver_cap, nxt_s
                        )
                        cap_txt = f" (Cap {self._trade_receiver_cap})" if self._trade_receiver_cap else ""
                        self._market_alert_text = (
                            f"⛔ NO SPACE FOR {b_label}{cap_txt} → AI Swapped Ctrl+V to: '{nxt_s}'"
                            if nxt_s
                            else f"⛔ NO SPACE FOR {b_label}{cap_txt} → Ctrl+V Cleared!"
                        )
                        self._market_alert_until = time.time() + 7.5
                        self.tracer.log(f"FILL_QUEUE_REPLACED {self._market_alert_text}", console=True)
                    elif hesitation_sweeten:
                        snap_h = self.fill_queue.snapshot()
                        nxt_h = snap_h.next_step.search_text if snap_h.next_step else ""
                        self._market_alert_text = (
                            f"🤖 AI Autopilot: Opponent hesitating → Safer WIN ready in Ctrl+V: '{nxt_h}'"
                        )
                        self._market_alert_until = time.time() + 6.5
                        self.tracer.log(f"AI_AUTOPILOT_SWEETEN {self._market_alert_text}", console=True)
                    elif auto_msg:
                        self._market_alert_text = auto_msg
                        self._market_alert_until = time.time() + 6.0
                        self.tracer.log(f"FILL_QUEUE_AUTO {auto_msg}", console=True)
                elif self._force_rearm_queue:
                    self._force_rearm_queue = False
                    if self.fill_queue.is_active():
                        self.fill_queue.clear()
                    if newly_blocked:
                        b_item = self.catalog.get_by_slug(newly_blocked)
                        b_base = b_item.name if b_item else newly_blocked
                        b_label = f"{b_base} (max {newly_blocked_k})" if newly_blocked_k > 0 else b_base
                        self.fill_queue.record_no_space_event(
                            b_label, self._trade_receiver_cap, None
                        )
                        cap_txt = f" (Cap {self._trade_receiver_cap})" if self._trade_receiver_cap else ""
                        self._market_alert_text = (
                            f"⛔ NO SPACE FOR {b_label}{cap_txt} — Ctrl+V CLEARED! Stop pasting!"
                        )
                        self._market_alert_until = time.time() + 8.5
                        self.tracer.log(f"FILL_QUEUE_NO_REPLACEMENT {self._market_alert_text}", console=True)
                elif (
                    not verified_their
                    and self._pending_their_streak >= 3
                    and self._auto_armed_their_sig not in (None, ())
                ):
                    # Opponent cleared their offer after placing fruits; clear old reactive queue
                    if self.fill_queue.is_active():
                        self.fill_queue.clear()
                    self._auto_armed_their_sig = None
                    self._user_cancelled_sig = None

                q_msg = (
                    early_q_msg
                    if analysis.left_picker_open
                    else self.fill_queue.sync_with_offer(
                        your_offer,
                        picker_open=False,
                        live_your_beli=analysis.your_live_beli,
                        picker_tile_clicked=False,
                        has_error_toast=has_err_now,
                    )
                )
                if q_msg:
                    self._market_alert_text = q_msg
                    self._market_alert_until = time.time() + 6.0
                    self.tracer.log(f"FILL_QUEUE_SYNC {q_msg}", console=True)
        elif self.trade_split:
            trade_verdict = evaluate_trade([], [], self.price_mode)
            trade_advice = self.advisor.advise([], [], self.price_mode)
            self.awareness.update(
                in_trade=False,
                active_tab=active_tab,
                analysis=analysis,
                your_offer=[],
                their_offer=[],
                verdict=None,
                fill_snap=None,
                mode=self.price_mode,
            )

        if trade_advice is None and self.upgrade_planner_on:
            trade_advice = self.advisor.build_upgrade_planner_advice(self.price_mode)

        self._last_advice = trade_advice
        active_alert = (
            self._market_alert_text if time.time() < self._market_alert_until else ""
        )

        kitsune_item = self.catalog.get_by_slug("kitsune")
        kitsune_bfv = kitsune_item.physical_value if kitsune_item is not None else 0

        goal_step_text = self._get_live_goal_step_text()

        state = OverlayState(
            region=region,
            analysis=analysis,
            price_mode=self.price_mode,
            trade_split=self.trade_split,
            auto_trade=auto_trade,
            trade_split_x=split_x,
            trade_box=analysis.trade_box if analysis is not None else None,
            active_tab=active_tab,
            roblox_only=self.roblox_only,
            visible=self.visible,
            sync_status=self.catalog.status_text,
            trace_on=self.tracer.enabled,
            inventory_count=self.inventory.count_distinct(),
            inventory_bfv=sum(
                self.catalog.get_by_slug(slug).value_for_mode(self.price_mode) * qty
                for slug, qty in self.inventory.snapshot_stock().items()
                if self.catalog.get_by_slug(slug) is not None
            ),
            inventory_unpriced=sum(
                1 for slug in self.inventory.snapshot_stock()
                if self.catalog.get_by_slug(slug) is None
                or self.catalog.get_by_slug(slug).value_for_mode(self.price_mode) <= 0
            ),
            treasure_scan_status="Complete" if self._treasure_scan_complete else "Partial",
            trade_verdict=trade_verdict,
            trade_advice=trade_advice,
            fill_queue=self.fill_queue.snapshot(),
            shield_alert=shield_alert,
            quota_status=self.ledger.quota_status(mode=self.price_mode),
            your_ready=your_ready,
            their_ready=their_ready,
            their_offer_uncertain=their_offer_uncertain,
            upgrade_planner_on=self.upgrade_planner_on,
            account_label=self.account_mgr.current.short_tag,
            market_alert=active_alert,
            kitsune_bfv=kitsune_bfv,
            anchor_price_egp=self.anchor_price_egp,
            usdt_to_egp=self.usdt_to_egp,
            show_cash_on_overlay=self.show_cash_on_overlay,
            avoid_roblox_chat=self.avoid_roblox_chat,
            allow_overlay_screenshots=self.allow_overlay_screenshots,
            auto_reveal_for_screenshots=self.auto_reveal_for_screenshots,
            overlay_font_scale=self.overlay_font_scale,
            goal_step_text=goal_step_text,
            awareness_status=self.awareness.last_snapshot.short_hud_status,
        )
        self._bridge.state_ready.emit(state)

        # Adaptive FPS: slow polite polling while playing normally, fast while Inventory/Trade/Post-Trade open
        is_active = (
            self.trade_split
            or self.completion.is_watching_outcome()
            or (analysis is not None and len(analysis.detections) > 0)
            or (getattr(self.detector, "last_raw_box_count", 0) >= 2)
        )
        target_interval = active_interval if is_active else idle_interval
        elapsed = time.perf_counter() - t0
        self.health.record_frame(
            "active" if is_active else "idle",
            analysis.elapsed_ms if analysis is not None else (elapsed * 1000.0),
        )
        sleep_time = target_interval - elapsed
        if sleep_time > 0.005:
            time.sleep(sleep_time)

    def quit(self) -> None:
        self.tracer.log("SHUTDOWN", console=True)
        self.behavior_ai.finalize_session(outcome="")
        self.flight_recorder.finalize_session(outcome="")
        self.flight_recorder.stop()
        self.logic_auditor.stop()
        self.health.flush_status(force=True)
        self._stop_event.set()
        if self._account_menu_win is not None:
            try:
                self._account_menu_win.close()
            except Exception:
                pass
        self.auto_trainer.stop()
        self.detector.stop()
        self.catalog.stop()
        self.capturer.close()
        app = QApplication.instance()
        if app:
            app.quit()


def _set_low_process_priority() -> None:
    """Keep overlay below normal priority so Roblox ALWAYS gets first CPU scheduling."""
    try:
        BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
        k32 = ctypes.windll.kernel32
        k32.SetPriorityClass(k32.GetCurrentProcess(), BELOW_NORMAL_PRIORITY_CLASS)
    except Exception:
        pass


def _ensure_single_overlay_instance(base_dir: Path) -> None:
    """Ensure any previous overlay PID exits cleanly before registering Win32 hotkeys / dxcam."""
    pid_file = base_dir / "cache" / "overlay.pid"
    my_pids = {os.getpid(), os.getppid()}
    try:
        if pid_file.exists():
            old_pid = int(pid_file.read_text(encoding="utf-8").strip())
            if old_pid > 0 and old_pid not in my_pids:
                k32 = ctypes.windll.kernel32
                PROCESS_TERMINATE = 0x0001
                SYNCHRONIZE = 0x00100000
                h_proc = k32.OpenProcess(PROCESS_TERMINATE | SYNCHRONIZE, False, old_pid)
                if h_proc:
                    try:
                        k32.TerminateProcess(h_proc, 0)
                        k32.WaitForSingleObject(h_proc, 1200)
                    finally:
                        k32.CloseHandle(h_proc)
                    time.sleep(0.08)
    except Exception:
        pass
    try:
        pid_file.parent.mkdir(parents=True, exist_ok=True)
        pid_file.write_text(str(os.getpid()), encoding="utf-8")
    except Exception:
        pass


def main() -> int:
    _set_low_process_priority()
    base_dir = _get_base_dir()
    cfg = load_config(base_dir / "config.json")

    parser = argparse.ArgumentParser(description="Blox Fruits Live Value Overlay")
    parser.add_argument("--fps", type=int, default=None, help="Override live analysis FPS")
    parser.add_argument(
        "--screen",
        action="store_true",
        help="Start in Full Primary Screen capture mode instead of Roblox-only",
    )
    parser.add_argument(
        "--schedule",
        type=str,
        default=None,
        help="Override price schedule: realtime, hourly, daily, weekly, monthly, manual",
    )
    parser.add_argument(
        "--trace",
        action="store_true",
        help="Force enable trace.log diagnostic logging",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Show debug console output (used by run.bat)",
    )
    parser.add_argument(
        "--smoke-test",
        action="store_true",
        help="Verify frozen imports and exit immediately without starting UI",
    )
    args = parser.parse_args()

    if args.smoke_test:
        import rapidocr_onnxruntime  # noqa: F401
        import dxcam  # noqa: F401
        from PySide6 import QtWebEngineWidgets  # noqa: F401
        return 0

    _ensure_single_overlay_instance(base_dir)

    if args.fps is not None:
        cfg.fps = max(5, min(60, args.fps))
    if args.screen:
        cfg.roblox_only = False
    if args.schedule is not None:
        cfg.price_refresh_schedule = args.schedule
        cfg.refresh_interval_sec = parse_schedule_seconds(args.schedule)
    if args.trace:
        cfg.enable_trace = True
    if args.debug:
        cfg.debug_console = True
        cfg.enable_trace = True

    print("=" * 64)
    print("  Blox Fruits Live Values Overlay (bloxfruitsvalues.com)")
    print(f"  Price Schedule : {cfg.price_refresh_schedule} (edit config.json)")
    print(f"  Chat Mode      : {'ON (Ask + Reactive)' if cfg.chat_enabled else 'OFF (React to Their Offer Only — edit config.json)'}")
    print(f"  Trace Log      : {'ON -> trace.log' if cfg.enable_trace else 'OFF (press F11)'}")
    print("  Hotkeys:")
    print("    F1  : Auto-Type Next Fruit into Roblox Search Box (Arabic/English safe!)")
    print("    Alt+1..4 : Select Suggestion #1..#4 • Alt+X Skip Full • Alt+S Log Trade • Alt+0 Clear")
    print("    Alt+A    : Open Multi-Account Switcher & Clickable Control Menu (or run menu.bat)")
    print("    F2  : Toggle Multi-Step Trade Ladder (STEP 1 -> STEP 2 -> STEP 3 -> STEP 4)")
    print("    F3  : Capture Overlay Visual Debug Snapshot (debug_frames/ + overlay_events.jsonl)")
    print("    F4  : Live Background ML Train + Hot-Reload (works while playing!)")
    print("    F5  : Clear / Re-scan saved My Inventory")
    print("    F6  : Toggle Trade Mode + Multi-Pattern WIN Suggestions")
    print("    F7  : Switch Roblox Window / Full Screen capture")
    print("    F8  : Show / Hide overlay")
    print("    F9  : Refresh live prices from website now")
    print("    F10 : Toggle Physical / Permanent value")
    print("    F11 : Toggle live Trace Log (trace.log)")
    print("    F12 : Quit")
    print("=" * 64)

    qt_app = QApplication(sys.argv)
    qt_app.setQuitOnLastWindowClosed(False)

    controller = LiveOverlayApp(cfg=cfg)
    controller.start()
    return qt_app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
