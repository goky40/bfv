from __future__ import annotations

import os

os.environ.setdefault("QT_LOGGING_RULES", "qt.qpa.fonts=false")
import sys
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFont, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .accounts import RobloxAccountManager
from .advisor import InventoryTracker
from .behavior_ai import TradeBehaviorAI
from .calculator_widget import create_trade_calculator_widget
from .config import (
    load_config,
    update_config_values,
)
from .economy import EconomyProfileStore
from .i18n import normalize_lang, tr
from .market_feed_learner import LiveMarketFeedLearner
from .models import (
    CashBenchmark,
    format_cash_pair,
    format_egp,
    format_usdt,
    format_value,
)
from .nl_commands import parse_natural_instruction, summarize_error_logs
from .scraper import PriceCatalog
from .trade_flight_recorder import TradeFlightRecorder
from .trade_hunter import AITradeHunter
from .ui.cash_dialog import CashPriceMenuDialog
from .ui.economy_dialog import AccountEconomyDialog, DailyPnlChartWidget
from .ui.launcher_store import (
    DEFAULT_BLOX_FRUITS_URL,
    INTERNAL_SANDBOX_MODE,
    AccountLauncherStore,
    _close_open_roblox_clients,
    _safe_folder_key,
    discover_browsers,
    summarize_inventory_value,
)
from .ui.tabs.hotkeys_tab import HotkeysTabMixin
from .ui.tabs.hunter_tab import HunterTabMixin
from .ui.tabs.market_tab import MarketTabMixin
from .ui.tabs.strategy_tab import StrategyTabMixin
from .ui.theme import _NumericSortItem, build_menu_stylesheet
from .web_sync import APP_VERSION, DEFAULT_WEB_PAGE_URL, WebSyncClient

__all__ = [
    "DEFAULT_BLOX_FRUITS_URL",
    "INTERNAL_SANDBOX_MODE",
    "AccountControlMenu",
    "AccountEconomyDialog",
    "AccountLauncherStore",
    "CashPriceMenuDialog",
    "DailyPnlChartWidget",
    "_NumericSortItem",
    "_close_open_roblox_clients",
    "_safe_folder_key",
    "discover_browsers",
    "main",
    "summarize_inventory_value",
]


