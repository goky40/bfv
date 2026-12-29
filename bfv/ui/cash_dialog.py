from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..config import load_config, update_config_values
from ..models import (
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
)
from ..scraper import PriceCatalog
from .launcher_store import summarize_inventory_value
from .theme import _NumericSortItem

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
            if cat_filter == "My Active Bag" and qty <= 0 or cat_filter in {"Fruits", "Skins", "Limiteds", "Gamepasses"} and it.category != cat_filter:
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
