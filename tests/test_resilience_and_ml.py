"""Unit tests for Resilience & ML in Patch 5 - no Roblox/GUI required."""

import sys
import os
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from bfv.models import DetectedFruit, FruitItem, FrameAnalysis


class TestResilienceAndML(unittest.TestCase):
    """Resilience and ML logic tests."""

    def test_detected_fruit_bbox_tuple(self):
        """DetectedFruit bbox should be a 4-tuple of ints."""
        fruit = FruitItem(slug="test", name="Test Fruit")
        det = DetectedFruit(bbox=(10, 20, 100, 200), item=fruit, confidence=0.85)
        self.assertIsInstance(det.bbox, tuple)
        self.assertEqual(len(det.bbox), 4)
        self.assertTrue(all(isinstance(v, int) for v in det.bbox))

    def test_detected_fruit_quantity_default(self):
        """DetectedFruit quantity should default to 1."""
        fruit = FruitItem(slug="test", name="Test Fruit")
        det = DetectedFruit(bbox=(0, 0, 100, 100), item=fruit, confidence=0.9)
        self.assertEqual(det.quantity, 1)

    def test_detected_fruit_quantity_custom(self):
        """DetectedFruit quantity should accept custom value."""
        fruit = FruitItem(slug="test", name="Test Fruit")
        det = DetectedFruit(bbox=(0, 0, 100, 100), item=fruit, confidence=0.9, quantity=5)
        self.assertEqual(det.quantity, 5)

    def test_frame_analysis_total_count(self):
        """FrameAnalysis.total_count should count all detections."""
        fruit1 = FruitItem(slug="test1", name="Test 1")
        fruit2 = FruitItem(slug="test2", name="Test 2")
        det1 = DetectedFruit(bbox=(0, 0, 100, 100), item=fruit1, confidence=0.8, quantity=2)
        det2 = DetectedFruit(bbox=(100, 100, 200, 200), item=fruit2, confidence=0.9, quantity=3)
        fa = FrameAnalysis(detections=[det1, det2])
        self.assertEqual(fa.total_count(), 5)

    def test_frame_analysis_grand_total_physical(self):
        """FrameAnalysis.grand_total with physical mode."""
        fruit1 = FruitItem(slug="test1", name="Test 1", physical_value=100000000)
        fruit2 = FruitItem(slug="test2", name="Test 2", physical_value=50000000)
        det1 = DetectedFruit(bbox=(0, 0, 100, 100), item=fruit1, confidence=0.8, quantity=2)
        det2 = DetectedFruit(bbox=(100, 100, 200, 200), item=fruit2, confidence=0.9, quantity=1)
        fa = FrameAnalysis(detections=[det1, det2])
        self.assertEqual(fa.grand_total("physical"), 250000000)

    def test_frame_analysis_grand_total_perm(self):
        """FrameAnalysis.grand_total with perm mode for gamepasses/limiteds."""
        fruit = FruitItem(slug="gamepass_1", name="Gamepass 1", category="Gamepasses", physical_value=0, perm_value=35000000)
        det = DetectedFruit(bbox=(0, 0, 100, 100), item=fruit, confidence=0.8, quantity=1)
        fa = FrameAnalysis(detections=[det])
        self.assertEqual(fa.grand_total("perm"), 35000000)

    def test_economy_summary_has_four_metrics(self):
        """compute_account_economy_summary should return 9 metrics."""
        from bfv.economy import compute_account_economy_summary
        from bfv.models import CashBenchmark
        class MockCatalog:
            def get_by_slug(self, slug): return None
        summary = compute_account_economy_summary(
            stock={},
            ledger_records=[],
            economy_profile={},
            catalog=MockCatalog(),
            mode="physical",
            cash_bench=CashBenchmark()
        )
        metric_keys = list(summary.keys())
        self.assertEqual(len(metric_keys), 9)

    def test_economy_summary_metrics_structure(self):
        """Each economy summary metric should have expected structure."""
        from bfv.economy import compute_account_economy_summary
        from bfv.models import CashBenchmark
        class MockCatalog:
            def get_by_slug(self, slug): return None
        summary = compute_account_economy_summary(
            stock={},
            ledger_records=[],
            economy_profile={},
            catalog=MockCatalog(),
            mode="physical",
            cash_bench=CashBenchmark()
        )
        expected = ["current_inventory_bfv", "realized_trade_pl_bfv", 
                    "unrealized_mtm_bfv", "market_signal_summary"]
        for key in expected:
            self.assertIn(key, summary)