class AccountControlMenu(StrategyTabMixin, MarketTabMixin, HotkeysTabMixin, HunterTabMixin, QWidget):
    """
    Interactive Account Switcher & Overlay Control Panel (opened via Alt+A or menu.bat).
    - Gives each Roblox account its own isolated Chrome/Edge profile (type 2FA ONCE forever!).
    - Includes clickable buttons for Overlay Options & Actions + ON/OFF toggle for Alt+A!
    """

    _hunter_live_done = Signal(object, str)
    _hunter_coach_done = Signal(bool, str)
    _hunter_paste_done = Signal(object, str)
    _icon_cached = Signal(str)
    _web_sync_done = Signal(bool, str)
    _hub_trades_done = Signal(object, str)
    _hub_publish_done = Signal(bool, str)
    _hub_offer_done = Signal(bool, str)

    def __init__(
        self,
        base_dir: Path,
        actions: dict[str, Callable[[], None]] | None = None,
        state_getter: Callable[[], dict] | None = None,
        catalog_getter: Callable[[], PriceCatalog] | None = None,
        trade_hunter: AITradeHunter | None = None,
        behavior_ai: TradeBehaviorAI | None = None,
        bug_report_getter: Callable[[], str] | None = None,
    ) -> None:
        super().__init__(None)
        self.base_dir = Path(base_dir)
        self.cfg_path = self.base_dir / "config.json"
        self.store = AccountLauncherStore(self.base_dir)
        self.actions = actions or {}
        self.state_getter = state_getter
        self._external_catalog_getter = catalog_getter
        self.trade_hunter = trade_hunter or AITradeHunter(self.base_dir / "cache" / "ai_hunter_weights.json")
        self.behavior_ai = behavior_ai or TradeBehaviorAI(self.base_dir / "cache" / "trade_behavior_ai.json")
        self.market_learner = (
            getattr(self.trade_hunter, "market_learner", None)
            or getattr(self.behavior_ai, "market_learner", None)
            or LiveMarketFeedLearner(self.base_dir / "cache")
        )
        self.trade_hunter.market_learner = self.market_learner
        self.behavior_ai.market_learner = self.market_learner
        self._live_trace_busy: bool = False
        self._live_trace_timer = QTimer(self)
        self._live_trace_timer.setInterval(22000)
        self._live_trace_timer.timeout.connect(self._on_live_trace_tick)
        self._bug_report_getter = bug_report_getter
        self._hunter_opps_cache: list = []
        self._hunter_listings_cache: list = []
        self._traced_listings_map: dict[str, object] = {}
        self._icon_pixmap_cache: dict[str, QPixmap] = {}
        self._icon_fetch_attempted: set[str] = set()
        self._icon_refresh_timer = QTimer(self)
        self._icon_refresh_timer.setSingleShot(True)
        self._icon_refresh_timer.setInterval(180)
        self._icon_refresh_timer.timeout.connect(self._render_hunter_listings_table)
        self._auto_scanned_hunter: bool = False
        self._hunter_live_done.connect(self._on_hunter_live_finished)
        self._hunter_coach_done.connect(self._on_hunter_coach_finished)
        self._hunter_paste_done.connect(self._on_hunter_paste_finished)
        self._icon_cached.connect(self._on_icon_cached)
        self._web_sync_done.connect(self._on_web_sync_finished)
        self._hub_trades_done.connect(self._on_hub_trades_finished)
        self._hub_publish_done.connect(self._on_hub_action_finished)
        self._hub_offer_done.connect(self._on_hub_action_finished)
        self._trades_browser: object | None = None
        self.web_sync = WebSyncClient(self.base_dir / "cache")
        self._price_dialog: CashPriceMenuDialog | None = None
        self.browsers = discover_browsers()
        self.settings = self.store.load_settings()

        init_cfg = load_config(self.cfg_path)
        self.setWindowTitle("BFV — Multi-Account Launcher & Control Menu")
        self._apply_always_on_top(bool(getattr(init_cfg, "menu_always_on_top", False)))
        self._last_font_scale: float = 1.0
        self._ui_lang: str = normalize_lang(init_cfg.ui_language)
        self._i18n_bindings: list[tuple[object, str]] = []
        self.setMinimumSize(860, 720)
        self.resize(920, 820)
        self._apply_theme(1.0)
        self._build_ui()
        self._apply_ui_language(self._ui_lang, save=False)
        self.refresh_ui()

    def _apply_always_on_top(self, on_top: bool) -> None:
        base_flags = (
            Qt.WindowType.Window
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        target_flags = base_flags | Qt.WindowType.WindowStaysOnTopHint if on_top else base_flags
        cur_on_top = bool(self.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        if cur_on_top == bool(on_top) and bool(self.windowFlags() & Qt.WindowType.WindowMinimizeButtonHint):
            return
        was_visible = self.isVisible()
        self.setWindowFlags(target_flags)
        if was_visible:
            self.show()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.refresh_ui()

    def closeEvent(self, event) -> None:
        if hasattr(self, "_live_trace_timer") and self._live_trace_timer.isActive():
            self._live_trace_timer.stop()
        if getattr(self, "_trades_browser", None) is not None:
            try:
                self._trades_browser.close()  # type: ignore[union-attr]
            except Exception:
                pass
        super().closeEvent(event)

    def _apply_theme(self, font_scale: float = 1.0) -> None:
        s = max(0.75, min(1.5, float(font_scale)))
        self._last_font_scale = s
        self.setStyleSheet(build_menu_stylesheet(s))
        if hasattr(self, "_title_lbl"):
            self._title_lbl.setFont(QFont("Segoe UI", max(10, round(13 * s)), QFont.Weight.Bold))

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        # Top Title Bar
        hdr = QHBoxLayout()
        self._title_lbl = QLabel(tr(self._ui_lang, "header_title"))
        self._title_lbl.setFont(QFont("Segoe UI", 13, QFont.Weight.Bold))
        self._title_lbl.setStyleSheet("color: #ffd666;")
        self._title_lbl.setMinimumWidth(0)
        self._title_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._i18n_bindings.append((self._title_lbl, "header_title"))
        hdr.addWidget(self._title_lbl, 1)

        self.lang_combo = QComboBox()
        self.lang_combo.addItem("🌐 EN", "en")
        self.lang_combo.addItem("🌐 العربية", "ar")
        self.lang_combo.setCurrentIndex(1 if self._ui_lang == "ar" else 0)
        self.lang_combo.setToolTip("Switch UI Language (English / العربية)")
        self.lang_combo.currentIndexChanged.connect(self._on_language_changed)
        hdr.addWidget(self.lang_combo)

        btn_font_dec = QPushButton("A-")
        btn_font_dec.setToolTip("Decrease Menu Font Size")
        btn_font_dec.setFixedWidth(40)
        btn_font_dec.clicked.connect(lambda: self.spin_menu_font_pct.setValue(self.spin_menu_font_pct.value() - 5))
        hdr.addWidget(btn_font_dec)

        btn_font_inc = QPushButton("A+")
        btn_font_inc.setToolTip("Increase Menu Font Size")
        btn_font_inc.setFixedWidth(40)
        btn_font_inc.clicked.connect(lambda: self.spin_menu_font_pct.setValue(self.spin_menu_font_pct.value() + 5))
        hdr.addWidget(btn_font_inc)

        self.btn_debug_toggle = QPushButton("🛠️ Debug & Backend")
        self.btn_debug_toggle.setCheckable(True)
        self.btn_debug_toggle.setToolTip("Show/Hide live backend capture logs & human-readable error report")
        self.btn_debug_toggle.clicked.connect(self._toggle_debug_panel)
        self._i18n_bindings.append((self.btn_debug_toggle, "btn_debug"))
        hdr.addWidget(self.btn_debug_toggle)

        self.add_acc_btn = QPushButton("+ Add Account")
        self.add_acc_btn.setObjectName("AddBtn")
        self.add_acc_btn.clicked.connect(self._on_add_account)
        self._i18n_bindings.append((self.add_acc_btn, "btn_add_account"))
        hdr.addWidget(self.add_acc_btn)

        btn_tray = QPushButton("📥 To Tray")
        btn_tray.setToolTip("Minimize Menu to System Tray next to the clock (click tray icon or press Alt+A to restore)")
        btn_tray.clicked.connect(self.hide)
        self._i18n_bindings.append((btn_tray, "btn_to_tray"))
        hdr.addWidget(btn_tray)
        root.addLayout(hdr)

        # Natural Language / Gemini Instruction Bar (always accessible at top)
        ai_card = QFrame()
        ai_card.setObjectName("Card")
        ai_lay = QVBoxLayout(ai_card)
        ai_lay.setContentsMargins(10, 6, 10, 6)
        ai_lay.setSpacing(4)
        ai_row = QHBoxLayout()
        ai_row.addWidget(QLabel("🤖"))
        self.ai_cmd_edit = QLineEdit()
        self.ai_cmd_edit.setPlaceholderText(tr(self._ui_lang, "nl_placeholder"))
        self.ai_cmd_edit.returnPressed.connect(self._on_run_ai_instruction)
        ai_row.addWidget(self.ai_cmd_edit, 1)
        self._btn_ai_go = QPushButton("⚡ Run")
        self._btn_ai_go.setObjectName("AddBtn")
        self._btn_ai_go.clicked.connect(self._on_run_ai_instruction)
        self._i18n_bindings.append((self._btn_ai_go, "nl_run"))
        ai_row.addWidget(self._btn_ai_go)
        ai_lay.addLayout(ai_row)
        self.lbl_ai_reply = QLabel("")
        self.lbl_ai_reply.setWordWrap(True)
        self.lbl_ai_reply.setVisible(False)
        self.lbl_ai_reply.setStyleSheet("color: #65f2a8; font-weight: 600;")
        ai_lay.addWidget(self.lbl_ai_reply)
        root.addWidget(ai_card)

        self.main_tabs = QTabWidget()
        self.main_tabs.currentChanged.connect(self._on_main_tab_changed)
        self.main_tabs.setStyleSheet(
            """
            QTabWidget::pane { border: 1px solid #283650; border-radius: 6px; background: #0e131d; }
            QTabBar::tab {
                background: #161e2e; color: #9bb0cc; padding: 7px 14px;
                border: 1px solid #283650; border-bottom: none; border-top-left-radius: 6px; border-top-right-radius: 6px;
                font-weight: 600;
            }
            QTabBar::tab:selected { background: #1f2b40; color: #ffd666; border-color: #4aa3ff; }
            """
        )
        tab_home = QWidget()
        home_lay = QVBoxLayout(tab_home)
        home_lay.setContentsMargins(8, 8, 8, 8)
        home_lay.setSpacing(8)
        self._home_root_lay = home_lay
        home_scroll = QScrollArea()
        home_scroll.setWidgetResizable(True)
        home_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        home_scroll.setFrameShape(QFrame.Shape.NoFrame)
        home_scroll.setWidget(tab_home)

        # Launcher Settings Card (Browser + Blox Fruits / Private Server URL)
        launch_card = QFrame()
        launch_card.setObjectName("Card")
        lc_lay = QVBoxLayout(launch_card)
        lc_lay.setContentsMargins(10, 10, 10, 10)
        lc_lay.setSpacing(7)

        row1 = QHBoxLayout()
        lbl_sb = QLabel("Sandbox Mode:")
        self._i18n_bindings.append((lbl_sb, "lbl_sandbox_mode"))
        row1.addWidget(lbl_sb)
        self.browser_combo = QComboBox()
        self.browser_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.browser_combo.setMinimumContentsLength(18)
        self.browser_combo.setMinimumWidth(180)
        self.browser_combo.addItem("🔒 BFV Internal Sandbox (Inside App Only)", INTERNAL_SANDBOX_MODE)
        for lbl, exe in self.browsers:
            self.browser_combo.addItem(f"External: {lbl}", exe)
        saved_b = str(self.settings.get("sandbox_mode") or INTERNAL_SANDBOX_MODE)
        for i in range(self.browser_combo.count()):
            if self.browser_combo.itemData(i) == saved_b:
                self.browser_combo.setCurrentIndex(i)
                break
        self.browser_combo.currentIndexChanged.connect(self._save_launcher_prefs)
        row1.addWidget(self.browser_combo, 1)

        self.chk_close_rbx = QCheckBox("Close open Roblox before switching")
        self._i18n_bindings.append((self.chk_close_rbx, "chk_close_rbx"))
        self.chk_close_rbx.setChecked(bool(self.settings.get("close_existing_roblox", False)))
        self.chk_close_rbx.toggled.connect(self._save_launcher_prefs)
        row1.addWidget(self.chk_close_rbx)
        lc_lay.addLayout(row1)

        row2 = QHBoxLayout()
        lbl_url = QLabel("Game / Private Server URL:")
        self._i18n_bindings.append((lbl_url, "lbl_server_url"))
        row2.addWidget(lbl_url)
        self.url_edit = QLineEdit(str(self.settings.get("target_url") or DEFAULT_BLOX_FRUITS_URL))
        self.url_edit.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.url_edit.setMinimumWidth(160)
        self.url_edit.setPlaceholderText(DEFAULT_BLOX_FRUITS_URL)
        self.url_edit.editingFinished.connect(self._save_launcher_prefs)
        row2.addWidget(self.url_edit, 1)

        reset_url_btn = QPushButton("Default")
        self._i18n_bindings.append((reset_url_btn, "btn_default"))
        reset_url_btn.clicked.connect(self._reset_default_url)
        row2.addWidget(reset_url_btn)
        lc_lay.addLayout(row2)

        hint = QLabel(tr(self._ui_lang, "sandbox_hint"))
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        self._i18n_bindings.append((hint, "sandbox_hint"))
        lc_lay.addWidget(hint)
        home_lay.addWidget(launch_card)

        # Cross-Account Empire & Live Server Meta Radar Card
        intel_card = QFrame()
        intel_card.setObjectName("Card")
        in_lay = QVBoxLayout(intel_card)
        in_lay.setContentsMargins(10, 8, 10, 8)
        in_lay.setSpacing(3)
        self.lbl_empire_best = QLabel("👑 Analyzing cross-account bags...")
        self.lbl_empire_best.setWordWrap(True)
        self.lbl_empire_best.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.lbl_empire_best.setStyleSheet("color: #65f2a8; font-weight: 600; font-size: 12px;")
        self.lbl_empire_combine = QLabel("")
        self.lbl_empire_combine.setWordWrap(True)
        self.lbl_empire_combine.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.lbl_empire_combine.setStyleSheet("color: #ffd666; font-size: 12px;")
        self.lbl_server_meta = QLabel("📡 Server Meta Radar: Ready")
        self.lbl_server_meta.setWordWrap(True)
        self.lbl_server_meta.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.lbl_server_meta.setObjectName("Muted")
        in_lay.addWidget(self.lbl_empire_best)
        in_lay.addWidget(self.lbl_empire_combine)
        in_lay.addWidget(self.lbl_server_meta)
        home_lay.addWidget(intel_card)

        # Accounts Scroll List
        acc_lbl = QLabel("👤 Saved Accounts (Isolated Sessions & Separate Fruit Bags)")
        acc_lbl.setObjectName("SectionTitle")
        self._i18n_bindings.append((acc_lbl, "lbl_saved_accounts"))
        home_lay.addWidget(acc_lbl)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setMinimumHeight(145)
        self.scroll.setMaximumHeight(210)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.acc_container = QWidget()
        self.acc_layout = QVBoxLayout(self.acc_container)
        self.acc_layout.setContentsMargins(0, 0, 4, 0)
        self.acc_layout.setSpacing(7)
        self.scroll.setWidget(self.acc_container)
        home_lay.addWidget(self.scroll)

        # Cash Valuation Settings & Sub-Menu Card (EGP / USDT anchored to live Kitsune)
        cash_card = QFrame()
        cash_card.setObjectName("Card")
        cash_lay = QVBoxLayout(cash_card)
        cash_lay.setContentsMargins(10, 8, 10, 8)
        cash_lay.setSpacing(6)

        cash_hdr_row = QHBoxLayout()
        cash_hdr = QLabel("💵 Cash Valuation (EGP / USDT — Live Kitsune Anchor)")
        cash_hdr.setObjectName("SectionTitle")
        self._i18n_bindings.append((cash_hdr, "lbl_cash_valuation"))
        cash_hdr_row.addWidget(cash_hdr)
        cash_hdr_row.addStretch(1)
        self.btn_cash_menu = QPushButton("📊 All Prices & Deal Audit (EGP / $)")
        self.btn_cash_menu.setObjectName("CashMenuBtn")
        self.btn_cash_menu.clicked.connect(self._open_cash_price_menu)
        self._i18n_bindings.append((self.btn_cash_menu, "btn_all_prices"))
        cash_hdr_row.addWidget(self.btn_cash_menu)
        cash_lay.addLayout(cash_hdr_row)

        cash_inputs = QHBoxLayout()
        lbl_kit = QLabel("Kitsune Price:")
        self._i18n_bindings.append((lbl_kit, "lbl_kitsune_price"))
        cash_inputs.addWidget(lbl_kit)
        self.spin_kit_egp = QDoubleSpinBox()
        self.spin_kit_egp.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.spin_kit_egp.setRange(1.0, 100_000.0)
        self.spin_kit_egp.setDecimals(1)
        self.spin_kit_egp.setSingleStep(5.0)
        self.spin_kit_egp.setSuffix(" EGP")
        self.spin_kit_egp.valueChanged.connect(self._on_cash_settings_changed)
        cash_inputs.addWidget(self.spin_kit_egp)

        cash_inputs.addSpacing(10)
        lbl_usdt_eq = QLabel("1 USDT =")
        lbl_usdt_eq.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        cash_inputs.addWidget(lbl_usdt_eq)
        self.spin_usdt_egp = QDoubleSpinBox()
        self.spin_usdt_egp.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.spin_usdt_egp.setRange(1.0, 10_000.0)
        self.spin_usdt_egp.setDecimals(2)
        self.spin_usdt_egp.setSingleStep(0.5)
        self.spin_usdt_egp.setSuffix(" EGP")
        self.spin_usdt_egp.valueChanged.connect(self._on_cash_settings_changed)
        cash_inputs.addWidget(self.spin_usdt_egp)

        self.btn_lock_cash_rates = QPushButton("🔒 Locked")
        self.btn_lock_cash_rates.setCheckable(True)
        self.btn_lock_cash_rates.setToolTip("Lock/Unlock Kitsune EGP & 1 USDT = EGP fields")
        self.btn_lock_cash_rates.toggled.connect(self._on_lock_cash_toggled)
        cash_inputs.addWidget(self.btn_lock_cash_rates)
        cash_inputs.addStretch(1)
        cash_lay.addLayout(cash_inputs)

        cash_opts_row = QHBoxLayout()
        cash_opts_row.setSpacing(14)
        self.chk_show_cash = QCheckBox("Show EGP/$ on Overlay")
        self._i18n_bindings.append((self.chk_show_cash, "chk_show_cash"))
        self.chk_show_cash.toggled.connect(self._on_cash_settings_changed)
        cash_opts_row.addWidget(self.chk_show_cash)
        self.chk_goal_hud = QCheckBox("Goal Step HUD")
        self._i18n_bindings.append((self.chk_goal_hud, "chk_goal_hud"))
        self.chk_goal_hud.setToolTip("Show active Goal Step summary in the top overlay HUD")
        self.chk_goal_hud.toggled.connect(self._on_toggle_config_flags)
        cash_opts_row.addWidget(self.chk_goal_hud)
        cash_opts_row.addStretch(1)
        cash_lay.addLayout(cash_opts_row)

        self.lbl_cash_rate = QLabel("Live Kitsune: syncing...")
        self.lbl_cash_rate.setWordWrap(True)
        self.lbl_cash_rate.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.lbl_cash_rate.setObjectName("Muted")
        cash_lay.addWidget(self.lbl_cash_rate)
        home_lay.addWidget(cash_card)

        # Options & Overlay Quick Action Buttons Card
        opt_card = QFrame()
        opt_card.setObjectName("Card")
        opt_lay = QVBoxLayout(opt_card)
        opt_lay.setContentsMargins(10, 10, 10, 10)
        opt_lay.setSpacing(8)

        opt_hdr = QLabel("🎛 Overlay Options & Clickable Controls")
        opt_hdr.setObjectName("SectionTitle")
        self._i18n_bindings.append((opt_hdr, "lbl_overlay_options"))
        opt_lay.addWidget(opt_hdr)

        # Toggle switches aligned in a clean 4x2 grid (saved directly to config.json)
        toggles_grid = QGridLayout()
        toggles_grid.setHorizontalSpacing(14)
        toggles_grid.setVerticalSpacing(6)
        self.chk_autopilot = QCheckBox("🤖 AI Autopilot (Max Auto)")
        self.chk_smart_audio = QCheckBox("🔉 Smart Soft Audio")
        self.chk_dataset = QCheckBox("📹 Record AI Dataset")
        self.chk_menu_hotkey = QCheckBox("Alt+A Menu")
        self.chk_chat_mode = QCheckBox("Chat 'Ask' Mode")
        self.chk_trace = QCheckBox("Trace Log")
        self.chk_debug_console = QCheckBox("Debug Console (on restart)")
        self.chk_open_on_start = QCheckBox("Open Menu on Start")
        self.chk_always_on_top = QCheckBox("📌 Always On Top")
        self._i18n_bindings.extend([
            (self.chk_autopilot, "chk_autopilot"),
            (self.chk_smart_audio, "chk_audio"),
            (self.chk_dataset, "chk_dataset"),
            (self.chk_menu_hotkey, "chk_alt_a"),
            (self.chk_chat_mode, "chk_chat"),
            (self.chk_trace, "chk_trace"),
            (self.chk_debug_console, "chk_debug_console"),
            (self.chk_open_on_start, "chk_open_start"),
            (self.chk_always_on_top, "chk_always_on_top"),
        ])
        all_cbs = (
            self.chk_autopilot,
            self.chk_smart_audio,
            self.chk_dataset,
            self.chk_menu_hotkey,
            self.chk_chat_mode,
            self.chk_trace,
            self.chk_open_on_start,
            self.chk_always_on_top,
            self.chk_debug_console,
        )
        for idx, cb in enumerate(all_cbs):
            cb.setMinimumWidth(0)
            cb.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            cb.toggled.connect(self._on_toggle_config_flags)
            toggles_grid.addWidget(cb, idx // 3, idx % 3)
        for col in range(3):
            toggles_grid.setColumnStretch(col, 1)
        toggles_r3 = QHBoxLayout()
        lbl_mfont = QLabel("🔤 Menu text size:")
        self._i18n_bindings.append((lbl_mfont, "lbl_menu_font"))
        toggles_r3.addWidget(lbl_mfont)
        self.spin_menu_font_pct = QSpinBox()
        self.spin_menu_font_pct.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.spin_menu_font_pct.setRange(75, 150)
        self.spin_menu_font_pct.setSingleStep(5)
        self.spin_menu_font_pct.setSuffix("%")
        self.spin_menu_font_pct.setToolTip("Change text size in this Alt+A control menu only (75%–150%)")
        self.spin_menu_font_pct.valueChanged.connect(self._on_menu_font_scale_changed)
        toggles_r3.addWidget(self.spin_menu_font_pct)
        toggles_r3.addSpacing(14)
        lbl_ofont = QLabel("🎮 In-game overlay text:")
        self._i18n_bindings.append((lbl_ofont, "lbl_overlay_font"))
        toggles_r3.addWidget(lbl_ofont)
        self.spin_overlay_font_pct = QSpinBox()
        self.spin_overlay_font_pct.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.spin_overlay_font_pct.setRange(75, 150)
        self.spin_overlay_font_pct.setSingleStep(5)
        self.spin_overlay_font_pct.setSuffix("%")
        self.spin_overlay_font_pct.setToolTip("Change text size in the live game overlay only (75%–150%)")
        self.spin_overlay_font_pct.valueChanged.connect(self._on_overlay_font_scale_changed)
        toggles_r3.addWidget(self.spin_overlay_font_pct)
        toggles_r3.addSpacing(14)
        self.chk_avoid_chat = QCheckBox(tr(self._ui_lang, "chk_avoid_chat"))
        self.chk_avoid_chat.setToolTip("Keep the in-game overlay away from the top-left Roblox chat box")
        self.chk_avoid_chat.toggled.connect(self._on_toggle_config_flags)
        self._i18n_bindings.append((self.chk_avoid_chat, "chk_avoid_chat"))
        toggles_r3.addWidget(self.chk_avoid_chat)
        toggles_r3.addSpacing(10)
        self.chk_allow_screenshots = QCheckBox(tr(self._ui_lang, "chk_allow_screenshots"))
        self.chk_allow_screenshots.setToolTip(
            "Keep overlay visible in ALL screenshot/recording tools (OBS, Discord, Snipping Tool). Auto-reveal on PrtSc / Win+Shift+S is always ON."
        )
        self.chk_allow_screenshots.toggled.connect(self._on_toggle_config_flags)
        self._i18n_bindings.append((self.chk_allow_screenshots, "chk_allow_screenshots"))
        toggles_r3.addWidget(self.chk_allow_screenshots)
        toggles_r3.addStretch(1)
        opt_lay.addLayout(toggles_grid)
        opt_lay.addLayout(toggles_r3)

        # Clickable buttons grid for overlay hotkeys/features
        grid = QGridLayout()
        grid.setSpacing(7)

        self.btn_vis = QPushButton("👁 Show / Hide Overlay (F8)")
        self.btn_mode = QPushButton("💎 Physical / Perm (F10)")
        self.btn_ladder = QPushButton("📶 Trade Ladder (F2)")
        self.btn_source = QPushButton("🖥️ Roblox / Screen (F7)")
        self.btn_sync = QPushButton(tr(self._ui_lang, "btn_refresh_prices"))
        self.btn_ml = QPushButton(tr(self._ui_lang, "btn_train_ml"))
        self.btn_reset_bag = QPushButton(tr(self._ui_lang, "btn_reset_bag"))
        self.btn_copy_neg = QPushButton(tr(self._ui_lang, "btn_copy_neg"))
        self.btn_copy_neg.setToolTip("Copy a short English negotiation reply to clipboard (only when Chat Mode is ON)")
        self.btn_quit = QPushButton(tr(self._ui_lang, "btn_quit_overlay"))
        self.btn_quit.setObjectName("DangerBtn")
        self._i18n_bindings.extend([
            (self.btn_sync, "btn_refresh_prices"),
            (self.btn_ml, "btn_train_ml"),
            (self.btn_reset_bag, "btn_reset_bag"),
            (self.btn_copy_neg, "btn_copy_neg"),
            (self.btn_quit, "btn_quit_overlay"),
        ])

        self.btn_vis.clicked.connect(lambda: self._run_action("toggle_visible", "Overlay visibility toggled"))
        self.btn_mode.clicked.connect(lambda: self._run_action("toggle_mode", "Switched Physical / Perm mode"))
        self.btn_ladder.clicked.connect(lambda: self._run_action("toggle_ladder", "Toggled Multi-Step Trade Ladder"))
        self.btn_source.clicked.connect(lambda: self._run_action("toggle_source", "Switched Roblox / Full Screen"))
        self.btn_sync.clicked.connect(lambda: self._run_action("refresh_prices", "Refreshing live prices..."))
        self.btn_ml.clicked.connect(lambda: self._run_action("train_ml", "Started background ML training"))
        self.btn_reset_bag.clicked.connect(lambda: self._run_action("reset_bag", "Cleared active account bag for fresh Treasure scan"))
        self.btn_copy_neg.clicked.connect(lambda: self._run_action("copy_negotiation", "Checked negotiation reply"))
        self.btn_quit.clicked.connect(self._on_quit_overlay)

        action_btns = (
            self.btn_vis,
            self.btn_mode,
            self.btn_ladder,
            self.btn_source,
            self.btn_sync,
            self.btn_ml,
            self.btn_reset_bag,
            self.btn_copy_neg,
            self.btn_quit,
        )
        for idx, b in enumerate(action_btns):
            b.setMinimumHeight(34)
            b.setMinimumWidth(0)
            b.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            grid.addWidget(b, idx // 3, idx % 3)
        for col in range(3):
            grid.setColumnStretch(col, 1)
        opt_lay.addLayout(grid)
        home_lay.addWidget(opt_card)

        # Opt-in Web Hub Sync Card (GitHub Pages + Supabase Verified Bag & Hashed Anti-Scam Attestation)
        hub_card = QFrame()
        hub_card.setObjectName("Card")
        hub_lay = QVBoxLayout(hub_card)
        hub_lay.setContentsMargins(10, 8, 10, 8)
        hub_lay.setSpacing(6)
        hub_hdr = QLabel(tr(self._ui_lang, "lbl_web_hub"))
        hub_hdr.setObjectName("SectionTitle")
        hub_hdr.setWordWrap(True)
        self._i18n_bindings.append((hub_hdr, "lbl_web_hub"))
        hub_lay.addWidget(hub_hdr)

        hub_tok_row = QHBoxLayout()
        self.web_token_edit = QLineEdit(self.web_sync.load_token())
        self.web_token_edit.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.web_token_edit.setMinimumWidth(160)
        self.web_token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.web_token_edit.setPlaceholderText(tr(self._ui_lang, "web_token_ph"))
        hub_tok_row.addWidget(self.web_token_edit, 1)

        btn_save_tok = QPushButton(tr(self._ui_lang, "btn_save_token"))
        self._i18n_bindings.append((btn_save_tok, "btn_save_token"))
        btn_save_tok.clicked.connect(self._on_save_web_token)
        hub_tok_row.addWidget(btn_save_tok)
        hub_lay.addLayout(hub_tok_row)

        hub_btn_row = QHBoxLayout()
        self.btn_sync_web_bag = QPushButton(tr(self._ui_lang, "btn_sync_bag"))
        self.btn_sync_web_bag.setObjectName("AddBtn")
        self.btn_sync_web_bag.setMinimumWidth(0)
        self.btn_sync_web_bag.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._i18n_bindings.append((self.btn_sync_web_bag, "btn_sync_bag"))
        self.btn_sync_web_bag.clicked.connect(self._on_sync_web_bag)
        hub_btn_row.addWidget(self.btn_sync_web_bag, 1)

        self.btn_gmail_connect = QPushButton(tr(self._ui_lang, "btn_gmail_login"))
        self.btn_gmail_connect.setObjectName("AddBtn")
        self.btn_gmail_connect.setMinimumWidth(0)
        self.btn_gmail_connect.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._i18n_bindings.append((self.btn_gmail_connect, "btn_gmail_login"))
        self.btn_gmail_connect.clicked.connect(self._on_connect_gmail_hub)
        hub_btn_row.addWidget(self.btn_gmail_connect, 1)

        btn_open_hub = QPushButton(tr(self._ui_lang, "btn_open_hub"))
        btn_open_hub.setMinimumWidth(0)
        btn_open_hub.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._i18n_bindings.append((btn_open_hub, "btn_open_hub"))
        btn_open_hub.clicked.connect(self._on_open_web_hub)
        hub_btn_row.addWidget(btn_open_hub, 1)
        hub_lay.addLayout(hub_btn_row)

        self.lbl_web_hub_status = QLabel("")
        self.lbl_web_hub_status.setObjectName("Muted")
        self.lbl_web_hub_status.setWordWrap(True)
        hub_lay.addWidget(self.lbl_web_hub_status)
        self._refresh_web_hub_status_label()
        home_lay.addWidget(hub_card)

        self.main_tabs.addTab(home_scroll, "🏠 Accounts & Controls")
        self._build_strategy_tab()
        self._build_market_tab()
        self._calculator_widget = create_trade_calculator_widget(
            base_dir=self.base_dir,
            catalog_getter=self._get_catalog,
            status_callback=lambda msg: self.status_lbl.setText(msg),
            lang=self._ui_lang,
        )
        self.main_tabs.addTab(self._calculator_widget, tr(self._ui_lang, "tab_calculator"))
        self._build_hotkeys_tab()
        self._build_ai_hunter_tab()
        root.addWidget(self.main_tabs, 1)

        # Collapsible Debug / Backend Log & Human-Readable Error Report (HIDDEN by default!)
        self.debug_panel = QFrame()
        self.debug_panel.setObjectName("Card")
        self.debug_panel.setVisible(False)
        dp_lay = QVBoxLayout(self.debug_panel)
        dp_lay.setContentsMargins(10, 8, 10, 8)
        dp_lay.setSpacing(6)

        dp_hdr = QHBoxLayout()
        dp_title = QLabel("🛠️ Live Backend Log & Error Report (Only visible when Debug is toggled)")
        dp_title.setObjectName("SectionTitle")
        dp_hdr.addWidget(dp_title)
        dp_hdr.addStretch(1)
        btn_dp_ref = QPushButton("🔄 Refresh")
        btn_dp_ref.clicked.connect(self._refresh_debug_panel)
        dp_hdr.addWidget(btn_dp_ref)
        btn_dp_copy = QPushButton("📋 Copy Error Report")
        btn_dp_copy.clicked.connect(self._copy_error_report)
        dp_hdr.addWidget(btn_dp_copy)
        btn_dp_bug = QPushButton("📋 Copy Sanitized Bug Report")
        btn_dp_bug.setToolTip("Copy 100% sanitized LogicAuditor & Awareness report (no usernames or paths)")
        btn_dp_bug.clicked.connect(self._copy_sanitized_bug_report)
        dp_hdr.addWidget(btn_dp_bug)
        btn_dp_clear = QPushButton("🧹 Clear Logs")
        btn_dp_clear.setToolTip("Clear historical error/audit/trace logs so only new events appear")
        btn_dp_clear.clicked.connect(self._clear_debug_logs)
        dp_hdr.addWidget(btn_dp_clear)
        dp_lay.addLayout(dp_hdr)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.txt_backend_log = QPlainTextEdit()
        self.txt_backend_log.setReadOnly(True)
        self.txt_backend_log.setMaximumHeight(165)
        self.txt_backend_log.setPlaceholderText("Live backend (trace.log)...")
        self.txt_backend_log.setStyleSheet("background-color: #0a0e16; color: #9be7c4; font-family: Consolas; font-size: 11px;")

        self.txt_error_report = QPlainTextEdit()
        self.txt_error_report.setReadOnly(True)
        self.txt_error_report.setMaximumHeight(165)
        self.txt_error_report.setPlaceholderText("Human-readable error report...")
        self.txt_error_report.setStyleSheet("background-color: #0a0e16; color: #ffd7a8; font-family: 'Segoe UI'; font-size: 11px;")
        splitter.addWidget(self.txt_backend_log)
        splitter.addWidget(self.txt_error_report)
        dp_lay.addWidget(splitter)
        root.addWidget(self.debug_panel)

        self._debug_timer = QTimer(self)
        self._debug_timer.timeout.connect(self._refresh_debug_panel)

        # Status Footer
        self.status_lbl = QLabel("Ready • Press Alt+A anytime to open/close this menu (or run menu.bat)")
        self.status_lbl.setObjectName("Muted")
        root.addWidget(self.status_lbl)

    def _on_run_ai_instruction(self) -> None:
        txt = self.ai_cmd_edit.text().strip()
        cat = self._get_catalog()
        res = parse_natural_instruction(txt, catalog_items=cat.all_items())
        self.lbl_ai_reply.setVisible(True)
        if not res["understood"]:
            self.lbl_ai_reply.setStyleSheet("color: #ffd27d; font-weight: 600;")
            self.lbl_ai_reply.setText(res["summary"])
            return

        if res["config_updates"]:
            update_config_values(self.cfg_path, res["config_updates"])
        active_uid = ""
        if self.state_getter is not None:
            active_uid = str(self.state_getter().get("active_uid") or "").strip()
        uid = active_uid or "default"
        if res["account_overrides"] or res["targets_update"]:
            store = EconomyProfileStore(self.base_dir / "cache" / "accounts", uid)
            if res["account_overrides"]:
                ov = dict(store.data.get("overrides") or {})
                ov.update(res["account_overrides"])
                store.set_overrides(ov)
            if res["targets_update"]:
                cur_t = dict(store.data.get("targets") or {})
                buy_t = res["targets_update"].get("buy_targets", cur_t.get("buy_targets", []))
                sell_t = res["targets_update"].get("sell_targets", cur_t.get("sell_targets", []))
                goal_t = res["targets_update"].get("upgrade_goal_slug", cur_t.get("upgrade_goal_slug", ""))
                store.set_targets(buy_t, sell_t, goal_t)

        if "reload_config" in self.actions:
            self.actions["reload_config"]()
        if "apply_economy" in self.actions:
            self.actions["apply_economy"]()
        for act in res["actions"]:
            if act in self.actions:
                self.actions[act]()

        self.lbl_ai_reply.setStyleSheet("color: #65f2a8; font-weight: 600;")
        self.lbl_ai_reply.setText(res["summary"])
        self.ai_cmd_edit.clear()
        self.refresh_ui()

    def _toggle_debug_panel(self) -> None:
        show = self.btn_debug_toggle.isChecked()
        self.debug_panel.setVisible(show)
        if show:
            self._refresh_debug_panel()
            self._debug_timer.start(1500)
        else:
            self._debug_timer.stop()

    def _refresh_debug_panel(self) -> None:
        if not self.debug_panel.isVisible():
            return
        info = summarize_error_logs(self.base_dir, max_trace_lines=35)
        self.txt_backend_log.setPlainText("\n".join(info["trace_lines"]) or "(trace.log empty or disabled)")

        lines: list[str] = []
        if self.state_getter is not None:
            st = self.state_getter()
            aw_txt = str(st.get("awareness_status") or "").strip()
            if aw_txt:
                lines.append(f"🧠 Awareness: {aw_txt}\n")
        if not info["errors"]:
            lines.append("✓ لا توجد أخطاء مسجّلة في logs/errors.jsonl.")
        else:
            lines.append("ملخص أسباب الأخطاء (من الأحدث/الأكثر تكراراً):")
            for err in info["errors"]:
                lines.append(
                    f"• [{err['count']}×] {err['type']} ({err['last_ts']})\n"
                    f"  السبب: {err['reason']}\n"
                    f"  التفصيل: {err['detail']}"
                )
        if info["audit_notes"]:
            lines.append("\nآخر تنبيهات LogicAuditor:")
            lines.extend(info["audit_notes"][-5:])
        self.txt_error_report.setPlainText("\n".join(lines))

    def _copy_error_report(self) -> None:
        QApplication.clipboard().setText(self.txt_error_report.toPlainText())
        self.status_lbl.setText("✓ Copied human-readable error report to clipboard!")

    def _copy_sanitized_bug_report(self) -> None:
        if self._bug_report_getter is not None:
            rep = self._bug_report_getter()
        else:
            from .logic_auditor import LogicAuditor
            rep = LogicAuditor(self.base_dir).build_sanitized_bug_report()
        QApplication.clipboard().setText(rep)
        self.status_lbl.setText("✓ Copied 100% sanitized LogicAuditor & Awareness bug report!")

    def _clear_debug_logs(self) -> None:
        """Clear historical error, logic_audit, and trace logs upon explicit user click."""
        ans = QMessageBox.question(
            self,
            "Clear Logs",
            "مسح سجلات الأخطاء والتنبيهات القديمة (errors.jsonl / logic_audit.jsonl / trace.log)؟",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        cleared = 0
        for p in (
            self.base_dir / "logs" / "errors.jsonl",
            self.base_dir / "logs" / "logic_audit.jsonl",
            self.base_dir / "trace.log",
        ):
            try:
                if p.exists():
                    p.write_text("", encoding="utf-8")
                    cleared += 1
            except Exception:
                pass
        self._refresh_debug_panel()
        self.status_lbl.setText(f"✓ Cleared {cleared} log file(s) — showing only new events now.")

    def _on_language_changed(self) -> None:
        code = normalize_lang(self.lang_combo.currentData())
        self._apply_ui_language(code, save=True)

    def _apply_ui_language(self, lang: str, save: bool = False) -> None:
        code = normalize_lang(lang)
        self._ui_lang = code
        self.setLayoutDirection(
            Qt.LayoutDirection.RightToLeft if code == "ar" else Qt.LayoutDirection.LeftToRight
        )
        self.setWindowTitle(tr(code, "window_title"))
        for widget, key in self._i18n_bindings:
            try:
                widget.setText(tr(code, key))
            except Exception:
                pass
        if hasattr(self, "ai_cmd_edit"):
            self.ai_cmd_edit.setPlaceholderText(tr(code, "nl_placeholder"))
        if hasattr(self, "market_search"):
            self.market_search.setPlaceholderText(tr(code, "market_search_ph"))
        if hasattr(self, "web_token_edit"):
            self.web_token_edit.setPlaceholderText(tr(code, "web_token_ph"))
        if hasattr(self, "main_tabs"):
            tab_keys = (
                "tab_accounts",
                "tab_strategy",
                "tab_market",
                "tab_calculator",
                "tab_hotkeys",
                "tab_hunter",
            )
            for idx, tkey in enumerate(tab_keys):
                if idx < self.main_tabs.count():
                    self.main_tabs.setTabText(idx, tr(code, tkey))
        if hasattr(self, "_calculator_widget") and self._calculator_widget is not None:
            self._calculator_widget.apply_language(code)
        if save:
            update_config_values(self.cfg_path, {"ui_language": code})
            if callable(self.actions.get("reload_config")):
                self.actions["reload_config"]()
            self.status_lbl.setText(
                f"✓ Language switched to {'العربية' if code == 'ar' else 'English'}."
            )

    def _on_save_web_token(self) -> None:
        tok = self.web_token_edit.text().strip()
        self.web_sync.save_token(tok)
        self.status_lbl.setText(
            "✓ Saved Web Hub sync token locally." if tok else "✓ Cleared Web Hub sync token."
        )

    def _on_open_web_hub(self) -> None:
        import webbrowser

        webbrowser.open(DEFAULT_WEB_PAGE_URL)

    def _on_sync_web_bag(self, custom_stock: dict[str, int] | None = None, target_uid: str = "") -> None:
        import threading as _threading

        tok = self.web_token_edit.text().strip()
        if tok and tok != self.web_sync.load_token():
            self.web_sync.save_token(tok)
        stock = dict(custom_stock) if isinstance(custom_stock, dict) and custom_stock else self._get_active_stock()
        if not stock:
            self.status_lbl.setText("⚠ Active bag is empty — scan Treasure tab in Roblox first.")
            return
        verified_trades = 0
        try:
            active_uid = str(target_uid or (self.state_getter().get("active_uid") if self.state_getter else "") or "")
            if active_uid:
                from .trade_ledger import TradeLedger

                tl = TradeLedger(self.base_dir / "cache" / "accounts" / f"trades_{active_uid}.jsonl")
                verified_trades = int(getattr(tl, "total_trades", 0) or 0)
        except Exception:
            verified_trades = 0

        self.btn_sync_web_bag.setEnabled(False)
        self.status_lbl.setText("☁️ Syncing sanitized bag to BFV Hub...")

        def _worker() -> None:
            ok, msg = self.web_sync.sync_bag(stock, verified_trades_count=verified_trades)
            self._web_sync_done.emit(ok, msg)

        _threading.Thread(target=_worker, daemon=True).start()

    def _refresh_web_hub_status_label(self) -> None:
        if not hasattr(self, "lbl_web_hub_status"):
            return
        st = self.web_sync.load_state()
        em = str(st.get("email_normalized") or "").strip()
        dev = str(st.get("device_code") or "").strip()
        w_egp = float(st.get("wallet_egp") or 0)
        w_usdt = float(st.get("wallet_usdt") or 0)
        d_cnt = int(st.get("devices_count") or 0)
        rel = st.get("latest_release") or {}
        rel_v = str(rel.get("version") or APP_VERSION)
        if em or dev:
            upd = f" • ⬆ Update v{rel_v}" if rel_v and rel_v != APP_VERSION else f" • v{APP_VERSION}"
            self.lbl_web_hub_status.setText(
                f"Gmail: {em or 'Connected'} • Device: {dev or 'PC'} • Wallet: {w_egp:.1f} EGP (${w_usdt:.2f}) • Devices: {d_cnt}{upd}"
            )
        else:
            self.lbl_web_hub_status.setText(f"BFV v{APP_VERSION} • Click 'Sign in with Gmail' to link this PC & sync your bag.")

    def _on_connect_gmail_hub(self) -> None:
        self.btn_gmail_connect.setEnabled(False)
        self.status_lbl.setText("🔐 Opening BFV Hub in browser for Google/Gmail sign-in...")

        def _done(ok: bool, msg: str) -> None:
            self._web_sync_done.emit(ok, msg)

        self.web_sync.connect_via_gmail_browser(_done)

    def _on_web_sync_finished(self, ok: bool, msg: str) -> None:
        self.btn_sync_web_bag.setEnabled(True)
        if hasattr(self, "btn_gmail_connect"):
            self.btn_gmail_connect.setEnabled(True)
        tok = self.web_sync.load_token()
        if tok and hasattr(self, "web_token_edit") and self.web_token_edit.text().strip() != tok:
            self.web_token_edit.setText(tok)
        self._refresh_web_hub_status_label()
        self.status_lbl.setText(msg)
        if ok and "Connected Gmail" in msg:
            self._on_sync_web_bag()

    def _save_launcher_prefs(self) -> None:
        self.settings["sandbox_mode"] = self.browser_combo.currentData() or INTERNAL_SANDBOX_MODE
        self.settings["close_existing_roblox"] = self.chk_close_rbx.isChecked()
        self.settings["target_url"] = self.url_edit.text().strip() or DEFAULT_BLOX_FRUITS_URL
        self.store.save_settings(self.settings)

    def _get_catalog(self) -> PriceCatalog:
        if self._external_catalog_getter is not None:
            cat = self._external_catalog_getter()
            if cat is not None:
                return cat
        cat = PriceCatalog(self.base_dir / "cache", refresh_interval_sec=None)
        cat.load_cache()
        return cat

    def _get_stock_for_uid(self, uid: str) -> dict[str, int]:
        u = str(uid or "").strip()
        if u:
            inv_p = self.base_dir / "cache" / "accounts" / f"inv_{u}.json"
            if inv_p.exists():
                return InventoryTracker(inv_p).snapshot_stock()
        default_inv = self.base_dir / "cache" / "my_inventory.json"
        return InventoryTracker(default_inv).snapshot_stock() if default_inv.exists() else {}

    def _get_active_stock(self) -> dict[str, int]:
        active_uid = ""
        if self.state_getter is not None:
            active_uid = str(self.state_getter().get("active_uid") or "")
        st = self._get_stock_for_uid(active_uid)
        if st:
            return st
        # Fallback if overlay hasn't detected active window yet: pick saved account with most fruits
        accs = list(self.store.load_settings().get("accounts") or [])
        best: dict[str, int] = {}
        for entry in accs:
            u = str(entry.get("user_id") or "").strip()
            if u:
                s = self._get_stock_for_uid(u)
                if sum(s.values()) > sum(best.values()):
                    best = s
        return best

    def _open_cash_price_menu(self) -> None:
        if self._price_dialog is None:
            self._price_dialog = CashPriceMenuDialog(
                parent=self,
                base_dir=self.base_dir,
                catalog_getter=self._get_catalog,
                active_stock_getter=self._get_active_stock,
                on_rates_saved=self._on_cash_dialog_saved,
                on_refresh_prices=lambda: self._run_action("refresh_prices", "Refreshing live prices..."),
            )
        self._price_dialog.reload_data()
        self._price_dialog.show()
        self._price_dialog.raise_()
        self._price_dialog.activateWindow()

    def _on_cash_dialog_saved(self) -> None:
        if "reload_config" in self.actions:
            self.actions["reload_config"]()
        self.refresh_ui()

    def _on_lock_cash_toggled(self, locked: bool) -> None:
        self._apply_cash_lock_ui(locked)
        if getattr(self, "_updating_checks", False):
            return
        update_config_values(self.cfg_path, {"cash_rates_locked": bool(locked)})
        if "reload_config" in self.actions:
            self.actions["reload_config"]()
        if self._price_dialog is not None and self._price_dialog.isVisible():
            self._price_dialog.reload_data()
        self.status_lbl.setText(
            "🔒 Cash rates locked (Kitsune EGP / 1 USDT)" if locked else "🔓 Cash rates unlocked — you can edit now"
        )

    def _apply_cash_lock_ui(self, locked: bool) -> None:
        self.spin_kit_egp.setEnabled(not locked)
        self.spin_usdt_egp.setEnabled(not locked)
        self.btn_lock_cash_rates.setText("🔒 Locked" if locked else "🔓 Unlocked")

    def _on_cash_settings_changed(self) -> None:
        if getattr(self, "_updating_checks", False):
            return
        updates = {
            "anchor_price_egp": round(float(self.spin_kit_egp.value()), 2),
            "usdt_to_egp": round(float(self.spin_usdt_egp.value()), 2),
            "show_cash_on_overlay": self.chk_show_cash.isChecked(),
        }
        update_config_values(self.cfg_path, updates)
        if "reload_config" in self.actions:
            self.actions["reload_config"]()
        self._update_cash_rate_label(self._get_catalog(), load_config(self.cfg_path))
        if self._price_dialog is not None and self._price_dialog.isVisible():
            self._price_dialog.reload_data()
        self.status_lbl.setText(
            f"✓ Saved Cash Rates: Kitsune={updates['anchor_price_egp']:.1f} EGP • 1 USDT={updates['usdt_to_egp']:.2f} EGP"
        )

    def _update_cash_rate_label(self, cat: PriceCatalog, cfg) -> None:
        kit = cat.get_by_slug("kitsune")
        kit_bfv = kit.physical_value if kit else 0
        bench = CashBenchmark(
            kitsune_bfv=kit_bfv,
            anchor_price_egp=float(cfg.anchor_price_egp),
            usdt_to_egp=float(cfg.usdt_to_egp),
        )
        if bench.is_ready:
            kit_usd = format_usdt(bench.anchor_price_egp / bench.usdt_to_egp)
            self.lbl_cash_rate.setText(
                f"Live Kitsune: {format_value(kit_bfv)} = {format_egp(bench.anchor_price_egp)} ({kit_usd})  •  "
                f"100M = {bench.rate_100m_egp:.2f} EGP (${bench.rate_100m_usdt:.3f})"
            )
        else:
            self.lbl_cash_rate.setText("⚠ Kitsune live price not loaded yet — click Refresh Prices (F9).")

    def _on_menu_font_scale_changed(self) -> None:
        if getattr(self, "_updating_checks", False):
            return
        pct = int(self.spin_menu_font_pct.value())
        scale = round(max(0.75, min(1.5, pct / 100.0)), 2)
        update_config_values(self.cfg_path, {"menu_font_scale": scale})
        self._apply_theme(scale)
        if self._price_dialog is not None and self._price_dialog.isVisible():
            self._price_dialog.apply_font_scale(scale)
        if hasattr(self, "_calculator_widget") and self._calculator_widget is not None:
            self._calculator_widget.apply_font_scale(scale)
        self.status_lbl.setText(f"✓ Saved menu text size: {pct}%")

    def _on_overlay_font_scale_changed(self) -> None:
        if getattr(self, "_updating_checks", False):
            return
        pct = int(self.spin_overlay_font_pct.value())
        scale = round(max(0.75, min(1.5, pct / 100.0)), 2)
        update_config_values(self.cfg_path, {"overlay_font_scale": scale})
        if "reload_config" in self.actions:
            self.actions["reload_config"]()
        self.status_lbl.setText(f"✓ Saved in-game overlay text size: {pct}%")

    def _on_toggle_config_flags(self) -> None:
        if getattr(self, "_updating_checks", False):
            return
        updates = {
            "ai_autopilot": self.chk_autopilot.isChecked(),
            "account_menu_enabled": self.chk_menu_hotkey.isChecked(),
            "smart_audio_enabled": self.chk_smart_audio.isChecked(),
            "record_trade_dataset": self.chk_dataset.isChecked(),
            "chat_enabled": self.chk_chat_mode.isChecked(),
            "enable_trace": self.chk_trace.isChecked(),
            "debug_console": self.chk_debug_console.isChecked(),
            "open_menu_on_start": self.chk_open_on_start.isChecked(),
            "menu_always_on_top": self.chk_always_on_top.isChecked(),
            "show_goal_step_hud": self.chk_goal_hud.isChecked(),
            "avoid_roblox_chat": self.chk_avoid_chat.isChecked(),
            "allow_overlay_screenshots": self.chk_allow_screenshots.isChecked(),
        }
        update_config_values(self.cfg_path, updates)
        self._apply_always_on_top(updates["menu_always_on_top"])
        if "reload_config" in self.actions:
            self.actions["reload_config"]()
        state_txt = "ON" if updates["account_menu_enabled"] else "OFF (use menu.bat to open)"
        self.status_lbl.setText(f"✓ Saved options to config.json • Alt+A Hotkey: {state_txt}")

    def _run_action(self, name: str, msg: str) -> None:
        fn = self.actions.get(name)
        if fn is not None:
            fn()
            self.status_lbl.setText(f"✓ {msg}")
            self.refresh_ui()
        else:
            self.status_lbl.setText("ℹ Start run.bat first so live overlay actions are connected!")

    def _on_quit_overlay(self) -> None:
        self.close()
        if "quit_overlay" in self.actions:
            self.actions["quit_overlay"]()

    def _on_add_account(self) -> None:
        text, ok = QInputDialog.getText(
            self,
            "Add Roblox Account",
            "Enter Account Label or Roblox Username (e.g. myAltAccount):",
        )
        if not ok or not text.strip():
            return
        uname = text.strip().lstrip("@")
        key = _safe_folder_key(uname)
        accs = list(self.settings.get("accounts") or [])
        if any(str(a.get("key", "")).lower() == key.lower() for a in accs):
            self.status_lbl.setText(f"Account '{uname}' is already in the list.")
            return
        accs.append({"key": key, "user_id": "", "username": uname, "display_name": uname})
        self.settings["accounts"] = accs
        self.store.save_settings(self.settings)
        self.refresh_ui()
        self.status_lbl.setText(f"✓ Added @{uname} — Click '▶ Open Blox Fruits' to sign in once!")

    def _remove_account(self, key: str) -> None:
        accs = [a for a in (self.settings.get("accounts") or []) if str(a.get("key")) != key]
        self.settings["accounts"] = accs
        self.store.save_settings(self.settings)
        self.refresh_ui()

    def _launch_account(self, entry: dict) -> None:
        self._save_launcher_prefs()
        browser_exe = str(self.browser_combo.currentData() or "")
        ok, msg = self.store.launch_account_browser(
            entry=entry,
            browser_exe=browser_exe,
            target_url=self.url_edit.text().strip() or DEFAULT_BLOX_FRUITS_URL,
            close_existing=self.chk_close_rbx.isChecked(),
        )
        self.status_lbl.setText(("✓ " if ok else "⚠ ") + msg)
        self.refresh_ui()

    def refresh_ui(self) -> None:
        cfg = load_config(self.cfg_path)
        self._updating_checks = True
        try:
            self.chk_autopilot.setChecked(cfg.ai_autopilot)
            self.chk_menu_hotkey.setChecked(cfg.account_menu_enabled)
            self.chk_smart_audio.setChecked(cfg.smart_audio_enabled)
            self.chk_dataset.setChecked(cfg.record_trade_dataset)
            self.chk_chat_mode.setChecked(cfg.chat_enabled)
            self.chk_trace.setChecked(cfg.enable_trace)
            self.chk_debug_console.setChecked(cfg.debug_console)
            self.chk_open_on_start.setChecked(cfg.open_menu_on_start)
            self.chk_always_on_top.setChecked(bool(getattr(cfg, "menu_always_on_top", False)))
            self._apply_always_on_top(bool(getattr(cfg, "menu_always_on_top", False)))
            self.spin_kit_egp.setValue(float(cfg.anchor_price_egp))
            self.spin_usdt_egp.setValue(float(cfg.usdt_to_egp))
            locked = bool(getattr(cfg, "cash_rates_locked", True))
            self.btn_lock_cash_rates.setChecked(locked)
            self._apply_cash_lock_ui(locked)
            self.chk_show_cash.setChecked(cfg.show_cash_on_overlay)
            self.chk_goal_hud.setChecked(bool(getattr(cfg, "show_goal_step_hud", True)))
            self.chk_avoid_chat.setChecked(bool(getattr(cfg, "avoid_roblox_chat", True)))
            self.chk_allow_screenshots.setChecked(bool(getattr(cfg, "allow_overlay_screenshots", False)))
            self.btn_copy_neg.setVisible(bool(cfg.chat_enabled))
            self.btn_copy_neg.setEnabled(bool(cfg.chat_enabled))
            self.spin_menu_font_pct.setValue(int(round(cfg.menu_font_scale * 100)))
            self.spin_overlay_font_pct.setValue(int(round(cfg.overlay_font_scale * 100)))
            active_uid_eff = ""
            if self.state_getter is not None:
                active_uid_eff = str(self.state_getter().get("active_uid") or "").strip()
            eff_uid = active_uid_eff or "default"
            eff = EconomyProfileStore(self.base_dir / "cache" / "accounts", eff_uid).effective_settings(cfg)
            self._select_strategy_mode(str(eff.get("trade_strategy", cfg.trade_strategy)))
            self.spin_strat_min_win.setValue(float(eff.get("min_win_pct", cfg.min_win_pct)))
            self.spin_strat_max_win.setValue(float(eff.get("max_win_pct", cfg.max_win_pct)))
            self.spin_strat_worth_m.setValue(float(eff.get("min_profit_worth", cfg.min_profit_worth)) / 1_000_000.0)
            self.spin_strat_demand.setValue(int(eff.get("min_demand_filter", cfg.min_demand_filter)))
            self.chk_strat_reject_decl.setChecked(bool(eff.get("reject_declining_in_win", cfg.reject_declining_in_win)))
            self.chk_strat_liq_win.setChecked(bool(eff.get("liquidity_adjusted_win", cfg.liquidity_adjusted_win)))
            self.chk_strat_quota.setChecked(bool(eff.get("smart_quota_guard", cfg.smart_quota_guard)))
            self.chk_strat_beli.setChecked(bool(eff.get("strict_beli_safety", cfg.strict_beli_safety)))
            self.chk_strat_autopilot.setChecked(cfg.ai_autopilot)
            self.chk_strat_chat.setChecked(cfg.chat_enabled)
            self.lbl_strat_scope.setText(f"Active Account: {eff_uid}")
        finally:
            self._updating_checks = False
        self._refresh_goal_roadmap()
        self._refresh_market_tab()
        if hasattr(self, "_calculator_widget") and self._calculator_widget is not None:
            self._calculator_widget.refresh_data()
        self._refresh_ai_hunter_tab()
        if abs(cfg.menu_font_scale - getattr(self, "_last_font_scale", 1.0)) > 0.01:
            self._apply_theme(cfg.menu_font_scale)

        # Refresh Cross-Account Empire Planner & Live Server Meta Radar!
        cat = None
        try:
            cat = self._get_catalog()
            self._update_cash_rate_label(cat, cfg)
            mgr = RobloxAccountManager(self.base_dir)
            emp = mgr.analyze_empire(cat, mode=cfg.default_price_mode, max_trades_8h=cfg.max_trades_8h)
            self.lbl_empire_best.setText(emp.get("summary_line") or "👑 Open Treasure on each account once to compare bags!")
            comb_t = emp.get("combine_tip") or ""
            self.lbl_empire_combine.setText(comb_t)
            self.lbl_empire_combine.setVisible(bool(comb_t))
            fl = TradeFlightRecorder(self.base_dir, enabled=False)
            fl.stop()
            _, _, meta_txt = fl.get_server_meta_radar()
            self.lbl_server_meta.setText(meta_txt)
        except Exception:
            pass

        if self.state_getter is not None:
            st = self.state_getter()
            if self._ui_lang == "ar":
                vis_s = "إخفاء" if st.get("visible", True) else "إظهار"
                self.btn_vis.setText(f"👁 {vis_s} الأوفرلاي (F8)")
                mode_s = "بيرم" if st.get("price_mode") == "perm" else "عادي"
                self.btn_mode.setText(f"💎 الوضع: {mode_s} (F10)")
                lad_s = "مفعّل" if st.get("ladder_on") else "متوقف"
                self.btn_ladder.setText(f"📶 السلم: {lad_s} (F2)")
                src_s = "روبلوكس" if st.get("roblox_only", True) else "الشاشة"
                self.btn_source.setText(f"🖥️ الالتقاط: {src_s} (F7)")
            else:
                vis_s = "Hide" if st.get("visible", True) else "Show"
                self.btn_vis.setText(f"👁 {vis_s} Overlay (F8)")
                mode_s = "PERM" if st.get("price_mode") == "perm" else "PHYS"
                self.btn_mode.setText(f"💎 Mode: {mode_s} (F10)")
                lad_s = "ON" if st.get("ladder_on") else "OFF"
                self.btn_ladder.setText(f"📶 Ladder: {lad_s} (F2)")
                src_s = "Roblox" if st.get("roblox_only", True) else "Screen"
                self.btn_source.setText(f"🖥️ Capture: {src_s} (F7)")

        # Reload accounts list (including any newly auto-discovered Roblox accounts!)
        self.settings = self.store.load_settings()
        while self.acc_layout.count():
            item = self.acc_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        active_uid = ""
        if self.state_getter is not None:
            active_uid = str(self.state_getter().get("active_uid") or "")

        accounts = list(self.settings.get("accounts") or [])
        if not accounts:
            empty = QLabel("No accounts yet — click '+ Add Account' above!")
            empty.setObjectName("Muted")
            self.acc_layout.addWidget(empty)
        else:
            for entry in accounts:
                row_frame = QFrame()
                row_frame.setObjectName("Card")
                rl = QHBoxLayout(row_frame)
                rl.setContentsMargins(10, 8, 10, 8)
                rl.setSpacing(10)

                uname = str(entry.get("username") or entry.get("key") or "Account")
                dname = str(entry.get("display_name") or "")
                uid = str(entry.get("user_id") or "")
                key = str(entry.get("key") or _safe_folder_key(uname))

                is_live = bool(uid and uid == active_uid)
                live_badge = "  🟢 ACTIVE IN GAME" if is_live else ""
                disp_part = f" ({dname})" if (dname and dname.lower() != uname.lower()) else ""

                info_col = QVBoxLayout()
                info_col.setSpacing(2)
                name_lbl = QLabel(f"@{uname}{disp_part}{live_badge}")
                name_lbl.setFont(QFont("Segoe UI", max(9, round(11 * cfg.menu_font_scale)), QFont.Weight.Bold))
                if is_live:
                    name_lbl.setStyleSheet("color: #5ef2a8;")
                info_col.addWidget(name_lbl)

                has_sess = self.store.has_saved_browser_profile(key)
                sess_txt = "Session Saved ✓ (No 2FA)" if has_sess else "First Login Needed (1-time 2FA)"
                stats_txt = self.store.account_stats_text(
                    entry,
                    max_trades_8h=cfg.max_trades_8h,
                    catalog=cat,
                    mode=cfg.default_price_mode,
                )
                uid_stock = self._get_stock_for_uid(uid)
                bag_preview = ""
                if uid_stock and cat is not None:
                    sorted_items = sorted(
                        (
                            (cat.get_by_slug(s), int(q))
                            for s, q in uid_stock.items()
                            if int(q or 0) > 0 and cat.get_by_slug(s) is not None
                        ),
                        key=lambda pair: -(pair[0].value_for_mode(cfg.default_price_mode) * pair[1]),
                    )
                    if sorted_items:
                        top_p = ", ".join(f"{it.name} ×{q}" for it, q in sorted_items[:4])
                        more_p = f" (+{len(sorted_items) - 4})" if len(sorted_items) > 4 else ""
                        bag_preview = f"\n🎒 Fruits: {top_p}{more_p}"
                sub_lbl = QLabel(f"{stats_txt}   •   {sess_txt}{bag_preview}")
                sub_lbl.setWordWrap(True)
                sub_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                sub_lbl.setObjectName("Muted")
                info_col.addWidget(sub_lbl)
                rl.addLayout(info_col, 1)

                bag_btn = QPushButton(f"{tr(self._ui_lang, 'btn_bag')} ({sum(uid_stock.values()) if uid_stock else 0})")
                bag_btn.setToolTip("View all fruits & EGP/USDT prices inside this account's saved bag")
                bag_btn.clicked.connect(lambda _=False, e=dict(entry): self._open_account_bag(e))
                rl.addWidget(bag_btn)

                econ_btn = QPushButton(tr(self._ui_lang, "btn_economy"))
                econ_btn.setToolTip("Manage isolated per-account targets, cost basis, and view 4 accounting metrics")
                econ_btn.clicked.connect(lambda _=False, e=dict(entry): self._open_account_economy(e))
                rl.addWidget(econ_btn)

                play_btn = QPushButton(tr(self._ui_lang, "btn_open_sandbox"))
                play_btn.setObjectName("PlayBtn")
                play_btn.clicked.connect(lambda _=False, e=dict(entry): self._launch_account(e))
                rl.addWidget(play_btn)

                del_btn = QPushButton("✕")
                del_btn.setFixedWidth(34)
                del_btn.setToolTip("Remove from launcher list (keeps saved fruit bag safe)")
                del_btn.clicked.connect(lambda _=False, k=key: self._remove_account(k))
                rl.addWidget(del_btn)

                self.acc_layout.addWidget(row_frame)

        self.acc_layout.addStretch(1)

    def _open_account_bag(self, entry: dict) -> None:
        """Open a clean dialog showing every fruit & cash value inside this account's bag."""
        uid = str(entry.get("user_id") or "").strip()
        uname = str(entry.get("username") or entry.get("key") or "Account")
        cfg = load_config(self.cfg_path)
        mode = cfg.default_price_mode
        if self.state_getter is not None:
            mode = str(self.state_getter().get("price_mode") or mode)

        dlg = QDialog(self)
        dlg.setWindowTitle(f"🎒 Saved Bag — @{uname}")
        dlg.resize(650, 480)
        vl = QVBoxLayout(dlg)

        hdr_lbl = QLabel("")
        hdr_lbl.setStyleSheet("color: #65f2a8; font-weight: bold;")
        vl.addWidget(hdr_lbl)

        tbl = QTableWidget(0, 5)
        tbl.setHorizontalHeaderLabels(["Fruit", "Category", "Qty", "Total BFV", "Fair EGP / $"])
        tbl.verticalHeader().setVisible(False)
        tbl.setAlternatingRowColors(True)
        tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        tbl.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in range(1, 5):
            tbl.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        vl.addWidget(tbl, 1)

        def _populate_bag_table() -> None:
            cur_stock = self._get_stock_for_uid(uid)
            cur_cfg = load_config(self.cfg_path)
            cur_cat = self._get_catalog()
            cur_kit = cur_cat.get_by_slug("kitsune")
            cur_bench = CashBenchmark(
                kitsune_bfv=cur_kit.physical_value if cur_kit else 0,
                anchor_price_egp=float(cur_cfg.anchor_price_egp),
                usdt_to_egp=float(cur_cfg.usdt_to_egp),
            )
            rows = []
            tot_bfv = 0
            tot_units = 0
            for slug, qty in cur_stock.items():
                q = int(qty or 0)
                if q <= 0:
                    continue
                it = cur_cat.get_by_slug(slug)
                unit_v = it.value_for_mode(mode) if it else 0
                line_v = unit_v * q
                tot_bfv += line_v
                tot_units += q
                rows.append((it.name if it else slug, it.category if it else "Unknown", q, unit_v, line_v))
            rows.sort(key=lambda r: (-r[4], r[0]))

            tot_cash = format_cash_pair(tot_bfv, cur_bench) if (cur_bench.is_ready and tot_bfv > 0) else ""
            hdr_lbl.setText(
                f"@{uname} — {len(rows)} types / {tot_units} fruits • Total: {format_value(tot_bfv)} {f'({tot_cash})' if tot_cash else ''}"
            )
            tbl.setRowCount(len(rows))
            for r_idx, (nm, ccat, q, _uv, lv) in enumerate(rows):
                tbl.setItem(r_idx, 0, QTableWidgetItem(nm))
                tbl.setItem(r_idx, 1, QTableWidgetItem(ccat))
                tbl.setItem(r_idx, 2, QTableWidgetItem(f"×{q}"))
                tbl.setItem(r_idx, 3, QTableWidgetItem(format_value(lv) if lv > 0 else "O/C"))
                tbl.setItem(r_idx, 4, QTableWidgetItem(format_cash_pair(lv, cur_bench) if (cur_bench.is_ready and lv > 0) else "—"))
            self.refresh_ui()

        _populate_bag_table()

        btn_row = QHBoxLayout()
        btn_ref = QPushButton("🔄 Refresh")
        btn_ref.setToolTip("Reload saved bag from disk")
        btn_ref.clicked.connect(_populate_bag_table)
        btn_row.addWidget(btn_ref)

        active_uid = ""
        if self.state_getter is not None:
            active_uid = str(self.state_getter().get("active_uid") or "").strip()
        if uid and uid == active_uid and "reset_bag" in self.actions:
            btn_rescan = QPushButton("🧹 Re-Scan Bag in Treasure (F5)")
            btn_rescan.setToolTip("Clear wrong bag data and open Treasure in Roblox to scan all fruits top → bottom")
            def _do_rescan() -> None:
                self.actions["reset_bag"]()
                _populate_bag_table()
                self.status_lbl.setText("🧹 Bag cleared — open Treasure in Roblox & scroll top → bottom to scan all fruits!")
            btn_rescan.clicked.connect(_do_rescan)
            btn_row.addWidget(btn_rescan)

        btn_sync_now = QPushButton("☁️ Sync Bag to Website")
        btn_sync_now.setToolTip("Push all fruits in this bag to BFV Hub website now")
        btn_sync_now.clicked.connect(lambda _=False: self._on_sync_web_bag(self._get_stock_for_uid(uid), uid))
        btn_row.addWidget(btn_sync_now)

        btn_sell_web = QPushButton("🌐 My Bag on Website")
        btn_sell_web.setToolTip("Open BFV Hub website to view or sell fruits from My Bag")
        btn_sell_web.clicked.connect(self._on_open_web_hub)
        btn_row.addWidget(btn_sell_web)

        btn_row.addStretch(1)
        btn_cls = QPushButton("Close")
        btn_cls.clicked.connect(dlg.close)
        btn_row.addWidget(btn_cls)
        vl.addLayout(btn_row)
        dlg.exec()

    def _open_account_economy(self, entry: dict) -> None:
        """Open the isolated Per-Account Economy Dialog."""
        uid = str(entry.get("user_id") or "").strip()
        mode = "physical"
        if self.state_getter is not None:
            mode = str(self.state_getter().get("price_mode") or "physical")
        dlg = AccountEconomyDialog(
            self,
            self.base_dir,
            entry,
            self._get_catalog(),
            stock_getter=lambda u=uid: self._get_stock_for_uid(u),
            on_applied=lambda: self.actions["apply_economy"]() if "apply_economy" in self.actions else None,
            price_mode=mode,
        )
        dlg.exec()


def main() -> int:
    base_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
    app = QApplication(sys.argv)
    win = AccountControlMenu(base_dir=base_dir)
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
