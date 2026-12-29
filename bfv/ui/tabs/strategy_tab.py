from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...advisor import InventoryTracker, TradeAdvisor
from ...config import load_config, update_config_values
from ...economy import EconomyProfileStore
from ...models import CashBenchmark, format_cash_pair, format_value
from ..launcher_store import DEFAULT_BLOX_FRUITS_URL


class StrategyTabMixin:
    """Trading strategy, target goals, roadmap, and launch URL tab for AccountControlMenu."""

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
