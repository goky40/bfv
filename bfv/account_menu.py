from __future__ import annotations

import ctypes
import json
import os
import re

os.environ.setdefault("QT_LOGGING_RULES", "qt.qpa.fonts=false")
import subprocess
import sys
import threading
import time
from io import BytesIO
from pathlib import Path
from typing import Callable

import httpx
from PIL import Image

from PySide6.QtCore import Qt, QTimer, QRectF, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QGroupBox,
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
from .advisor import InventoryTracker, TradeAdvisor
from .behavior_ai import TradeBehaviorAI
from .calculator_widget import create_trade_calculator_widget
from .i18n import normalize_lang, tr
from .market_feed_learner import LiveMarketFeedLearner
from .trade_hunter import (
    AITradeHunter,
    ParsedTradeListing,
    TradeSlotItem,
    ask_local_ai_coach_ollama,
    generate_built_in_coach_plan,
    parse_pasted_trade_ads_with_ollama,
)
from .web_sync import APP_VERSION, DEFAULT_WEB_PAGE_URL, WebSyncClient
from .config import (
    DEFAULT_HOTKEYS,
    HOTKEY_ACTIONS,
    format_hotkey_spec,
    load_config,
    parse_hotkey_spec,
    update_config_values,
    validate_hotkeys_map,
)
from .economy import EconomyProfileStore, compute_account_economy_summary, compute_daily_pnl_series
from .market_intel import (
    build_market_intel,
    compute_portfolio_impact,
    load_price_snapshots,
    quick_what_if_trade,
)
from .nl_commands import parse_natural_instruction, summarize_error_logs
from .models import (
    ARABIC_FRUIT_ALIASES,
    CashBenchmark,
    FruitItem,
    audit_cash_deal,
    classify_trend_risk,
    compute_cash_valuation,
    format_cash_pair,
    format_egp,
    format_usdt,
    format_value,
    normalize_name,
)
from .scraper import PriceCatalog, _KNOWN_SITE_BANNER_IMAGE, _is_banner_dimensions
from .trade_flight_recorder import TradeFlightRecorder
from .trade_ledger import TradeLedger

DEFAULT_BLOX_FRUITS_URL = "https://www.roblox.com/games/2753915549/Blox-Fruits"
INTERNAL_SANDBOX_MODE = "__internal__"


def discover_browsers() -> list[tuple[str, str]]:
    """Return list of (label, exe_path) for installed official Chromium browsers on Windows."""
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    pfx86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    local = os.environ.get("LOCALAPPDATA", "")

    candidates = [
        ("Google Chrome", Path(pf) / "Google/Chrome/Application/chrome.exe"),
        ("Google Chrome", Path(pfx86) / "Google/Chrome/Application/chrome.exe"),
        ("Google Chrome", Path(local) / "Google/Chrome/Application/chrome.exe"),
        ("Microsoft Edge", Path(pfx86) / "Microsoft/Edge/Application/msedge.exe"),
        ("Microsoft Edge", Path(pf) / "Microsoft/Edge/Application/msedge.exe"),
        ("Brave Browser", Path(pf) / "BraveSoftware/Brave-Browser/Application/brave.exe"),
        ("Brave Browser", Path(local) / "BraveSoftware/Brave-Browser/Application/brave.exe"),
    ]
    seen_labels: set[str] = set()
    found: list[tuple[str, str]] = []
    for label, p in candidates:
        if label not in seen_labels and p.exists():
            seen_labels.add(label)
            found.append((label, str(p)))
    return found


