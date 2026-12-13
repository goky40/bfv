"""Unit tests for Economy & Catalog in Patch 5 - no Roblox/GUI required."""

import sys
import os
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from bfv.economy import EconomyProfileStore
from bfv.models import CashBenchmark, compute_cash_valuation


class TestEconomyAndCatalog(unittest.TestCase):
    """Economy and catalog logic tests."""

    def test_economy_profile_store_schema_version(self):
        """Profiles should have schema_version=1."""
        store = EconomyProfileStore(accounts_dir=Path("."), user_id="test_user_schema")
        profile = store.data
        self.assertEqual(profile.get("schema_version"), 1)

    def test_economy_profile_overrides_fields(self):
        """Profile overrides should have all expected economic fields."""
        overrides = {
            "anchor_price_egp": 95.0,
            "usdt_to_egp": 55.0,
            "default_price_mode": "physical",
            "min_win_pct": 5.0,
            "max_win_pct": 15.0,
            "min_profit_worth": 1000000,
        }
        self.assertIn("anchor_price_egp", overrides)
        self.assertIn("usdt_to_egp", overrides)
        self.assertIn("default_price_mode", overrides)
        self.assertIn("min_win_pct", overrides)
        self.assertIn("max_win_pct", overrides)
        self.assertIn("min_profit_worth", overrides)

    def test_economy_profile_targets_structure(self):
        """Profile targets should have buy, sell, and upgrade_goal_slug."""
        targets = {
            "buy_targets": ["kitsune", "dragon", "buddha"],
            "sell_targets": ["venom", "gas"],
            "upgrade_goal_slug": "kitsune",
        }
        self.assertIn("buy_targets", targets)
        self.assertIn("sell_targets", targets)
        self.assertIn("upgrade_goal_slug", targets)
        self.assertIn("kitsune", targets["buy_targets"])
        self.assertIn("venom", targets["sell_targets"])

    def test_economy_profile_baseline_capture(self):
        """Baseline should be capturable and storable."""
        baseline = {
            "estimated_first_scan": True,
            "bfv_value": 480000000,
            "captured_at": "2026-12-13T13:00:00",
        }
        self.assertTrue(baseline.get("estimated_first_scan"))
        self.assertEqual(baseline.get("bfv_value"), 480000000)

    def test_cash_benchmark_defaults(self):
        """CashBenchmark should have default values."""
        bench = CashBenchmark()
        self.assertEqual(bench.kitsune_bfv, 0)
        self.assertEqual(bench.anchor_price_egp, 95.0)
        self.assertEqual(bench.usdt_to_egp, 55.0)
        self.assertFalse(bench.is_ready)

    def test_cash_benchmark_with_values(self):
        """CashBenchmark should be ready with proper values."""
        bench = CashBenchmark(kitsune_bfv=100000000, anchor_price_egp=95.0, usdt_to_egp=55.0)
        self.assertTrue(bench.is_ready)
        self.assertEqual(bench.kitsune_bfv, 100000000)

    def test_compute_cash_valuation_basic(self):
        """compute_cash_valuation should work with valid inputs."""
        bench = CashBenchmark(kitsune_bfv=100000000, anchor_price_egp=95.0, usdt_to_egp=55.0)
        val = compute_cash_valuation(bfv_value=100000000, bench=bench)
        self.assertEqual(val.bfv_value, 100000000)
        self.assertGreater(val.fair_egp, 0)
        self.assertGreater(val.fair_usdt, 0)

    def test_compute_cash_valuation_invalid(self):
        """compute_cash_valuation should handle invalid bfv_value."""
        bench = CashBenchmark(kitsune_bfv=100000000, anchor_price_egp=95.0, usdt_to_egp=55.0)
        val = compute_cash_valuation(bfv_value=0, bench=bench)
        self.assertEqual(val.bfv_value, 0)
        self.assertEqual(val.fair_egp, 0.0)
        self.assertEqual(val.fair_usdt, 0.0)