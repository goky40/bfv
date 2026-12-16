from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from bfv.advisor import InventoryTracker, TradeAdvisor, build_negotiation_message
from bfv.config import DEFAULT_HOTKEYS, parse_hotkey_spec, validate_hotkeys_map
from bfv.economy import compute_daily_pnl_series
from bfv.logic_auditor import LogicAuditor
from bfv.models import CashBenchmark, DetectedFruit, FrameAnalysis, FruitItem
from bfv.overlay import OverlayState, resolve_badge_rect
from bfv.overlay_recorder import _rects_overlap
from bfv.scraper import PriceCatalog
from bfv.search_helper import FillQueueSnapshot, FillStep, compute_search_plan, search_query_for_item


def _make_item(
    slug: str,
    name: str,
    *,
    category: str = "Fruits",
    rarity: str = "Mythical",
    physical_value: int = 10_000_000,
    beli_price: int = 2_000_000,
) -> FruitItem:
    return FruitItem(
        name=name,
        slug=slug,
        category=category,
        rarity=rarity,
        physical_value=physical_value,
        perm_value=0,
        beli_price=beli_price,
    )


def _make_analysis(
    *,
    left_picker_open: bool = False,
    your_live_beli: int | None = None,
) -> FrameAnalysis:
    return FrameAnalysis(
        frame_size=(1280, 720),
        detections=[],
        active_tab="trade",
        left_picker_open=left_picker_open,
        your_live_beli=your_live_beli,
    )


