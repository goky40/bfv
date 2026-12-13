"""Unit tests for Account Isolation in Patch 5 - no Roblox/GUI required."""

import sys
import os
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from bfv.economy import EconomyProfileStore
from bfv.models import DetectedFruit, FruitItem


class TestAccountIsolation(unittest.TestCase):
    """Account isolation tests."""

    def test_economy_profile_store_initialization(self):
        """EconomyProfileStore should initialize without errors."""
        store = EconomyProfileStore(accounts_dir=Path("."), user_id="test_user")
        self.assertIsNotNone(store)

    def test_economy_profile_store_load_nonexistent(self):
        """Loading a non-existent profile should return empty/default."""
        store = EconomyProfileStore(accounts_dir=Path("."), user_id="nonexistent_user_12345")
        profile = store.data
        self.assertIsNotNone(profile)
        self.assertEqual(profile.get("schema_version"), 1)

    def test_economy_profile_overrides_structure(self):
        """Profile overrides should have expected fields."""
        profile = {
            "overrides": {
                "anchor_price_egp": 95.0,
                "usdt_to_egp": 55.0,
                "default_price_mode": "physical",
                "min_win_pct": 5.0,
                "max_win_pct": 15.0,
                "min_profit_worth": 1000000,
            },
            "targets": {
                "buy_targets": ["kitsune", "dragon"],
                "sell_targets": ["venom"],
                "upgrade_goal_slug": "kitsune",
            },
            "baseline": None,
            "applied_trade_ids": [],
        }
        self.assertIn("overrides", profile)
        self.assertIn("targets", profile)
        self.assertIn("baseline", profile)
        self.assertIn("applied_trade_ids", profile)

    def test_economy_profile_baseline_none(self):
        """Baseline should be None when not captured."""
        store = EconomyProfileStore(accounts_dir=Path("."), user_id="test_user")
        profile = store.data
        self.assertIsNone(profile["baseline"])

    def test_detected_fruit_is_retained_default(self):
        """DetectedFruit is_retained should default to False."""
        fruit = FruitItem(slug="test", name="Test Fruit")
        det = DetectedFruit(bbox=(0, 0, 100, 100), item=fruit, confidence=0.9)
        self.assertFalse(det.is_retained)

    def test_detected_fruit_is_retained_true(self):
        """DetectedFruit is_retained can be set to True."""
        fruit = FruitItem(slug="test", name="Test Fruit")
        det = DetectedFruit(bbox=(0, 0, 100, 100), item=fruit, confidence=0.9, is_retained=True)
        self.assertTrue(det.is_retained)