def _safe_folder_key(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", name.strip())
    return cleaned[:48] or "account"


def summarize_inventory_value(
    stock: dict[str, int], items: list[FruitItem], mode: str = "physical"
) -> tuple[int, int, int]:
    """Return (priced BFV total, unpriced fruit types, unpriced units) for a saved bag."""
    by_slug = {item.slug: item for item in items}
    total = 0
    unpriced_types = 0
    unpriced_units = 0
    for slug, raw_qty in stock.items():
        qty = max(0, int(raw_qty or 0))
        if qty <= 0:
            continue
        item = by_slug.get(slug)
        value = item.value_for_mode(mode) if item else 0
        if value <= 0:
            unpriced_types += 1
            unpriced_units += qty
        else:
            total += value * qty
    return total, unpriced_types, unpriced_units


def _close_open_roblox_clients() -> None:
    """Politely close running RobloxPlayerBeta.exe before switching single-client sessions."""
    try:
        subprocess.run(
            ["taskkill", "/IM", "RobloxPlayerBeta.exe", "/F"],
            capture_output=True,
            timeout=3.0,
            creationflags=0x08000000,
        )
    except Exception:
        pass


class AccountLauncherStore:
    """Manages saved account list & isolated official browser profile folders (never touches cookies!)."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir)
        self.accounts_dir = self.base_dir / "cache" / "accounts"
        self.sessions_dir = self.base_dir / "cache" / "browser_sessions"
        self.accounts_dir.mkdir(parents=True, exist_ok=True)
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        self.settings_path = self.accounts_dir / "launcher_settings.json"
        self.profiles_path = self.accounts_dir / "profiles.json"

    def load_settings(self) -> dict:
        data: dict = {
            "sandbox_mode": INTERNAL_SANDBOX_MODE,
            "target_url": DEFAULT_BLOX_FRUITS_URL,
            "close_existing_roblox": False,
            "accounts": [],
        }
        if self.settings_path.exists():
            try:
                raw = json.loads(self.settings_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    data.update(raw)
            except Exception:
                pass

        # Auto-merge any accounts discovered from Roblox logs (`profiles.json`)!
        known_entries: list[dict] = list(data.get("accounts") or [])
        seen_keys = {str(e.get("key", "")).lower() for e in known_entries}
        seen_unames = {str(e.get("username", "")).lower() for e in known_entries}

        if self.profiles_path.exists():
            try:
                profs = json.loads(self.profiles_path.read_text(encoding="utf-8"))
                if isinstance(profs, dict):
                    for uid, info in profs.items():
                        if not isinstance(info, dict):
                            continue
                        uname = str(info.get("username") or "").strip()
                        dname = str(info.get("display_name") or uname).strip()
                        key = _safe_folder_key(uname or uid)
                        if key.lower() in seen_keys or (uname and uname.lower() in seen_unames):
                            # Backfill user_id if missing
                            for e in known_entries:
                                if str(e.get("username", "")).lower() == uname.lower() and not e.get("user_id"):
                                    e["user_id"] = str(uid)
                            continue
                        known_entries.append(
                            {
                                "key": key,
                                "user_id": str(uid),
                                "username": uname or f"User_{uid}",
                                "display_name": dname,
                            }
                        )
                        seen_keys.add(key.lower())
                        if uname:
                            seen_unames.add(uname.lower())
            except Exception:
                pass

        data["accounts"] = known_entries
        return data

    def save_settings(self, data: dict) -> None:
        tmp = self.settings_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(self.settings_path)

    def has_saved_browser_profile(self, key: str) -> bool:
        sdir = self.sessions_dir / _safe_folder_key(key)
        return (sdir / "storage" / "Cookies").exists() or (sdir / "Default" / "Network" / "Cookies").exists()

    def account_stats_text(
        self,
        entry: dict,
        max_trades_8h: int = 5,
        catalog: PriceCatalog | None = None,
        mode: str = "physical",
    ) -> str:
        uid = str(entry.get("user_id") or "").strip()
        if not uid:
            return "Bag: auto-links on first join"
        inv_p = self.accounts_dir / f"inv_{uid}.json"
        tr_p = self.accounts_dir / f"trades_{uid}.jsonl"
        inventory = InventoryTracker(inv_p) if inv_p.exists() else None
        n_types = inventory.count_distinct() if inventory else 0
        n_units = inventory.count_total_units() if inventory else 0
        value_text = ""
        if inventory is not None and catalog is not None:
            total, unpriced_types, unpriced_units = summarize_inventory_value(
                inventory.snapshot_stock(), catalog.all_items(), mode
            )
            value_text = f" • Total: {format_value(total)} BFV"
            if unpriced_types:
                value_text += f" • Unpriced: {unpriced_types} types / {unpriced_units} fruits"
        qs = TradeLedger(tr_p, max_trades_8h=max_trades_8h).quota_status()
        return f"Bag: {n_types} types / {n_units} fruits{value_text} • Trades: {qs.trades_left}/{qs.max_trades_8h}"

    def launch_account_browser(
        self,
        entry: dict,
        browser_exe: str,
        target_url: str,
        close_existing: bool = False,
    ) -> tuple[bool, str]:
        if close_existing:
            _close_open_roblox_clients()

        key = _safe_folder_key(str(entry.get("key") or entry.get("username") or "account"))
        uname = str(entry.get("username") or key).lstrip("@")
        prof_dir = self.sessions_dir / key
        prof_dir.mkdir(parents=True, exist_ok=True)
        url = (target_url or DEFAULT_BLOX_FRUITS_URL).strip()
        if not url.startswith(("http://", "https://")):
            url = DEFAULT_BLOX_FRUITS_URL

        # Default: 100% Built-in Internal App Sandbox (no Chrome/Edge opened!)
        if not browser_exe or browser_exe == INTERNAL_SANDBOX_MODE:
            py_exe = Path(sys.executable)
            pyw = py_exe.with_name("pythonw.exe")
            runner = str(pyw if pyw.exists() else py_exe)
            cmd = [
                runner,
                "-m",
                "bfv.sandbox_browser",
                "--session-dir",
                str(prof_dir),
                "--account",
                uname,
                "--url",
                url,
            ]
            try:
                subprocess.Popen(cmd, cwd=str(self.base_dir))
                return (
                    True,
                    f"Opened Internal BFV Sandbox for @{uname} → Click green Play ▶ (auto-closes after launch!)",
                )
            except Exception as exc:
                return False, f"Internal sandbox launch failed: {exc}"

        if not Path(browser_exe).exists():
            return False, "Selected external browser was not found."

        cmd = [
            browser_exe,
            f"--user-data-dir={prof_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            f"--app={url}",
        ]
        try:
            subprocess.Popen(cmd, cwd=str(self.base_dir))
            return True, f"Opened @{uname} session → Click green Play ▶!"
        except Exception as exc:
            return False, f"Launch failed: {exc}"


class _NumericSortItem(QTableWidgetItem):
    """Table item that sorts numerically by UserRole without calling C++ super().__lt__."""

    def __lt__(self, other: QTableWidgetItem) -> bool:
        if other is None:
            return False
        a = self.data(Qt.ItemDataRole.UserRole)
        b = other.data(Qt.ItemDataRole.UserRole)
        if (
            isinstance(a, (int, float))
            and not isinstance(a, bool)
            and isinstance(b, (int, float))
            and not isinstance(b, bool)
        ):
            return float(a) < float(b)
        return (self.text() or "").lower() < (other.text() or "").lower()


class CashPriceMenuDialog(QDialog):
    """
    Sub-menu inside Control Panel showing live EGP & USDT valuations for every fruit,
    skin, Limited, and Gamepass, plus a Kitsune-isolated Bundle & Flipping Deal Audit tab.
    """

    def __init__(
        self,
        parent: QWidget | None,
        base_dir: Path,
        catalog_getter: Callable[[], PriceCatalog],
        active_stock_getter: Callable[[], dict[str, int]],
        on_rates_saved: Callable[[], None] | None = None,
        on_refresh_prices: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.base_dir = Path(base_dir)
        self.cfg_path = self.base_dir / "config.json"
        self.catalog_getter = catalog_getter
        self.active_stock_getter = active_stock_getter
        self.on_rates_saved = on_rates_saved
        self.on_refresh_prices = on_refresh_prices
        self._bundle_entries: list[tuple[FruitItem, int, str]] = []
        self._syncing_rates = False
        self._all_items_cache: list[FruitItem] = []

        self.setWindowTitle("BFV — Live Fruit Prices & Deal Audit (EGP / USDT)")
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setMinimumSize(860, 620)
        self.resize(940, 680)
        self._build_ui()
        self.reload_data()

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
        self.reload_data()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)

        # Top Live Benchmark Controls
        bench_card = QFrame()
        bench_card.setObjectName("Card")
        bc_lay = QVBoxLayout(bench_card)
        bc_lay.setContentsMargins(10, 8, 10, 8)
        bc_lay.setSpacing(6)

        row_top = QHBoxLayout()
        row_top.addWidget(QLabel("Kitsune (EGP):"))
        self.spin_kit_egp = QDoubleSpinBox()
        self.spin_kit_egp.setRange(1.0, 100_000.0)
        self.spin_kit_egp.setDecimals(1)
        self.spin_kit_egp.setSingleStep(5.0)
        self.spin_kit_egp.setSuffix(" EGP")
        self.spin_kit_egp.valueChanged.connect(self._on_rates_edited)
        row_top.addWidget(self.spin_kit_egp)

        row_top.addSpacing(10)
        row_top.addWidget(QLabel("1 USDT ="))
        self.spin_usdt_egp = QDoubleSpinBox()
        self.spin_usdt_egp.setRange(1.0, 10_000.0)
        self.spin_usdt_egp.setDecimals(2)
        self.spin_usdt_egp.setSingleStep(0.5)
        self.spin_usdt_egp.setSuffix(" EGP")
        self.spin_usdt_egp.valueChanged.connect(self._on_rates_edited)
        row_top.addWidget(self.spin_usdt_egp)

        self.btn_lock_cash_rates = QPushButton("🔒 Locked")
        self.btn_lock_cash_rates.setCheckable(True)
        self.btn_lock_cash_rates.setToolTip("Lock/Unlock Kitsune EGP & 1 USDT = EGP fields")
        self.btn_lock_cash_rates.toggled.connect(self._on_lock_cash_toggled)
        row_top.addWidget(self.btn_lock_cash_rates)

        row_top.addStretch(1)
        self.btn_sync_live = QPushButton("🔄 Sync Live Site Values")
        self.btn_sync_live.clicked.connect(self._on_click_sync)
        row_top.addWidget(self.btn_sync_live)
        bc_lay.addLayout(row_top)

        self.lbl_bench_info = QLabel("Loading live Kitsune benchmark...")
        # Leave font size to apply_font_scale(); an inline fixed size here
        # would override the menu's independent font-size control.
        self.lbl_bench_info.setStyleSheet("color: #ffd666; font-weight: 600;")
        bc_lay.addWidget(self.lbl_bench_info)
        root.addWidget(bench_card)

        # Tabs: [All Prices Table] & [Bundle / Flipping Audit]
        self.tabs = QTabWidget()
        self.tabs.setStyleSheet(
            """
            QTabWidget::pane { border: 1px solid #283650; border-radius: 6px; background: #101622; }
            QTabBar::tab {
                background: #161e2e; color: #9bb0cc; padding: 7px 14px;
                border: 1px solid #283650; border-bottom: none; border-top-left-radius: 6px; border-top-right-radius: 6px;
                font-weight: 600;
            }
            QTabBar::tab:selected { background: #1f2b40; color: #ffd666; border-color: #4aa3ff; }
            """
        )

        # Tab 1: Full Price List
        tab_prices = QWidget()
        tp_lay = QVBoxLayout(tab_prices)
        tp_lay.setContentsMargins(8, 8, 8, 8)
        tp_lay.setSpacing(6)

        flt_row = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search English or Arabic (e.g. kitsune, كيتسوني, lightning, البرق, hellfire)...")
        self.search_edit.textChanged.connect(self._populate_price_table)
        flt_row.addWidget(self.search_edit, 2)

        self.filter_cat = QComboBox()
        self.filter_cat.addItems(["All Items", "My Active Bag", "Fruits", "Skins", "Limiteds", "Gamepasses"])
        self.filter_cat.currentIndexChanged.connect(self._populate_price_table)
        flt_row.addWidget(self.filter_cat)

        self.filter_mode = QComboBox()
        self.filter_mode.addItem("Physical (Regular)", "physical")
        self.filter_mode.addItem("Permanent (Perm)", "perm")
        self.filter_mode.currentIndexChanged.connect(self._populate_price_table)
        flt_row.addWidget(self.filter_mode)
        tp_lay.addLayout(flt_row)

        self.lbl_table_summary = QLabel("")
        self.lbl_table_summary.setWordWrap(True)
        self.lbl_table_summary.setStyleSheet("color: #65f2a8; font-weight: 600;")
        tp_lay.addWidget(self.lbl_table_summary)

        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            ["Item", "Bag", "BFV", "Kitsune", "Fair EGP", "Fair USDT ($)", "Demand", "Trend / Risk"]
        )
        self.table.setSortingEnabled(True)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setStyleSheet(
            """
            QTableWidget {
                background-color: #0d121c; alternate-background-color: #121a28;
                gridline-color: #223049; color: #eaf2ff; border: 1px solid #283650;
            }
            QHeaderView::section {
                background-color: #182338; color: #ffd666; padding: 5px; border: 1px solid #283650; font-weight: bold;
            }
            QTableWidget::item:selected { background-color: #1f446b; }
            """
        )
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in range(1, 8):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self.table.doubleClicked.connect(self._on_table_double_click)
        tp_lay.addWidget(self.table, 1)

        hint_lbl = QLabel("💡 Double-click any item row to add it directly to the Bundle & Flipping Audit tab.")
        hint_lbl.setObjectName("Muted")
        tp_lay.addWidget(hint_lbl)
        self.tabs.addTab(tab_prices, "💰 All Prices (EGP / USDT)")

        # Tab 2: Bundle & Flipping Deal Audit
        tab_audit = QWidget()
        ta_lay = QVBoxLayout(tab_audit)
        ta_lay.setContentsMargins(10, 10, 10, 10)
        ta_lay.setSpacing(8)

        add_row = QHBoxLayout()
        self.audit_item_combo = QComboBox()
        self.audit_item_combo.setEditable(True)
        self.audit_item_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        add_row.addWidget(self.audit_item_combo, 2)

        self.audit_qty = QSpinBox()
        self.audit_qty.setRange(1, 99)
        self.audit_qty.setPrefix("×")
        add_row.addWidget(self.audit_qty)

        self.audit_item_mode = QComboBox()
        self.audit_item_mode.addItem("Physical", "physical")
        self.audit_item_mode.addItem("Perm", "perm")
        add_row.addWidget(self.audit_item_mode)

        btn_add_b = QPushButton("+ Add Item")
        btn_add_b.setObjectName("AddBtn")
        btn_add_b.clicked.connect(self._on_add_bundle_item)
        add_row.addWidget(btn_add_b)

        btn_load_bag = QPushButton("🎒 Load My Bag")
        btn_load_bag.clicked.connect(self._on_load_bag_to_audit)
        add_row.addWidget(btn_load_bag)

        btn_clear_b = QPushButton("Clear")
        btn_clear_b.clicked.connect(self._on_clear_bundle)
        add_row.addWidget(btn_clear_b)
        ta_lay.addLayout(add_row)

        self.bundle_table = QTableWidget(0, 5)
        self.bundle_table.setHorizontalHeaderLabels(["Item", "Qty", "BFV", "Fair EGP", "Fair USDT ($)"])
        self.bundle_table.setMaximumHeight(180)
        self.bundle_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.bundle_table.setStyleSheet(self.table.styleSheet())
        bh = self.bundle_table.horizontalHeader()
        bh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in range(1, 5):
            bh.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        ta_lay.addWidget(self.bundle_table)

        offer_row = QHBoxLayout()
        offer_row.addWidget(QLabel("Cash Offer Price:"))
        self.spin_offer = QDoubleSpinBox()
        self.spin_offer.setRange(0.0, 1_000_000.0)
        self.spin_offer.setDecimals(2)
        self.spin_offer.setSingleStep(10.0)
        self.spin_offer.valueChanged.connect(self._recalc_audit)
        offer_row.addWidget(self.spin_offer)

        self.offer_curr = QComboBox()
        self.offer_curr.addItems(["EGP", "USDT"])
        self.offer_curr.currentIndexChanged.connect(self._recalc_audit)
        offer_row.addWidget(self.offer_curr)
        offer_row.addStretch(1)
        ta_lay.addLayout(offer_row)

        self.lbl_audit_result = QLabel("Add items above and enter an EGP or USDT offer to audit Kitsune isolation, discount/premium %, and flipping ROI.")
        self.lbl_audit_result.setWordWrap(True)
        self.lbl_audit_result.setStyleSheet(
            "background-color: #0c111a; border: 1px solid #2e405e; border-radius: 6px; padding: 10px; color: #e8eef7;"
        )
        ta_lay.addWidget(self.lbl_audit_result, 1)
        self.tabs.addTab(tab_audit, "🧮 Deal & Flipping Audit")

        root.addWidget(self.tabs, 1)

    def _current_benchmark(self, cat: PriceCatalog) -> CashBenchmark:
        kit = cat.get_by_slug("kitsune")
        kit_bfv = kit.physical_value if kit else 0
        return CashBenchmark(
            kitsune_bfv=kit_bfv,
            anchor_price_egp=float(self.spin_kit_egp.value()),
            usdt_to_egp=float(self.spin_usdt_egp.value()),
        )

    def _on_lock_cash_toggled(self, locked: bool) -> None:
        self._apply_cash_lock_ui(locked)
        if self._syncing_rates:
            return
        update_config_values(self.cfg_path, {"cash_rates_locked": bool(locked)})
        if self.on_rates_saved is not None:
            self.on_rates_saved()

    def _apply_cash_lock_ui(self, locked: bool) -> None:
        self.spin_kit_egp.setEnabled(not locked)
        self.spin_usdt_egp.setEnabled(not locked)
        self.btn_lock_cash_rates.setText("🔒 Locked" if locked else "🔓 Unlocked")

    def _on_rates_edited(self) -> None:
        if self._syncing_rates:
            return
        update_config_values(
            self.cfg_path,
            {
                "anchor_price_egp": round(float(self.spin_kit_egp.value()), 2),
                "usdt_to_egp": round(float(self.spin_usdt_egp.value()), 2),
            },
        )
        if self.on_rates_saved is not None:
            self.on_rates_saved()
        self._refresh_benchmark_banner()
        self._populate_price_table()
        self._refresh_bundle_table()

    def _on_click_sync(self) -> None:
        if self.on_refresh_prices is not None:
            self.on_refresh_prices()
        self.reload_data()

    def _refresh_benchmark_banner(self) -> None:
        cat = self.catalog_getter()
        bench = self._current_benchmark(cat)
        updated_str = (
            time.strftime("%Y-%m-%d %H:%M", time.localtime(cat.last_updated))
            if getattr(cat, "last_updated", 0) > 0
            else "cached"
        )
        if bench.is_ready:
            self.lbl_bench_info.setText(
                f"Live Kitsune: {format_value(bench.kitsune_bfv)}  •  1 Kitsune = {format_egp(bench.anchor_price_egp)} "
                f"({format_usdt(bench.anchor_price_egp / bench.usdt_to_egp)})  •  "
                f"100M Rate = {bench.rate_100m_egp:.2f} EGP (${bench.rate_100m_usdt:.3f})  •  Cache: {updated_str}"
            )
        else:
            self.lbl_bench_info.setText(
                "⚠ Live Kitsune value not loaded yet — press Sync Live Site Values (F9) to enable EGP/USDT pricing."
            )

    def reload_data(self) -> None:
        cfg = load_config(self.cfg_path)
        self._syncing_rates = True
        try:
            self.spin_kit_egp.setValue(float(cfg.anchor_price_egp))
            self.spin_usdt_egp.setValue(float(cfg.usdt_to_egp))
            locked = bool(getattr(cfg, "cash_rates_locked", True))
            self.btn_lock_cash_rates.setChecked(locked)
            self._apply_cash_lock_ui(locked)
        finally:
            self._syncing_rates = False

        cat = self.catalog_getter()
        items = sorted(cat.all_items(), key=lambda x: (-x.physical_value, x.name))
        self._all_items_cache = items
        if self.audit_item_combo.count() != len(items):
            self.audit_item_combo.clear()
            for it in items:
                self.audit_item_combo.addItem(f"{it.name} ({it.category})", it.slug)

        self._refresh_benchmark_banner()
        self._populate_price_table()
        self._refresh_bundle_table()
        self.apply_font_scale(cfg.menu_font_scale)

    def apply_font_scale(self, scale: float) -> None:
        s = max(0.75, min(1.5, float(scale)))
        base_px = max(10, round(13 * s))
        hdr_px = max(10, round(12 * s))
        self.setStyleSheet(
            f"""
            QDialog, QLabel, QPushButton, QLineEdit, QComboBox, QDoubleSpinBox, QSpinBox, QTableWidget {{ font-size: {base_px}px; }}
            QHeaderView::section, QTabBar::tab {{ font-size: {hdr_px}px; }}
            """
        )
        self.table.verticalHeader().setDefaultSectionSize(max(24, round(26 * s)))
        self.bundle_table.verticalHeader().setDefaultSectionSize(max(22, round(24 * s)))

    def _matches_search(self, item: FruitItem, query: str) -> bool:
        q = query.strip().lower()
        if not q:
            return True
        if q in item.name.lower() or q in item.slug.lower() or q in item.category.lower():
            return True
        for ar_key, en_val in ARABIC_FRUIT_ALIASES.items():
            if ar_key in q and en_val in (item.name.lower() + " " + item.slug.lower()):
                return True
        return False

    def _populate_price_table(self) -> None:
        cat = self.catalog_getter()
        bench = self._current_benchmark(cat)
        stock = self.active_stock_getter()
        query = self.search_edit.text()
        cat_filter = self.filter_cat.currentText()
        mode = str(self.filter_mode.currentData() or "physical")

        items = self._all_items_cache or cat.all_items()
        bag_total_bfv, unpriced_types, unpriced_units = summarize_inventory_value(
            stock, items, mode
        )
        filtered: list[FruitItem] = []
        for it in items:
            qty = int(stock.get(it.slug, 0) or 0)
            if cat_filter == "My Active Bag" and qty <= 0:
                continue
            elif cat_filter in {"Fruits", "Skins", "Limiteds", "Gamepasses"} and it.category != cat_filter:
                continue
            if not self._matches_search(it, query):
                continue
            filtered.append(it)

        filtered.sort(key=lambda x: (-x.value_for_mode(mode), x.name))

        was_sorting = self.table.isSortingEnabled()
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(filtered))

        shown_bfv_sum = 0
        for row, it in enumerate(filtered):
            val = it.value_for_mode(mode)
            qty = int(stock.get(it.slug, 0) or 0)
            shown_bfv_sum += val * max(1, qty if cat_filter == "My Active Bag" else 1)
            cv = compute_cash_valuation(val, bench)
            risk_lbl, mult = classify_trend_risk(it.trend, it.demand)

            name_it = _NumericSortItem(it.name)
            name_it.setData(Qt.ItemDataRole.UserRole + 1, it.slug)
            if it.slug == "kitsune":
                name_it.setForeground(QColor("#ffd666"))

            qty_it = _NumericSortItem(f"×{qty}" if qty > 0 else "—")
            qty_it.setData(Qt.ItemDataRole.UserRole, qty)
            qty_it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if qty > 0:
                qty_it.setForeground(QColor("#65f2a8"))

            bfv_it = _NumericSortItem(format_value(val) if val > 0 else "O/C")
            bfv_it.setData(Qt.ItemDataRole.UserRole, val)
            bfv_it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

            kit_it = _NumericSortItem(f"{cv.anchor_units:.2f}x" if cv.valid else "—")
            kit_it.setData(Qt.ItemDataRole.UserRole, cv.anchor_units)
            kit_it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

            egp_it = _NumericSortItem(format_egp(cv.fair_egp) if cv.valid else "—")
            egp_it.setData(Qt.ItemDataRole.UserRole, cv.fair_egp)
            egp_it.setForeground(QColor("#7ef7b8"))
            egp_it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

            usd_it = _NumericSortItem(format_usdt(cv.fair_usdt) if cv.valid else "—")
            usd_it.setData(Qt.ItemDataRole.UserRole, cv.fair_usdt)
            usd_it.setForeground(QColor("#82d4ff"))
            usd_it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

            dem_it = _NumericSortItem(f"{it.demand}/10" if it.demand > 0 else "—")
            dem_it.setData(Qt.ItemDataRole.UserRole, it.demand)
            dem_it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            tr_txt = f"{it.trend or 'Stable'} ({risk_lbl})" if mult < 1.0 else (it.trend or risk_lbl)
            tr_it = _NumericSortItem(tr_txt)
            if mult < 0.9:
                tr_it.setForeground(QColor("#ff8a8a"))
            elif mult < 1.0:
                tr_it.setForeground(QColor("#ffd27d"))
            elif it.is_hot():
                tr_it.setForeground(QColor("#65f2a8"))

            for col, cell in enumerate((name_it, qty_it, bfv_it, kit_it, egp_it, usd_it, dem_it, tr_it)):
                self.table.setItem(row, col, cell)

        self.table.setSortingEnabled(was_sorting)
        bag_pair = format_cash_pair(bag_total_bfv, bench)
        bag_types = sum(1 for qty in stock.values() if int(qty or 0) > 0)
        bag_units = sum(max(0, int(qty or 0)) for qty in stock.values())
        bag_note = f"  •  SAVED BAG TOTAL: {bag_types} types / {bag_units} fruits • {format_value(bag_total_bfv)} BFV"
        if bag_pair:
            bag_note += f" ({bag_pair})"
        if unpriced_types:
            bag_note += f" • Unpriced: {unpriced_types} types / {unpriced_units} fruits"
        self.lbl_table_summary.setText(f"Showing {len(filtered)} items [{mode.upper()}]{bag_note}")

    def _on_table_double_click(self, index) -> None:
        row = index.row()
        cell = self.table.item(row, 0)
        if cell is None:
            return
        slug = str(cell.data(Qt.ItemDataRole.UserRole + 1) or "")
        cat = self.catalog_getter()
        item = cat.get_by_slug(slug)
        if item is None:
            return
        mode = str(self.filter_mode.currentData() or "physical")
        self._bundle_entries.append((item, 1, mode))
        self._refresh_bundle_table()
        self.tabs.setCurrentIndex(1)

    def _on_add_bundle_item(self) -> None:
        cat = self.catalog_getter()
        idx = self.audit_item_combo.currentIndex()
        slug = str(self.audit_item_combo.itemData(idx) or "") if idx >= 0 else ""
        item = cat.get_by_slug(slug) if slug else None
        if item is None:
            txt = self.audit_item_combo.currentText().strip()
            for it in self._all_items_cache:
                if self._matches_search(it, txt):
                    item = it
                    break
        if item is None:
            return
        qty = int(self.audit_qty.value())
        mode = str(self.audit_item_mode.currentData() or "physical")
        self._bundle_entries.append((item, qty, mode))
        self._refresh_bundle_table()

    def _on_load_bag_to_audit(self) -> None:
        cat = self.catalog_getter()
        stock = self.active_stock_getter()
        loaded: list[tuple[FruitItem, int, str]] = []
        for slug, qty in stock.items():
            if int(qty or 0) <= 0:
                continue
            it = cat.get_by_slug(slug)
            if it is not None and it.physical_value > 0:
                loaded.append((it, int(qty), "physical"))
        loaded.sort(key=lambda e: -e[0].physical_value * e[1])
        self._bundle_entries = loaded
        self._refresh_bundle_table()

    def _on_clear_bundle(self) -> None:
        self._bundle_entries.clear()
        self._refresh_bundle_table()

    def _refresh_bundle_table(self) -> None:
        cat = self.catalog_getter()
        bench = self._current_benchmark(cat)
        self.bundle_table.setRowCount(len(self._bundle_entries))
        for r, (it, qty, m) in enumerate(self._bundle_entries):
            val = it.value_for_mode(m) * max(1, qty)
            cv = compute_cash_valuation(val, bench)
            m_tag = " [PERM]" if m == "perm" else ""
            self.bundle_table.setItem(r, 0, QTableWidgetItem(f"{it.name}{m_tag}"))
            self.bundle_table.setItem(r, 1, QTableWidgetItem(f"×{qty}"))
            self.bundle_table.setItem(r, 2, QTableWidgetItem(format_value(val)))
            self.bundle_table.setItem(r, 3, QTableWidgetItem(format_egp(cv.fair_egp) if cv.valid else "—"))
            self.bundle_table.setItem(r, 4, QTableWidgetItem(format_usdt(cv.fair_usdt) if cv.valid else "—"))
        self._recalc_audit()

    def _recalc_audit(self) -> None:
        if not self._bundle_entries:
            self.lbl_audit_result.setText(
                "Add items above (or double-click any row in All Prices, or click Load My Bag) to evaluate EGP / USDT cash value & flipping profit."
            )
            return
        cat = self.catalog_getter()
        bench = self._current_benchmark(cat)
        if not bench.is_ready:
            self.lbl_audit_result.setText("⚠ Live Kitsune value is required before computing EGP / USDT pricing.")
            return
        offer_amt = float(self.spin_offer.value())
        curr = self.offer_curr.currentText()
        res = audit_cash_deal(self._bundle_entries, offer_amt, curr, bench)

        lines = [
            f"<b>Total Value:</b> {format_value(res.total_bfv)} ({res.anchor_units:.2f}× Kitsune)  •  "
            f"<b>Fair Cash:</b> <span style='color:#65f2a8'>{format_egp(res.total_fair_egp)} ({format_usdt(res.total_fair_usdt)})</span>"
        ]
        if offer_amt > 0:
            sign_lbl = "Overpaid" if res.difference_egp > 0 else "Discount"
            col = "#ff8a8a" if res.difference_egp > 0 else "#65f2a8"
            lines.append(
                f"<b>Offer:</b> {format_egp(res.offer_egp)} ({format_usdt(res.offer_usdt)})  •  "
                f"<b>Diff:</b> <span style='color:{col}'>{format_egp(res.difference_egp, signed=True)} "
                f"({sign_lbl} {abs(res.premium_or_discount_pct):.1f}%)</span>"
            )
            if res.has_kitsune_isolation:
                lines.append(
                    f"<b>Kitsune Isolated:</b> Remainder {format_value(res.remainder_bfv)} → "
                    f"Paid {format_egp(res.remainder_paid_egp)} vs Fair {format_egp(res.remainder_fair_egp)} "
                    f"(Eff. Rate: {res.remainder_effective_rate_100m:.1f} vs Fair {bench.rate_100m_egp:.1f} EGP/100M)"
                )
            roi_col = "#65f2a8" if res.expected_net_profit_egp > 0 else "#ff8a8a"
            lines.append(
                f"<b>Flipping Audit:</b> Gross {format_egp(res.gross_profit_egp, signed=True)}  •  "
                f"<span style='color:{roi_col}'>Risk-Adj Net {format_egp(res.expected_net_profit_egp, signed=True)} "
                f"(ROI {res.roi_pct:+.1f}%)</span>"
            )
        if res.risk_notes:
            lines.append(f"<span style='color:#ffd27d'><b>Trend Alerts:</b> {' | '.join(res.risk_notes[:4])}</span>")
        self.lbl_audit_result.setText("<br>".join(lines))


class AccountControlMenu(QWidget):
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
        base_px = max(10, round(13 * s))
        sec_px = max(11, round(14 * s))
        muted_px = max(9, round(12 * s))
        btn_px = max(10, round(13 * s))
        self.setStyleSheet(
            f"""
            QWidget {{
                background-color: #0e131d;
                color: #e8eef7;
                font-family: 'Segoe UI';
                font-size: {base_px}px;
            }}
            QFrame#Card {{
                background-color: #161e2e;
                border: 1px solid #283650;
                border-radius: 8px;
            }}
            QLabel#SectionTitle {{
                color: #ffd15c;
                font-size: {sec_px}px;
                font-weight: bold;
            }}
            QLabel#Muted {{
                color: #9bb0cc;
                font-size: {muted_px}px;
            }}
            QLineEdit, QComboBox, QDoubleSpinBox, QSpinBox {{
                background-color: #0c111a;
                border: 1px solid #2e405e;
                border-radius: 5px;
                padding: 5px 8px;
                color: #f0f5fc;
                font-size: {base_px}px;
            }}
            QPushButton#CashMenuBtn {{
                background-color: #3d2e10;
                border: 1px solid #ffd15c;
                color: #ffe8a3;
                font-weight: bold;
                padding: 6px 12px;
                font-size: {btn_px}px;
            }}
            QPushButton#CashMenuBtn:hover {{
                background-color: #523d14;
            }}
            QPushButton {{
                background-color: #1f2b40;
                border: 1px solid #354a6e;
                border-radius: 6px;
                padding: 6px 12px;
                font-weight: 600;
                color: #eaf2ff;
                font-size: {btn_px}px;
            }}
            QPushButton:hover {{
                background-color: #2a3a57;
                border-color: #5580c2;
            }}
            QPushButton#PlayBtn {{
                background-color: #16794b;
                border: 1px solid #2ad882;
                color: #ffffff;
                font-weight: bold;
                padding: 6px 14px;
            }}
            QPushButton#PlayBtn:hover {{
                background-color: #1e9960;
            }}
            QPushButton#AddBtn {{
                background-color: #1b4b7a;
                border: 1px solid #4aa3ff;
                color: #ffffff;
            }}
            QPushButton#DangerBtn {{
                background-color: #4a1c24;
                border: 1px solid #d95362;
                color: #ffd7dc;
            }}
            QPushButton#DangerBtn:hover {{
                background-color: #662430;
            }}
            QCheckBox {{
                spacing: 8px;
                font-weight: 600;
                font-size: {base_px}px;
            }}
            QTableWidget {{
                background-color: #0e131d;
                alternate-background-color: #131a27;
                gridline-color: #243044;
                border: 1px solid #283650;
            }}
            QHeaderView::section {{
                background-color: #182338;
                color: #ffd666;
                padding: 5px;
                border: 1px solid #283650;
                font-weight: bold;
                font-size: {base_px}px;
            }}
            """
        )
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

    def _build_strategy_tab(self) -> None:
        """Build Tab 2: Strategy & Behavior configuration (Global or Per-Account)."""
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)

        strat_card = QFrame()
        strat_card.setObjectName("Card")
        sc_lay = QVBoxLayout(strat_card)
        sc_lay.setContentsMargins(10, 10, 10, 10)
        sc_lay.setSpacing(8)

        hdr = QLabel("🎯 Trade Strategy Mode")
        hdr.setObjectName("SectionTitle")
        sc_lay.addWidget(hdr)

        self._strategy_meta = [
            ("balanced", "⚖️ Balanced", "Standard WIN range, neutral ranking across liquidity & profit."),
            ("guaranteed_win", "🛡️ Guaranteed WIN", "Raises min WIN to >=10%, adjusts for liquidity, avoids low-demand/declining traps."),
            ("buy_accumulate", "🧲 Buy & Accumulate", "Prioritizes your buy targets & high-demand fruits (Demand >= 8 / Overpaid)."),
            ("sell_liquidate", "📦 Sell & Liquidate", "Prioritizes offloading sell targets, duplicates, and weak fruits into 1 stronger fruit."),
            ("upgrade_ladder", "🪜 Upgrade Ladder", "Steers trade suggestions toward your upgrade goal slug in fewer steps."),
        ]

        btn_grid = QGridLayout()
        btn_grid.setSpacing(6)
        self.strategy_btns: dict[str, QPushButton] = {}
        self.combo_strategy = QComboBox()
        for idx, (key, label, _) in enumerate(self._strategy_meta):
            self.combo_strategy.addItem(label, key)
            b = QPushButton(label)
            b.setCheckable(True)
            b.setMinimumWidth(0)
            b.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            b.setMinimumHeight(32)
            b.clicked.connect(lambda _=False, k=key: self._select_strategy_mode(k))
            self.strategy_btns[key] = b
            btn_grid.addWidget(b, idx // 3, idx % 3)
        for col in range(3):
            btn_grid.setColumnStretch(col, 1)
        sc_lay.addLayout(btn_grid)

        self.combo_strategy.currentIndexChanged.connect(self._on_strategy_combo_changed)
        self.combo_strategy.setVisible(False)
        sc_lay.addWidget(self.combo_strategy)

        self.lbl_strategy_desc = QLabel("")
        self.lbl_strategy_desc.setWordWrap(True)
        self.lbl_strategy_desc.setStyleSheet("color: #65f2a8; font-weight: 600;")
        sc_lay.addWidget(self.lbl_strategy_desc)
        lay.addWidget(strat_card)

        # Behavior parameters card
        beh_card = QFrame()
        beh_card.setObjectName("Card")
        b_lay = QGridLayout(beh_card)
        b_lay.setContentsMargins(10, 10, 10, 10)
        b_lay.setSpacing(8)

        b_lay.addWidget(QLabel("Min WIN %:"), 0, 0)
        self.spin_strat_min_win = QDoubleSpinBox()
        self.spin_strat_min_win.setRange(0.0, 100.0)
        self.spin_strat_min_win.setDecimals(1)
        self.spin_strat_min_win.setSuffix("%")
        b_lay.addWidget(self.spin_strat_min_win, 0, 1)

        b_lay.addWidget(QLabel("Max WIN %:"), 0, 2)
        self.spin_strat_max_win = QDoubleSpinBox()
        self.spin_strat_max_win.setRange(5.0, 100.0)
        self.spin_strat_max_win.setDecimals(1)
        self.spin_strat_max_win.setSuffix("%")
        b_lay.addWidget(self.spin_strat_max_win, 0, 3)

        b_lay.addWidget(QLabel("Min Profit (M BFV):"), 1, 0)
        self.spin_strat_worth_m = QDoubleSpinBox()
        self.spin_strat_worth_m.setRange(0.0, 500.0)
        self.spin_strat_worth_m.setDecimals(1)
        self.spin_strat_worth_m.setSuffix("M")
        b_lay.addWidget(self.spin_strat_worth_m, 1, 1)

        b_lay.addWidget(QLabel("Min Demand (0-10):"), 1, 2)
        self.spin_strat_demand = QSpinBox()
        self.spin_strat_demand.setRange(0, 10)
        b_lay.addWidget(self.spin_strat_demand, 1, 3)
        b_lay.setColumnStretch(1, 1)
        b_lay.setColumnStretch(3, 1)

        self.chk_strat_reject_decl = QCheckBox("Reject Declining in WIN")
        self.chk_strat_liq_win = QCheckBox("Liquidity-Adjusted WIN")
        self.chk_strat_quota = QCheckBox("Smart Quota Guard (<=2 trades -> 2x)")
        self.chk_strat_beli = QCheckBox("Strict Beli Safety (40%/100%)")
        self.chk_strat_autopilot = QCheckBox("AI Autopilot")
        self.chk_strat_chat = QCheckBox("Chat 'Ask Them' Mode")

        for cb in (
            self.chk_strat_reject_decl,
            self.chk_strat_liq_win,
            self.chk_strat_quota,
            self.chk_strat_beli,
            self.chk_strat_autopilot,
            self.chk_strat_chat,
        ):
            cb.setMinimumWidth(0)
            cb.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

        b_lay.addWidget(self.chk_strat_reject_decl, 2, 0, 1, 2)
        b_lay.addWidget(self.chk_strat_liq_win, 2, 2, 1, 2)
        b_lay.addWidget(self.chk_strat_quota, 3, 0, 1, 2)
        b_lay.addWidget(self.chk_strat_beli, 3, 2, 1, 2)
        b_lay.addWidget(self.chk_strat_autopilot, 4, 0, 1, 2)
        b_lay.addWidget(self.chk_strat_chat, 4, 2, 1, 2)
        lay.addWidget(beh_card)

        # Save Scope Buttons
        save_row = QHBoxLayout()
        self.lbl_strat_scope = QLabel("Active Account: —")
        self.lbl_strat_scope.setObjectName("Muted")
        self.lbl_strat_scope.setWordWrap(True)
        self.lbl_strat_scope.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        save_row.addWidget(self.lbl_strat_scope, 1)

        btn_acc = QPushButton("👤 Apply to Active Account Only")
        btn_acc.setObjectName("AddBtn")
        btn_acc.setMinimumWidth(0)
        btn_acc.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        btn_acc.clicked.connect(self._save_strategy_active_account)
        save_row.addWidget(btn_acc, 1)

        btn_glob = QPushButton("🌐 Save as Global Default")
        btn_glob.setObjectName("PlayBtn")
        btn_glob.setMinimumWidth(0)
        btn_glob.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        btn_glob.clicked.connect(self._save_strategy_global)
        save_row.addWidget(btn_glob, 1)
        lay.addLayout(save_row)

        # Goal Roadmap & Daily Profit Plan Card
        rm_card = QFrame()
        rm_card.setObjectName("Card")
        rm_lay = QVBoxLayout(rm_card)
        rm_lay.setContentsMargins(10, 10, 10, 10)
        rm_lay.setSpacing(6)

        rm_hdr = QHBoxLayout()
        rm_title = QLabel("🗺️ Goal Roadmap & Daily Profit Plan (What to Trade for What)")
        rm_title.setObjectName("SectionTitle")
        rm_title.setWordWrap(True)
        rm_title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        rm_hdr.addWidget(rm_title, 1)
        rm_lay.addLayout(rm_hdr)

        rm_ctrl = QHBoxLayout()
        rm_ctrl.addWidget(QLabel("Target Item:"))
        self.combo_roadmap_goal = QComboBox()
        self.combo_roadmap_goal.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.combo_roadmap_goal.setMinimumContentsLength(14)
        self.combo_roadmap_goal.setMinimumWidth(160)
        rm_ctrl.addWidget(self.combo_roadmap_goal, 1)

        btn_rm_build = QPushButton("🗺️ Build Plan")
        btn_rm_build.setObjectName("AddBtn")
        btn_rm_build.setMinimumWidth(0)
        btn_rm_build.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        btn_rm_build.clicked.connect(self._refresh_goal_roadmap)
        rm_ctrl.addWidget(btn_rm_build, 1)

        btn_rm_set_goal = QPushButton("🎯 Set as Live Goal")
        btn_rm_set_goal.setObjectName("PlayBtn")
        btn_rm_set_goal.setMinimumWidth(0)
        btn_rm_set_goal.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        btn_rm_set_goal.setToolTip("Save this target as your active account's Upgrade Goal for live trades")
        btn_rm_set_goal.clicked.connect(self._apply_roadmap_goal)
        rm_ctrl.addWidget(btn_rm_set_goal, 1)
        rm_lay.addLayout(rm_ctrl)

        rm_opt_row = QHBoxLayout()
        self.chk_roadmap_cross_acc = QCheckBox("Include Other Saved Accounts")
        self.chk_roadmap_cross_acc.setToolTip("Read-only check: see if transferring an item from another saved account (costs 1 trade) shortens the path")
        self.chk_roadmap_cross_acc.toggled.connect(self._refresh_goal_roadmap)
        rm_opt_row.addWidget(self.chk_roadmap_cross_acc)
        rm_opt_row.addStretch(1)
        rm_lay.addLayout(rm_opt_row)

        self.lbl_roadmap_summary = QLabel("Select a target item and click Build Plan.")
        self.lbl_roadmap_summary.setWordWrap(True)
        self.lbl_roadmap_summary.setStyleSheet("color: #65f2a8; font-weight: 600;")
        rm_lay.addWidget(self.lbl_roadmap_summary)

        self.tbl_roadmap = QTableWidget(0, 5)
        self.tbl_roadmap.setHorizontalHeaderLabels(["Step", "You Give (From Bag)", "You Get", "Profit (+BFV / %)", "Beli 40% Rule"])
        self.tbl_roadmap.verticalHeader().setVisible(False)
        self.tbl_roadmap.setAlternatingRowColors(True)
        self.tbl_roadmap.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl_roadmap.setMinimumHeight(170)
        self.tbl_roadmap.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for col in (0, 2, 3, 4):
            self.tbl_roadmap.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        rm_lay.addWidget(self.tbl_roadmap)
        lay.addWidget(rm_card)
        lay.addStretch(1)

        strat_scroll = QScrollArea()
        strat_scroll.setWidgetResizable(True)
        strat_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        strat_scroll.setFrameShape(QFrame.Shape.NoFrame)
        strat_scroll.setWidget(tab)
        self.main_tabs.addTab(strat_scroll, "🎯 Strategy & Behavior")

    def _refresh_goal_roadmap(self) -> None:
        if not hasattr(self, "combo_roadmap_goal") or not hasattr(self, "tbl_roadmap"):
            return
        cat = self._get_catalog()
        cfg = load_config(self.cfg_path)
        mode = str(self.state_getter().get("price_mode", "physical")) if self.state_getter else "physical"
        active_uid = str(self.state_getter().get("active_uid") or "").strip() if self.state_getter else ""
        eff_uid = active_uid or "default"
        store = EconomyProfileStore(self.base_dir / "cache" / "accounts", eff_uid)
        saved_goal = str((store.data.get("targets") or {}).get("upgrade_goal_slug") or "").strip().lower()

        if self.combo_roadmap_goal.count() == 0:
            items = sorted(
                [it for it in cat.all_items() if it.value_for_mode(mode) > 0],
                key=lambda x: (-x.value_for_mode(mode), x.name),
            )
            self.combo_roadmap_goal.blockSignals(True)
            try:
                for it in items:
                    self.combo_roadmap_goal.addItem(
                        f"{it.name} ({format_value(it.value_for_mode(mode))})", it.slug
                    )
                target_pick = saved_goal or "kitsune"
                idx = self.combo_roadmap_goal.findData(target_pick)
                if idx >= 0:
                    self.combo_roadmap_goal.setCurrentIndex(idx)
            finally:
                self.combo_roadmap_goal.blockSignals(False)

        goal_slug = str(self.combo_roadmap_goal.currentData() or saved_goal or "kitsune")
        inv_p = (
            self.base_dir / "cache" / "accounts" / f"inv_{active_uid}.json"
            if active_uid
            else self.base_dir / "cache" / "my_inventory.json"
        )
        inv = InventoryTracker(inv_p)
        strat = str(self.combo_strategy.currentData() or cfg.trade_strategy or "balanced")
        adv = TradeAdvisor(
            catalog=cat,
            inventory=inv,
            max_slots=cfg.max_trade_slots,
            min_win_pct=float(self.spin_strat_min_win.value()),
            max_win_pct=float(self.spin_strat_max_win.value()),
            trade_strategy=strat,
        )
        other_bags: dict[str, dict[str, int]] | None = None
        if hasattr(self, "chk_roadmap_cross_acc") and self.chk_roadmap_cross_acc.isChecked():
            other_bags = {}
            for acc in self.store.load_accounts():
                ouid = str(acc.get("user_id") or "").strip()
                if not ouid or ouid == active_uid:
                    continue
                olbl = f"@{acc.get('username') or acc.get('key') or ouid}"
                obag = self._get_stock_for_uid(ouid)
                if obag:
                    other_bags[olbl] = obag

        rm = adv.build_goal_roadmap(
            goal_slug,
            mode=mode,
            strategy=strat,
            max_trades_8h=cfg.max_trades_8h,
            other_account_bags=other_bags,
        )
        kit = cat.get_by_slug("kitsune")
        bench = CashBenchmark(
            kitsune_bfv=kit.physical_value if kit else 0,
            anchor_price_egp=float(cfg.anchor_price_egp),
            usdt_to_egp=float(cfg.usdt_to_egp),
        )
        daily_cash = (
            f" (~{format_cash_pair(rm.daily_profit_bfv, bench)} / 8h)"
            if (bench.is_ready and rm.daily_profit_bfv > 0)
            else ""
        )
        self.lbl_roadmap_summary.setText(f"{rm.summary_text}{daily_cash}")
        self.tbl_roadmap.setRowCount(len(rm.steps))
        for r_idx, st in enumerate(rm.steps):
            give_txt = st.compact_items_text()
            get_txt = f"{st.target_item.name} ({format_value(st.their_total)})" if st.target_item else "—"
            prof_txt = f"+{format_value(st.profit)} ({st.profit_pct:+.1f}%)" if st.profit >= 0 else f"-{format_value(abs(st.profit))} ({st.profit_pct:.1f}%)"
            beli_txt = f"{st.beli_diff_pct:.0f}% <= {st.beli_limit_pct:.0f}% ✓" if st.beli_ok else "LOCK ✗"
            self.tbl_roadmap.setItem(r_idx, 0, QTableWidgetItem(st.tag))
            self.tbl_roadmap.setItem(r_idx, 1, QTableWidgetItem(give_txt))
            self.tbl_roadmap.setItem(r_idx, 2, QTableWidgetItem(get_txt))
            self.tbl_roadmap.setItem(r_idx, 3, QTableWidgetItem(prof_txt))
            self.tbl_roadmap.setItem(r_idx, 4, QTableWidgetItem(beli_txt))

    def _apply_roadmap_goal(self) -> None:
        if not hasattr(self, "combo_roadmap_goal"):
            return
        goal_slug = str(self.combo_roadmap_goal.currentData() or "").strip().lower()
        if not goal_slug:
            return
        active_uid = str(self.state_getter().get("active_uid") or "").strip() if self.state_getter else ""
        eff_uid = active_uid or "default"
        store = EconomyProfileStore(self.base_dir / "cache" / "accounts", eff_uid)
        targets = dict(store.data.get("targets") or {})
        targets["upgrade_goal_slug"] = goal_slug
        store.set_targets(
            buy=list(targets.get("buy") or []),
            sell=list(targets.get("sell") or []),
            upgrade_goal_slug=goal_slug,
        )
        if "apply_economy" in self.actions:
            self.actions["apply_economy"]()
        self._refresh_goal_roadmap()
        self.status_lbl.setText(f"🎯 Saved '{goal_slug}' as Live Upgrade Goal for account {eff_uid}!")

    def _matches_item_query(self, item: FruitItem, query: str) -> bool:
        q = query.strip().lower()
        if not q:
            return True
        if q in item.name.lower() or q in item.slug.lower() or q in item.category.lower():
            return True
        for ar_key, en_val in ARABIC_FRUIT_ALIASES.items():
            if ar_key in q and en_val in (item.name.lower() + " " + item.slug.lower()):
                return True
        return False

    def _build_market_tab(self) -> None:
        """Build Tab 3: Market Movers, Price History Radar, Portfolio Impact & What-If Checker."""
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        # Portfolio Impact Card
        imp_card = QFrame()
        imp_card.setObjectName("Card")
        imp_lay = QVBoxLayout(imp_card)
        imp_lay.setContentsMargins(10, 8, 10, 8)
        imp_lay.setSpacing(3)
        self.lbl_mkt_impact = QLabel("📊 Portfolio Impact: Loading price history...")
        self.lbl_mkt_impact.setStyleSheet("color: #65f2a8; font-weight: 600;")
        self.lbl_mkt_movers = QLabel("")
        self.lbl_mkt_movers.setObjectName("Muted")
        self.lbl_mkt_movers.setWordWrap(True)
        imp_lay.addWidget(self.lbl_mkt_impact)
        imp_lay.addWidget(self.lbl_mkt_movers)
        self.mkt_pnl_chart = DailyPnlChartWidget()
        imp_lay.addWidget(self.mkt_pnl_chart)
        lay.addWidget(imp_card)

        # Search & Filters
        flt_row = QHBoxLayout()
        self.mkt_search = QLineEdit()
        self.mkt_search.setPlaceholderText("Search English or Arabic (e.g. kitsune, كيتسوني, lightning)...")
        self.mkt_search.textChanged.connect(self._refresh_market_tab)
        flt_row.addWidget(self.mkt_search, 2)

        self.mkt_filter = QComboBox()
        self.mkt_filter.addItems([
            "All Items", "My Active Bag", "Movers (Changed)",
            "🔥 Likely Rising", "⚠️ Drop Risk",
            "Fruits", "Skins", "Limiteds", "Gamepasses",
        ])
        self.mkt_filter.currentIndexChanged.connect(self._refresh_market_tab)
        flt_row.addWidget(self.mkt_filter)

        self.mkt_mode = QComboBox()
        self.mkt_mode.addItem("Physical", "physical")
        self.mkt_mode.addItem("Permanent", "perm")
        self.mkt_mode.currentIndexChanged.connect(self._refresh_market_tab)
        flt_row.addWidget(self.mkt_mode)
        lay.addLayout(flt_row)

        # Market Table
        self.mkt_table = QTableWidget(0, 8)
        self.mkt_table.setHorizontalHeaderLabels([
            "Item", "Cat", "BFV", "Fair EGP / $", "Demand", "Trend", "Last Δ / 7d Δ", "Radar Signal (Est.)"
        ])
        self.mkt_table.setSortingEnabled(True)
        self.mkt_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.mkt_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.mkt_table.setStyleSheet(
            """
            QTableWidget {
                background-color: #0d121c; alternate-background-color: #121a28;
                gridline-color: #223049; color: #eaf2ff; border: 1px solid #283650;
            }
            QHeaderView::section {
                background-color: #182338; color: #ffd666; padding: 4px; border: 1px solid #283650; font-weight: bold;
            }
            """
        )
        mh = self.mkt_table.horizontalHeader()
        mh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in range(1, 8):
            mh.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        lay.addWidget(self.mkt_table, 1)

        # Quick What-If Trade Checker
        wi_card = QFrame()
        wi_card.setObjectName("Card")
        wi_lay = QVBoxLayout(wi_card)
        wi_lay.setContentsMargins(10, 8, 10, 8)
        wi_lay.setSpacing(6)

        wi_row = QHBoxLayout()
        wi_row.addWidget(QLabel("⚡ Quick What-If:"))
        self.wi_combo = QComboBox()
        self.wi_combo.setEditable(True)
        self.wi_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        wi_row.addWidget(self.wi_combo, 1)

        btn_wi_y = QPushButton("+ Your Side")
        btn_wi_y.clicked.connect(lambda: self._on_whatif_add(True))
        wi_row.addWidget(btn_wi_y)

        btn_wi_t = QPushButton("+ Their Side")
        btn_wi_t.clicked.connect(lambda: self._on_whatif_add(False))
        wi_row.addWidget(btn_wi_t)

        btn_wi_clr = QPushButton("Clear")
        btn_wi_clr.clicked.connect(self._on_whatif_clear)
        wi_row.addWidget(btn_wi_clr)
        wi_lay.addLayout(wi_row)

        self._wi_yours: list[tuple[FruitItem, int]] = []
        self._wi_theirs: list[tuple[FruitItem, int]] = []
        self.lbl_wi_result = QLabel("Pick items for Your Side & Their Side to check BFV, Beli 40%/100%, and EGP/USDT diff.")
        self.lbl_wi_result.setWordWrap(True)
        self.lbl_wi_result.setObjectName("Muted")
        wi_lay.addWidget(self.lbl_wi_result)
        lay.addWidget(wi_card)

        self.main_tabs.addTab(tab, "📈 Market & Prices")

    def _on_whatif_add(self, is_yours: bool) -> None:
        cat = self._get_catalog()
        idx = self.wi_combo.currentIndex()
        slug = str(self.wi_combo.itemData(idx) or "") if idx >= 0 else ""
        it = cat.get_by_slug(slug) if slug else None
        if it is None:
            txt = self.wi_combo.currentText().strip()
            for cand in cat.all_items():
                if self._matches_item_query(cand, txt):
                    it = cand
                    break
        if it is None:
            return
        target = self._wi_yours if is_yours else self._wi_theirs
        target.append((it, 1))
        self._recalc_whatif()

    def _on_whatif_clear(self) -> None:
        self._wi_yours.clear()
        self._wi_theirs.clear()
        self._recalc_whatif()

    def _recalc_whatif(self) -> None:
        if not self._wi_yours and not self._wi_theirs:
            self.lbl_wi_result.setText("Pick items for Your Side & Their Side to check BFV, Beli 40%/100%, and EGP/USDT diff.")
            return
        cat = self._get_catalog()
        cfg = load_config(self.cfg_path)
        kit = cat.get_by_slug("kitsune")
        bench = CashBenchmark(
            kitsune_bfv=kit.physical_value if kit else 0,
            anchor_price_egp=float(cfg.anchor_price_egp),
            usdt_to_egp=float(cfg.usdt_to_egp),
        )
        mode = str(self.mkt_mode.currentData() or "physical")
        res = quick_what_if_trade(self._wi_yours, self._wi_theirs, mode, bench)
        y_names = ", ".join(it.name for it, _ in self._wi_yours) or "None"
        t_names = ", ".join(it.name for it, _ in self._wi_theirs) or "None"
        beli_tag = f"Beli ✓ ({res['beli_diff_pct']:.0f}%/{res['beli_limit_pct']:.0f}%)" if res["beli_ok"] else f"Beli ✗ LOCK ({res['beli_diff_pct']:.0f}%>{res['beli_limit_pct']:.0f}%)"
        self.lbl_wi_result.setText(
            f"YOU [{y_names}]: {format_value(res['your_bfv'])} vs THEM [{t_names}]: {format_value(res['their_bfv'])}  •  "
            f"{res['headline']}  |  {res['diff_egp_str']} ({res['diff_usdt_str']})  •  {beli_tag}"
        )

    def _refresh_market_tab(self) -> None:
        if not hasattr(self, "mkt_table"):
            return
        cat = self._get_catalog()
        cfg = load_config(self.cfg_path)
        items = sorted(cat.all_items(), key=lambda x: (-x.physical_value, x.name))
        if self.wi_combo.count() != len(items):
            self.wi_combo.clear()
            for it in items:
                self.wi_combo.addItem(f"{it.name} ({it.category})", it.slug)

        kit = cat.get_by_slug("kitsune")
        bench = CashBenchmark(
            kitsune_bfv=kit.physical_value if kit else 0,
            anchor_price_egp=float(cfg.anchor_price_egp),
            usdt_to_egp=float(cfg.usdt_to_egp),
        )
        mode = str(self.mkt_mode.currentData() or "physical")
        snapshots = load_price_snapshots(self.base_dir / "cache")
        all_rows = build_market_intel(items, snapshots, bench, mode=mode)

        stock = self._get_active_stock()
        active_uid = ""
        if self.state_getter is not None:
            active_uid = str(self.state_getter().get("active_uid") or "").strip()
        prof_targets = EconomyProfileStore(self.base_dir / "cache" / "accounts", active_uid or "default").data.get("targets", {})
        if hasattr(self, "mkt_pnl_chart"):
            tr_p = (
                self.base_dir / "cache" / "accounts" / f"trades_{active_uid}.jsonl"
                if active_uid
                else self.base_dir / "cache" / "trade_history.jsonl"
            )
            self.mkt_pnl_chart.set_series(
                compute_daily_pnl_series(tr_p, days=7, mode=mode, bench=bench)
            )
        watch = set(prof_targets.get("buy_targets", [])) | set(prof_targets.get("sell_targets", []))
        impact = compute_portfolio_impact(all_rows, stock, bench, watchlist_slugs=watch)
        if not impact.has_history:
            self.lbl_mkt_impact.setText("📊 Portfolio Impact: No history yet — sync live prices (F9) over time to track deltas.")
            self.lbl_mkt_movers.setText("")
        else:
            d_egp_s = format_egp(impact.total_delta_egp, signed=True) if bench.is_ready else ""
            d_bfv_s = f"{'+' if impact.total_delta_bfv >= 0 else '-'}{format_value(abs(impact.total_delta_bfv))}"
            self.lbl_mkt_impact.setText(f"📊 Active Bag Impact (Last Sync): {d_bfv_s} BFV {f'({d_egp_s})' if d_egp_s else ''}")
            if impact.movers:
                top_m = [
                    f"{m.name} ({'+' if m.delta_bfv_unit > 0 else '-'}{format_value(abs(m.delta_bfv_unit))}, x{m.owned_qty})"
                    for m in impact.movers[:5]
                ]
                self.lbl_mkt_movers.setText("Movers in Bag/Watchlist: " + " • ".join(top_m))
            else:
                self.lbl_mkt_movers.setText("No price changes recorded on items currently in your bag/watchlist.")

        flt = self.mkt_filter.currentText()
        q = self.mkt_search.text()
        shown = []
        for r in all_rows:
            qty = int(stock.get(r.item.slug, 0) or 0)
            if flt == "My Active Bag" and qty <= 0:
                continue
            elif flt == "Movers (Changed)" and not (r.last_delta_bfv or r.delta_7d_bfv):
                continue
            elif flt == "🔥 Likely Rising" and "Likely Rising" not in r.forecast_signal:
                continue
            elif flt == "⚠️ Drop Risk" and "Drop Risk" not in r.forecast_signal:
                continue
            elif flt in {"Fruits", "Skins", "Limiteds", "Gamepasses"} and r.item.category != flt:
                continue
            if not self._matches_item_query(r.item, q):
                continue
            shown.append(r)

        was_sort = self.mkt_table.isSortingEnabled()
        self.mkt_table.setSortingEnabled(False)
        self.mkt_table.setRowCount(len(shown))
        for idx, r in enumerate(shown):
            it = r.item
            qty = int(stock.get(it.slug, 0) or 0)
            lbl = f"{it.name} (x{qty})" if qty > 0 else it.name
            c0 = _NumericSortItem(lbl)
            c1 = _NumericSortItem(it.category)
            c2 = _NumericSortItem(format_value(r.bfv_value) if r.bfv_value > 0 else "O/C")
            c2.setData(Qt.ItemDataRole.UserRole, r.bfv_value)
            cash_txt = f"{format_egp(r.fair_egp)} | {format_usdt(r.fair_usdt)}" if (bench.is_ready and r.bfv_value > 0) else "—"
            c3 = _NumericSortItem(cash_txt)
            c3.setData(Qt.ItemDataRole.UserRole, r.fair_egp)
            c4 = _NumericSortItem(f"{it.demand}/10" if it.demand > 0 else "—")
            c4.setData(Qt.ItemDataRole.UserRole, it.demand)
            c5 = _NumericSortItem(it.trend or "Stable")
            if r.history_status == "insufficient_history":
                delta_txt = "No history yet"
                d_sort = 0
            else:
                ld = f"{'+' if (r.last_delta_bfv or 0) >= 0 else '-'}{format_value(abs(r.last_delta_bfv or 0))}" if r.last_delta_bfv is not None else "—"
                d7 = f"{'+' if (r.delta_7d_bfv or 0) >= 0 else '-'}{format_value(abs(r.delta_7d_bfv or 0))}" if r.delta_7d_bfv is not None else "—"
                delta_txt = f"{ld} / {d7}"
                d_sort = r.last_delta_bfv or 0
            c6 = _NumericSortItem(delta_txt)
            c6.setData(Qt.ItemDataRole.UserRole, d_sort)
            c7 = _NumericSortItem(f"{r.forecast_signal} [{r.forecast_confidence}]")
            c7.setToolTip(r.forecast_reason)
            if "Likely Rising" in r.forecast_signal:
                c7.setForeground(QColor("#65f2a8"))
            elif "Drop Risk" in r.forecast_signal:
                c7.setForeground(QColor("#ff8a8a"))
            for col, cell in enumerate((c0, c1, c2, c3, c4, c5, c6, c7)):
                self.mkt_table.setItem(idx, col, cell)
        self.mkt_table.setSortingEnabled(was_sort)

    def _select_strategy_mode(self, key: str) -> None:
        for k, _, desc in self._strategy_meta:
            if k in self.strategy_btns:
                self.strategy_btns[k].setChecked(k == key)
            if k == key:
                self.lbl_strategy_desc.setText(desc)
        for i in range(self.combo_strategy.count()):
            if self.combo_strategy.itemData(i) == key:
                self.combo_strategy.setCurrentIndex(i)
                break

    def _on_strategy_combo_changed(self) -> None:
        key = str(self.combo_strategy.currentData() or "balanced")
        self._select_strategy_mode(key)

    def _collect_strategy_values(self) -> dict:
        return {
            "trade_strategy": str(self.combo_strategy.currentData() or "balanced"),
            "min_win_pct": round(float(self.spin_strat_min_win.value()), 1),
            "max_win_pct": round(float(self.spin_strat_max_win.value()), 1),
            "min_profit_worth": int(round(float(self.spin_strat_worth_m.value()) * 1_000_000)),
            "min_demand_filter": int(self.spin_strat_demand.value()),
            "reject_declining_in_win": self.chk_strat_reject_decl.isChecked(),
            "liquidity_adjusted_win": self.chk_strat_liq_win.isChecked(),
            "smart_quota_guard": self.chk_strat_quota.isChecked(),
            "strict_beli_safety": self.chk_strat_beli.isChecked(),
        }

    def _save_strategy_active_account(self) -> None:
        uid = ""
        if self.state_getter is not None:
            uid = str(self.state_getter().get("active_uid") or "").strip()
        uid = uid or "default"
        vals = self._collect_strategy_values()
        store = EconomyProfileStore(self.base_dir / "cache" / "accounts", uid)
        merged = dict(store.data.get("overrides") or {})
        merged.update(vals)
        store.set_overrides(merged)
        update_config_values(
            self.cfg_path,
            {
                "ai_autopilot": self.chk_strat_autopilot.isChecked(),
                "chat_enabled": self.chk_strat_chat.isChecked(),
            },
        )
        if "reload_config" in self.actions:
            self.actions["reload_config"]()
        if "apply_economy" in self.actions:
            self.actions["apply_economy"]()
        self.refresh_ui()
        self.status_lbl.setText(f"✓ Applied Strategy '{vals['trade_strategy']}' to active account ({uid})!")

    def _save_strategy_global(self) -> None:
        vals = self._collect_strategy_values()
        vals["ai_autopilot"] = self.chk_strat_autopilot.isChecked()
        vals["chat_enabled"] = self.chk_strat_chat.isChecked()
        update_config_values(self.cfg_path, vals)
        if "reload_config" in self.actions:
            self.actions["reload_config"]()
        if "apply_economy" in self.actions:
            self.actions["apply_economy"]()
        self.refresh_ui()
        self.status_lbl.setText(f"✓ Saved Global Strategy '{vals['trade_strategy']}' to config.json!")

    def _reset_default_url(self) -> None:
        self.url_edit.setText(DEFAULT_BLOX_FRUITS_URL)
        self._save_launcher_prefs()

    def _build_hotkeys_tab(self) -> None:
        """Build Tab 4: Hotkeys customization table with key capture & conflict detection."""
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        self.lbl_hk_status = QLabel("Click 'Change' to capture a new key combo (Esc cancels), or 'Disable' to set OFF.")
        self.lbl_hk_status.setObjectName("Muted")
        self.lbl_hk_status.setWordWrap(True)
        lay.addWidget(self.lbl_hk_status)

        self._hk_draft: dict[str, str] = dict(load_config(self.cfg_path).hotkeys)
        self.hotkey_table = QTableWidget(len(HOTKEY_ACTIONS), 5)
        self.hotkey_table.setHorizontalHeaderLabels(["Action", "Description", "Hotkey", "Change", "Disable"])
        self.hotkey_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.hotkey_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.hotkey_table.setStyleSheet(
            """
            QTableWidget {
                background-color: #0d121c; alternate-background-color: #121a28;
                gridline-color: #223049; color: #eaf2ff; border: 1px solid #283650;
            }
            QHeaderView::section {
                background-color: #182338; color: #ffd666; padding: 4px; border: 1px solid #283650; font-weight: bold;
            }
            """
        )
        hh = self.hotkey_table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for col in (2, 3, 4):
            hh.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)

        for row, (action, title, desc) in enumerate(HOTKEY_ACTIONS):
            self.hotkey_table.setItem(row, 0, QTableWidgetItem(title))
            self.hotkey_table.setItem(row, 1, QTableWidgetItem(desc))
            hk_cell = QTableWidgetItem(self._hk_draft.get(action, "") or "OFF")
            hk_cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.hotkey_table.setItem(row, 2, hk_cell)

            btn_chg = QPushButton("Change")
            btn_chg.clicked.connect(lambda _=False, a=action: self._on_capture_hotkey(a))
            self.hotkey_table.setCellWidget(row, 3, btn_chg)

            btn_dis = QPushButton("Disable")
            btn_dis.clicked.connect(lambda _=False, a=action: self._on_disable_hotkey(a))
            self.hotkey_table.setCellWidget(row, 4, btn_dis)

        lay.addWidget(self.hotkey_table, 1)

        btn_row = QHBoxLayout()
        btn_reset = QPushButton("Reset Defaults")
        btn_reset.clicked.connect(self._on_reset_hotkeys_defaults)
        btn_row.addWidget(btn_reset)
        btn_row.addStretch(1)
        self.btn_hk_save = QPushButton("✓ Save & Apply")
        self.btn_hk_save.setObjectName("PlayBtn")
        self.btn_hk_save.clicked.connect(self._on_save_hotkeys)
        btn_row.addWidget(self.btn_hk_save)
        lay.addLayout(btn_row)

        self.main_tabs.addTab(tab, "⌨️ Hotkeys")
        self._refresh_hotkeys_table_state()

    def _build_ai_hunter_tab(self) -> None:
        """Build Tab 5: 🏹 AI Hunter (Bag Win Hunter, Live/Pasted Listings Matcher, Self-Learning & Coach)."""
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        sub_tabs = QTabWidget()

        # Sub-tab 1: Win Deals to Hunt (From My Bag)
        t_hunt = QWidget()
        hl = QVBoxLayout(t_hunt)
        hl.setContentsMargins(8, 8, 8, 8)
        hl.setSpacing(6)
        h_top = QHBoxLayout()
        self.lbl_hunt_summary = QLabel("🎯 Top EV WIN opportunities from your active bag:")
        self.lbl_hunt_summary.setStyleSheet("color: #65f2a8; font-weight: 600;")
        h_top.addWidget(self.lbl_hunt_summary, 1)
        btn_hunt_ref = QPushButton("🔄 Refresh Hunts")
        btn_hunt_ref.clicked.connect(self._refresh_ai_hunter_tab)
        h_top.addWidget(btn_hunt_ref)
        self.btn_hunt_post_hub = QPushButton("📤 Post Deal to BFV Hub")
        self.btn_hunt_post_hub.setToolTip("Publish a trade listing from your verified bag straight to BFV Hub")
        self.btn_hunt_post_hub.clicked.connect(lambda: self._open_post_hub_dialog())
        h_top.addWidget(self.btn_hunt_post_hub)
        hl.addLayout(h_top)

        self.tbl_hunter = QTableWidget(0, 7)
        self.tbl_hunter.setHorizontalHeaderLabels(
            ["Target", "Your Offer (Bag)", "Profit (BFV / % / EGP)", "Beli", "Accept %", "Why / Reason", "Actions"]
        )
        self.tbl_hunter.verticalHeader().setVisible(False)
        self.tbl_hunter.setAlternatingRowColors(True)
        self.tbl_hunter.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl_hunter.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        for col in (0, 1, 2, 3, 4, 6):
            self.tbl_hunter.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        hl.addWidget(self.tbl_hunter, 1)
        sub_tabs.addTab(t_hunt, "🎯 Win Deals to Hunt")

        # Sub-tab 2: Live Listings & Quick Paste Scanner
        t_live = QWidget()
        ll = QVBoxLayout(t_live)
        ll.setContentsMargins(8, 8, 8, 8)
        ll.setSpacing(6)

        l_top = QHBoxLayout()
        self.btn_scan_live = QPushButton("🔄 Scan Live /trades")
        self.btn_scan_live.setObjectName("AddBtn")
        self.btn_scan_live.clicked.connect(self._on_hunt_live_trades)
        l_top.addWidget(self.btn_scan_live)
        self.btn_live_trace = QPushButton("🔴 Live Trace (OFF)")
        self.btn_live_trace.setCheckable(True)
        self.btn_live_trace.setToolTip(
            "Continuously trace live Offering / Looking For listings from bloxfruitsvalues.com/trades (every 22s), "
            "separating Perm vs Normal fruits to train the AI automatically."
        )
        self.btn_live_trace.toggled.connect(self._on_toggle_live_trace)
        l_top.addWidget(self.btn_live_trace)
        l_top.addWidget(QLabel("🎒 Bag:"))
        self.combo_hunter_bag = QComboBox()
        self.combo_hunter_bag.setMinimumWidth(190)
        self.combo_hunter_bag.setToolTip("Choose which saved account bag to match & hunt deals with")
        self.combo_hunter_bag.currentIndexChanged.connect(self._on_hunter_bag_changed)
        l_top.addWidget(self.combo_hunter_bag)
        self.btn_toggle_paste = QPushButton("📋 Paste Ad")
        self.btn_toggle_paste.setCheckable(True)
        self.btn_toggle_paste.setChecked(False)
        self.btn_toggle_paste.setToolTip("Optional: show/hide manual Discord/web text ad matcher")
        l_top.addWidget(self.btn_toggle_paste)
        l_top.addStretch(1)
        ll.addLayout(l_top)

        # Row 1b: In-App Trade Browser & Direct BFV Hub Controls
        l_hub = QHBoxLayout()
        l_hub.setSpacing(6)
        self.btn_scan_hub = QPushButton("🏠 Scan BFV Hub")
        self.btn_scan_hub.setToolTip("Load active BFV Hub listings and match them with your bag for 1-click offers")
        self.btn_scan_hub.clicked.connect(self._on_scan_hub_listings)
        l_hub.addWidget(self.btn_scan_hub)
        self.btn_post_hub_deal = QPushButton("📤 Post to BFV Hub")
        self.btn_post_hub_deal.setToolTip("Publish a bag-verified trade post directly on BFV Hub")
        self.btn_post_hub_deal.clicked.connect(lambda: self._open_post_hub_dialog())
        l_hub.addWidget(self.btn_post_hub_deal)
        self.btn_trade_browser = QPushButton("💬 Trade Browser (/trades & Chat)")
        self.btn_trade_browser.setToolTip(
            "Open persistent in-app browser to sign in, post listings, send offers & chat inside BFV"
        )
        self.btn_trade_browser.clicked.connect(lambda: self._open_in_app_trades_browser())
        l_hub.addWidget(self.btn_trade_browser)
        l_hub.addStretch(1)
        ll.addLayout(l_hub)

        # Row 2: Explicit Deal Filter Mode Buttons (Can Do + WIN Only vs WIN / Fair vs All)
        l_mode = QHBoxLayout()
        l_mode.setSpacing(6)
        self._lst_mode_group = QButtonGroup(self)
        self._lst_mode_group.setExclusive(True)

        self.btn_mode_win = QPushButton("✅ أنفذه: مكسب فقط (WIN)")
        self.btn_mode_win.setCheckable(True)
        self.btn_mode_win.setChecked(True)
        self.btn_mode_win.setToolTip("Show ONLY deals you can execute right now from your bag with PROFIT (> 0)")
        self.btn_mode_fair = QPushButton("⚖️ أنفذه: مكسب أو مساوي (WIN/Fair)")
        self.btn_mode_fair.setCheckable(True)
        self.btn_mode_fair.setToolTip("Show deals you can execute right now that are WIN or Fair (±5%)")
        self.btn_mode_all = QPushButton("🌐 كل السوق (All)")
        self.btn_mode_all.setCheckable(True)
        self.btn_mode_all.setToolTip("Browse all traced live market listings (including missing items)")

        for b in (self.btn_mode_win, self.btn_mode_fair, self.btn_mode_all):
            self._lst_mode_group.addButton(b)
            b.toggled.connect(self._on_listing_mode_changed)
            l_mode.addWidget(b)

        # Synced compatibility checkboxes (used internally & by unit tests)
        self.chk_lst_can_do = QCheckBox("Only What I Own (Can Do Now)")
        self.chk_lst_can_do.setChecked(True)
        self.chk_lst_win = QCheckBox("WIN Only")
        self.chk_lst_win.setChecked(True)
        self.chk_lst_beli = QCheckBox("Beli 40% OK")
        self.chk_lst_beli.setChecked(True)
        self.chk_lst_beli.toggled.connect(self._render_hunter_listings_table)
        l_mode.addWidget(self.chk_lst_beli)
        l_mode.addStretch(1)
        ll.addLayout(l_mode)
        self._apply_listing_mode_styles()

        self.lbl_live_status = QLabel(
            "Live /trades: Showing ONLY bag-verified WIN deals (click Scan Live /trades or Live Trace)."
        )
        self.lbl_live_status.setObjectName("Muted")
        self.lbl_live_status.setWordWrap(True)
        ll.addWidget(self.lbl_live_status)

        self.lbl_crowd_behavior = QLabel(
            "🧠 Crowd Behavior AI: Ready — Live Trace learns human upgrades, markups & Perm vs Normal demand."
        )
        self.lbl_crowd_behavior.setStyleSheet("color: #9ed7ff; font-size: 11px; padding: 1px 2px;")
        self.lbl_crowd_behavior.setWordWrap(True)
        ll.addWidget(self.lbl_crowd_behavior)

        self.paste_card = QFrame()
        self.paste_card.setObjectName("Card")
        self.paste_card.setVisible(False)
        self.btn_toggle_paste.toggled.connect(self.paste_card.setVisible)
        pl = QVBoxLayout(self.paste_card)
        pl.setContentsMargins(8, 6, 8, 6)
        pl.setSpacing(4)
        p_hdr = QHBoxLayout()
        p_hdr.addWidget(QLabel("📋 Quick Paste Ads (Discord / Web):"))
        p_hdr.addStretch(1)
        btn_match = QPushButton("🔍 Match Against My Bag")
        btn_match.setObjectName("PlayBtn")
        btn_match.clicked.connect(self._on_match_pasted_ads)
        p_hdr.addWidget(btn_match)
        pl.addLayout(p_hdr)
        self.txt_paste_ads = QPlainTextEdit()
        self.txt_paste_ads.setMaximumHeight(68)
        self.txt_paste_ads.setPlaceholderText("Example:\nTrading Dough for T-Rex + Portal\nLF Kitsune offering Yeti + Gas")
        pl.addWidget(self.txt_paste_ads)
        ll.addWidget(self.paste_card)

        self.tbl_listings = QTableWidget(0, 6)
        self.tbl_listings.setHorizontalHeaderLabels(
            ["Status", "They Offer", "They Want / Your Bag", "Profit", "Beli / Trend", "Action"]
        )
        self.tbl_listings.verticalHeader().setVisible(False)
        self.tbl_listings.setAlternatingRowColors(True)
        self.tbl_listings.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        hdr_l = self.tbl_listings.horizontalHeader()
        hdr_l.setMinimumSectionSize(85)
        hdr_l.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        hdr_l.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hdr_l.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hdr_l.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr_l.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        hdr_l.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.tbl_listings.setColumnWidth(0, 128)
        self.tbl_listings.setColumnWidth(5, 110)
        ll.addWidget(self.tbl_listings, 1)
        sub_tabs.addTab(t_live, "🌐 Live Listings & Ad Scanner")

        # Sub-tab 3: Self-Learning & Coach
        t_learn = QWidget()
        sl = QVBoxLayout(t_learn)
        sl.setContentsMargins(8, 8, 8, 8)
        sl.setSpacing(8)

        learn_card = QFrame()
        learn_card.setObjectName("Card")
        lc = QVBoxLayout(learn_card)
        lc.setContentsMargins(10, 10, 10, 10)
        lc.setSpacing(6)
        self.lbl_learning_report = QLabel("Loading self-learning summary...")
        self.lbl_learning_report.setWordWrap(True)
        lc.addWidget(self.lbl_learning_report)

        l_btns = QHBoxLayout()
        btn_eval_mkt = QPushButton("📈 Re-Evaluate Market Outcomes")
        btn_eval_mkt.clicked.connect(self._on_re_evaluate_market)
        l_btns.addWidget(btn_eval_mkt)

        btn_reset_w = QPushButton("🧹 Reset AI Weights")
        btn_reset_w.clicked.connect(self._on_reset_hunter_weights)
        l_btns.addWidget(btn_reset_w)

        self.btn_local_coach = QPushButton("🧠 Generate AI Coach & Chat Ads")
        self.btn_local_coach.setObjectName("AddBtn")
        self.btn_local_coach.setToolTip(
            "Generates instant built-in strategy + uses local Ollama for Discord Ads, Roblox Chat Replies & Arabic Coaching."
        )
        self.btn_local_coach.clicked.connect(self._on_ask_local_coach)
        l_btns.addWidget(self.btn_local_coach)
        l_btns.addStretch(1)
        lc.addLayout(l_btns)
        sl.addWidget(learn_card)

        self.txt_coach_reply = QPlainTextEdit()
        self.txt_coach_reply.setReadOnly(True)
        self.txt_coach_reply.setPlaceholderText(
            "Click 'Generate AI Coach & Chat Ads' for strategy + copy-paste Discord ads, Roblox chat replies & Arabic coaching..."
        )
        sl.addWidget(self.txt_coach_reply, 1)
        sub_tabs.addTab(t_learn, "🧠 Self-Learning & Coach")

        lay.addWidget(sub_tabs, 1)
        self._tab_ai_hunter = tab
        self.main_tabs.addTab(tab, "🏹 AI Hunter")

    def _on_main_tab_changed(self, idx: int) -> None:
        if (
            not getattr(self, "_auto_scanned_hunter", False)
            and hasattr(self, "_tab_ai_hunter")
            and self.main_tabs.widget(idx) is self._tab_ai_hunter
        ):
            self._auto_scanned_hunter = True
            self._refresh_ai_hunter_tab()
            if not self._hunter_listings_cache:
                self._on_hunt_live_trades()

    def _refresh_ai_hunter_tab(self) -> None:
        if not hasattr(self, "tbl_hunter"):
            return
        cat = self._get_catalog()
        cfg = load_config(self.cfg_path)
        mode = str(self.state_getter().get("price_mode", "physical")) if self.state_getter else "physical"
        active_uid = str(self.state_getter().get("active_uid") or "").strip() if self.state_getter else ""
        eff_uid = active_uid or "default"
        store = EconomyProfileStore(self.base_dir / "cache" / "accounts", eff_uid)
        eff = store.effective_settings(cfg)
        targets = dict(store.data.get("targets") or {})
        stock, bag_label = self._get_hunter_selected_stock()
        kit = cat.get_by_slug("kitsune")
        bench = CashBenchmark(
            kitsune_bfv=kit.physical_value if kit else 0,
            anchor_price_egp=float(cfg.anchor_price_egp),
            usdt_to_egp=float(cfg.usdt_to_egp),
        )
        opps = self.trade_hunter.hunt_bag_opportunities(
            stock=stock,
            catalog=cat,
            behavior_ai=self.behavior_ai,
            mode=mode,
            strategy=str(eff.get("trade_strategy", cfg.trade_strategy)),
            buy_targets=list(targets.get("buy_targets") or []),
            sell_targets=list(targets.get("sell_targets") or []),
            upgrade_goal_slug=str(targets.get("upgrade_goal_slug") or ""),
            min_win_pct=float(eff.get("min_win_pct", cfg.min_win_pct)),
            min_profit_worth=int(eff.get("min_profit_worth", cfg.min_profit_worth)),
            min_demand_filter=int(eff.get("min_demand_filter", cfg.min_demand_filter)),
            liquidity_adjusted_win=bool(eff.get("liquidity_adjusted_win", cfg.liquidity_adjusted_win)),
            bench=bench,
            max_slots=cfg.max_trade_slots,
            limit=15,
        )
        self._hunter_opps_cache = opps
        self.lbl_hunt_summary.setText(
            f"🎯 [{bag_label}] Found {len(opps)} Beli-safe WIN deal(s) from {sum(stock.values())} fruits"
            if opps
            else f"🎯 [{bag_label}] No Beli-safe WIN deals yet — scan Treasure (F5) or switch Bag."
        )
        self.tbl_hunter.setSortingEnabled(False)
        self.tbl_hunter.setRowCount(len(opps))
        for r, opp in enumerate(opps):
            cash_s = f" / {opp.fair_egp:.1f} EGP" if opp.fair_egp is not None else ""
            tgt_item = QTableWidgetItem(f"{opp.target_item.name} ({format_value(opp.target_bfv)})")
            pm_t = self._load_slot_pixmap(opp.target_item, size=20)
            if pm_t is not None:
                tgt_item.setIcon(QIcon(pm_t))
            self.tbl_hunter.setItem(r, 0, tgt_item)
            self.tbl_hunter.setItem(r, 1, QTableWidgetItem(opp.offer_text()))
            self.tbl_hunter.setItem(r, 2, QTableWidgetItem(f"+{format_value(opp.profit_bfv)} ({opp.profit_pct:.1f}%{cash_s})"))
            self.tbl_hunter.setItem(r, 3, QTableWidgetItem(f"{opp.beli_diff_pct:.0f}%/{opp.beli_limit_pct:.0f}% ✓"))
            self.tbl_hunter.setItem(r, 4, QTableWidgetItem(f"{opp.accept_prob * 100:.0f}%"))
            self.tbl_hunter.setItem(r, 5, QTableWidgetItem(opp.reason))

            act_w = QWidget()
            al = QHBoxLayout(act_w)
            al.setContentsMargins(2, 1, 2, 1)
            al.setSpacing(3)
            b_copy = QPushButton("📋 Ad")
            b_copy.setToolTip("Copy trade ad to clipboard")
            b_copy.clicked.connect(lambda _=False, txt=opp.ad_text: self._copy_hunter_ad(txt))
            b_hub = QPushButton("📤")
            b_hub.setToolTip("Post this deal straight to BFV Hub")
            b_hub.clicked.connect(lambda _=False, o=opp: self._open_post_hub_dialog(opp=o))
            b_ok = QPushButton("✓")
            b_ok.setToolTip("Mark Worked / Closed (teaches AI)")
            b_ok.clicked.connect(lambda _=False, o=opp: self._record_hunter_fb(o, True))
            b_no = QPushButton("✕")
            b_no.setToolTip("Mark Rejected / Hard to Find (teaches AI)")
            b_no.clicked.connect(lambda _=False, o=opp: self._record_hunter_fb(o, False))
            al.addWidget(b_copy)
            al.addWidget(b_hub)
            al.addWidget(b_ok)
            al.addWidget(b_no)
            self.tbl_hunter.setCellWidget(r, 6, act_w)

        # Refresh Self-Learning Report
        rep = self.trade_hunter.build_self_learning_report(self.behavior_ai, cat)
        self.lbl_learning_report.setText(
            f"• Best WIN% Bucket: {rep.best_win_bucket}\n"
            f"• Fastest Closing Fruits: {', '.join(rep.fastest_closing_fruits) or 'Need more trades'}\n"
            f"• Most Saturated (No Space): {', '.join(rep.most_saturated_fruits) or 'None recorded'}\n"
            f"• Price-Aware Targets (Lowball Rejected): {', '.join(rep.strict_value_targets) or 'None yet'}\n"
            f"• Quick Chair Bounces / Repeat Skips: {rep.seat_bounces} / {rep.repeat_skips}\n"
            f"• Opponent Archetypes Seen: {rep.archetype_summary or 'Collecting live trades'}\n"
            f"• Logic AI Model: {rep.logic_model_summary or 'Game-Theory Priors'}\n"
            f"• Live Market Brain (/trades): {rep.live_market_summary or 'Click Live Trace to collect'}\n"
            f"• Post-Trade Market Validation: {rep.market_validation_summary}\n"
            f"• Learned Samples: {rep.learned_samples}"
        )
        self._render_hunter_listings_table()
        self._refresh_hunter_bag_combo()

    def _apply_listing_mode_styles(self) -> None:
        if not hasattr(self, "btn_mode_win"):
            return
        active_win = "background-color: #164f33; border: 1px solid #4be395; color: #eafff3; font-weight: bold;"
        active_fair = "background-color: #164463; border: 1px solid #55b9ff; color: #ebf7ff; font-weight: bold;"
        active_all = "background-color: #3d3316; border: 1px solid #ffd15c; color: #fff6db; font-weight: bold;"
        idle = "background-color: #1a2335; border: 1px solid #30415e; color: #9bb0cc;"
        self.btn_mode_win.setStyleSheet(active_win if self.btn_mode_win.isChecked() else idle)
        self.btn_mode_fair.setStyleSheet(active_fair if self.btn_mode_fair.isChecked() else idle)
        self.btn_mode_all.setStyleSheet(active_all if self.btn_mode_all.isChecked() else idle)

    def _on_listing_mode_changed(self, checked: bool = True) -> None:
        if not checked:
            return
        self._apply_listing_mode_styles()
        if self.btn_mode_all.isChecked():
            self.chk_lst_can_do.setChecked(False)
            self.chk_lst_win.setChecked(False)
        else:
            self.chk_lst_can_do.setChecked(True)
            self.chk_lst_win.setChecked(True)
        self._render_hunter_listings_table()

    def _list_hunter_bag_accounts(self) -> list[tuple[str, str]]:
        found: dict[str, str] = {}
        for entry in list(self.store.load_settings().get("accounts") or []):
            u = str(entry.get("user_id") or "").strip()
            if u:
                found[u] = str(entry.get("username") or u)
        prof_path = self.store.profiles_path
        if prof_path.exists():
            try:
                pdata = json.loads(prof_path.read_text(encoding="utf-8"))
                if isinstance(pdata, dict):
                    for u, info in pdata.items():
                        us = str(u or "").strip()
                        if us and us not in found:
                            uname = str((info or {}).get("username") or us)
                            found[us] = uname
            except Exception:
                pass
        acc_dir = self.base_dir / "cache" / "accounts"
        if acc_dir.exists():
            for inv_p in sorted(acc_dir.glob("inv_*.json")):
                us = inv_p.stem[4:].strip()
                if not us or us == "default" or us in found:
                    continue
                uname = us
                try:
                    raw = json.loads(inv_p.read_text(encoding="utf-8"))
                    acc_meta = raw.get("account") if isinstance(raw, dict) else None
                    if isinstance(acc_meta, dict) and acc_meta.get("username"):
                        uname = str(acc_meta["username"])
                except Exception:
                    pass
                found[us] = uname
        return list(found.items())

    def _refresh_hunter_bag_combo(self) -> None:
        if not hasattr(self, "combo_hunter_bag"):
            return
        prev_data = self.combo_hunter_bag.currentData() or "auto"
        self.combo_hunter_bag.blockSignals(True)
        self.combo_hunter_bag.clear()

        act_stock = self._get_active_stock()
        act_t = sum(1 for v in act_stock.values() if int(v or 0) > 0)
        act_u = sum(max(0, int(v or 0)) for v in act_stock.values())
        self.combo_hunter_bag.addItem(f"📍 Active Window ({act_t} types / {act_u})", "auto")

        accs = self._list_hunter_bag_accounts()
        for u, uname in accs:
            s = self._get_stock_for_uid(u)
            nt = sum(1 for v in s.values() if int(v or 0) > 0)
            nu = sum(max(0, int(v or 0)) for v in s.values())
            self.combo_hunter_bag.addItem(f"🎒 @{uname} ({nt} types / {nu})", f"uid:{u}")

        if len(accs) >= 2:
            self.combo_hunter_bag.addItem("🌐 All Saved Bags Combined", "all_combined")

        idx = self.combo_hunter_bag.findData(prev_data)
        self.combo_hunter_bag.setCurrentIndex(idx if idx >= 0 else 0)
        self.combo_hunter_bag.blockSignals(False)

    def _on_hunter_bag_changed(self) -> None:
        self._refresh_ai_hunter_tab()

    def _get_hunter_selected_stock(self) -> tuple[dict[str, int], str]:
        sel = self.combo_hunter_bag.currentData() if hasattr(self, "combo_hunter_bag") else "auto"
        accs = dict(self._list_hunter_bag_accounts())
        if isinstance(sel, str) and sel.startswith("uid:"):
            u = sel[4:]
            uname = accs.get(u, u)
            return self._get_stock_for_uid(u), f"@{uname}"
        if sel == "all_combined":
            merged: dict[str, int] = {}
            for u in accs:
                for k, v in self._get_stock_for_uid(u).items():
                    merged[k] = merged.get(k, 0) + max(0, int(v or 0))
            if not merged:
                merged = self._get_active_stock()
            return merged, "All Bags Combined"
        active_uid = str(self.state_getter().get("active_uid") or "").strip() if self.state_getter else ""
        if active_uid and active_uid != "default":
            uname = accs.get(active_uid, "Active")
            return self._get_active_stock(), f"@{uname}"
        return self._get_active_stock(), "Active Bag"

    def _copy_hunter_ad(self, txt: str) -> None:
        QApplication.clipboard().setText(txt)
        self.status_lbl.setText(f"📋 Copied trade ad: {txt}")

    def _record_hunter_fb(self, opp, accepted: bool) -> None:
        self.trade_hunter.weights.record_feedback(
            opp.target_item.slug, opp.profit_pct, opp.target_item.trend, accepted=accepted
        )
        self.behavior_ai.record_hunter_feedback(
            opp.target_item.slug,
            opp.profit_pct,
            [it.slug for it, _ in opp.offer_items],
            accepted=accepted,
        )
        self._refresh_ai_hunter_tab()
        self.status_lbl.setText(
            f"🧠 Recorded {'Worked ✓' if accepted else 'Rejected ✕'} for {opp.target_item.name} — AI weights updated."
        )

    def _on_hunt_live_trades(self) -> None:
        self.btn_scan_live.setEnabled(False)
        self.lbl_live_status.setText("⏳ Scanning https://bloxfruitsvalues.com/trades (read-only)...")
        cat = self._get_catalog()
        threading.Thread(
            target=lambda: self._hunter_live_done.emit(
                *self.trade_hunter.fetch_live_trade_listings(cat, timeout_sec=15.0, force=True)
            ),
            daemon=True,
        ).start()

    def _on_toggle_live_trace(self, checked: bool) -> None:
        if checked:
            self.btn_live_trace.setText("🟢 Live Trace (ON)")
            self.lbl_live_status.setText("⏳ Live Trace ON — fetching live /trades...")
            self._live_trace_timer.start()
            self._on_live_trace_tick()
        else:
            self._live_trace_timer.stop()
            self.btn_live_trace.setText("🔴 Live Trace (OFF)")

    def _on_live_trace_tick(self) -> None:
        if self._live_trace_busy:
            return
        self._live_trace_busy = True
        cat = self._get_catalog()

        def _bg() -> None:
            try:
                listings, status = self.trade_hunter.fetch_live_trade_listings(
                    cat, cooldown_sec=18.0, timeout_sec=15.0, force=True
                )
            except Exception as exc:
                listings, status = [], f"Live trace error: {type(exc).__name__}"
            self._live_trace_busy = False
            self._hunter_live_done.emit(listings, status)

        threading.Thread(target=_bg, daemon=True).start()

    def _on_icon_cached(self, slug: str) -> None:
        clean = str(slug or "").strip().lower()
        if clean:
            for k in [k for k in self._icon_pixmap_cache if k.startswith(f"{clean}:")]:
                self._icon_pixmap_cache.pop(k, None)
        if hasattr(self, "_icon_refresh_timer") and not self._icon_refresh_timer.isActive():
            self._icon_refresh_timer.start()

    def _fetch_and_cache_icon_bg(self, slug: str, icon_url: str, item: object | None = None) -> None:
        """One-time background backfill for missing/banner-corrupted local icons."""
        clean_slug = re.sub(r"[^a-z0-9-]+", "-", str(slug or "").strip().lower()).strip("-")
        if not clean_slug or not icon_url or _KNOWN_SITE_BANNER_IMAGE in icon_url:
            return
        try:
            r = httpx.get(icon_url, timeout=8.0, follow_redirects=True)
            if r.status_code != 200 or len(r.content) <= 100:
                return
            img = Image.open(BytesIO(r.content)).convert("RGBA")
            if _is_banner_dimensions(img.width, img.height):
                return
            icons_dir = self.base_dir / "cache" / "icons"
            icons_dir.mkdir(parents=True, exist_ok=True)
            dest = icons_dir / f"{clean_slug}.png"
            tmp = icons_dir / f"{clean_slug}.{os.getpid()}.{threading.get_ident()}.tmp.png"
            img.save(tmp, format="PNG")
            tmp.replace(dest)
            if item is not None and hasattr(item, "local_icon"):
                try:
                    setattr(item, "local_icon", str(dest))
                except Exception:
                    pass
            self._icon_cached.emit(clean_slug)
        except Exception:
            return

    def _load_slot_pixmap(self, item: object, size: int = 24, icon_url: str = "") -> QPixmap | None:
        slug = str(getattr(item, "slug", "") or "").strip().lower()
        name_slug = re.sub(
            r"[^a-z0-9]+", "-", normalize_name(str(getattr(item, "name", "") or ""))
        ).strip("-")
        cache_slug = slug or name_slug
        cache_key = f"{cache_slug}:{size}"
        if cache_key in self._icon_pixmap_cache:
            return self._icon_pixmap_cache[cache_key]

        candidates: list[Path] = []
        loc = str(getattr(item, "local_icon", "") or "").strip()
        if loc:
            candidates.append(Path(loc))
        icons_dir = self.base_dir / "cache" / "icons"
        slug_variants = [s for s in dict.fromkeys([slug, name_slug]) if s]
        for s_var in slug_variants:
            for ext in ("webp", "png", "jpg"):
                candidates.append(icons_dir / f"{s_var}.{ext}")
                candidates.append(icons_dir / f"{s_var}_raw.{ext}")

        for cand in candidates:
            if cand.exists():
                pm = QPixmap(str(cand))
                if not pm.isNull() and not _is_banner_dimensions(pm.width(), pm.height()):
                    scaled = pm.scaled(
                        size,
                        size,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    self._icon_pixmap_cache[cache_key] = scaled
                    return scaled

        # Local-first failed or cached file was a wide banner: backfill once from URL if known.
        eff_url = str(
            icon_url
            or getattr(item, "icon_url", "")
            or getattr(item, "image_url", "")
            or ""
        ).strip()
        if (
            cache_slug
            and eff_url
            and _KNOWN_SITE_BANNER_IMAGE not in eff_url
            and cache_slug not in self._icon_fetch_attempted
        ):
            self._icon_fetch_attempted.add(cache_slug)
            threading.Thread(
                target=self._fetch_and_cache_icon_bg,
                args=(cache_slug, eff_url, item),
                daemon=True,
            ).start()
        return None

    def _build_trade_side_widget(
        self,
        slots: list,
        wildcards: list[str],
        total_bfv: int,
        side_text: str,
    ) -> QWidget:
        w = QWidget()
        outer = QVBoxLayout(w)
        outer.setContentsMargins(4, 2, 4, 2)
        outer.setSpacing(1)

        icons_row = QHBoxLayout()
        icons_row.setContentsMargins(0, 0, 0, 0)
        icons_row.setSpacing(5)

        tip_lines: list[str] = []
        for s in slots[:4]:
            slot_url = str(
                getattr(s, "icon_url", "") or getattr(s.item, "image_url", "") or ""
            ).strip()
            pm = self._load_slot_pixmap(s.item, size=22, icon_url=slot_url)

            chip = QWidget()
            chip_lay = QHBoxLayout(chip)
            chip_lay.setContentsMargins(0, 0, 0, 0)
            chip_lay.setSpacing(2)

            if pm is not None:
                ico = QLabel()
                ico.setPixmap(pm)
                ico.setFixedSize(22, 22)
                chip_lay.addWidget(ico)
            else:
                abbr = "".join(part[0].upper() for part in str(s.item.name).split()[:2]) or "?"
                fb = QLabel(abbr[:2])
                fb.setFixedSize(22, 22)
                fb.setAlignment(Qt.AlignmentFlag.AlignCenter)
                fb.setStyleSheet(
                    "background-color: #202c44; color: #cbd5e1; border: 1px solid #3c4f73; "
                    "border-radius: 4px; font-weight: bold; font-size: 9px;"
                )
                chip_lay.addWidget(fb)

            if s.is_perm:
                p_lbl = QLabel("P")
                p_lbl.setStyleSheet(
                    "background-color: #61430c; color: #ffd15c; border: 1px solid #ffd15c; "
                    "border-radius: 3px; padding: 0px 2px; font-weight: bold; font-size: 9px;"
                )
                chip_lay.addWidget(p_lbl)
            if s.qty > 1:
                qty_badge = QLabel(f"×{s.qty}")
                qty_badge.setStyleSheet("color: #ffd15c; font-weight: bold; font-size: 10px;")
                chip_lay.addWidget(qty_badge)
            icons_row.addWidget(chip)

            uv = s.unit_value()
            mode_tag = "PERM" if s.is_perm else "NORM"
            tip_lines.append(
                f"• [{mode_tag}] {s.qty}x {s.item.name}" + (f" ({format_value(uv)})" if uv > 0 else "")
            )
        icons_row.addStretch(1)
        outer.addLayout(icons_row)

        for s in slots[4:]:
            uv = s.unit_value()
            mode_tag = "PERM" if s.is_perm else "NORM"
            tip_lines.append(
                f"• [{mode_tag}] {s.qty}x {s.item.name}" + (f" ({format_value(uv)})" if uv > 0 else "")
            )
        if wildcards:
            tip_lines.append(f"• Wildcards: {', '.join(wildcards)}")

        val_s = format_value(total_bfv) if total_bfv > 0 else "Offers"
        summary = f"{side_text} ({val_s})"
        txt_lbl = QLabel(summary)
        txt_lbl.setStyleSheet("color: #dbe6f5; font-size: 10px;")
        outer.addWidget(txt_lbl)
        w.setToolTip("\n".join(tip_lines) if tip_lines else summary)
        return w

    def _get_quick_offer_clipboard_hint(self) -> str:
        if self._hunter_opps_cache:
            return str(getattr(self._hunter_opps_cache[0], "ad_text", "") or "").strip()
        if hasattr(self, "txt_paste_ads"):
            return self.txt_paste_ads.toPlainText().strip()
        return ""

    def _open_in_app_trades_browser(self, url: str = "", quick_offer_text: str = "") -> None:
        from .trades_browser import DEFAULT_EXTERNAL_TRADES_URL

        clean = str(url or "").strip() or DEFAULT_EXTERNAL_TRADES_URL
        try:
            from .trades_browser import TradesBrowserWindow

            if self._trades_browser is None:
                self._trades_browser = TradesBrowserWindow(
                    profile_dir=self.base_dir / "cache" / "web_profiles" / "trades_browser",
                    start_url=clean,
                    offer_text_getter=self._get_quick_offer_clipboard_hint,
                )
            else:
                self._trades_browser.open_url(clean)  # type: ignore[union-attr]
            if quick_offer_text:
                self._trades_browser.set_quick_offer_text(quick_offer_text)  # type: ignore[union-attr]
            self._trades_browser.show()  # type: ignore[union-attr]
            self._trades_browser.raise_()  # type: ignore[union-attr]
            self._trades_browser.activateWindow()  # type: ignore[union-attr]
            self.status_lbl.setText(f"💬 Opened in-app Trade Browser: {clean}")
        except Exception:
            QDesktopServices.openUrl(QUrl(clean))
            self.status_lbl.setText(f"🌐 Opened trade deal in external browser: {clean}")

    def _open_trade_listing_url(self, url: str, ad_text: str = "") -> None:
        clean = str(url or "").strip()
        if not clean:
            return
        self._open_in_app_trades_browser(clean, quick_offer_text=ad_text)

    def _on_scan_hub_listings(self) -> None:
        self.btn_scan_hub.setEnabled(False)
        self.lbl_live_status.setText("⏳ Loading active listings from BFV Hub...")

        def _bg() -> None:
            ok, rows, msg = self.web_sync.fetch_hub_listings(limit=30)
            self._hub_trades_done.emit(rows if ok else [], msg)

        threading.Thread(target=_bg, daemon=True).start()

    def _hub_row_to_listing(self, row: dict, cat: PriceCatalog) -> ParsedTradeListing | None:
        lid = int(row.get("id") or 0)
        if lid <= 0:
            return None

        def _to_slots(raw_list: object, default_mode: str) -> list[TradeSlotItem]:
            out: list[TradeSlotItem] = []
            if not isinstance(raw_list, list):
                return out
            for ent in raw_list[:4]:
                if not isinstance(ent, dict):
                    continue
                slug = str(ent.get("slug") or "").strip().lower()
                if not slug:
                    continue
                qty = max(1, min(10, int(ent.get("qty") or 1)))
                is_perm = str(ent.get("mode") or default_mode).lower() == "perm"
                it = cat.get_by_slug(slug)
                unit_bfv = int(ent.get("unit_bfv") or 0)
                if it is None:
                    it = FruitItem(
                        slug=slug,
                        name=str(ent.get("name") or slug.replace("-", " ").title()),
                        category=str(ent.get("category") or "Fruits"),
                        physical_value=0 if is_perm else unit_bfv,
                        perm_value=unit_bfv if is_perm else 0,
                        demand=int(ent.get("demand") or 5),
                        trend=str(ent.get("trend") or "Stable"),
                    )
                out.append(TradeSlotItem(item=it, qty=qty, is_perm=is_perm, value_hint=unit_bfv))
            return out

        mode_s = str(row.get("mode") or "physical").lower()
        off_slots = _to_slots(row.get("offering_json"), "perm" if mode_s == "perm" else "physical")
        want_slots = _to_slots(row.get("wanting_json"), "perm" if mode_s == "perm" else "physical")
        wildcards = ["Offers"] if row.get("open_to_offers") and not want_slots else []
        if not off_slots or (not want_slots and not wildcards):
            return None
        seller = row.get("seller") if isinstance(row.get("seller"), dict) else {}
        seller_name = str(seller.get("roblox_username") or seller.get("display_name") or "BFV Hub").strip()
        return ParsedTradeListing(
            they_offer=[(s.item, s.qty) for s in off_slots],
            they_want=[(s.item, s.qty) for s in want_slots],
            mode=mode_s if mode_s in {"physical", "perm", "mixed"} else "physical",
            posted_at=f"BFV Hub ({seller_name})",
            url=f"{DEFAULT_WEB_PAGE_URL.rstrip('/')}/#/trades",
            raw_text=str(row.get("notes") or ""),
            offer_slots=off_slots,
            want_slots=want_slots,
            wildcards=wildcards,
            listing_id=f"hub-{lid}",
        )

    def _on_hub_trades_finished(self, rows: object, status: str) -> None:
        self.btn_scan_hub.setEnabled(True)
        self.lbl_live_status.setText(status)
        if isinstance(rows, list) and rows:
            cat = self._get_catalog()
            converted: list[ParsedTradeListing] = []
            for row in rows:
                if isinstance(row, dict):
                    lst = self._hub_row_to_listing(row, cat)
                    if lst is not None:
                        converted.append(lst)
            if converted:
                for lst in converted:
                    k = lst.listing_id
                    if k in self._traced_listings_map:
                        del self._traced_listings_map[k]
                    self._traced_listings_map[k] = lst
                self._hunter_listings_cache = list(reversed(list(self._traced_listings_map.values())))
                self._render_hunter_listings_table()

    def _on_hub_action_finished(self, ok: bool, msg: str) -> None:
        self.status_lbl.setText(msg)
        self.lbl_live_status.setText(msg)
        if ok:
            self._on_scan_hub_listings()

    def _on_submit_hub_offer(self, m) -> None:
        lid_raw = str(getattr(m.listing, "listing_id", "") or "")
        if not lid_raw.startswith("hub-"):
            return
        try:
            hub_id = int(lid_raw[4:])
        except ValueError:
            return
        slots_src = (
            getattr(m, "suggested_offer_slots", None)
            or m.listing.resolved_want_slots()
        )
        offered_payload = [
            {
                "slug": s.item.slug,
                "qty": max(1, int(s.qty or 1)),
                "mode": "perm" if getattr(s, "is_perm", False) else "physical",
            }
            for s in (slots_src or [])[:4]
        ]
        if not offered_payload:
            self.status_lbl.setText("⚠ No offer items resolved for this BFV Hub deal.")
            return
        self.status_lbl.setText(f"⏳ Sending verified offer to BFV Hub deal #{hub_id}...")
        note = f"Sent from BFV Desktop ({m.ad_text[:120]})"

        def _bg() -> None:
            ok, _data, msg = self.web_sync.submit_offer(hub_id, offered_payload, note=note)
            self._hub_offer_done.emit(ok, msg)

        threading.Thread(target=_bg, daemon=True).start()

    def _open_post_hub_dialog(self, opp=None) -> None:
        if not self.web_sync.load_token():
            self.status_lbl.setText("⚠ Connect Gmail in Home → BFV Hub first to post deals.")
            QMessageBox.information(
                self,
                "Connect BFV Hub",
                "Sign in with Gmail first (Accounts & Controls → BFV Hub) so posts verify your bag automatically.",
            )
            return

        cat = self._get_catalog()
        _, _, stock = self._get_hunter_selected_stock()
        all_items = sorted(cat.all_items(), key=lambda x: (-x.physical_value, x.name))
        if not all_items:
            self.status_lbl.setText("⚠ Catalog not loaded yet.")
            return

        dlg = QDialog(self)
        dlg.setWindowTitle("📤 Post Trade Deal to BFV Hub")
        dlg.setMinimumWidth(460)
        dl = QVBoxLayout(dlg)
        dl.setSpacing(8)

        dl.addWidget(QLabel("Pick up to 2 items to OFFER from your bag (or catalog):"))
        bag_items = [cat.get_by_slug(s) for s, q in sorted(stock.items()) if int(q or 0) > 0]
        bag_items = [it for it in bag_items if it is not None]
        bag_items.sort(key=lambda x: (-x.physical_value, x.name))
        offer_pool = bag_items if bag_items else all_items

        c_off1 = QComboBox()
        for it in offer_pool:
            qty_have = int(stock.get(it.slug, 0) or 0)
            tag = f" [in bag ×{qty_have}]" if qty_have > 0 else ""
            c_off1.addItem(f"{it.name} ({format_value(it.physical_value)}){tag}", it.slug)
        c_off2 = QComboBox()
        c_off2.addItem("— None (only 1 item) —", "")
        for it in offer_pool:
            qty_have = int(stock.get(it.slug, 0) or 0)
            tag = f" [×{qty_have}]" if qty_have > 0 else ""
            c_off2.addItem(f"{it.name} ({format_value(it.physical_value)}){tag}", it.slug)

        if opp is not None and getattr(opp, "offer_items", None):
            idx0 = c_off1.findData(opp.offer_items[0][0].slug)
            if idx0 >= 0:
                c_off1.setCurrentIndex(idx0)
            if len(opp.offer_items) > 1:
                idx1 = c_off2.findData(opp.offer_items[1][0].slug)
                if idx1 >= 0:
                    c_off2.setCurrentIndex(idx1)

        dl.addWidget(c_off1)
        dl.addWidget(c_off2)

        dl.addWidget(QLabel("Target item you WANT (or leave as Open to Offers):"))
        c_want = QComboBox()
        c_want.addItem("— Open to Offers —", "")
        for it in all_items:
            c_want.addItem(f"{it.name} ({format_value(it.physical_value)})", it.slug)
        if opp is not None and getattr(opp, "target_item", None):
            widx = c_want.findData(opp.target_item.slug)
            if widx >= 0:
                c_want.setCurrentIndex(widx)
        dl.addWidget(c_want)

        chk_open = QCheckBox("Accept open offers too (Open to Offers)")
        chk_open.setChecked(True)
        dl.addWidget(chk_open)

        note_edit = QLineEdit()
        note_edit.setMaxLength(200)
        note_edit.setPlaceholderText("Optional short note (no external links)...")
        if opp is not None:
            note_edit.setText(f"Trading for {opp.target_item.name}"[:200])
        dl.addWidget(note_edit)

        b_row = QHBoxLayout()
        b_cancel = QPushButton("Cancel")
        b_cancel.clicked.connect(dlg.reject)
        b_post = QPushButton("📤 Publish Now on BFV Hub")
        b_post.setObjectName("PlayBtn")
        b_post.clicked.connect(dlg.accept)
        b_row.addStretch(1)
        b_row.addWidget(b_cancel)
        b_row.addWidget(b_post)
        dl.addLayout(b_row)

        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        off_counts: dict[str, int] = {}
        for slug in (str(c_off1.currentData() or ""), str(c_off2.currentData() or "")):
            if slug:
                off_counts[slug] = off_counts.get(slug, 0) + 1
        offering = [{"slug": s, "qty": q, "mode": "physical"} for s, q in off_counts.items()]
        w_slug = str(c_want.currentData() or "")
        wanting = [{"slug": w_slug, "qty": 1, "mode": "physical"}] if w_slug else []
        open_offers = chk_open.isChecked() or not wanting
        notes = note_edit.text().strip()

        self.status_lbl.setText("⏳ Publishing verified deal to BFV Hub...")

        def _bg() -> None:
            ok, _data, msg = self.web_sync.publish_listing(
                offering=offering,
                wanting=wanting,
                notes=notes,
                open_to_offers=open_offers,
            )
            self._hub_publish_done.emit(ok, msg)

        threading.Thread(target=_bg, daemon=True).start()

    def _copy_trade_link_and_ad(self, m) -> None:
        url = str(getattr(m.listing, "url", "") or "").strip()
        txt = f"{m.ad_text}\n{url}" if url else m.ad_text
        QApplication.clipboard().setText(txt)
        self.status_lbl.setText(f"🔗 Copied trade link & offer: {url or m.ad_text}")

    def _on_hunter_live_finished(self, listings: object, status: str) -> None:
        self.btn_scan_live.setEnabled(True)
        self.lbl_live_status.setText(status)
        if isinstance(listings, list) and listings:
            cat = self._get_catalog()
            self.behavior_ai.train_from_live_market(listings, cat)
            for lst in listings:
                lid = str(getattr(lst, "listing_id", "") or "").strip()
                k = lid or f"{lst.offer_text()}->{lst.want_text()}"
                if k in self._traced_listings_map:
                    del self._traced_listings_map[k]
                self._traced_listings_map[k] = lst
            if len(self._traced_listings_map) > 150:
                excess = len(self._traced_listings_map) - 150
                for old_k in list(self._traced_listings_map.keys())[:excess]:
                    del self._traced_listings_map[old_k]
            self._hunter_listings_cache = list(reversed(list(self._traced_listings_map.values())))
            self._render_hunter_listings_table()
            if hasattr(self, "lbl_learning_report"):
                rep = self.trade_hunter.build_self_learning_report(self.behavior_ai, cat)
                self.lbl_learning_report.setText(
                    f"• Best WIN% Bucket: {rep.best_win_bucket}\n"
                    f"• Fastest Closing Fruits: {', '.join(rep.fastest_closing_fruits) or 'Need more trades'}\n"
                    f"• Most Saturated (No Space): {', '.join(rep.most_saturated_fruits) or 'None recorded'}\n"
                    f"• Price-Aware Targets (Lowball Rejected): {', '.join(rep.strict_value_targets) or 'None yet'}\n"
                    f"• Quick Chair Bounces / Repeat Skips: {rep.seat_bounces} / {rep.repeat_skips}\n"
                    f"• Opponent Archetypes Seen: {rep.archetype_summary or 'Collecting live trades'}\n"
                    f"• Logic AI Model: {rep.logic_model_summary or 'Game-Theory Priors'}\n"
                    f"• Live Market Brain (/trades): {rep.live_market_summary or 'Click Live Trace to collect'}\n"
                    f"• Post-Trade Market Validation: {rep.market_validation_summary}\n"
                    f"• Learned Samples: {rep.learned_samples}"
                )
        self._refresh_hunter_bag_combo()

    def _on_match_pasted_ads(self) -> None:
        raw_txt = self.txt_paste_ads.toPlainText().strip()
        if not raw_txt:
            if self._hunter_listings_cache:
                self._render_hunter_listings_table()
                return
            self.lbl_live_status.setText(
                "⚠ Paste ads above OR click Scan Live /trades / Live Trace first."
            )
            return
        cat = self._get_catalog()
        parsed = self.trade_hunter.parse_pasted_trade_ads(raw_txt, cat)
        if parsed:
            self._hunter_listings_cache = parsed
            self.lbl_live_status.setText(
                f"✓ Parsed {len(parsed)} pasted listing(s) and matched against your active bag."
            )
            self._render_hunter_listings_table()
            self._refresh_hunter_bag_combo()
            return

        # Fallback: parse messy Arabic / Franco-Arabic / slang trade ads via local Ollama in background
        self.lbl_live_status.setText(
            "🤖 Parsing Arabic / Franco / unstructured ad via local Ollama..."
        )
        threading.Thread(
            target=lambda: self._hunter_paste_done.emit(
                *parse_pasted_trade_ads_with_ollama(raw_txt, cat)
            ),
            daemon=True,
        ).start()

    def _on_hunter_paste_finished(self, parsed: object, src_tag: str) -> None:
        if isinstance(parsed, list) and parsed:
            self._hunter_listings_cache = parsed
            self.lbl_live_status.setText(
                f"🤖 Ollama parsed {len(parsed)} ad(s) ({src_tag}) and matched against your bag!"
            )
        else:
            self.lbl_live_status.setText(
                "⚠ Could not parse any fruit listings — try format: 'Trading Dough for T-Rex + Portal'."
            )
        self._render_hunter_listings_table()
        self._refresh_hunter_bag_combo()

    def _render_hunter_listings_table(self) -> None:
        if not hasattr(self, "tbl_listings"):
            return
        cat = self._get_catalog()
        cfg = load_config(self.cfg_path)
        kit = cat.get_by_slug("kitsune")
        bench = CashBenchmark(
            kitsune_bfv=kit.physical_value if kit else 0,
            anchor_price_egp=float(cfg.anchor_price_egp),
            usdt_to_egp=float(cfg.usdt_to_egp),
        )
        active_stock, bag_label = self._get_hunter_selected_stock()
        n_bag_types = sum(1 for v in active_stock.values() if int(v or 0) > 0)
        n_bag_units = sum(max(0, int(v or 0)) for v in active_stock.values())
        allow_fair = bool(hasattr(self, "btn_mode_fair") and self.btn_mode_fair.isChecked())
        if hasattr(self, "btn_mode_all") and self.btn_mode_all.isChecked():
            only_can_do = False
            win_only = False
        elif hasattr(self, "btn_mode_win") and (self.btn_mode_win.isChecked() or allow_fair):
            only_can_do = True
            win_only = True
        else:
            only_can_do = self.chk_lst_can_do.isChecked()
            win_only = self.chk_lst_win.isChecked()
        matches = self.trade_hunter.match_listings_to_bag(
            self._hunter_listings_cache,
            stock=active_stock,
            bench=bench,
            behavior_ai=self.behavior_ai,
            win_only=win_only,
            allow_fair=allow_fair,
            can_do_only=only_can_do,
            beli_ok_only=self.chk_lst_beli.isChecked(),
            catalog=cat,
        )
        if hasattr(self, "lbl_crowd_behavior"):
            mkt_rep = self.market_learner.summary_report(cat)
            beh = str(mkt_rep.get("behavior_summary") or "").strip()
            if beh:
                self.lbl_crowd_behavior.setText(f"🧠 {beh}")

        total_cached = len(self._hunter_listings_cache)
        if total_cached > 0:
            hidden_cnt = max(0, total_cached - len(matches))
            mode_desc = "WIN / Fair" if allow_fair else ("WIN only" if win_only else "All")
            if n_bag_units <= 0 and only_can_do:
                self.lbl_live_status.setText(
                    f"Traced {total_cached} live trade(s) • ⚠ {bag_label} has 0 fruits! "
                    "Scan Treasure (F5) or pick another Bag above."
                )
            elif not matches:
                self.lbl_live_status.setText(
                    f"Bag verified ({bag_label}: {n_bag_types} types / {n_bag_units} fruits) • "
                    f"Traced {total_cached} trade(s) — 0 matching ({mode_desc}) deals yet. Try 'WIN or Fair' or switch Bag."
                )
            else:
                self.lbl_live_status.setText(
                    f"Bag verified ({bag_label}: {n_bag_types} types / {n_bag_units} fruits) • "
                    f"Showing {len(matches)} ({mode_desc}) deal(s) of {total_cached} traced ({hidden_cnt} filtered out)."
                )

        self.tbl_listings.setRowCount(len(matches))
        for r, m in enumerate(matches):
            self.tbl_listings.setRowHeight(r, 48)
            mode_s = str(getattr(m.listing, "mode", "physical") or "physical").lower()
            m_tag = "[PERM]" if mode_s == "perm" else ("[MIXED]" if mode_s == "mixed" else "[NORM]")
            st_tip = ""
            if m.status == "AUTO_OFFER":
                st_txt = f"{m_tag} AUTO BAG ✓" if m.profit_bfv > 0 else f"{m_tag} AUTO BAG FAIR"
            elif m.status == "CAN_DO_NOW":
                st_txt = f"{m_tag} CAN_DO_NOW" if m.profit_bfv > 0 else f"{m_tag} FAIR ✓"
            elif m.status == "FAIR":
                st_txt = f"{m_tag} FAIR ✓"
            elif m.status == "NEAR_MATCH" and m.missing_items:
                miss_it, miss_q = m.missing_items[0]
                st_txt = f"{m_tag} NEAR (-{miss_q}x {miss_it.name})"
            elif m.status == "MISSING_ITEMS":
                if m.missing_items:
                    miss_prev = ", ".join(f"{mq}x {mi.name}" for mi, mq in m.missing_items[:2])
                    if len(m.missing_items) > 2:
                        miss_prev += f" +{len(m.missing_items) - 2}"
                    st_txt = f"{m_tag} Need {miss_prev}"
                    all_miss = ", ".join(f"{mq}x {mi.name}" for mi, mq in m.missing_items)
                    st_tip = f"Missing from selected bag: {all_miss}\nSwitch mode to WIN Only to hide deals you cannot complete."
                else:
                    st_txt = f"{m_tag} Not in bag"
            else:
                st_txt = f"{m_tag} {m.status}"

            cash_s = f" / {m.fair_egp:+.1f} EGP" if m.fair_egp is not None else ""
            if m.they_want_bfv <= 0:
                prof_txt = "Open / Offers"
            else:
                psign = "+" if m.profit_bfv >= 0 else "-"
                pval_s = format_value(abs(m.profit_bfv)) if m.profit_bfv != 0 else "0"
                prof_txt = f"{psign}{pval_s} ({m.profit_pct:+.0f}%{cash_s})"

            trend_short = m.trend_risk
            if len(trend_short) > 20:
                trend_short = trend_short[:18] + "…"
            beli_item = QTableWidgetItem(f"{'✓' if m.beli_ok else '✗'} {m.beli_diff_pct:.0f}% • {trend_short}")
            beli_item.setToolTip(f"Beli diff: {m.beli_diff_pct:.1f}% (limit {m.beli_limit_pct:.0f}%)\n{m.trend_risk}")

            st_item = QTableWidgetItem(st_txt)
            if st_tip:
                st_item.setToolTip(st_tip)
            self.tbl_listings.setItem(r, 0, st_item)
            off_w = self._build_trade_side_widget(
                m.listing.resolved_offer_slots(), [], m.they_offer_bfv, m.listing.offer_text()
            )
            sug_slots = getattr(m, "suggested_offer_slots", None) or []
            if m.status == "AUTO_OFFER" and sug_slots:
                sug_names = " + ".join(
                    (f"{s.qty}x {s.item.name}" if s.qty > 1 else s.item.name) for s in sug_slots
                )
                want_w = self._build_trade_side_widget(
                    sug_slots, [], m.they_want_bfv, sug_names
                )
            else:
                want_w = self._build_trade_side_widget(
                    m.listing.resolved_want_slots(), m.listing.wildcards, m.they_want_bfv, m.listing.want_text()
                )
            self.tbl_listings.setCellWidget(r, 1, off_w)
            self.tbl_listings.setCellWidget(r, 2, want_w)
            self.tbl_listings.setItem(r, 3, QTableWidgetItem(prof_txt))
            self.tbl_listings.setItem(r, 4, beli_item)

            act_w = QWidget()
            act_lay = QHBoxLayout(act_w)
            act_lay.setContentsMargins(2, 2, 2, 2)
            act_lay.setSpacing(4)
            deal_url = str(getattr(m.listing, "url", "") or "").strip()
            has_specific_url = bool(deal_url and "/trades/" in deal_url)
            b_open = QPushButton("🌐 Open")
            b_open.setEnabled(bool(deal_url))
            b_open.setToolTip(deal_url if has_specific_url else "Open /trades page in browser")
            b_open.clicked.connect(
                lambda _=False, u=deal_url, ad=m.ad_text: self._open_trade_listing_url(u, ad)
            )
            b_link = QPushButton("🔗")
            b_link.setToolTip(f"Copy trade link & offer\n{deal_url}" if deal_url else "Copy offer text")
            b_link.clicked.connect(lambda _=False, match=m: self._copy_trade_link_and_ad(match))
            act_lay.addWidget(b_open)
            act_lay.addWidget(b_link)
            lid_s = str(getattr(m.listing, "listing_id", "") or "")
            if lid_s.startswith("hub-") and m.status in {"CAN_DO_NOW", "AUTO_OFFER", "FAIR"}:
                b_hub_offer = QPushButton("⚡")
                b_hub_offer.setToolTip("Send verified offer straight to this BFV Hub listing")
                b_hub_offer.clicked.connect(lambda _=False, match=m: self._on_submit_hub_offer(match))
                act_lay.addWidget(b_hub_offer)
            self.tbl_listings.setCellWidget(r, 5, act_w)

    def _on_re_evaluate_market(self) -> None:
        cat = self._get_catalog()
        active_uid = str(self.state_getter().get("active_uid") or "").strip() if self.state_getter else ""
        tr_p = (
            self.base_dir / "cache" / "accounts" / f"trades_{active_uid}.jsonl"
            if active_uid
            else self.base_dir / "cache" / "trade_history.jsonl"
        )
        records = []
        if tr_p.exists():
            for line in tr_p.read_text(encoding="utf-8", errors="ignore").splitlines():
                try:
                    if line.strip():
                        records.append(json.loads(line))
                except Exception:
                    pass
        snaps = load_price_snapshots(self.base_dir / "cache")
        note = self.trade_hunter.weights.evaluate_post_trade_outcomes(records, snaps, cat)
        self._refresh_ai_hunter_tab()
        self.status_lbl.setText(f"📈 {note}")

    def _on_reset_hunter_weights(self) -> None:
        self.trade_hunter.weights.reset_weights()
        self._refresh_ai_hunter_tab()
        self.status_lbl.setText("🧹 AI Hunter adaptive weights reset to 1.0 (trade log & bag untouched).")

    def _on_ask_local_coach(self) -> None:
        self.btn_local_coach.setEnabled(False)
        cat = self._get_catalog()
        cfg = load_config(self.cfg_path)
        rep = self.trade_hunter.build_self_learning_report(self.behavior_ai, cat)
        opps = list(self._hunter_opps_cache[:5])
        strat = str(self.combo_strategy.currentData() or cfg.trade_strategy)
        instant_plan = generate_built_in_coach_plan(opps, rep, strategy=strat)
        self.txt_coach_reply.setPlainText(
            f"{instant_plan}\n\n⏳ Checking optional local Ollama (127.0.0.1:11434)..."
        )
        threading.Thread(
            target=lambda: self._hunter_coach_done.emit(
                *ask_local_ai_coach_ollama(opps, rep, strategy=strat)
            ),
            daemon=True,
        ).start()

    def _on_hunter_coach_finished(self, ok: bool, reply: str) -> None:
        self.btn_local_coach.setEnabled(True)
        self.txt_coach_reply.setPlainText(reply)

    def _qt_key_to_spec(self, event) -> tuple[bool, str]:
        """Convert a Qt QKeyEvent into (accepted, canonical_hotkey_spec)."""
        key = event.key()
        if key in (
            Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt,
            Qt.Key.Key_Meta, Qt.Key.Key_AltGr, Qt.Key.Key_unknown,
        ):
            return False, ""
        if key == Qt.Key.Key_Escape:
            return True, "__CANCEL__"

        mods_qt = event.modifiers()
        mods: list[str] = []
        if mods_qt & Qt.KeyboardModifier.ControlModifier:
            mods.append("Ctrl")
        if mods_qt & Qt.KeyboardModifier.AltModifier:
            mods.append("Alt")
        if mods_qt & Qt.KeyboardModifier.ShiftModifier:
            mods.append("Shift")

        key_name = ""
        if Qt.Key.Key_F1 <= key <= Qt.Key.Key_F12:
            key_name = f"F{key - Qt.Key.Key_F1 + 1}"
        elif Qt.Key.Key_A <= key <= Qt.Key.Key_Z:
            key_name = chr(ord("A") + (key - Qt.Key.Key_A))
        elif Qt.Key.Key_0 <= key <= Qt.Key.Key_9:
            num = chr(ord("0") + (key - Qt.Key.Key_0))
            if mods_qt & Qt.KeyboardModifier.KeypadModifier:
                key_name = f"Numpad{num}"
            else:
                key_name = num
        elif key == Qt.Key.Key_Insert:
            key_name = "Insert"
        elif key == Qt.Key.Key_Home:
            key_name = "Home"
        elif key == Qt.Key.Key_End:
            key_name = "End"
        elif key == Qt.Key.Key_PageUp:
            key_name = "PgUp"
        elif key == Qt.Key.Key_PageDown:
            key_name = "PgDn"
        if not key_name:
            return True, ""
        return True, format_hotkey_spec(mods, key_name)

    def _on_capture_hotkey(self, action: str) -> None:
        if "pause_hotkeys" in self.actions:
            self.actions["pause_hotkeys"]()
        try:
            dlg = QDialog(self)
            dlg.setWindowTitle(f"Press New Hotkey — {action}")
            dlg.setFixedSize(360, 120)
            vl = QVBoxLayout(dlg)
            lbl = QLabel("Press desired key combo now...\n(Press Esc to cancel)")
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            vl.addWidget(lbl)
            captured = {"spec": ""}

            def _on_key(ev):
                done, spec = self._qt_key_to_spec(ev)
                if not done:
                    return
                if spec == "__CANCEL__":
                    dlg.reject()
                    return
                if not spec:
                    lbl.setText("Unsupported key! Try A-Z, 0-9, F1-F12, Numpad0-9, Home/End/PgUp/PgDn.")
                    return
                ok, _, _, _, err = parse_hotkey_spec(spec)
                if not ok:
                    lbl.setText(f"Rejected: {err}\nTry another combo or Esc.")
                    return
                captured["spec"] = spec
                dlg.accept()

            dlg.keyPressEvent = _on_key  # type: ignore[method-assign]
            if dlg.exec() == QDialog.DialogCode.Accepted and captured["spec"]:
                self._hk_draft[action] = captured["spec"]
                self._refresh_hotkeys_table_state()
        finally:
            if "resume_hotkeys" in self.actions:
                self.actions["resume_hotkeys"]()

    def _on_disable_hotkey(self, action: str) -> None:
        self._hk_draft[action] = ""
        self._refresh_hotkeys_table_state()

    def _on_reset_hotkeys_defaults(self) -> None:
        self._hk_draft = dict(DEFAULT_HOTKEYS)
        self._refresh_hotkeys_table_state()

    def _refresh_hotkeys_table_state(self) -> None:
        ok, norm, dups, errs = validate_hotkeys_map(self._hk_draft)
        self._hk_draft = norm
        dup_actions = {a for pair in dups for a in pair}
        for row, (action, _, _) in enumerate(HOTKEY_ACTIONS):
            val = self._hk_draft.get(action, "")
            cell = self.hotkey_table.item(row, 2)
            if cell is not None:
                cell.setText(val or "OFF")
                if action in dup_actions:
                    cell.setForeground(QColor("#ff6b6b"))
                    cell.setBackground(QColor("#4a1c24"))
                else:
                    cell.setForeground(QColor("#65f2a8") if val else QColor("#9bb0cc"))
                    cell.setBackground(QColor("#0d121c"))
        self.btn_hk_save.setEnabled(ok)
        if not ok:
            self.lbl_hk_status.setText("⚠ Conflict/Error: " + " | ".join(errs[:2]))
            self.lbl_hk_status.setStyleSheet("color: #ff8a8a; font-weight: 600;")
        else:
            self.lbl_hk_status.setText("✓ No conflicts — click 'Save & Apply' to activate live.")
            self.lbl_hk_status.setStyleSheet("color: #9bb0cc;")

    def _on_save_hotkeys(self) -> None:
        ok, norm, _, errs = validate_hotkeys_map(self._hk_draft)
        if not ok:
            QMessageBox.warning(self, "Hotkey Conflict", "\n".join(errs))
            return
        update_config_values(self.cfg_path, {"hotkeys": norm})
        if "reload_config" in self.actions:
            self.actions["reload_config"]()
        self.status_lbl.setText("✓ Saved & applied custom hotkeys live!")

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
        stock = self._get_stock_for_uid(uid)
        cat = self._get_catalog()
        cfg = load_config(self.cfg_path)
        mode = cfg.default_price_mode
        if self.state_getter is not None:
            mode = str(self.state_getter().get("price_mode") or mode)
        kit = cat.get_by_slug("kitsune")
        bench = CashBenchmark(
            kitsune_bfv=kit.physical_value if kit else 0,
            anchor_price_egp=float(cfg.anchor_price_egp),
            usdt_to_egp=float(cfg.usdt_to_egp),
        )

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


class DailyPnlChartWidget(QWidget):
    """Lightweight QPainter 7-day Realized Trade P/L bar chart (no external libs)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._series: list[dict] = []
        self.setMinimumHeight(112)
        self.setMaximumHeight(130)

    def set_series(self, series: list[dict]) -> None:
        self._series = list(series or [])
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        painter.fillRect(QRectF(0, 0, w, h), QColor(12, 16, 24))
        painter.setPen(QPen(QColor(36, 48, 68), 1))
        painter.drawRect(QRectF(0.5, 0.5, w - 1, h - 1))

        tot_trades = sum(int(d.get("trades", 0)) for d in self._series)
        tot_bfv = sum(int(d.get("bfv_profit", 0)) for d in self._series)
        tot_egp = sum(float(d.get("egp", 0.0)) for d in self._series)
        painter.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        painter.setPen(QColor(255, 214, 102))
        hdr_txt = (
            f"📊 7-Day Realized Trade P/L: {'+' if tot_bfv >= 0 else '-'}{format_value(abs(tot_bfv))} "
            f"({'+' if tot_egp >= 0 else ''}{tot_egp:.1f} EGP • {tot_trades} trade(s) — Realized Only, excl. Market MTM)"
        )
        painter.drawText(QRectF(8, 4, w - 16, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, hdr_txt)

        if not self._series or tot_trades == 0:
            painter.setFont(QFont("Segoe UI", 9))
            painter.setPen(QColor(150, 165, 188))
            painter.drawText(
                QRectF(8, 24, w - 16, h - 30),
                Qt.AlignmentFlag.AlignCenter,
                "No realized trades recorded in the last 7 days for this account.",
            )
            painter.end()
            return

        max_abs = max(max(abs(int(d.get("bfv_profit", 0))) for d in self._series), 1)
        plot_x = 12.0
        plot_w = max(40.0, w - 24.0)
        plot_top = 28.0
        plot_bot = h - 22.0
        mid_y = (plot_top + plot_bot) / 2.0
        half_h = max(10.0, (plot_bot - plot_top) / 2.0 - 4.0)

        painter.setPen(QPen(QColor(58, 72, 96), 1))
        painter.drawLine(int(plot_x), int(mid_y), int(plot_x + plot_w), int(mid_y))

        n = len(self._series)
        slot_w = plot_w / float(max(1, n))
        bar_w = min(38.0, max(12.0, slot_w * 0.52))
        for i, d in enumerate(self._series):
            val = int(d.get("bfv_profit", 0))
            cx = plot_x + (i + 0.5) * slot_w
            bx = cx - bar_w / 2.0
            bh = (abs(val) / float(max_abs)) * half_h if val != 0 else 2.0
            if val > 0:
                by = mid_y - bh
                col = QColor(72, 232, 148)
            elif val < 0:
                by = mid_y
                col = QColor(245, 98, 110)
            else:
                by = mid_y - 1.0
                col = QColor(90, 108, 136)
            painter.fillRect(QRectF(bx, by, bar_w, max(2.0, bh)), col)

            painter.setFont(QFont("Segoe UI", 7))
            painter.setPen(QColor(175, 192, 215))
            painter.drawText(
                QRectF(cx - slot_w / 2.0, plot_bot + 2, slot_w, 16),
                Qt.AlignmentFlag.AlignCenter,
                str(d.get("label", "")),
            )
        painter.end()


class AccountEconomyDialog(QDialog):
    """Isolated per-account economy dialog: view/modify targets, baseline, and 4 metrics."""

    def __init__(
        self,
        parent,
        base_dir: Path,
        entry: dict,
        catalog: PriceCatalog | None = None,
        stock_getter: Callable[[], dict[str, int]] | None = None,
        log_fn: Callable[[str], None] | None = None,
        on_applied: Callable[[], None] | None = None,
        price_mode: str = "physical",
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Per-Account Economy — @{entry.get('username', 'Unknown')}")
        self.resize(520, 430)
        self.base_dir = Path(base_dir)
        self.entry = entry
        self.catalog = catalog or PriceCatalog(self.base_dir / "cache")
        if not self.catalog.all_items():
            self.catalog.load_cache()
        self.stock_getter = stock_getter
        self.log_fn = log_fn
        self.on_applied = on_applied
        self.price_mode = "perm" if price_mode == "perm" else "physical"
        uid = str(entry.get("user_id") or entry.get("key") or "default")
        self.uid = uid
        self.economy = EconomyProfileStore(self.base_dir / "cache" / "accounts", uid)

        layout = QVBoxLayout(self)

        # Targets group
        g_targets = QGroupBox("Buy / Sell Targets (soft preferences)")
        tg = QVBoxLayout(g_targets)
        self.buy_edit = QLineEdit("; ".join(self.economy.data.get("targets", {}).get("buy_targets", [])))
        self.sell_edit = QLineEdit("; ".join(self.economy.data.get("targets", {}).get("sell_targets", [])))
        self.goal_edit = QLineEdit(self.economy.data.get("targets", {}).get("upgrade_goal_slug", ""))
        tg.addWidget(QLabel("Buy targets (semicolon-separated):"))
        tg.addWidget(self.buy_edit)
        tg.addWidget(QLabel("Sell targets (semicolon-separated):"))
        tg.addWidget(self.sell_edit)
        tg.addWidget(QLabel("Upgrade goal slug:"))
        tg.addWidget(self.goal_edit)
        layout.addWidget(g_targets)

        # Baseline group
        g_baseline = QGroupBox("Cost Basis (Baseline)")
        bg = QVBoxLayout(g_baseline)
        baseline = self.economy.data.get("baseline")
        if isinstance(baseline, dict) and baseline.get("items"):
            items_txt = "; ".join(f"{k}:{v['qty']}" for k, v in list(baseline["items"].items())[:8])
        else:
            items_txt = "(not captured yet — click 'Capture Baseline' after full Treasure sweep)"
        self.baseline_txt = QLabel(items_txt)
        bg.addWidget(QLabel("Baseline status:"))
        bg.addWidget(self.baseline_txt)
        btn_capture = QPushButton("Capture Baseline (Full Treasure Sweep)")
        btn_capture.clicked.connect(self._capture_baseline)
        bg.addWidget(btn_capture)
        layout.addWidget(g_baseline)

        # Metrics summary
        g_metrics = QGroupBox("Accounting Metrics (4 views)")
        mg = QVBoxLayout(g_metrics)
        self.metrics_txt = QLabel("— Loading metrics —")
        mg.addWidget(self.metrics_txt)
        self.pnl_chart = DailyPnlChartWidget()
        mg.addWidget(self.pnl_chart)
        layout.addWidget(g_metrics)

        # Buttons
        btns = QHBoxLayout()
        btn_apply = QPushButton("Apply Targets")
        btn_apply.clicked.connect(self._apply_targets)
        btn_save = QPushButton("Save Profile")
        btn_save.clicked.connect(self._save_profile)
        btn_close = QPushButton("Close")
        btn_close.clicked.connect(self.close)
        btns.addWidget(btn_apply)
        btns.addWidget(btn_save)
        btns.addWidget(btn_close)
        layout.addLayout(btns)

        self._update_metrics()

    def _resolve_stock(self) -> dict[str, int]:
        if self.stock_getter is not None:
            return dict(self.stock_getter() or {})
        u = str(self.entry.get("user_id") or "").strip()
        if u:
            inv_p = self.base_dir / "cache" / "accounts" / f"inv_{u}.json"
            if inv_p.exists():
                return InventoryTracker(inv_p).snapshot_stock()
        default_inv = self.base_dir / "cache" / "my_inventory.json"
        return InventoryTracker(default_inv).snapshot_stock() if default_inv.exists() else {}

    def _resolve_trade_records(self) -> list[dict]:
        u = str(self.entry.get("user_id") or "").strip()
        tr_p = (
            self.base_dir / "cache" / "accounts" / f"trades_{u}.jsonl"
            if u
            else self.base_dir / "cache" / "trade_history.jsonl"
        )
        if not tr_p.exists():
            return []
        try:
            return list(TradeLedger(tr_p)._records)
        except Exception:
            return []

    def _capture_baseline(self) -> None:
        """Capture baseline from current inventory after full Treasure sweep."""
        stock = self._resolve_stock()
        basis = self.economy.capture_baseline(stock, self.catalog, self.price_mode, "estimated_first_scan")
        self.baseline_txt.setText(f"Baseline captured: {basis['total_bfv']:,} BFV ({len(basis['unpriced_types'])} unpriced types)")
        self._update_metrics()

    def _apply_targets(self) -> None:
        """Save buy/sell targets from the dialog."""
        buy = [s.strip().lower() for s in self.buy_edit.text().split(";") if s.strip()]
        sell = [s.strip().lower() for s in self.sell_edit.text().split(";") if s.strip()]
        goal = self.goal_edit.text().strip().lower() or ""
        self.economy.set_targets(buy, sell, goal)
        if self.log_fn is not None:
            self.log_fn(f"ACCOUNT_ECONOMY_TARGETS_APPLIED uid={self.uid} buy={buy} sell={sell} goal={goal}")
        if self.on_applied is not None:
            self.on_applied()
        QMessageBox.information(self, "Applied", "Targets saved to isolated profile.")

    def _save_profile(self) -> None:
        """Save the economy profile with atomic file write."""
        try:
            self.economy.save()
            if self.on_applied is not None:
                self.on_applied()
            QMessageBox.information(self, "Saved", "Profile saved atomically via temp+PID file.")
            self._update_metrics()
        except Exception as e:
            QMessageBox.warning(self, "Error", f"Failed to save profile: {e}")

    def _update_metrics(self) -> None:
        """Compute and display the 4 accounting metrics."""
        from bfv.models import CashBenchmark

        stock = self._resolve_stock()
        ledger_records = self._resolve_trade_records()
        cfg = load_config(self.base_dir / "config.json")
        kit = self.catalog.get_by_slug("kitsune")
        kit_bfv = kit.physical_value if kit else 0
        bench = CashBenchmark(
            kitsune_bfv=kit_bfv,
            anchor_price_egp=float(cfg.anchor_price_egp),
            usdt_to_egp=float(cfg.usdt_to_egp),
        )
        try:
            summary = compute_account_economy_summary(
                stock, ledger_records, self.economy.data, self.catalog, self.price_mode, bench
            )
            unpriced = summary.get("unpriced_types", [])
            unpriced_units = summary.get("unpriced_units", 0)
            current_bfv = summary.get("current_inventory_bfv", 0)
            fair_egp = summary.get("fair_egp")
            fair_usdt = summary.get("fair_usdt")
            realized = summary.get("realized_trade_pl_bfv", 0)
            unrealized = summary.get("unrealized_mtm_bfv")
            baseline_status = summary.get("baseline_status", "missing")
            market = summary.get("market_signal_summary", {})

            cash_str = ""
            if fair_egp is not None and fair_usdt is not None:
                cash_str = f" ({format_egp(fair_egp)} | {format_usdt(fair_usdt)})"

            lines = []
            lines.append(f"1. Current Inventory BFV: {current_bfv:,}{cash_str}")
            lines.append(f"   Unpriced types: {', '.join(unpriced[:6]) or 'none'} ({unpriced_units} units)")
            lines.append(f"2. Realized Trade P/L BFV: {realized:,}")
            lines.append(f"3. Unrealized MTM BFV: {f'{unrealized:,}' if unrealized is not None else 'N/A (no baseline)'}")
            lines.append(f"   Baseline status: {baseline_status}")
            lines.append(f"4. Market Signal: {market.get('status', 'unknown')} (history_days={market.get('history_days', 0)})")
            self.metrics_txt.setText("\n".join(lines))
            tr_p = self.base_dir / "cache" / "accounts" / f"trades_{self.uid}.jsonl"
            self.pnl_chart.set_series(
                compute_daily_pnl_series(tr_p, days=7, mode=self.price_mode, bench=bench)
            )
        except Exception as e:
            self.metrics_txt.setText(f"Error computing metrics: {e}")

if __name__ == "__main__":
    raise SystemExit(main())
