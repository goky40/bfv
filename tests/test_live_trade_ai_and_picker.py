from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from bfv.advisor import InventoryTracker, TradeAdvice, TradeAdvisor, TradePattern, evaluate_trade
from bfv.behavior_ai import TradeBehaviorAI
from bfv.detector import DetectionStabilizer, FruitDetector
from bfv.logic_auditor import LogicAuditor
from bfv.models import DetectedFruit, FrameAnalysis, FruitItem
from bfv.scraper import PriceCatalog
from bfv.search_helper import (
    FillQueueSnapshot,
    FillStep,
    PickerSearchAI,
    TradeFillQueue,
    compute_search_plan,
    estimate_bag_grid_ranks,
    optimize_fill_steps,
)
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

    def test_lowball_vs_fair_reachability_and_yeti_scenario(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cat = PriceCatalog(cache_dir=tdir / "cache")
            yeti = _mk("yeti", "Yeti", 70_000_000, 5_000_000, demand=9, trend="Doing Well")
            pain = _mk("pain", "Pain", 10_000_000, 2_300_000, demand=6)
            shadow = _mk("shadow", "Shadow", 6_500_000, 2_900_000, demand=5)
            cat._items = [yeti, pain, shadow]
            cat._items_by_slug = {it.slug: it for it in cat._items}

            inv = InventoryTracker(tdir / "inv.json")
            inv._stock = {"pain": 1, "shadow": 1}
            bai = TradeBehaviorAI(tdir / "bai.json")
            adv = TradeAdvisor(catalog=cat, inventory=inv, chat_enabled=False, behavior_ai=bai)

            t_yeti = DetectedFruit((800, 200, 80, 80), yeti, 1, confidence=0.95, method="hybrid")
            y_pain = DetectedFruit((100, 200, 80, 80), pain, 1, confidence=0.95, method="hybrid")
            y_shadow = DetectedFruit((200, 200, 80, 80), shadow, 1, confidence=0.95, method="hybrid")

            # 1) Before placing offer: Bag top-4 = 16.5M < 65% of 70M Yeti
            a_before = adv.advise([], [t_yeti], mode="physical")
            self.assertIn("Can't reach Yeti", a_before.live_ai_verdict)
            self.assertIn("Only if unaware", a_before.live_ai_verdict)
            self.assertIn("Bag < fair value", a_before.status_headline)
            self.assertTrue(all(p.tag == "LOWBALL" for p in a_before.patterns))

            # 2) After placing Pain + Shadow (16.5M = 24% of 70M, Beli 5.2M vs 5.0M OK)
            a_placed = adv.advise([y_pain, y_shadow], [t_yeti], mode="physical")
            self.assertIn("HUGE WIN IF ACCEPTED", a_placed.live_ai_verdict)
            self.assertIn("24%", a_placed.live_ai_verdict)
            self.assertIn("unaware", a_placed.live_ai_verdict)
            self.assertIn("Lowball vs Yeti", a_placed.take_recommendation)

            # 3) If opponent actually clicks Ready! on the lowball -> immediately switches to ACCEPT WIN
            bai.observe_trade_tick([y_pain, y_shadow], [t_yeti], mode="physical", beli_ok=True, their_ready=True)
            a_ready = adv.advise([y_pain, y_shadow], [t_yeti], mode="physical")
            self.assertIn("ACCEPT WIN", a_ready.live_ai_verdict)

    def test_behavior_ai_lowball_anti_pollution_fast_cancel_and_migration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            bai_path = tdir / "bai.json"
            # Seed legacy greedy_25_plus format to confirm backward-compatible migration
            bai_path.write_text(
                json.dumps(
                    {
                        "bucket_stats": {"greedy_25_plus": {"pos": 1.0, "neg": 2.0}},
                        "target_buckets": {"dough": {"greedy_25_plus": {"pos": 1.0, "neg": 1.0}}},
                    }
                ),
                encoding="utf-8",
            )
            bai = TradeBehaviorAI(bai_path)
            self.assertIn("greedy_25_40", bai.bucket_stats)
            self.assertNotIn("greedy_25_plus", bai.bucket_stats)
            self.assertIn("greedy_25_40", bai.target_buckets["dough"])

            yeti = _mk("yeti", "Yeti", 70_000_000, 5_000_000)
            pain = _mk("pain", "Pain", 10_000_000, 2_300_000)
            shadow = _mk("shadow", "Shadow", 6_500_000, 2_900_000)
            t_yeti = DetectedFruit((800, 200, 80, 80), yeti, 1, confidence=0.95, method="hybrid")
            y_pain = DetectedFruit((100, 200, 80, 80), pain, 1, confidence=0.95, method="hybrid")
            y_shadow = DetectedFruit((200, 200, 80, 80), shadow, 1, confidence=0.95, method="hybrid")

            prior_lowball_prob = bai.bucket_accept_prob(76.0, target_slug="yeti")
            prior_pain_appeal = bai.fruit_appeal_prob("pain")
            prior_shadow_appeal = bai.fruit_appeal_prob("shadow")

            # Simulate 1.8s dwell (< 2.8s old threshold!) followed by cancelled/jumped trade
            with patch("bfv.behavior_ai.time.monotonic", side_effect=[100.0, 101.8]):
                bai.observe_trade_tick([y_pain, y_shadow], [t_yeti], mode="physical", beli_ok=True, their_ready=False)
                bai.observe_trade_tick([y_pain, y_shadow], [t_yeti], mode="physical", beli_ok=True, their_ready=False)
            note = bai.finalize_session(outcome="cancelled")
            self.assertIsNotNone(note)

            # Accept prob for 76% lowball vs Yeti drops & Yeti is flagged as price-aware target
            self.assertLess(bai.bucket_accept_prob(76.0, target_slug="yeti"), prior_lowball_prob)
            self.assertIn("yeti", bai.strict_value_targets())
            # Pain & Shadow appeal MUST NOT be penalized for a >=40% lowball gap!
            self.assertEqual(bai.fruit_appeal_prob("pain"), prior_pain_appeal)
            self.assertEqual(bai.fruit_appeal_prob("shadow"), prior_shadow_appeal)

    def test_behavior_ai_repeat_visitor_fast_jump_and_seat_bounce(self) -> None:
        from bfv.trade_hunter import AIHunterWeightsStore

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            # Legacy greedy_25_plus migration in AIHunterWeightsStore
            w_path = tdir / "weights.json"
            w_path.write_text(
                json.dumps({"bucket_weights": {"greedy_25_plus": 1.12}}),
                encoding="utf-8",
            )
            store = AIHunterWeightsStore(w_path)
            self.assertIn("greedy_25_40", store.bucket_weights)
            self.assertNotIn("greedy_25_plus", store.bucket_weights)

            cat = PriceCatalog(cache_dir=tdir / "cache")
            yeti = _mk("yeti", "Yeti", 70_000_000, 5_000_000)
            pain = _mk("pain", "Pain", 10_000_000, 2_300_000)
            shadow = _mk("shadow", "Shadow", 6_500_000, 2_900_000)
            cat._items = [yeti, pain, shadow]
            cat._items_by_slug = {it.slug: it for it in cat._items}

            inv = InventoryTracker(tdir / "inv.json")
            inv._stock = {"pain": 1, "shadow": 1}
            bai = TradeBehaviorAI(tdir / "bai.json")
            adv = TradeAdvisor(catalog=cat, inventory=inv, chat_enabled=False, behavior_ai=bai)

            t_yeti = DetectedFruit((800, 200, 80, 80), yeti, 1, confidence=0.95, method="hybrid")
            y_pain = DetectedFruit((100, 200, 80, 80), pain, 1, confidence=0.95, method="hybrid")
            y_shadow = DetectedFruit((200, 200, 80, 80), shadow, 1, confidence=0.95, method="hybrid")

            clk = [100.0]
            with patch("bfv.behavior_ai.time.monotonic", side_effect=lambda: clk[0]):
                # Session 1: Opponent declines Yeti lowball after 1.8s
                clk[0] = 100.0
                bai.observe_trade_tick([y_pain, y_shadow], [t_yeti], mode="physical", beli_ok=True, their_ready=False)
                clk[0] = 101.8
                bai.observe_trade_tick([y_pain, y_shadow], [t_yeti], mode="physical", beli_ok=True, their_ready=False)
                clk[0] = 101.9
                bai.finalize_session(outcome="cancelled")
                appeal_after_s1 = bai.fruit_appeal_prob("pain")

                # Session 2 (30s later): Same Yeti offer returns -> live profile flags Returning Offer; jumps in 0.6s
                clk[0] = 130.0
                bai.observe_trade_tick([], [t_yeti], mode="physical", beli_ok=True, their_ready=False)
                clk[0] = 130.2
                mood_ret, _ = bai.live_opponent_profile()
                self.assertIn("Returning Offer", mood_ret)
                clk[0] = 130.6
                note_rep = bai.finalize_session(outcome="cancelled")
                self.assertIsNotNone(note_rep)
                self.assertEqual(bai.repeat_skips, 1)
                self.assertEqual(bai.fruit_appeal_prob("pain"), appeal_after_s1)

                # Quick empty chair bounces (2x 0.8s within 3 min) -> Case 0 surfaces Quick Chair Bounces
                clk[0] = 200.0
                bai.observe_trade_tick([y_pain], [], mode="physical", beli_ok=True, their_ready=False)
                clk[0] = 200.8
                b1 = bai.finalize_session(outcome="")
                clk[0] = 210.0
                bai.observe_trade_tick([y_pain], [], mode="physical", beli_ok=True, their_ready=False)
                clk[0] = 210.8
                b2 = bai.finalize_session(outcome="")
                self.assertIsNotNone(b1)
                self.assertIsNotNone(b2)
                self.assertEqual(bai.seat_bounces, 2)

                clk[0] = 220.0
                bai.observe_trade_tick([], [], mode="physical", beli_ok=True, their_ready=False)
                a_wait = adv.advise([], [], mode="physical")
                self.assertIn("Quick Chair Bounces", a_wait.opponent_mood)

    def test_realtime_behavior_algorithm_archetypes_and_tactics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cat = PriceCatalog(cache_dir=tdir / "cache")
            venom = _mk("venom", "Venom", 100_000_000, 3_000_000, demand=8)
            control = _mk("control", "Control", 90_000_000, 9_000_000, demand=7)
            tiger = _mk("tiger", "Tiger", 80_000_000, 3_000_000, demand=8)
            pain = _mk("pain", "Pain", 10_000_000, 2_300_000, demand=6)
            sound = _mk("sound", "Sound", 2_500_000, 1_700_000, demand=4)
            cat._items = [venom, control, tiger, pain, sound]
            cat._items_by_slug = {it.slug: it for it in cat._items}

            inv = InventoryTracker(tdir / "inv.json")
            inv._stock = {"venom": 1, "pain": 1}
            bai = TradeBehaviorAI(tdir / "bai.json")
            adv = TradeAdvisor(catalog=cat, inventory=inv, chat_enabled=False, behavior_ai=bai)

            y_venom = DetectedFruit((100, 200, 80, 80), venom, 1, confidence=0.95, method="hybrid")
            t_ctrl = DetectedFruit((700, 200, 80, 80), control, 1, confidence=0.95, method="hybrid")
            t_tiger = DetectedFruit((800, 200, 80, 80), tiger, 1, confidence=0.95, method="hybrid")
            t_sound = DetectedFruit((900, 200, 80, 80), sound, 1, confidence=0.95, method="hybrid")
            y_pain = DetectedFruit((150, 200, 80, 80), pain, 1, confidence=0.95, method="hybrid")

            # 2) Conceding Opponent: starts Tiger (80M, $3M), you hold Pain+Shadow (16.5M, $5.2M),
            #    opponent adds Dough (30M, $2.8M) -> 110M, $5.8M (Beli 11% <= 40% OK!)
            dough = _mk("dough", "Dough", 30_000_000, 2_800_000, demand=9)
            shadow = _mk("shadow", "Shadow", 6_500_000, 2_900_000, demand=5)
            cat._items.extend([dough, shadow])
            cat._items_by_slug["dough"] = dough
            cat._items_by_slug["shadow"] = shadow
            t_dough = DetectedFruit((920, 200, 80, 80), dough, 1, confidence=0.95, method="hybrid")
            y_shadow = DetectedFruit((210, 200, 80, 80), shadow, 1, confidence=0.95, method="hybrid")

            clk = [10.0]
            with patch("bfv.behavior_ai.time.monotonic", side_effect=lambda: clk[0]):
                # 1) Bait & Pressure Trick: Control+Tiger (170M) -> you place Venom (100M) -> drops Control (to 80M) + Ready
                clk[0] = 10.0
                bai.observe_trade_tick([], [t_ctrl, t_tiger], mode="physical", beli_ok=True, their_ready=False)
                clk[0] = 12.0
                bai.observe_trade_tick([y_venom], [t_ctrl, t_tiger], mode="physical", beli_ok=True, their_ready=False)
                clk[0] = 14.0
                bai.observe_trade_tick([y_venom], [t_tiger], mode="physical", beli_ok=True, their_ready=True)
                rt_bait = bai.infer_realtime_behavior()
                self.assertEqual(rt_bait.archetype, "BAIT_PRESSURE")
                a_bait = adv.advise([y_venom], [t_tiger], mode="physical")
                self.assertIn("BAIT / PRESSURE", a_bait.live_ai_verdict)
                bai.finalize_session(outcome="cancelled")
                self.assertEqual(bai.archetype_counts.get("BAIT_PRESSURE", 0), 1)

                # 2) Conceding Opponent: starts Tiger (80M), you hold Pain+Shadow (16.5M), opponent adds Dough -> 110M
                clk[0] = 50.0
                bai.observe_trade_tick([y_pain, y_shadow], [t_tiger], mode="physical", beli_ok=True, their_ready=False)
                clk[0] = 52.0
                bai.observe_trade_tick([y_pain, y_shadow], [t_tiger, t_dough], mode="physical", beli_ok=True, their_ready=False)
                rt_conc = bai.infer_realtime_behavior()
                self.assertEqual(rt_conc.archetype, "CONCEDING")
                self.assertLess(rt_conc.win_push_delta, 0.0)
                a_conc = adv.advise([y_pain, y_shadow], [t_tiger, t_dough], mode="physical")
                self.assertIn("Conceding", a_conc.live_ai_verdict)
                bai.finalize_session(outcome="")

                # 3) Calc Strict Opponent: freezes >= 6.5s after you change offer without Ready
                clk[0] = 100.0
                bai.observe_trade_tick([], [t_ctrl], mode="physical", beli_ok=True, their_ready=False)
                clk[0] = 101.0
                bai.observe_trade_tick([y_pain], [t_ctrl], mode="physical", beli_ok=True, their_ready=False)
                clk[0] = 108.5
                bai.observe_trade_tick([y_pain], [t_ctrl], mode="physical", beli_ok=True, their_ready=False)
                rt_calc = bai.infer_realtime_behavior()
                self.assertEqual(rt_calc.archetype, "CALC_STRICT")
                self.assertGreaterEqual(rt_calc.price_awareness_pct, 70)
                self.assertGreater(rt_calc.win_push_delta, 0.0)
                bai.finalize_session(outcome="")

                # 4) Unaware Casual Opponent: adds <3M Sound junk onto 80M Tiger & clicks fast Ready on big win
                clk[0] = 200.0
                bai.observe_trade_tick([], [t_tiger], mode="physical", beli_ok=True, their_ready=False)
                clk[0] = 201.0
                bai.observe_trade_tick([y_pain], [t_tiger, t_sound], mode="physical", beli_ok=True, their_ready=False)
                clk[0] = 202.0
                bai.observe_trade_tick([y_pain], [t_tiger, t_sound], mode="physical", beli_ok=True, their_ready=True)
                rt_unaware = bai.infer_realtime_behavior()
                self.assertIn(rt_unaware.archetype, {"UNAWARE_CASUAL", "READY_WIN"})
                self.assertLessEqual(rt_unaware.price_awareness_pct, 36)
                bai._session.last_their_ready = False
                rt_unaware2 = bai.infer_realtime_behavior()
                self.assertEqual(rt_unaware2.archetype, "UNAWARE_CASUAL")
                self.assertLess(rt_unaware2.win_push_delta, 0.0)
                bai.finalize_session(outcome="completed")

    def test_trade_window_detection_survives_roblox_chat_overlay(self) -> None:
        # Construct realistic 1280x720 frame with centered TREASURE TRADE window
        fw, fh = 1280, 720
        frame = np.full((fh, fw, 3), 45, dtype=np.uint8)
        tx, ty, tw, th = 260, 140, 760, 480  # aspect ~ 1.58
        gold_bgr = (0, 210, 255)
        # Bright gold border (~12px thick)
        b = 12
        frame[ty : ty + th, tx : tx + tw] = gold_bgr
        # Dark interior
        frame[ty + b : ty + th - b, tx + b : tx + tw - b] = (24, 24, 28)
        # Black 'TREASURE TRADE' title bar (top 3%..13%)
        frame[ty + int(th * 0.03) : ty + int(th * 0.13), tx + b : tx + tw - b] = (8, 8, 10)
        # Yellow Accept / Cancel buttons at bottom-center (y: 74%..92%, x: 30%..70%)
        frame[
            ty + int(th * 0.74) : ty + int(th * 0.92),
            tx + int(tw * 0.30) : tx + int(tw * 0.70),
        ] = (0, 200, 245)

        # Occupied top-left fruit slot inside the trade window (x: 2.0%..25.6%, y: 17.5%..43.1%)
        sx = tx + int(round(tw * 0.020))
        sy = ty + int(round(th * 0.175))
        sw = int(round(tw * 0.236))
        sh = int(round(th * 0.256))
        frame[sy : sy + sh, sx : sx + sw] = (235, 235, 235)
        frame[sy : sy + int(sh * 0.22), sx : sx + sw] = (60, 220, 60)  # bright green top name bar

        # 1) Baseline (no chat): Pass A detects exact window
        box = FruitDetector.detect_trade_window(frame)
        self.assertIsNotNone(box)
        assert box is not None
        self.assertLessEqual(abs(box[0] - tx), 6)
        self.assertLessEqual(abs(box[1] - ty), 6)

        # 2) Translucent Roblox Chat covering top-left corner (0..42% W, 0..52% H)
        frame_chat = frame.copy()
        cx1, cy1 = int(fw * 0.42), int(fh * 0.52)
        chat_bg = np.full((cy1, cx1, 3), 16, dtype=np.uint8)
        frame_chat[0:cy1, 0:cx1] = (frame_chat[0:cy1, 0:cx1].astype(np.float32) * 0.32 + chat_bg.astype(np.float32) * 0.68).astype(np.uint8)

        # Both cold discovery (prev_box=None) AND cached re-validation (prev_box=box) succeed
        box_cold = FruitDetector.detect_trade_window(frame_chat)
        self.assertIsNotNone(box_cold)
        box_cached = FruitDetector.detect_trade_window(frame_chat, prev_box=box)
        self.assertIsNotNone(box_cached)

        # Dimmed top-left slot under translucent chat is still recoverable when allow_dimmed=True
        chat_slot = frame_chat[sy : sy + sh, sx : sx + sw]
        self.assertIsNone(FruitDetector._prepare_trade_slot(chat_slot, side_ready=False, allow_dimmed=False))
        self.assertIsNotNone(FruitDetector._prepare_trade_slot(chat_slot, side_ready=False, allow_dimmed=True))

        # 3) 100% Opaque black Roblox Chat box over top-left corner (0..40% W, 0..42% H)
        frame_opaque = frame.copy()
        frame_opaque[0 : int(fh * 0.42), 0 : int(fw * 0.40)] = (10, 10, 12)
        box_opaque = FruitDetector.detect_trade_window(frame_opaque)
        self.assertIsNotNone(box_opaque)

        # 4) Negative control: plain dark frame or single yellow bar must NOT trigger false positive
        neg_frame = np.full((fh, fw, 3), 25, dtype=np.uint8)
        neg_frame[500:520, 300:900] = gold_bgr
        self.assertIsNone(FruitDetector.detect_trade_window(neg_frame))

    def test_mirror_fruit_excluded_from_pool_and_reachability(self) -> None:
        magnet = _mk("magnet", "Magnet", 340_000_000, 6_000_000, demand=9, trend="Overpaid")
        venom = _mk("venom", "Venom", 100_000_000, 3_000_000, demand=8, trend="Stable")
        mammoth = _mk("mammoth", "Mammoth", 12_000_000, 2_700_000, demand=6, trend="Stable")
        portal = _mk("portal", "Portal", 10_000_000, 1_900_000, demand=7, trend="Stable")

        with tempfile.TemporaryDirectory() as td:
            cat = PriceCatalog(cache_dir=Path(td))
            cat._items = [magnet, venom, mammoth, portal]
            cat._items_by_slug = {it.slug: it for it in cat._items}
            inv = InventoryTracker(Path(td) / "inv.json")
            inv._stock = {"venom": 1, "mammoth": 2, "portal": 3}
            bai = TradeBehaviorAI(Path(td) / "bai.json")
            adv = TradeAdvisor(catalog=cat, inventory=inv, max_slots=4, behavior_ai=bai)

            t_mag = DetectedFruit((800, 200, 80, 80), magnet, 1, confidence=0.95, method="hybrid")
            t_v1 = DetectedFruit((900, 200, 80, 80), venom, 1, confidence=0.95, method="hybrid")
            t_v2 = DetectedFruit((800, 320, 80, 80), venom, 1, confidence=0.95, method="hybrid")
            t_v3 = DetectedFruit((900, 320, 80, 80), venom, 1, confidence=0.95, method="hybrid")
            their_offer = [t_mag, t_v1, t_v2, t_v3]

            # Empty left side: Venom MUST NOT be suggested back to an opponent offering 3x Venom!
            a_empty = adv.advise([], their_offer, mode="physical")
            suggested_slugs = {it.slug for p in a_empty.patterns for it, _ in p.items}
            self.assertNotIn("venom", suggested_slugs)
            # Bag Top-4 excl. Venom = 2*12M + 2*10M = 44M (< 140M which wrongly counted Venom!)
            self.assertIn("44M", a_empty.opponent_intent)
            self.assertIn("Upgrade", a_empty.opponent_intent)

            # Reachability check directly against Magnet or Venom excludes Venom
            reach = adv._compute_target_reachability(
                magnet, mode="physical", your_offer=[], patterns=a_empty.patterns, exclude_slugs={"venom"}
            )
            self.assertIn("44M", reach)
            self.assertNotIn("144M", reach)

            # Placing Venom on left triggers Mirror warning
            y_venom = DetectedFruit((100, 200, 80, 80), venom, 1, confidence=0.95, method="hybrid")
            a_mirror = adv.advise([y_venom], their_offer, mode="physical")
            self.assertTrue(any("Mirror:" in w and "Venom" in w for w in a_mirror.trap_warnings))

    def test_downgrade_trap_flags_small_profit_1_to_4_split(self) -> None:
        kitsune = _mk("kitsune", "Kitsune", 400_000_000, 8_000_000, demand=10, trend="Overpaid")
        leo = _mk("leopard", "Leopard", 150_000_000, 5_000_000, demand=7, trend="Stable")
        dough = _mk("dough", "Dough", 100_000_000, 2_800_000, demand=7, trend="Stable")
        pain = _mk("pain", "Pain", 90_000_000, 2_300_000, demand=3, trend="Declining")
        shadow = _mk("shadow", "Shadow", 80_000_000, 2_900_000, demand=4, trend="Underpaid")

        with tempfile.TemporaryDirectory() as td:
            cat = PriceCatalog(cache_dir=Path(td))
            cat._items = [kitsune, leo, dough, pain, shadow]
            cat._items_by_slug = {it.slug: it for it in cat._items}
            inv = InventoryTracker(Path(td) / "inv.json")
            inv._stock = {"kitsune": 1}
            bai = TradeBehaviorAI(Path(td) / "bai.json")
            adv = TradeAdvisor(catalog=cat, inventory=inv, max_slots=4, behavior_ai=bai)

            y_kit = DetectedFruit((100, 200, 80, 80), kitsune, 1, confidence=0.95, method="hybrid")
            their_4 = [
                DetectedFruit((800, 200, 80, 80), leo, 1, confidence=0.95, method="hybrid"),
                DetectedFruit((900, 200, 80, 80), dough, 1, confidence=0.95, method="hybrid"),
                DetectedFruit((800, 320, 80, 80), pain, 1, confidence=0.95, method="hybrid"),
                DetectedFruit((900, 320, 80, 80), shadow, 1, confidence=0.95, method="hybrid"),
            ]
            # 420M vs 400M (+4.8% profit, splitting 1->4 into weaker/declining fruits)
            res = adv.advise([y_kit], their_4, mode="physical")
            self.assertTrue(any("Downgrade Trap" in w for w in res.trap_warnings))
            self.assertIn("DOWNGRADE TRAP", res.live_ai_verdict)
            self.assertNotIn("ACCEPT WIN", res.live_ai_verdict)

    def test_offline_episode_replay_trainer_learns_and_is_idempotent(self) -> None:
        dough = _mk("dough", "Dough", 100_000_000, 2_800_000, demand=9, trend="Overpaid")
        tiger = _mk("tiger", "Tiger", 88_000_000, 3_000_000, demand=8, trend="Stable")
        sound = _mk("sound", "Sound", 20_000_000, 1_700_000, demand=3, trend="Declining")

        with tempfile.TemporaryDirectory() as td:
            cat = PriceCatalog(cache_dir=Path(td))
            cat._items = [dough, tiger, sound]
            cat._items_by_slug = {it.slug: it for it in cat._items}
            bai = TradeBehaviorAI(Path(td) / "bai.json")
            ep_path = Path(td) / "episodes.jsonl"

            records = []
            for i in range(10):
                records.append({
                    "session_id": f"win_{i}",
                    "duration_sec": 12.0,
                    "outcome": "completed",
                    "peak_your_bfv": 88_000_000,
                    "peak_their_bfv": 100_000_000,
                    "peak_your_offer": [{"slug": "tiger", "qty": 1, "unit_bfv": 88_000_000}],
                    "peak_their_offer": [{"slug": "dough", "qty": 1, "unit_bfv": 100_000_000}],
                    "no_space_fruits": [],
                })
                records.append({
                    "session_id": f"loss_{i}",
                    "duration_sec": 5.0,
                    "outcome": "cancelled",
                    "peak_your_bfv": 20_000_000,
                    "peak_their_bfv": 100_000_000,
                    "peak_your_offer": [{"slug": "sound", "qty": 1, "unit_bfv": 20_000_000}],
                    "peak_their_offer": [{"slug": "dough", "qty": 1, "unit_bfv": 100_000_000}],
                    "no_space_fruits": ["sound"] if i < 2 else [],
                })
            ep_path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

            r1 = bai.train_from_episodes(ep_path, cat)
            self.assertTrue(r1["ok"])
            self.assertEqual(r1["labeled_samples"], 20)
            self.assertEqual(r1["new_sessions"], 20)
            self.assertGreaterEqual(r1["train_accuracy"], 0.75)

            t_det = [DetectedFruit((800, 200, 80, 80), dough, 1, confidence=0.95, method="hybrid")]
            p_clean = bai.predict_offer_accept_prob([(tiger, 1)], profit=12_000_000, their_total=100_000_000, their_offer=t_det)
            p_lowball = bai.predict_offer_accept_prob([(sound, 1)], profit=80_000_000, their_total=100_000_000, their_offer=t_det)
            p_mirror = bai.predict_offer_accept_prob([(dough, 1)], profit=12_000_000, their_total=100_000_000, their_offer=t_det)
            self.assertGreater(p_clean, p_lowball)
            self.assertGreater(p_clean, p_mirror)

            # Second call is idempotent on session counters / no_space_stats
            ns_before = float(bai.no_space_stats.get("sound", {}).get("full", 0.0))
            r2 = bai.train_from_episodes(ep_path, cat)
            self.assertEqual(r2["new_sessions"], 0)
            self.assertEqual(float(bai.no_space_stats.get("sound", {}).get("full", 0.0)), ns_before)

    def test_two_step_negotiation_plan_for_calc_strict_and_conceding(self) -> None:
        ctrl = _mk("control", "Control", 100_000_000, 3_200_000, demand=9, trend="Overpaid")
        tiger = _mk("tiger", "Tiger", 80_000_000, 3_000_000, demand=8, trend="Stable")
        dough = _mk("dough", "Dough", 30_000_000, 2_800_000, demand=9, trend="Stable")
        pain = _mk("pain", "Pain", 11_000_000, 2_300_000, demand=4, trend="Stable")
        shadow = _mk("shadow", "Shadow", 6_500_000, 2_900_000, demand=5, trend="Stable")
        buddha = _mk("buddha", "Buddha", 10_000_000, 1_200_000, demand=8, trend="Stable")

        with tempfile.TemporaryDirectory() as td:
            cat = PriceCatalog(cache_dir=Path(td))
            cat._items = [ctrl, tiger, dough, pain, shadow, buddha]
            cat._items_by_slug = {it.slug: it for it in cat._items}
            inv = InventoryTracker(Path(td) / "inv.json")
            inv._stock = {"tiger": 1, "dough": 1, "pain": 1, "shadow": 1, "buddha": 2}
            bai = TradeBehaviorAI(Path(td) / "bai.json")
            adv = TradeAdvisor(catalog=cat, inventory=inv, max_slots=4, behavior_ai=bai)

            t_ctrl = DetectedFruit((800, 200, 80, 80), ctrl, 1, confidence=0.95, method="hybrid")
            t_tiger = DetectedFruit((800, 200, 80, 80), tiger, 1, confidence=0.95, method="hybrid")
            t_dough = DetectedFruit((900, 200, 80, 80), dough, 1, confidence=0.95, method="hybrid")
            y_pain = DetectedFruit((100, 200, 80, 80), pain, 1, confidence=0.95, method="hybrid")
            y_shadow = DetectedFruit((200, 200, 80, 80), shadow, 1, confidence=0.95, method="hybrid")

            clk = [100.0]
            with patch("bfv.behavior_ai.time.monotonic", side_effect=lambda: clk[0]):
                # CALC_STRICT: paused >= 6.5s after your change -> bump plan
                clk[0] = 100.0
                bai.observe_trade_tick([], [t_ctrl], mode="physical", beli_ok=True, their_ready=False)
                clk[0] = 101.0
                bai.observe_trade_tick([y_pain], [t_ctrl], mode="physical", beli_ok=True, their_ready=False)
                clk[0] = 108.5
                bai.observe_trade_tick([y_pain], [t_ctrl], mode="physical", beli_ok=True, their_ready=False)
                a_calc = adv.advise([y_pain], [t_ctrl], mode="physical")
                if len(a_calc.patterns) >= 2 and any(
                    p.resulting_your_total > a_calc.patterns[0].resulting_your_total for p in a_calc.patterns[1:]
                ):
                    self.assertIn("bump to", a_calc.negotiation_plan)
                bai.finalize_session(outcome="")

                # CONCEDING: added dough -> HOLD FIRM
                clk[0] = 200.0
                bai.observe_trade_tick([y_pain, y_shadow], [t_tiger], mode="physical", beli_ok=True, their_ready=False)
                clk[0] = 202.0
                bai.observe_trade_tick([y_pain, y_shadow], [t_tiger, t_dough], mode="physical", beli_ok=True, their_ready=False)
                a_conc = adv.advise([y_pain, y_shadow], [t_tiger, t_dough], mode="physical")
                self.assertIn("HOLD FIRM", a_conc.negotiation_plan)
                bai.finalize_session(outcome="")

    def test_self_healing_inventory_floor_from_trade_offer(self) -> None:
        venom = _mk("venom", "Venom", 100_000_000, 3_000_000, demand=8)
        portal = _mk("portal", "Portal", 10_000_000, 1_900_000, demand=7)
        with tempfile.TemporaryDirectory() as td:
            inv = InventoryTracker(Path(td) / "inv.json")
            inv._stock = {"portal": 5}
            y_list = [
                DetectedFruit((100, 200, 80, 80), venom, 2, confidence=0.95, method="hybrid"),
                DetectedFruit((200, 200, 80, 80), portal, 1, confidence=0.92, method="ocr"),
                DetectedFruit((300, 200, 80, 80), venom, 1, confidence=0.60, method="template"),  # low conf ignored
            ]
            changed = inv.ensure_at_least_from_trade_offer(y_list)
            self.assertTrue(changed)
            self.assertEqual(inv.snapshot_stock().get("venom"), 2)
            self.assertEqual(inv.snapshot_stock().get("portal"), 5)  # never shrinks existing higher stock
            self.assertFalse(inv.ensure_at_least_from_trade_offer(y_list))

    def test_smart_picker_grid_rank_top_of_bag_and_duplicate_skip(self) -> None:
        # Realistic 10-fruit bag ordered by Beli desc
        kit = _mk("kitsune", "Kitsune", 480_000_000, 8_000_000)
        yeti = _mk("yeti", "Yeti", 140_000_000, 5_000_000)
        ctrl = _mk("control", "Control", 40_000_000, 3_200_000)
        gas = _mk("gas", "Gas", 65_000_000, 3_200_000)
        venom = _mk("venom", "Venom", 100_000_000, 3_000_000)
        dough = _mk("dough", "Dough", 30_000_000, 2_800_000)
        trex = _mk("t-rex", "T-Rex", 20_000_000, 2_700_000)
        mam = _mk("mammoth", "Mammoth", 10_000_000, 2_700_000)
        portal = _mk("portal", "Portal", 10_000_000, 1_900_000)
        buddha = _mk("buddha", "Buddha", 10_000_000, 1_200_000)
        flame = _mk("flame", "Flame", 1_000_000, 250_000)
        cat = [flame, buddha, portal, mam, trex, dough, venom, gas, ctrl, yeti, kit]
        owned = {it.slug: 2 for it in cat}

        ranks = estimate_bag_grid_ranks(cat, owned)
        self.assertEqual(ranks["kitsune"][0], 1)
        self.assertEqual(ranks["flame"][0], 11)

        # Input puts bottom fruits (2x Buddha #10, Flame #11) + Top fruit (Kitsune #1)
        steps, need_n, naive_n = optimize_fill_steps(
            [(buddha, 2), (flame, 1), (kit, 1)],
            catalog_items=cat,
            owned_stock=owned,
            smart_key=True,
        )
        self.assertEqual(naive_n, 4)
        self.assertEqual(need_n, 2)  # Kitsune (TOP) + 2nd Buddha (SAME_TILE) skip Ctrl+V!
        # Step 1 reordered to Kitsune (TOP #1 -> 0 Ctrl+V, 0 Scroll!)
        self.assertEqual(steps[0].item.slug, "kitsune")
        self.assertTrue(steps[0].skip_search)
        self.assertEqual(steps[0].skip_reason, "TOP_OF_BAG")
        # Duplicate Buddhas grouped adjacent with 2nd skipping Ctrl+V
        b_steps = [s for s in steps if s.item.slug == "buddha"]
        self.assertEqual(len(b_steps), 2)
        self.assertFalse(b_steps[0].skip_search)
        self.assertTrue(b_steps[1].skip_search)
        self.assertEqual(b_steps[1].skip_reason, "SAME_TILE")

        pat = TradePattern(
            tag="AI OPT",
            items=[(buddha, 2), (flame, 1), (kit, 1)],
            add_value=501_000_000,
            resulting_your_total=501_000_000,
            their_total=520_000_000,
            profit=19_000_000,
            profit_pct=3.6,
        )
        fq = TradeFillQueue()
        with patch("bfv.search_helper.copy_to_clipboard"):
            msg = fq.activate(0, pat, [], catalog_items=cat, owned_stock=owned)
            snap = fq.snapshot()
            self.assertEqual(snap.searches_needed, 2)
            self.assertEqual(snap.naive_searches, 4)
            self.assertEqual(snap.searches_saved, 2)
            self.assertIn("NO Ctrl+V", msg)

    def test_smart_picker_shared_query_and_self_learning_scroll_ai(self) -> None:
        # 8 higher-beli fruits so Light & Lightning sit past Top-6 in the bag
        top_filler = [
            _mk(f"top-{i}", f"Top{i}", 50_000_000, 9_000_000 - i * 100_000)
            for i in range(8)
        ]
        lightning = _mk("lightning", "Lightning", 25_000_000, 2_100_000)
        light = _mk("light", "Light", 1_000_000, 650_000)
        mam = _mk("mammoth", "Mammoth", 10_000_000, 2_700_000)
        cat = top_filler + [mam, lightning, light]
        owned = {it.slug: 1 for it in cat}

        # Shared query 'light' covers both Lightning + Light in 1 search!
        steps, need_n, naive_n = optimize_fill_steps(
            [(lightning, 1), (light, 1)],
            catalog_items=cat,
            owned_stock=owned,
            smart_key=True,
        )
        self.assertEqual(naive_n, 2)
        self.assertEqual(need_n, 1)
        self.assertEqual(steps[0].search_text, "light")
        self.assertFalse(steps[0].skip_search)
        self.assertEqual(steps[1].search_text, "light")
        self.assertTrue(steps[1].skip_search)
        self.assertEqual(steps[1].skip_reason, "SHARED_QUERY")

        # Self-learning scroll AI: if user scrolled on a short key, AI promotes future searches to full name
        with tempfile.TemporaryDirectory() as td:
            pai = PickerSearchAI(Path(td) / "picker_ai.json")
            fq = TradeFillQueue(picker_ai=pai)
            pat = TradePattern(
                tag="AI LEARN",
                items=[(mam, 1)],
                add_value=10_000_000,
                resulting_your_total=10_000_000,
                their_total=15_000_000,
                profit=5_000_000,
                profit_pct=33.0,
            )
            with patch("bfv.search_helper.copy_to_clipboard"):
                fq.activate(0, pat, [], catalog_items=cat, owned_stock=owned, smart_key=True)
                self.assertEqual(fq.snapshot().next_step.search_text, "mam")
                # User scrolls during search before finally placing Mammoth
                fq.sync_with_offer([], picker_open=True, live_your_beli=0, picker_scrolling=True)
                fq.sync_with_offer([], picker_open=True, live_your_beli=2_700_000, picker_scrolling=False)

            self.assertTrue(pai.should_avoid_short("mammoth"))
            s_after, _, _ = optimize_fill_steps([(mam, 1)], catalog_items=cat, owned_stock=owned, smart_key=True, picker_ai=pai)
            self.assertEqual(s_after[0].search_text, "mammoth")
            self.assertEqual(pai.summary_metrics().get("scroll_incidents"), 1)


if __name__ == "__main__":
    unittest.main()
