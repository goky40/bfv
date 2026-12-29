from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from ...config import load_config
from ...economy import EconomyProfileStore, compute_daily_pnl_series
from ...market_intel import (
    build_market_intel,
    compute_portfolio_impact,
    load_price_snapshots,
    quick_what_if_trade,
)
from ...models import ARABIC_FRUIT_ALIASES, CashBenchmark, FruitItem, format_egp, format_usdt, format_value
from ..economy_dialog import DailyPnlChartWidget
from ..theme import _NumericSortItem


class MarketTabMixin:
    """Market intelligence, portfolio impact, and what-if calculator tab for AccountControlMenu."""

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
            if flt == "My Active Bag" and qty <= 0 or flt == "Movers (Changed)" and not (r.last_delta_bfv or r.delta_7d_bfv) or flt == "🔥 Likely Rising" and "Likely Rising" not in r.forecast_signal or flt == "⚠️ Drop Risk" and "Drop Risk" not in r.forecast_signal or flt in {"Fruits", "Skins", "Limiteds", "Gamepasses"} and r.item.category != flt:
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
