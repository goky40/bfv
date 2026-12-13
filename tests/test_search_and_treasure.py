"""Unit tests for Search & Treasure logic in Patch 5 - no Roblox/GUI required."""

import sys
import os
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from bfv.models import DetectedFruit, FruitItem, FrameAnalysis


class TestSearchAndTreasure(unittest.TestCase):
    """Search and Treasure logic tests."""

    def test_detected_fruit_confidence_range(self):
        """DetectedFruit confidence should be valid float."""
        fruit = FruitItem(slug="test", name="Test Fruit")
        det = DetectedFruit(bbox=(0, 0, 100, 100), item=fruit, confidence=0.1)
        self.assertGreaterEqual(det.confidence, 0.0)
        self.assertLessEqual(det.confidence, 1.0)
        det = DetectedFruit(bbox=(0, 0, 100, 100), item=fruit, confidence=0.99)
        self.assertGreaterEqual(det.confidence, 0.0)
        self.assertLessEqual(det.confidence, 1.0)

    def test_frame_analysis_defaults(self):
        """FrameAnalysis should have all expected default values."""
        fa = FrameAnalysis()
        self.assertIsNone(fa.their_live_beli)
        self.assertEqual(fa.detections, [])
        self.assertEqual(fa.elapsed_ms, 0.0)
        self.assertEqual(fa.frame_size, (0, 0))
        self.assertEqual(fa.active_tab, "")

    def test_frame_analysis_with_full_init(self):
        """FrameAnalysis should accept all fields at init."""
        fruit = FruitItem(slug="kitsune", name="Kitsune")
        det = DetectedFruit(bbox=(10, 10, 50, 50), item=fruit, confidence=0.85, is_retained=True)
        fa = FrameAnalysis(
            detections=[det],
            elapsed_ms=42.5,
            frame_size=(1920, 1080),
            active_tab="treasure",
            their_live_beli=2100000,
        )
        self.assertEqual(len(fa.detections), 1)
        self.assertEqual(fa.elapsed_ms, 42.5)
        self.assertEqual(fa.frame_size, (1920, 1080))
        self.assertEqual(fa.active_tab, "treasure")
        self.assertEqual(fa.their_live_beli, 2100000)

    def test_select_live_trade_offer_basic(self):
        """select_live_trade_offer should work with observed offer."""
        from bfv.models import select_live_trade_offer
        observed = [DetectedFruit(bbox=(0, 0, 100, 100), item=FruitItem(slug="test", name="Test"), confidence=0.9)]
        last = []
        result = select_live_trade_offer(observed, last, preserve_if_empty=True)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].confidence, 0.9)

    def test_select_live_trade_offer_preserves_last(self):
        """select_live_trade_offer should preserve last when observed is empty."""
        from bfv.models import select_live_trade_offer
        observed = []
        last = [DetectedFruit(bbox=(0, 0, 100, 100), item=FruitItem(slug="test", name="Test"), confidence=0.8)]
        result = select_live_trade_offer(observed, last, preserve_if_empty=True)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].confidence, 0.8)

    def test_select_live_trade_offer_no_preserve(self):
        """select_live_trade_offer should not preserve last when preserve_if_empty=False."""
        from bfv.models import select_live_trade_offer
        observed = []
        last = [DetectedFruit(bbox=(0, 0, 100, 100), item=FruitItem(slug="test", name="Test"), confidence=0.8)]
        result = select_live_trade_offer(observed, last, preserve_if_empty=False)
        self.assertEqual(len(result), 0)