class TestRuntimeWarningFixes(unittest.TestCase):
    def test_beli_checksum_ignores_empty_and_retained_and_special_offers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            auditor = LogicAuditor(Path(tmp))
            try:
                # 1) Empty your_offer must NOT trigger BELI_SLOT_CHECKSUM_MISMATCH even if OCR reads noise
                for _ in range(10):
                    auditor.audit_trade_tick(
                        frame_bgr=None,
                        analysis=_make_analysis(your_live_beli=2_700_000),
                        your_offer=[],
                        their_offer=[],
                        verdict=None,
                        advice=None,
                        fill_snap=None,
                        blocked_slugs=set(),
                        max_slug_qty={},
                        receiver_cap=None,
                        mode="physical",
                    )
                self.assertEqual(auditor.counts_by_code.get("BELI_SLOT_CHECKSUM_MISMATCH", 0), 0)

                # 2) Retained detection must NOT trigger BELI_SLOT_CHECKSUM_MISMATCH
                dough = _make_item("dough", "Dough", beli_price=2_800_000)
                retained_det = DetectedFruit(
                    item=dough, bbox=(10, 10, 80, 80), confidence=0.90, method="ocr", is_retained=True
                )
                for _ in range(10):
                    auditor.audit_trade_tick(
                        frame_bgr=None,
                        analysis=_make_analysis(your_live_beli=0),
                        your_offer=[retained_det],
                        their_offer=[],
                        verdict=None,
                        advice=None,
                        fill_snap=None,
                        blocked_slugs=set(),
                        max_slug_qty={},
                        receiver_cap=None,
                        mode="physical",
                    )
                self.assertEqual(auditor.counts_by_code.get("BELI_SLOT_CHECKSUM_MISMATCH", 0), 0)

                # 3) Limited/Skin item with inherited base Beli (3.2M) vs $0-special must NOT false-alarm
                hellfire = _make_item(
                    "hellfire-gas",
                    "Hellfire Gas",
                    category="Limiteds",
                    rarity="Limited",
                    physical_value=150_000_000,
                    beli_price=3_200_000,
                )
                skin_det = DetectedFruit(
                    item=hellfire, bbox=(10, 10, 80, 80), confidence=0.92, method="hybrid"
                )
                for _ in range(10):
                    auditor.audit_trade_tick(
                        frame_bgr=None,
                        analysis=_make_analysis(your_live_beli=3_200_000),
                        your_offer=[skin_det],
                        their_offer=[],
                        verdict=None,
                        advice=None,
                        fill_snap=None,
                        blocked_slugs=set(),
                        max_slug_qty={},
                        receiver_cap=None,
                        mode="physical",
                    )
                self.assertEqual(auditor.counts_by_code.get("BELI_SLOT_CHECKSUM_MISMATCH", 0), 0)

                # 4) Real Beli mismatch on normal hybrid fruit STILL triggers after settled streak
                auditor.reset_trade()
                real_det = DetectedFruit(
                    item=dough, bbox=(10, 10, 80, 80), confidence=0.95, method="hybrid"
                )
                for _ in range(9):
                    auditor.audit_trade_tick(
                        frame_bgr=None,
                        analysis=_make_analysis(your_live_beli=5_500_000),
                        your_offer=[real_det],
                        their_offer=[],
                        verdict=None,
                        advice=None,
                        fill_snap=None,
                        blocked_slugs=set(),
                        max_slug_qty={},
                        receiver_cap=None,
                        mode="physical",
                    )
                self.assertEqual(auditor.counts_by_code.get("BELI_SLOT_CHECKSUM_MISMATCH", 0), 1)
            finally:
                auditor.stop()

    def test_active_queue_blocked_rearm_only_fires_when_stale_step_remains(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            auditor = LogicAuditor(Path(tmp))
            try:
                gas = _make_item("gas", "Gas", beli_price=3_200_000)
                step = FillStep(item=gas, slot_num=1, search_text="gas", collision_hint="")
                # Cleared snapshot (after pre-audit clear) -> no rearm needed
                cleared_snap = FillQueueSnapshot(
                    active=False, pattern_index=-1, pattern_tag="", steps=[], done=False, next_step=None, placed_count=0, total_count=0
                )
                need_rearm_clean = auditor.audit_trade_tick(
                    frame_bgr=None,
                    analysis=_make_analysis(),
                    your_offer=[],
                    their_offer=[],
                    verdict=None,
                    advice=None,
                    fill_snap=cleared_snap,
                    blocked_slugs={"gas"},
                    max_slug_qty={"gas": 0},
                    receiver_cap=None,
                )
                self.assertFalse(need_rearm_clean)
                self.assertEqual(auditor.counts_by_code.get("ACTIVE_QUEUE_BLOCKED_REARM", 0), 0)

                # Un-cleared stale snapshot -> guard still catches and returns True
                stale_snap = FillQueueSnapshot(
                    active=True, pattern_index=0, pattern_tag="SAFE WIN", steps=[step], done=False, next_step=step, placed_count=0, total_count=1
                )
                need_rearm_stale = auditor.audit_trade_tick(
                    frame_bgr=None,
                    analysis=_make_analysis(),
                    your_offer=[],
                    their_offer=[],
                    verdict=None,
                    advice=None,
                    fill_snap=stale_snap,
                    blocked_slugs={"gas"},
                    max_slug_qty={"gas": 0},
                    receiver_cap=None,
                )
                self.assertTrue(need_rearm_stale)
                self.assertEqual(auditor.counts_by_code.get("ACTIVE_QUEUE_BLOCKED_REARM", 0), 1)
            finally:
                auditor.stop()

    def test_resolve_badge_rect_prevents_hud_and_badge_overlaps(self) -> None:
        hud = (230, 8, 820, 54)
        # Badge initially overlapping HUD gets pushed down cleanly below HUD
        bx, by, bw, bh = resolve_badge_rect(
            300.0, 20.0, 120.0, 24.0, win_w=1280.0, win_h=720.0, avoid_rects=[hud], prefer_down=True
        )
        r1 = (int(bx), int(by), int(bw), int(bh))
        self.assertFalse(_rects_overlap(r1, hud))

        # Second badge at same spot gets separated from both HUD and first badge
        bx2, by2, bw2, bh2 = resolve_badge_rect(
            300.0, by, 120.0, 24.0, win_w=1280.0, win_h=720.0, avoid_rects=[hud, r1], prefer_down=True
        )
        r2 = (int(bx2), int(by2), int(bw2), int(bh2))
        self.assertFalse(_rects_overlap(r2, hud))
        self.assertFalse(_rects_overlap(r2, r1))

    def test_search_query_always_uses_full_fruit_name(self) -> None:
        mam = _make_item("mammoth", "Mammoth")
        dough = _make_item("dough", "Dough")
        wd = _make_item("west-dragon", "West Dragon")
        q_mam, hint_mam = compute_search_plan(mam, catalog_items=[mam, dough], owned_stock={"dough": 1})
        self.assertEqual(q_mam, "mammoth")
        self.assertEqual(hint_mam, "")
        self.assertEqual(search_query_for_item(dough, catalog_items=[mam, dough], owned_stock={"mammoth": 1}), "dough")
        self.assertEqual(search_query_for_item(wd, catalog_items=[wd]), "dragon (west)")

    def test_select_1_to_9_hotkeys_default_and_valid(self) -> None:
        for i in range(1, 10):
            key = f"select_{i}"
            self.assertEqual(DEFAULT_HOTKEYS.get(key), str(i))
            spec = parse_hotkey_spec(str(i))
            self.assertIsNotNone(spec)
        res = validate_hotkeys_map(DEFAULT_HOTKEYS)
        self.assertTrue(res[0])
        self.assertEqual(res[-1], [])

    def test_build_goal_roadmap_finds_profitable_beli_valid_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cat = PriceCatalog(cache_dir=tdir / "cache")
            items = [
                _make_item("buddha", "Buddha", physical_value=10_000_000, beli_price=1_200_000),
                _make_item("t-rex", "T-Rex", physical_value=20_000_000, beli_price=2_700_000),
                _make_item("dough", "Dough", physical_value=30_000_000, beli_price=2_800_000),
                _make_item("gas", "Gas", physical_value=65_000_000, beli_price=3_200_000),
            ]
            cat._items = items
            cat._items_by_slug = {it.slug: it for it in items}
            inv = InventoryTracker(tdir / "inv.json")
            inv._stock = {"buddha": 2, "t-rex": 2}
            adv = TradeAdvisor(catalog=cat, inventory=inv, max_slots=4, min_win_pct=5.0)
            rm = adv.build_goal_roadmap("gas", mode="physical", strategy="balanced")
            self.assertIsNotNone(rm.goal_item)
            self.assertTrue(len(rm.steps) >= 1)
            for st in rm.steps:
                self.assertTrue(st.beli_ok)
                self.assertGreaterEqual(st.profit, 0)

    def test_bundle_up_prefers_many_smaller_fruits_at_close_value(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cat = PriceCatalog(cache_dir=tdir / "cache")
            items = [
                _make_item("flame", "Flame", physical_value=5_000_000, beli_price=250_000),
                _make_item("buddha", "Buddha", physical_value=15_000_000, beli_price=1_200_000),
                _make_item("portal", "Portal", physical_value=15_000_000, beli_price=1_900_000),
                _make_item("dough", "Dough", physical_value=30_000_000, beli_price=2_800_000),
                _make_item("yeti", "Yeti", physical_value=75_000_000, beli_price=5_000_000),
            ]
            cat._items = items
            cat._items_by_slug = {it.slug: it for it in items}
            inv = InventoryTracker(tdir / "inv.json")
            inv._stock = {"flame": 1, "buddha": 1, "portal": 1, "dough": 1}
            adv = TradeAdvisor(catalog=cat, inventory=inv, max_slots=4, min_win_pct=5.0)
            their_offer = [DetectedFruit(item=items[-1], bbox=(800, 200, 80, 80), confidence=0.95, method="hybrid")]
            advice = adv.advise([], their_offer, mode="physical")
            bundle_pats = [p for p in advice.patterns if p.tag == "BUNDLE UP"]
            self.assertTrue(bundle_pats)
            top_bundle = bundle_pats[0]
            self.assertGreaterEqual(sum(cnt for _, cnt in top_bundle.items), 3)
            self.assertGreaterEqual(top_bundle.resulting_your_total, int(75_000_000 * 0.85))

    def test_overlay_state_goal_step_text_default_and_set(self) -> None:
        st_default = OverlayState()
        self.assertEqual(st_default.goal_step_text, "")
        st_goal = OverlayState(goal_step_text="Goal: Kitsune • Step 1/3")
        self.assertEqual(st_goal.goal_step_text, "Goal: Kitsune • Step 1/3")

    def test_cross_account_goal_roadmap_counts_transfer_cost(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cat = PriceCatalog(cache_dir=tdir / "cache")
            items = [
                _make_item("flame", "Flame", physical_value=5_000_000, beli_price=250_000),
                _make_item("buddha", "Buddha", physical_value=15_000_000, beli_price=1_200_000),
                _make_item("kitsune", "Kitsune", physical_value=480_000_000, beli_price=8_000_000),
            ]
            cat._items = items
            cat._items_by_slug = {it.slug: it for it in items}
            inv = InventoryTracker(tdir / "inv.json")
            inv._stock = {"flame": 1}
            adv = TradeAdvisor(catalog=cat, inventory=inv, max_slots=4, min_win_pct=5.0)
            # Without other accounts, Kitsune is unreachable
            rm_alone = adv.build_goal_roadmap("kitsune", mode="physical", max_trades_8h=5)
            self.assertFalse(rm_alone.reached)
            # With another saved account holding Kitsune (and special/Beli-valid transfer), 1 XFER step reaches it
            items[2].category = "Limiteds"
            items[2].rarity = "Limited"
            rm_cross = adv.build_goal_roadmap(
                "kitsune",
                mode="physical",
                max_trades_8h=5,
                other_account_bags={"@alt_acc": {"kitsune": 1}},
            )
            self.assertTrue(rm_cross.reached)
            self.assertEqual(len(rm_cross.steps), 1)
            self.assertTrue(rm_cross.steps[0].tag.startswith("XFER"))

    def test_quick_negotiation_copy_respects_chat_enabled(self) -> None:
        dough = _make_item("dough", "Dough", physical_value=30_000_000, beli_price=2_800_000)
        their_offer = [DetectedFruit(item=dough, bbox=(800, 200, 80, 80), confidence=0.95, method="hybrid")]
        msg_off = build_negotiation_message(None, None, [], their_offer, chat_enabled=False)
        self.assertEqual(msg_off, "")
        msg_on = build_negotiation_message(None, None, [], their_offer, chat_enabled=True)
        self.assertIn("Dough", msg_on)

    def test_daily_pnl_series_isolated_per_account_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            p_a = tdir / "trades_accA.jsonl"
            p_b = tdir / "trades_accB.jsonl"
            now_ts = time.time()
            p_a.write_text(
                json.dumps({"ts": now_ts, "mode": "physical", "profit": 25_000_000}) + "\n",
                encoding="utf-8",
            )
            p_b.write_text(
                json.dumps({"ts": now_ts, "mode": "physical", "profit": 100_000_000}) + "\n",
                encoding="utf-8",
            )
            bench = CashBenchmark(kitsune_bfv=500_000_000, anchor_price_egp=100.0, usdt_to_egp=50.0)
            s_a = compute_daily_pnl_series(p_a, days=7, mode="physical", bench=bench, reference_ts=now_ts)
            self.assertEqual(len(s_a), 7)
            self.assertEqual(sum(d["trades"] for d in s_a), 1)
            self.assertEqual(sum(d["bfv_profit"] for d in s_a), 25_000_000)
            self.assertAlmostEqual(sum(d["egp"] for d in s_a), 5.0, places=2)

    def test_tray_menu_has_no_export_roadmap_and_includes_useful_shortcuts(self) -> None:
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from main import LiveOverlayApp

        _ = QApplication.instance() or QApplication([])
        dummy = LiveOverlayApp.__new__(LiveOverlayApp)
        dummy.visible = True
        dummy.price_mode = "physical"
        dummy.roblox_only = True
        dummy._open_account_menu = lambda: None
        dummy._open_ai_hunter_from_tray = lambda: None
        dummy._toggle_visible = lambda: None
        dummy._toggle_mode = lambda: None
        dummy._toggle_source = lambda: None
        dummy._refresh_prices = lambda: None
        dummy._reset_inventory = lambda: None
        dummy._schedule_web_hub_sync = lambda force=False: None
        dummy.quit = lambda: None

        menu = LiveOverlayApp._build_tray_menu(dummy)
        labels = [act.text() for act in menu.actions() if act.text()]
        joined = " | ".join(labels)
        self.assertNotIn("Export Project Roadmap", joined)
        self.assertIn("Open Control Menu", joined)
        self.assertIn("Open AI Trade Hunter", joined)
        self.assertIn("Overlay:", joined)
        self.assertIn("Price Mode:", joined)
        self.assertIn("Capture:", joined)
        self.assertIn("Refresh Prices", joined)
        self.assertIn("Fresh Scan Bag", joined)
        self.assertIn("Sync Bag to Web Hub", joined)
        self.assertIn("Quit", joined)


if __name__ == "__main__":
    unittest.main()
