from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from bfv.advisor import InventoryTracker, TradeAdvice, TradeAdvisor, TradePattern, evaluate_trade
from bfv.detector import DetectionStabilizer
from bfv.logic_auditor import LogicAuditor
from bfv.models import DetectedFruit, FrameAnalysis, FruitItem
from bfv.scraper import PriceCatalog
from bfv.search_helper import FillQueueSnapshot, FillStep, TradeFillQueue, compute_search_plan
from bfv.trade_awareness import TradeAwarenessEngine


def _mk(slug: str, name: str, val: int, beli: int, *, demand: int = 8, trend: str = "Stable") -> FruitItem:
    return FruitItem(
        name=name,
        slug=slug,
        category="Fruits",
        rarity="Mythical",
        physical_value=val,
        perm_value=0,
        beli_price=beli,
        demand=demand,
        trend=trend,
        aliases=[name.lower(), slug],
    )


class TestLiveTradeAIAndPicker(unittest.TestCase):
    def test_awareness_phases_bait_manual_override_and_speed(self) -> None:
        eng = TradeAwarenessEngine()
        dough = _mk("dough", "Dough", 30_000_000, 2_800_000, demand=9, trend="Overpaid")
        trex = _mk("t-rex", "T-Rex", 20_000_000, 2_700_000, demand=7)
        y_det = DetectedFruit((100, 200, 80, 80), trex, 1, confidence=0.95, method="hybrid")
        t_det = DetectedFruit((800, 200, 80, 80), dough, 1, confidence=0.95, method="hybrid")

        # 1) Scrolling picker phase
        fa_scroll = FrameAnalysis(frame_size=(1280, 720), active_tab="trade", left_picker_open=True, picker_scrolling=True)
        sn1 = eng.update(in_trade=True, active_tab="trade", analysis=fa_scroll, your_offer=[], their_offer=[t_det], verdict=None, fill_snap=None)
        self.assertEqual(sn1.phase, "TRADE_PICKER_SCROLLING")
        self.assertTrue(sn1.suspend_stuck_checks)

        # 2) Beli drift drops confidence < 60% -> TRADE_UNCERTAIN_READ
        fa_drift = FrameAnalysis(frame_size=(1280, 720), active_tab="trade", left_picker_open=False, your_live_beli=9_000_000)
        sn2 = eng.update(in_trade=True, active_tab="trade", analysis=fa_drift, your_offer=[y_det], their_offer=[t_det], verdict=None, fill_snap=None)
        self.assertLess(sn2.confidence_pct, 60)
        self.assertEqual(sn2.phase, "TRADE_UNCERTAIN_READ")
        self.assertTrue(sn2.suspend_aggressive_advice)

        # 3) BAIT_REMOVE when opponent drops peak value sharply
        eng.reset_trade()
        fa_ok = FrameAnalysis(frame_size=(1280, 720), active_tab="trade", your_live_beli=2_700_000)
        eng.update(in_trade=True, active_tab="trade", analysis=fa_ok, your_offer=[y_det], their_offer=[t_det], verdict=evaluate_trade([y_det], [t_det]), fill_snap=None)
        flame = _mk("flame", "Flame", 1_000_000, 250_000, demand=3)
        t_low = DetectedFruit((800, 200, 80, 80), flame, 1, confidence=0.95, method="hybrid")
        sn_bait = eng.update(in_trade=True, active_tab="trade", analysis=fa_ok, your_offer=[y_det], their_offer=[t_low], verdict=evaluate_trade([y_det], [t_low]), fill_snap=None)
        self.assertEqual(sn_bait.opponent_signal, "BAIT_REMOVE")

        # 4) Manual override + speed < 1ms
        eng.note_manual_override()
        t0 = time.perf_counter()
        sn_fast = eng.update(in_trade=True, active_tab="trade", analysis=fa_ok, your_offer=[y_det], their_offer=[t_det], verdict=evaluate_trade([y_det], [t_det]), fill_snap=None)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(sn_fast.user_intent, "MANUAL_OVERRIDE")
        self.assertLess(elapsed_ms, 1.0)

    def test_live_trade_ai_verdict_and_take_recommendation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cat = PriceCatalog(cache_dir=tdir / "cache")
            dough = _mk("dough", "Dough", 30_000_000, 2_800_000, demand=9, trend="Overpaid")
            trex = _mk("t-rex", "T-Rex", 20_000_000, 2_700_000, demand=7)
            flame = _mk("flame", "Flame", 1_000_000, 250_000, demand=2, trend="Declining")
            cat._items = [dough, trex, flame]
            cat._items_by_slug = {it.slug: it for it in cat._items}
            inv = InventoryTracker(tdir / "inv.json")
            inv._stock = {"t-rex": 1}

            adv = TradeAdvisor(catalog=cat, inventory=inv, chat_enabled=False)
            y_trex = DetectedFruit((100, 200, 80, 80), trex, 1, confidence=0.95, method="hybrid")
            t_dough = DetectedFruit((800, 200, 80, 80), dough, 1, confidence=0.95, method="hybrid")
            # WIN case
            a_win = adv.advise([y_trex], [t_dough], mode="physical")
            self.assertIn("ACCEPT WIN", a_win.live_ai_verdict)
            self.assertIn("Dough", a_win.take_recommendation)

            # Overpay with chat_enabled=False
            y_dough = DetectedFruit((100, 200, 80, 80), dough, 1, confidence=0.95, method="hybrid")
            t_flame = DetectedFruit((800, 200, 80, 80), flame, 1, confidence=0.95, method="hybrid")
            a_ov = adv.advise([y_dough], [t_flame], mode="physical")
            self.assertIn("OVERPAY", a_ov.live_ai_verdict)
            self.assertIn("Chat OFF", a_ov.take_recommendation)

    def test_scroll_protection_and_out_of_order_sync_and_stabilizer(self) -> None:
        dough = _mk("dough", "Dough", 30_000_000, 2_800_000)
        buddha = _mk("buddha", "Buddha", 10_000_000, 1_200_000)
        pat = TradePattern(
            tag="BUNDLE UP",
            items=[(dough, 1), (buddha, 1)],
            add_value=40_000_000,
            resulting_your_total=40_000_000,
            their_total=50_000_000,
            profit=10_000_000,
            profit_pct=20.0,
        )
        fq = TradeFillQueue()
        with patch("bfv.search_helper.copy_to_clipboard"):
            fq.activate(0, pat, [])
            # Scrolling must NOT trigger STUCK or increment click streak
            clicked = fq.poll_picker_tile_click(True, (0, 0, 800, 500), (800, 500), 0, 0, 800, 500, picker_scrolling=True)
            self.assertFalse(clicked)
            self.assertNotEqual(fq.snapshot().action_state, "STUCK")

            # Out-of-order placement: user places step #2 (Buddha, 1.2M Beli) before step #1 (Dough, 2.8M Beli)
            msg = fq.sync_with_offer([], picker_open=True, live_your_beli=1_200_000)
            self.assertIsNotNone(msg)
            self.assertTrue(fq.last_out_of_order)
            snap = fq.snapshot()
            self.assertEqual(snap.placed_count, 1)
            self.assertIsNotNone(snap.next_step)
            self.assertEqual(snap.next_step.item.slug, "dough")

            # If Dough is already visible in your_offer, queue marks it placed immediately
            y_dough = DetectedFruit((100, 200, 80, 80), dough, 1, confidence=0.95, method="hybrid")
            fq.sync_with_offer([y_dough], picker_open=True, live_your_beli=4_000_000)
            self.assertTrue(fq.snapshot().done)

        # DetectionStabilizer preserves picker_scrolling, picker_empty_results, picker_query_text
        stab = DetectionStabilizer()
        raw = FrameAnalysis(
            frame_size=(320, 120),
            active_tab="trade",
            picker_scrolling=True,
            picker_empty_results=True,
            picker_query_text="mammoth",
        )
        out = stab.update(np.zeros((120, 320, 3), dtype=np.uint8), raw)
        self.assertTrue(out.picker_scrolling)
        self.assertTrue(out.picker_empty_results)
        self.assertEqual(out.picker_query_text, "mammoth")

    def test_logic_auditor_new_codes_and_sanitized_bug_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            auditor = LogicAuditor(Path(tmp))
            try:
                dough = _mk("dough", "Dough", 30_000_000, 2_800_000)
                y_dough = DetectedFruit((100, 200, 80, 80), dough, 1, confidence=0.95, method="hybrid")
                step = FillStep(item=dough, search_text="dough", slot_num=1, placed=False)
                fs = FillQueueSnapshot(active=True, pattern_index=0, pattern_tag="SAFE WIN", steps=[step], next_step=step, placed_count=0, total_count=1)
                fa = FrameAnalysis(frame_size=(1280, 720), active_tab="trade", left_picker_open=False, picker_scrolling=True)

                rearm = auditor.audit_trade_tick(
                    frame_bgr=None,
                    analysis=fa,
                    your_offer=[y_dough],
                    their_offer=[],
                    verdict=None,
                    advice=None,
                    fill_snap=fs,
                    blocked_slugs=set(),
                    max_slug_qty={},
                    receiver_cap=None,
                    stuck_step_age_sec=9.5,
                    out_of_order_placed=True,
                )
                self.assertTrue(rearm)
                self.assertGreaterEqual(auditor.counts_by_code.get("STALE_SEARCH_ALREADY_PLACED", 0), 1)
                self.assertGreaterEqual(auditor.counts_by_code.get("OUT_OF_ORDER_PLACEMENT", 0), 1)
                self.assertGreaterEqual(auditor.counts_by_code.get("PICKER_SCROLL_GUARD", 0), 1)

                rep = auditor.build_sanitized_bug_report()
                self.assertNotIn("C:\\", rep)
                self.assertNotIn("user_id", rep.lower())
                self.assertNotIn("@", rep)
            finally:
                auditor.stop()

    def test_target_reachability_check_value_gap_and_beli_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cat = PriceCatalog(cache_dir=tdir / "cache")
            kitsune = _mk("kitsune", "Kitsune", 480_000_000, 8_000_000, demand=10, trend="Overpaid")
            yeti = _mk("yeti", "Yeti", 150_000_000, 5_000_000, demand=9, trend="Doing Well")
            dough = _mk("dough", "Dough", 30_000_000, 2_800_000, demand=9)
            trex = _mk("t-rex", "T-Rex", 20_000_000, 2_700_000, demand=7)
            low_beli_high_bfv = _mk("pain", "Pain", 100_000_000, 1_000_000, demand=7)
            cat._items = [kitsune, yeti, dough, trex, low_beli_high_bfv]
            cat._items_by_slug = {it.slug: it for it in cat._items}

            inv = InventoryTracker(tdir / "inv.json")
            inv._stock = {"dough": 1, "t-rex": 1}
            adv = TradeAdvisor(catalog=cat, inventory=inv, chat_enabled=False)

            t_kit = DetectedFruit((800, 200, 80, 80), kitsune, 1, confidence=0.95, method="hybrid")
            # 1) Value gap: Bag top-4 = 50M vs Kitsune 480M
            a_gap = adv.advise([], [t_kit], mode="physical")
            self.assertIn("Can't reach Kitsune", a_gap.take_recommendation)
            self.assertIn("Need +430M", a_gap.take_recommendation)
            self.assertIn("Can't reach Kitsune", a_gap.live_ai_verdict)

            # 2) Reachable: opponent puts Dough (30M), bag has T-Rex (20M)
            t_dough = DetectedFruit((800, 200, 80, 80), dough, 1, confidence=0.95, method="hybrid")
            a_reach = adv.advise([], [t_dough], mode="physical")
            self.assertIn("Reachable: Dough", a_reach.take_recommendation)
            self.assertIn("WIN + Beli OK", a_reach.take_recommendation)

            # 3) Blocked by 40% Beli: Bag has 4x 100M (400M >= 65% of 480M), but Beli 4M vs 8M (50% > 40%)
            inv._stock = {"pain": 4}
            a_beli = adv.advise([], [t_kit], mode="physical")
            self.assertIn("blocked by 40% Beli", a_beli.take_recommendation)

    def test_smart_key_copier_discovers_unique_keys_without_collisions(self) -> None:
        mam = _mk("mammoth", "Mammoth", 10_000_000, 2_700_000)
        magma = _mk("magma", "Magma", 1_000_000, 960_000)
        bliz = _mk("blizzard", "Blizzard", 5_000_000, 2_400_000)
        blade = _mk("blade", "Blade", 50_000, 30_000)
        phoe = _mk("phoenix", "Phoenix", 2_000_000, 1_800_000)
        wd = _mk("west-dragon", "West Dragon", 1_500_000_000, 15_000_000)
        ed = _mk("east-dragon", "East Dragon", 1_200_000_000, 15_000_000)
        gas = _mk("gas", "Gas", 75_000_000, 3_200_000)
        hgas = _mk("hellfire-gas", "Hellfire Gas", 300_000_000, 3_200_000)
        cat = [mam, magma, bliz, blade, phoe, wd, ed, gas, hgas]
        owned = {it.slug: 1 for it in cat}

        # Mammoth must NOT pick 'mam' (fuzzy-collides with 'magma'), picks 'mammo'
        q_mam, hint_mam = compute_search_plan(mam, catalog_items=cat, owned_stock=owned, smart_key=True)
        self.assertEqual(q_mam, "mammo")
        self.assertEqual(hint_mam, "")

        # Blizzard picks short unique key 'bliz'
        q_bliz, _ = compute_search_plan(bliz, catalog_items=cat, owned_stock=owned, smart_key=True)
        self.assertEqual(q_bliz, "bliz")

        # West Dragon picks short unique key ('wes' or 'west') cleanly without colliding with East Dragon
        q_wd, hint_wd = compute_search_plan(wd, catalog_items=cat, owned_stock=owned, smart_key=True)
        self.assertIn(q_wd, {"wes", "west"})
        self.assertEqual(hint_wd, "")

        # Gas collides with Hellfire Gas in bag -> keeps 'gas' and warns
        q_gas, hint_gas = compute_search_plan(gas, catalog_items=cat, owned_stock=owned, smart_key=True)
        self.assertEqual(q_gas, "gas")
        self.assertIn("Hellfire Gas", hint_gas)


if __name__ == "__main__":
    unittest.main()
