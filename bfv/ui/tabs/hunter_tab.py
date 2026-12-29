from __future__ import annotations

import json
import os
import re
import threading
from io import BytesIO
from pathlib import Path

import httpx
from PIL import Image
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ...config import load_config
from ...economy import EconomyProfileStore
from ...market_intel import load_price_snapshots
from ...models import CashBenchmark, FruitItem, format_value, normalize_name
from ...scraper import PriceCatalog, _KNOWN_SITE_BANNER_IMAGE, _is_banner_dimensions
from ...trade_hunter import (
    ParsedTradeListing,
    TradeSlotItem,
    ask_local_ai_coach_ollama,
    generate_built_in_coach_plan,
    parse_pasted_trade_ads_with_ollama,
)
from ...web_sync import DEFAULT_WEB_PAGE_URL


class HunterTabMixin:
    """AI Trade Hunter, BFV Hub listings, icon caching, and local coach tab for AccountControlMenu."""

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
                    item.local_icon = str(dest)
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
