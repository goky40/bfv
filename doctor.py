"""
BFV Health Doctor & Regression Self-Test (`doctor.py` / `doctor.bat`)
Run anytime to inspect program stability, ML accuracy, latency, layout jumps,
caught errors (`logs/errors.jsonl`), and optionally auto-repair (`--fix`).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path

import numpy as np

from bfv.advisor import InventoryTracker, TradeAdvisor, TradePattern, _is_limited_skin, evaluate_trade
from bfv.config import load_config
from bfv.diagnostics import rotate_file_if_large
from bfv.ml_model import FruitMLClassifier, QuantityMLClassifier, TradeSlotMLClassifier
from bfv.models import (
    CashBenchmark,
    DetectedFruit,
    FrameAnalysis,
    FruitItem,
    audit_cash_deal,
    compute_cash_valuation,
    select_live_trade_offer,
)
from bfv.detector import DetectionStabilizer, FruitDetector
from bfv.scraper import PriceCatalog
from bfv.search_helper import (
    TradeFillQueue, _full_picker_query, _item_trade_beli, compute_search_plan,
    search_query_for_item, stock_excluding_offer,
)
from bfv.trade_ledger import AntiSwapGuard, TradeCompletionTracker, TradeLedger


def _ok(msg: str) -> None:
    print(f"  [OK]   {msg}")


def _warn(msg: str) -> None:
    print(f"  [WARN] {msg}")


def _fail(msg: str) -> None:
    print(f"  [FAIL] {msg}")


def run_doctor(base_dir: Path, auto_fix: bool = False) -> int:
    print("=" * 68)
    print("  BFV Overlay — Health Doctor & Future-Error Diagnostics")
    print("=" * 68)
    failures = 0
    warnings = 0

    # 1) Config validation
    print("\n[1/7] Configuration (config.json)")
    try:
        cfg = load_config(base_dir / "config.json")
        _ok(
            f"Loaded config.json | fps={cfg.fps} | schedule={cfg.price_refresh_schedule} "
            f"| chat_enabled={cfg.chat_enabled} | mode={cfg.default_price_mode}"
        )
    except Exception as e:
        _fail(f"Config error: {e}")
        failures += 1
        return 1

    # 2) Catalog & Icons integrity
    print("\n[2/7] Price Catalog & Fruit Icons")
    cache_dir = base_dir / "cache"
    cat = PriceCatalog(cache_dir)
    cat.load_cache()
    items = cat.all_items()
    icons_dir = cache_dir / "icons"
    missing_icons = [it.slug for it in items if not (icons_dir / f"{it.slug}.png").exists()]
    if len(items) >= 80:
        _ok(f"Catalog loaded: {len(items)} items ({cat.status_text})")
    else:
        _warn(f"Low catalog item count: {len(items)} (press F9 in app to refresh)")
        warnings += 1
    if not missing_icons:
        _ok(f"All {len(items)} fruit icons present in cache/icons/")
    else:
        _warn(f"{len(missing_icons)} missing icon PNGs: {missing_icons[:6]}")
        warnings += 1

    # 3) ML Models & Self-Audit Report
    print("\n[3/7] ML Models & Latest Self-Audit")
    f_ml = FruitMLClassifier(cache_dir / "fruit_ml_model.npz")
    t_ml = TradeSlotMLClassifier(cache_dir / "trade_ml_model.npz")
    q_ml = QuantityMLClassifier(cache_dir / "qty_ml_model.npz")
    for name, m, p in [
        ("FruitML", f_ml, cache_dir / "fruit_ml_model.npz"),
        ("TradeSlotML", t_ml, cache_dir / "trade_ml_model.npz"),
        ("QuantityML", q_ml, cache_dir / "qty_ml_model.npz"),
    ]:
        if m.is_loaded:
            age_min = (time.time() - p.stat().st_mtime) / 60.0
            _ok(f"{name:12s} loaded ({p.stat().st_size // 1024} KB, trained {age_min:.0f}m ago)")
        else:
            _fail(f"{name:12s} NOT loaded! Run train_ml.bat or press F4.")
            failures += 1

    audit_path = cache_dir / "ml_audit_report.json"
    if audit_path.exists():
        try:
            rep = json.loads(audit_path.read_text(encoding="utf-8"))
            af = rep.get("after", {})
            _ok(
                f"Last Self-Audit: Fruits={af.get('fruits',{}).get('acc','?')}% "
                f"| Trade={af.get('trade',{}).get('acc','?')}% "
                f"| Qty={af.get('qty',{}).get('acc','?')}% "
                f"(in-sample; fixed {rep.get('mistakes_fixed', 0)} mistakes)"
            )
            holdout_parts = []
            for model_name in ("fruits", "trade", "qty"):
                model_result = af.get(model_name, {})
                holdout = model_result.get("holdout", {})
                if holdout.get("available"):
                    holdout_parts.append(f"{model_name}={holdout.get('acc', '?')}% (n={holdout.get('total', 0)})")
                else:
                    holdout_parts.append(f"{model_name}=unavailable ({holdout.get('reason', 'not recorded')})")
            _ok(f"Holdout (deterministic, seed={rep.get('holdout_seed', '?')}): " + " | ".join(holdout_parts))
        except Exception as e:
            _warn(f"Could not parse ml_audit_report.json: {e}")
            warnings += 1

    from bfv.behavior_ai import TradeBehaviorAI
    from bfv.trade_flight_recorder import TradeFlightRecorder
    delta = TradeFlightRecorder._offer_delta(
        (("apple", 2), ("buddha", 1)),
        (("apple", 1), ("dough", 1)),
        [
            {"slug": "apple", "qty": 2, "unit_bfv": 100, "confidence": 0.91, "method": "ocr"},
            {"slug": "buddha", "qty": 1, "unit_bfv": 200, "confidence": 0.95, "method": "hybrid"},
        ],
        [
            {"slug": "apple", "qty": 1, "unit_bfv": 100, "confidence": 0.92, "method": "ocr"},
            {"slug": "dough", "qty": 1, "unit_bfv": 300, "confidence": 0.88, "method": "trade-ml"},
        ],
    )
    assert [(x["action"], x["slug"], x["qty"]) for x in delta] == [
        ("REMOVE", "apple", 1), ("REMOVE", "buddha", 1), ("ADD", "dough", 1)
    ]
    assert delta[-1]["confidence"] == 0.88 and delta[-1]["method"] == "trade-ml"
    _ok("Trade event delta: add/remove/quantity plus detector evidence")
    tracker = TradeCompletionTracker()
    tracker._armed_your = [DetectedFruit((0, 0, 1, 1), FruitItem("apple", "Apple", physical_value=100), 1, 0.9, "ocr")]
    tracker._armed_their = [DetectedFruit((0, 0, 1, 1), FruitItem("dough", "Dough", physical_value=200), 1, 0.9, "ocr")]
    tracker._watch_until = time.monotonic() + 6.0
    old_deadline = tracker._watch_until
    assert tracker.extend_watch_if_armed(False, True)
    assert tracker._watch_until > old_deadline and tracker._watch_until >= time.monotonic() + 19.9
    _ok("Trade completion watch extends during Ready uncertainty only when armed")
    assert FruitItem("x", "X", trend="Declining").is_weak()
    assert FruitItem("x", "X", trend="Lowering").is_weak()
    _ok("Weak trend recognizes Declining and Lowering")
    handoff = TradeFlightRecorder.render_latest_diagnostics({
        "time": "2026-12-07 12:00:00",
        "outcome": "cancelled",
        "duration_sec": 4.0,
        "account": "PRIVATE_ACCOUNT_MARKER",
        "keyframes": ["private-frame.jpg"],
        "peak_your_bfv": 100,
        "peak_their_bfv": 200,
        "events": [{
            "t": 1.0,
            "ev": "THEIR_OFFER_CHANGED",
            "changes": delta,
        }],
    })
    assert "REMOVE" in handoff and "Confidence" in handoff
    assert "PRIVATE_ACCOUNT_MARKER" not in handoff and "private-frame.jpg" not in handoff
    _ok("Trade AI handoff: event details included; account/frame identifiers excluded")
    beh_ai = TradeBehaviorAI(cache_dir / "trade_behavior_ai.json")
    fl_rec = TradeFlightRecorder(base_dir, enabled=cfg.record_trade_dataset)
    fl_rec.stop()
    _ok(f"BehaviorAI   ready ({beh_ai.status_summary()})")
    _ok(f"DatasetRec   ready ({fl_rec.dataset_stats_summary()})")

    # 4) Card Memory & Inventory Sanity
    print("\n[4/7] Card Memory & Saved Inventory")
    mem_path = cache_dir / "card_memory.npz"
    if mem_path.exists():
        try:
            d = np.load(mem_path, allow_pickle=False)
            slugs = list(d["slugs"])
            feats = d["card_feats"]
            has_nan = bool(np.isnan(feats).any())
            invalid = [s for s in slugs if cat.get_by_slug(str(s)) is None]
            if has_nan or invalid:
                _warn(f"card_memory.npz has issues: nan={has_nan}, invalid_slugs={len(invalid)}")
                warnings += 1
                if auto_fix and mem_path.exists():
                    mem_path.unlink()
                    _ok("Auto-fixed: cleared corrupted card_memory.npz (will relearn cleanly)")
            else:
                _ok(f"card_memory.npz healthy: {len(slugs)} learned cards, 0 NaNs, 0 invalid slugs")
        except Exception as e:
            _warn(f"card_memory.npz unreadable: {e}")
            warnings += 1
    else:
        _ok("card_memory.npz not created yet (normal on fresh install)")

    inv = InventoryTracker(cache_dir / "my_inventory.json")
    stock = inv.snapshot_stock()
    bad_inv = [s for s in stock if cat.get_by_slug(s) is None]
    skins = [s for s in stock if (cat.get_by_slug(s) and cat.get_by_slug(s).category == "Limiteds")]
    if bad_inv:
        _warn(f"my_inventory.json has unknown slugs: {bad_inv}")
        warnings += 1
    else:
        _ok(
            f"my_inventory.json: {len(stock)} fruit types ({sum(stock.values())} total units) "
            f"| Limited skins: {len(skins)} ({', '.join(skins[:6])})"
        )

    acc_dir = cache_dir / "accounts"
    if acc_dir.exists():
        for bag_p in sorted(acc_dir.glob("inv_*.json")):
            a_inv = InventoryTracker(bag_p)
            a_stock = a_inv.snapshot_stock()
            a_bad = [s for s in a_stock if cat.get_by_slug(s) is None]
            u_lbl = a_inv.account_meta.get("username") or bag_p.stem
            if a_bad:
                _warn(f"{bag_p.name} (@{u_lbl}) has unknown slugs: {a_bad}")
                warnings += 1
            else:
                _ok(
                    f"Account @{u_lbl} ({bag_p.name}): {len(a_stock)} fruit types "
                    f"({sum(a_stock.values())} total units)"
                )

    # 5) Runtime Health, Latency & Overlay Stability Logs
    print("\n[5/7] Runtime Latency, Overlay Jumps & Error Log")
    trace_p = base_dir / "trace.log"
    if trace_p.exists():
        ms_vals = []
        for ln in trace_p.read_text(encoding="utf-8", errors="ignore").splitlines():
            m = re.search(r"ms=([0-9.]+)", ln)
            if m:
                v = float(m.group(1))
                if v > 0:
                    ms_vals.append(v)
        if ms_vals:
            arr = np.array(ms_vals)
            p50, p95, mx = np.percentile(arr, 50), np.percentile(arr, 95), float(arr.max())
            msg = f"trace.log ({len(arr)} frames): p50={p50:.1f}ms | p95={p95:.1f}ms | max={mx:.1f}ms"
            if p95 > 400.0:
                _warn(msg + " (high p95 — check background load)")
                warnings += 1
            else:
                _ok(msg)
        if auto_fix and rotate_file_if_large(trace_p, max_bytes=4 * 1024 * 1024):
            _ok("Rotated oversized trace.log")

    ev_p = base_dir / "overlay_events.jsonl"
    if ev_p.exists():
        evc = Counter()
        for ln in ev_p.read_text(encoding="utf-8", errors="ignore").splitlines():
            try:
                evc[json.loads(ln).get("event", "")] += 1
            except Exception:
                pass
        ov = evc.get("LAYOUT_OVERLAP", 0)
        jm = evc.get("HUD_RESIZE_OR_JUMP", 0) + evc.get("ADVISOR_RESIZE_OR_JUMP", 0)
        if ov > 0:
            _warn(f"overlay_events.jsonl: {ov} layout overlaps, {jm} HUD/Advisor jumps")
            warnings += 1
        else:
            _ok(f"overlay_events.jsonl: 0 overlaps, {jm} jumps, {evc.get('REPAINT', 0)} repaints")

    err_p = base_dir / "logs" / "errors.jsonl"
    if err_p.exists():
        errs = [
            json.loads(ln)
            for ln in err_p.read_text(encoding="utf-8", errors="ignore").splitlines()
            if ln.strip()
        ]
        if errs:
            _warn(f"logs/errors.jsonl has {len(errs)} logged exception(s); latest:")
            for e in errs[-3:]:
                print(f"         [{e.get('ts')}] {e.get('component')} -> {e.get('type')}: {e.get('message')}")
            warnings += 1
        else:
            _ok("logs/errors.jsonl: 0 runtime exceptions recorded")
    else:
        _ok("logs/errors.jsonl: clean (no runtime exceptions yet)")

    la_sum_p = cache_dir / "logic_audit_summary.json"
    la_log_p = base_dir / "logs" / "logic_audit.jsonl"
    if la_sum_p.exists():
        try:
            las = json.loads(la_sum_p.read_text(encoding="utf-8"))
            _ok(
                f"LogicAuditor: {las.get('ticks_audited', 0)} ticks verified | "
                f"guards_fixed={las.get('guards_triggered', 0)} | "
                f"suspicious_logged={las.get('suspicious_logged', 0)}"
            )
        except Exception:
            pass
    if la_log_p.exists():
        la_lines = [
            json.loads(ln)
            for ln in la_log_p.read_text(encoding="utf-8", errors="ignore").splitlines()
            if ln.strip()
        ]
        if la_lines:
            _warn(f"logs/logic_audit.jsonl has {len(la_lines)} suspicious/guarded case(s) for review:")
            for r in la_lines[-3:]:
                print(f"         [{r.get('ts')}] {r.get('code')} ({r.get('severity')}): {r.get('detail')}")
            warnings += 1
        else:
            _ok("logs/logic_audit.jsonl: 0 logic anomalies (100% clean)")
    else:
        _ok("logs/logic_audit.jsonl: clean (0 logic anomalies)")

    # 6) Automated Core Regression Tests (Advisor, Beli 40%/90%/100%, Storage Cap, FillQueue)
    print("\n[6/7] Core Regression Smoke Tests")
    try:
        mk = lambda s: DetectedFruit(
            item=cat.get_by_slug(s), bbox=(0, 0, 100, 100), confidence=0.98, method="ocr", quantity=1
        )
        # Live Ready-state offer changes must replace stale snapshots; only an obscured
        # Ready frame may retain the prior offer, while a non-Ready empty offer means removal.
        last_offer = [mk("dough")]
        changed_offer = [mk("control")]
        assert select_live_trade_offer(changed_offer, last_offer, preserve_if_empty=True) == changed_offer
        assert select_live_trade_offer([], last_offer, preserve_if_empty=True) == last_offer
        assert select_live_trade_offer([], last_offer, preserve_if_empty=False) == []
        # Beli caps (40% standard fruits; 100% Special skins & Gamepasses per live Blox Fruits UI)
        assert evaluate_trade([mk("gravity")], [mk("control")], "physical").beli_limit_pct == 40.0
        assert evaluate_trade([mk("hellfire-gas")], [mk("pain")], "physical").beli_limit_pct == 100.0
        assert evaluate_trade([mk("2x-mastery")], [mk("gravity")], "physical").beli_limit_pct == 100.0
        assert evaluate_trade([mk("scarlet-ghost"), mk("topaz-diamond")], [mk("dough")], "physical").beli_limit_pct == 100.0

        # Chat OFF mode: no ask_them, opening offers work, blocked_slugs & cap=1 respected
        adv = TradeAdvisor(cat, inv, chat_enabled=False)
        a_open = adv.advise([], [], "physical")
        assert all(p.direction != "ask_them" for p in a_open.patterns)
        a_cap = adv.advise([mk("gravity")], [mk("t-rex")], "physical", blocked_slugs={"phoenix"}, receiver_capacity=1)
        for p in a_cap.patterns:
            for it, cnt in p.items:
                assert it.slug not in {"phoenix", "gravity"} and cnt <= 1

        # Smart collision-free Search abbreviations & FillQueue off-script detection
        all_cat = cat.all_items()
        q_hf = search_query_for_item(cat.get_by_slug("hellfire-gas"), catalog_items=all_cat)
        q_wd = search_query_for_item(cat.get_by_slug("west-dragon"), catalog_items=all_cat)
        q_qk = search_query_for_item(cat.get_by_slug("quake"), catalog_items=all_cat)
        q_lt = search_query_for_item(cat.get_by_slug("lightning"), catalog_items=all_cat)
        q_light, hint_light = compute_search_plan(cat.get_by_slug("light"), catalog_items=all_cat)
        q_lt_owned_light, hint_no_unowned_skins = compute_search_plan(
            cat.get_by_slug("lightning"), catalog_items=all_cat, owned_stock={"light": 1}
        )
        _, hint_owned_collision = compute_search_plan(
            cat.get_by_slug("light"), catalog_items=all_cat, owned_stock={"lightning": 1}
        )
        assert q_hf == "hellfire"
        assert q_wd in "dragon (west)" and q_wd not in "dragon (east)"
        assert q_qk in "quake" and q_qk not in "rose quartz diamond"
        assert q_lt in "lightning" and q_lt not in "light"
        assert q_light in "light" and "Lightning" in hint_light and "tile #" not in hint_light.lower()
        assert q_lt_owned_light == "lightning" and hint_no_unowned_skins == ""
        assert "Light" in hint_owned_collision and "Lightning" in hint_owned_collision
        q_mam_with_magma, hint_mam_magma = compute_search_plan(
            cat.get_by_slug("mammoth"), catalog_items=all_cat, owned_stock={"magma": 1}
        )
        q_mam_no_magma, hint_mam_clean = compute_search_plan(
            cat.get_by_slug("mammoth"), catalog_items=all_cat, owned_stock={"dough": 1}
        )
        assert q_mam_with_magma == "mammoth" and hint_mam_magma == ""
        assert q_mam_no_magma == "mammoth" and hint_mam_clean == ""
    except Exception as e:
        _fail(f"Core regression test failed: {e}")
        failures += 1

    # 7) Per-Account Economy Module
    print("\n[7/7] Per-Account Economy Module (bfv/economy.py)")
    try:
        from bfv.economy import EconomyProfileStore, compute_account_economy_summary
        store = EconomyProfileStore(cache_dir / "accounts", "doctor_test_uid")
        store.set_overrides({"anchor_price_egp": 95.0})
        store.set_targets(["kitsune"], ["dragon"], "kitsune")
        stock_test = {"kitsune": 1, "dragon": 2}
        basis = store.capture_baseline(stock_test, cat, "physical", "estimated_first_scan")
        summary = compute_account_economy_summary(stock_test, [], store.data, cat, "physical", CashBenchmark(kitsune_bfv=100_000_000))
        if summary["current_inventory_bfv"] > 0 and summary["baseline_status"] == "estimated":
            _ok(f"Economy summary computed successfully (Inventory BFV: {summary['current_inventory_bfv']})")
        else:
            _fail("Economy summary computation returned invalid total")
            failures += 1

        # Existing offered copies are baseline, not newly-added queue progress;
        # repeated requested copies must be verified one at a time.
        import bfv.search_helper as search_helper_module
        original_clipboard = search_helper_module.copy_to_clipboard
        search_helper_module.copy_to_clipboard = lambda _text: True
        try:
            repeated = TradePattern(
                tag="TEST", items=[(cat.get_by_slug("control"), 2)], add_value=0,
                resulting_your_total=0, their_total=0, profit=0, profit_pct=0.0,
            )
            baseline_offer = [mk("control")]
            repeated_queue = TradeFillQueue()
            repeated_queue.activate(0, repeated, baseline_offer, catalog_items=all_cat)
            assert repeated_queue.snapshot().placed_count == 0
            one_added = [mk("control"), mk("control")]
            repeated_queue.sync_with_offer(one_added)
            one_snapshot = repeated_queue.snapshot()
            assert one_snapshot.placed_count == 1 and one_snapshot.total_count == 2
            assert one_snapshot.next_step is not None
            repeated_queue.sync_with_offer([mk("control"), mk("control"), mk("control")])
            two_snapshot = repeated_queue.snapshot()
            assert two_snapshot.done and two_snapshot.placed_count == 2
        finally:
            search_helper_module.copy_to_clipboard = original_clipboard

        # Detection stabilization must preserve picker metadata consumed by bag-sync logic.
        raw_picker = FrameAnalysis(
            active_tab="trade",
            trade_box=(10, 10, 200, 100),
            left_picker_open=True,
            picker_empty_results=True,
            picker_query_text="quake",
        )
        stable_picker = DetectionStabilizer().update(np.zeros((120, 320, 3), dtype=np.uint8), raw_picker)
        assert stable_picker.picker_empty_results is True
        assert stable_picker.picker_query_text == "quake"
        assert stable_picker.left_picker_open is True
        fq = TradeFillQueue()
        a_ctrl = adv.advise([], [mk("control")], "physical")
        if a_ctrl.patterns:
            fq.activate(0, a_ctrl.patterns[0], [])
            p_slugs = {it.slug for it, _ in a_ctrl.patterns[0].items}
            off_slug = next(s for s in ("rocket", "spin", "kitsune", "west-dragon") if s not in p_slugs)
            assert fq.is_off_script([mk(off_slug)]) is True
        # Focused Scam Shield (ONLY when opponent is Ready! on a way-off unequal value!)
        guard = AntiSwapGuard()
        assert not guard.update([mk("dough")], [mk("love")], "physical", their_ready=False).active
        sh = guard.update([mk("dough")], [mk("love")], "physical", their_ready=True)
        assert sh.active and sh.level == "SCAM_READY"
        assert not guard.update([mk("dough")], [mk("control")], "physical", their_ready=True).active

        # Message-Confirmed Trade Completion Tracker (NEVER logs without 'completed' message!)
        comp = TradeCompletionTracker()
        comp.observe_in_trade([mk("gravity")], [mk("t-rex")], True, True, True)
        comp.on_trade_closed()
        assert comp.is_watching_outcome() is True
        assert comp.confirm_from_message("") is None
        assert comp.confirm_from_message("completed") is not None

        # Low-profit 5/8h slot warning + Multi-Step Trade Ladder
        a_low = adv.advise([], [mk("love")], "physical")
        assert bool(a_low.worth_warning)
        ladder = adv.suggest_trade_ladder("physical", max_steps=3)
        assert len(ladder) >= 2 and all(p.beli_ok and p.profit > 0 for p in ladder)

        # Kitsune-anchored Cash Pricing (EGP / USDT) & Bundle Isolation Audit
        bench = CashBenchmark(kitsune_bfv=400_000_000, anchor_price_egp=95.0, usdt_to_egp=55.0)
        cv_half = compute_cash_valuation(200_000_000, bench)
        assert abs(cv_half.anchor_units - 0.5) < 1e-6
        assert abs(cv_half.fair_egp - 47.5) < 1e-6
        assert abs(cv_half.fair_usdt - (47.5 / 55.0)) < 1e-6
        it_kit = FruitItem(slug="kitsune", name="Kitsune", physical_value=400_000_000, trend="Doing Well", demand=10)
        it_drop = FruitItem(slug="yeti", name="Yeti", physical_value=200_000_000, trend="Declining", demand=6)
        audit = audit_cash_deal([(it_kit, 1, "physical"), (it_drop, 1, "physical")], 130.0, "EGP", bench)
        assert audit.has_kitsune_isolation is True
        assert abs(audit.remainder_paid_egp - 35.0) < 1e-6
        assert abs(audit.remainder_fair_egp - 47.5) < 1e-6
        assert audit.expected_net_profit_egp < audit.gross_profit_egp  # Declining penalty applied

        # Patch 2: one-page Treasure scan evidence, deterministic text matching, and stock exclusion.
        scroll_frame = np.zeros((320, 320, 3), dtype=np.uint8)
        assert FruitDetector._detect_treasure_scroll_pos(scroll_frame, (0, 0, 320, 320), 2) == "single_page"
        assert FruitDetector._detect_treasure_scroll_pos(scroll_frame, (0, 0, 320, 320), 9) == ""
        detector_probe = object.__new__(FruitDetector)
        detector_probe._lock = threading.RLock()
        probe_items = [
            FruitItem("light", "Light", aliases=["light"], physical_value=1),
            FruitItem("lightning", "Lightning", aliases=["lightning"], physical_value=1),
        ]
        detector_probe._alias_candidates = {it.aliases[0]: [it] for it in probe_items}
        detector_probe._alias_map = {it.aliases[0]: it for it in probe_items}
        detector_probe._alias_choices = sorted(detector_probe._alias_candidates)
        assert detector_probe._match_text_to_item("light")[0].slug == "light"
        assert detector_probe._match_text_to_item("ligh")[0] is None
        offer_copy = DetectedFruit((0, 0, 1, 1), probe_items[0], 1, 1.0, "ocr")
        assert stock_excluding_offer({"light": 1, "lightning": 2}, [offer_copy]) == {"lightning": 2}
        _ok("Treasure single-page evidence, deterministic match ambiguity, and offered-stock exclusion")

        # Patch 2: valuation mode compatibility and non-destructive corrupt/O-C status semantics.
        physical_only = FruitItem("fruit", "Fruit", category="Fruits", physical_value=100)
        pass_only = FruitItem("pass", "Pass", category="Gamepasses", physical_value=100)
        limited_only = FruitItem("limited", "Limited", category="Limiteds", physical_value=100)
        assert physical_only.value_for_mode("perm") == 0
        assert pass_only.value_for_mode("perm") == limited_only.value_for_mode("perm") == 100
        assert FruitItem.from_dict({"slug": "x", "name": "X", "physical_str": "O/C"}).valuation_status == "offer_only"
        _ok("Perm valuation avoids fruit fallback and preserves single-price Gamepasses/Limiteds")

        # Patch 2.1: Skins are a distinct catalog category even when their rarity is Mythical.
        skin = FruitItem(
            "hellfire-gas", "Hellfire Gas", category="Skins", rarity="Mythical",
            physical_value=130_000_000, beli_price=1_000_000,
        )
        assert skin.value_for_mode("perm") == 130_000_000
        assert _is_limited_skin(skin)
        assert _item_trade_beli(skin) == 0
        assert _full_picker_query(skin) == "hellfire"
        _ok("Skins category keeps perm value, special-item trade rules, and full picker query")

        # Patch 2: reconciliation, temporal price history, ledger snapshots, mode accounting and failed-write safety.
        with tempfile.TemporaryDirectory(prefix="bfv-doctor-patch2-") as temp_dir:
            temp_root = Path(temp_dir)
            tiny_inv = InventoryTracker(temp_root / "tiny_inventory.json")
            tiny_inv._stock = {"light": 1, "lightning": 1}
            tiny_inv.save()
            assert tiny_inv.reconcile_full_sweep({"light": 1}, min_distinct=1) == 1
            assert tiny_inv.snapshot_stock() == {"light": 1}

            history_cat = PriceCatalog(temp_root / "catalog")
            history_cat._append_price_history([physical_only], 1_798_000_000.0, {})
            assert (temp_root / "catalog" / "price_history.jsonl").exists()

            trade_file = temp_root / "trade_history.jsonl"
            ledger_probe = TradeLedger(trade_file)
            apple = FruitItem("apple", "Apple", physical_value=100, perm_value=250, demand=7, trend="Stable")
            dough = FruitItem("dough", "Dough", physical_value=140, perm_value=300)
            given = [DetectedFruit((0, 0, 1, 1), apple, 1, 0.99, "ocr")]
            received = [DetectedFruit((0, 0, 1, 1), dough, 1, 0.99, "ocr")]
            saved_rec, _ = ledger_probe.record_trade(given, received, catalog_updated_at=123.0)
            perm_rec, _ = ledger_probe.record_trade(given, received, mode="perm", catalog_updated_at=123.0)
            assert saved_rec["schema_version"] == 2 and saved_rec["trade_id"]
            assert saved_rec["given_items"][0] == {
                "slug": "apple", "qty": 1, "unit_bfv": 100, "demand": 7, "trend": "Stable"
            }
            assert ledger_probe.quota_status(mode="physical").today_profit == 40
            assert ledger_probe.quota_status(mode="perm").today_profit == 50

            bad_path = temp_root / "is_a_directory"
            bad_path.mkdir()
            failed_ledger = TradeLedger(bad_path)
            class _InventoryProbe:
                applied = False
                def apply_completed_trade(self, *_args):
                    self.applied = True
            inventory_probe = _InventoryProbe()
            failed_rec, failed_msg = failed_ledger.record_trade(
                given, received, inventory=inventory_probe
            )
            assert failed_rec["persisted"] is False and "NOT SAVED" in failed_msg
            assert not inventory_probe.applied and failed_ledger._records == []
        _ok("Small-bag reconciliation, append-only price history, per-mode ledger snapshots, and failed-save safety")

        _ok("Core regressions PASSED (live Ready offer changes, obscured-frame fallback, offer removal, Beli limits, picker metadata, search ambiguity, repeated queue counts, Scam Shield, verified trade log, Ladder, Cash EGP/USDT)")
    except Exception as e:
        import traceback
        _fail(f"Regression test failed: {str(e) or ' | '.join(traceback.format_exc().strip().splitlines()[-4:])}")
        failures += 1

    # 7) Health Status Snapshot
    print("\n[7/7] Live Watchdog Snapshot")
    hs_p = cache_dir / "health_status.json"
    if hs_p.exists():
        try:
            hs = json.loads(hs_p.read_text(encoding="utf-8"))
            _ok(
                f"Last session: uptime={hs.get('uptime_sec')}s | frames={hs.get('total_frames')} "
                f"| errors={hs.get('total_errors')} | auto_recoveries={hs.get('recoveries')}"
            )
        except Exception:
            pass
    else:
        _ok("Will be generated automatically on next run.bat session")

    print("\n" + "=" * 68)
    if failures == 0:
        print(f"  RESULT: HEALTHY ({warnings} warning(s), 0 failures)")
    else:
        print(f"  RESULT: NEEDS ATTENTION ({failures} failure(s), {warnings} warning(s))")
    print("=" * 68)
    return 1 if failures else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="BFV Overlay Health Doctor")
    parser.add_argument("--fix", action="store_true", help="Auto-repair corrupted caches and rotate large logs")
    args = parser.parse_args()
    raise SystemExit(run_doctor(Path(__file__).resolve().parent, auto_fix=args.fix))
