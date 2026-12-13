"""Isolated unit tests for Phases 1-4: Economy wiring, Trade Strategies, Market Intel, and Hotkeys."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from bfv.advisor import InventoryTracker, TradeAdvisor
from bfv.config import (
    DEFAULT_HOTKEYS,
    load_config,
    parse_hotkey_spec,
    validate_hotkeys_map,
)
from bfv.economy import EconomyProfileStore, compute_account_economy_summary
from bfv.market_intel import (
    build_market_intel,
    compute_portfolio_impact,
    estimate_market_signal,
    quick_what_if_trade,
    update_compact_price_history,
    load_price_snapshots,
)
from bfv.models import CashBenchmark, DetectedFruit, FruitItem
from bfv.nl_commands import explain_error_message, parse_natural_instruction, summarize_error_logs
from bfv.scraper import PriceCatalog
from bfv.trade_ledger import TradeLedger


class TestStrategyMarketHotkeys(unittest.TestCase):
    def test_economy_store_roundtrip_and_ledger_metrics(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bfv-test-econ-") as td:
            root = Path(td)
            cat = PriceCatalog(root / "cache")
            kit = FruitItem("kitsune", "Kitsune", physical_value=400_000_000, beli_price=8_000_000, demand=10, trend="Doing Well")
            dough = FruitItem("dough", "Dough", physical_value=30_000_000, beli_price=2_800_000, demand=8, trend="Stable")
            cat._items_by_slug = {"kitsune": kit, "dough": dough}

            inv = InventoryTracker(root / "cache" / "accounts" / "inv_12345.json")
            inv._stock = {"kitsune": 1, "dough": 2}
            inv.save()

            ledger = TradeLedger(root / "cache" / "accounts" / "trades_12345.jsonl")
            ledger.record_trade(
                [DetectedFruit((0, 0, 1, 1), dough, 1, 0.99, "ocr")],
                [DetectedFruit((0, 0, 1, 1), kit, 1, 0.99, "ocr")],
                mode="physical",
                catalog_updated_at=1000.0,
            )

            store = EconomyProfileStore(root / "cache" / "accounts", "12345")
            store.set_overrides({"trade_strategy": "guaranteed_win", "min_win_pct": 12.0})
            store.set_targets(["kitsune"], ["dough"], upgrade_goal_slug="kitsune")

            cfg = load_config(root / "config.json")
            eff = store.effective_settings(cfg)
            self.assertEqual(eff["trade_strategy"], "guaranteed_win")
            self.assertEqual(eff["min_win_pct"], 12.0)

            bench = CashBenchmark(kitsune_bfv=kit.physical_value, anchor_price_egp=95.0, usdt_to_egp=55.0)
            summary = compute_account_economy_summary(
                inv.snapshot_stock(), ledger._records, store.data, cat, "physical", bench
            )
            self.assertEqual(summary["current_inventory_bfv"], 460_000_000)
            self.assertEqual(summary["realized_trade_pl_bfv"], 370_000_000)
            self.assertAlmostEqual(summary["fair_egp"], 109.25, places=2)

    def test_strategy_modes_liquidity_and_smart_quota_guard(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bfv-test-strat-") as td:
            root = Path(td)
            cat = PriceCatalog(root / "cache")
            yeti = FruitItem("yeti", "Yeti", physical_value=140_000_000, beli_price=5_000_000, demand=4, trend="Declining")
            dough = FruitItem("dough", "Dough", physical_value=30_000_000, beli_price=2_800_000, demand=9, trend="Overpaid")
            spirit = FruitItem("spirit", "Spirit", physical_value=20_000_000, beli_price=3_400_000, demand=6, trend="Stable")
            buddha = FruitItem("buddha", "Buddha", physical_value=10_000_000, beli_price=1_200_000, demand=9, trend="Doing Well")
            venom = FruitItem("venom", "Venom", physical_value=15_000_000, beli_price=3_000_000, demand=3, trend="Lowering")
            cat._items_by_slug = {it.slug: it for it in (yeti, dough, spirit, buddha, venom)}

            inv = InventoryTracker(root / "inv.json")
            inv._stock = {"dough": 1, "spirit": 2, "buddha": 2, "venom": 2}

            adv = TradeAdvisor(
                cat,
                inv,
                min_profit_worth=3_000_000,
                trade_strategy="guaranteed_win",
                liquidity_adjusted_win=True,
                smart_quota_guard=True,
                min_demand_filter=5,
            )
            # Liquidity-adjusted value of Declining Yeti (140M * 0.875 * 0.90) is lower than raw 140M
            their_yeti = [DetectedFruit((0, 0, 1, 1), yeti, 1, 0.99, "ocr")]
            liq_val = adv._liquidity_adjusted_their_total(their_yeti, 140_000_000, "physical")
            self.assertLess(liq_val, 140_000_000)

            # Smart Quota Guard doubles effective min_profit_worth when <= 2 trades remain
            adv.trades_left_8h = 5
            self.assertEqual(adv._effective_min_profit_worth(), 3_000_000)
            adv.trades_left_8h = 2
            self.assertEqual(adv._effective_min_profit_worth(), 6_000_000)

            # Buy & Accumulate lowers min win threshold for high-demand / buy_targets
            adv.trade_strategy = "buy_accumulate"
            adv.buy_targets = ["dough"]
            their_dough = [DetectedFruit((0, 0, 1, 1), dough, 1, 0.99, "ocr")]
            self.assertLess(adv._effective_min_win_pct(their_dough), adv.min_win_pct)

            # Sell & Liquidate boosts patterns offloading sell_targets / weak / duplicates
            adv.trade_strategy = "sell_liquidate"
            adv.sell_targets = ["venom"]
            advice = adv.advise([], their_dough, "physical")
            self.assertTrue(all(p.beli_ok for p in advice.patterns))

    def test_market_intel_no_history_and_deltas(self) -> None:
        kit = FruitItem("kitsune", "Kitsune", physical_value=400_000_000, beli_price=8_000_000, demand=10, trend="Overpaid")
        leo = FruitItem("venom", "Venom", physical_value=15_000_000, beli_price=3_000_000, demand=3, trend="Declining")
        bench = CashBenchmark(kitsune_bfv=400_000_000, anchor_price_egp=95.0, usdt_to_egp=55.0)

        # No history: never invents deltas; forecast carries Estimate label
        rows_empty = build_market_intel([kit, leo], [], bench, mode="physical")
        self.assertEqual(rows_empty[0].history_status, "insufficient_history")
        self.assertIsNone(rows_empty[0].last_delta_bfv)
        self.assertIn("Estimate", rows_empty[0].forecast_signal)
        self.assertIn("Likely Rising", rows_empty[0].forecast_signal)
        self.assertIn("Drop Risk", rows_empty[1].forecast_signal)

        # With history snapshots
        with tempfile.TemporaryDirectory(prefix="bfv-test-hist-") as td:
            cdir = Path(td)
            kit_old = FruitItem("kitsune", "Kitsune", physical_value=380_000_000, demand=10, trend="Overpaid")
            update_compact_price_history(cdir, [kit_old, leo], updated_at=1_700_000_000.0)
            update_compact_price_history(cdir, [kit, leo], updated_at=1_700_100_000.0)
            snaps = load_price_snapshots(cdir)
            rows = build_market_intel([kit, leo], snaps, bench, mode="physical", now_ts=1_700_100_000.0)
            self.assertEqual(rows[0].last_delta_bfv, 20_000_000)
            imp = compute_portfolio_impact(rows, {"kitsune": 2}, bench)
            self.assertEqual(imp.total_delta_bfv, 40_000_000)
            self.assertAlmostEqual(imp.total_delta_egp, 9.5, places=2)

        sig, conf, _ = estimate_market_signal(kit, 20_000_000, 20_000_000)
        self.assertIn("Estimate", sig)
        self.assertIn("Est.", conf)

        # Quick What-If check
        wi = quick_what_if_trade([(leo, 1)], [(kit, 1)], "physical", bench)
        self.assertEqual(wi["diff_bfv"], 385_000_000)
        self.assertFalse(wi["beli_ok"])  # 8M vs 3M Beli fails 40% rule

    def test_hotkeys_parser_and_validator(self) -> None:
        ok, mods, key, vk, _ = parse_hotkey_spec("Ctrl+Shift+Numpad1")
        self.assertTrue(ok)
        self.assertEqual(mods, ("Ctrl", "Shift"))
        self.assertEqual(key, "Numpad1")
        self.assertEqual(vk, 0x61)

        # Disabled hotkey is valid
        ok_off, _, key_off, vk_off, _ = parse_hotkey_spec("")
        self.assertTrue(ok_off)
        self.assertEqual(key_off, "")
        self.assertIsNone(vk_off)

        # Dangerous/reserved combos rejected
        self.assertFalse(parse_hotkey_spec("Alt+F4")[0])
        self.assertFalse(parse_hotkey_spec("Win+A")[0])

        # Duplicate conflict detection
        bad_map = dict(DEFAULT_HOTKEYS)
        bad_map["toggle_visible"] = "F1"  # conflicts with type_next=F1
        valid, _, dups, _ = validate_hotkeys_map(bad_map)
        self.assertFalse(valid)
        self.assertTrue(any("toggle_visible" in pair for pair in dups))

        # Legacy select_pattern_1 migration
        legacy = {"select_pattern_1": "Ctrl+1"}
        valid_leg, norm_leg, _, _ = validate_hotkeys_map(legacy)
        self.assertTrue(valid_leg)
        self.assertEqual(norm_leg["select_1"], "Ctrl+1")

    def test_nl_instructions_and_error_report(self) -> None:
        kit = FruitItem("kitsune", "Kitsune", physical_value=400_000_000)
        res_ar = parse_natural_instruction(
            "خلّي الاستراتيجية مضمونة الفوز وسعر الدولار 56 وعايز أشتري كيتسوني",
            catalog_items=[kit],
        )
        self.assertTrue(res_ar["understood"])
        self.assertEqual(res_ar["config_updates"]["trade_strategy"], "guaranteed_win")
        self.assertEqual(res_ar["config_updates"]["usdt_to_egp"], 56.0)
        self.assertIn("kitsune", res_ar["targets_update"]["buy_targets"])

        res_en = parse_natural_instruction("refresh prices and turn off autopilot", catalog_items=[kit])
        self.assertTrue(res_en["understood"])
        self.assertIn("refresh_prices", res_en["actions"])
        self.assertIs(res_en["config_updates"]["ai_autopilot"], False)

        exp = explain_error_message("PermissionError", "Permission denied: inv_1.tmp")
        self.assertIn("PID", exp)
        with tempfile.TemporaryDirectory(prefix="bfv-test-logs-") as td:
            root = Path(td)
            (root / "logs").mkdir()
            (root / "trace.log").write_text("backend=dxcam boxes=0 ms=25.0\n", encoding="utf-8")
            (root / "logs" / "errors.jsonl").write_text(
                '{"ts": "2026-12-13 18:00:00", "type": "TypeError", "traceback": "TypeError: test"}\n',
                encoding="utf-8",
            )
            rep = summarize_error_logs(root)
            self.assertEqual(len(rep["trace_lines"]), 1)
            self.assertEqual(rep["errors"][0]["count"], 1)


if __name__ == "__main__":
    unittest.main()
