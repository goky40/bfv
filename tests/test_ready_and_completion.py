"""Unit tests for Ready/Completion logic in Patch 5 - no Roblox/GUI required."""

import sys
import os
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from bfv.models import DetectedFruit, FruitItem, FrameAnalysis


class TestReadyAndCompletion(unittest.TestCase):
    """Ready/Completion logic tests."""

    def test_detected_fruit_has_is_retained_default(self):
        """DetectedFruit should have is_retained=False by default."""
        fruit = FruitItem(slug="test", name="Test Fruit")
        det = DetectedFruit(bbox=(0, 0, 100, 100), item=fruit, confidence=0.9)
        self.assertFalse(det.is_retained)

    def test_detected_fruit_can_set_is_retained(self):
        """DetectedFruit should accept is_retained=True."""
        fruit = FruitItem(slug="test", name="Test Fruit")
        det = DetectedFruit(bbox=(0, 0, 100, 100), item=fruit, confidence=0.9, is_retained=True)
        self.assertTrue(det.is_retained)

    def test_frame_analysis_their_live_beli_default(self):
        """FrameAnalysis should have their_live_beli=None by default."""
        fa = FrameAnalysis()
        self.assertIsNone(fa.their_live_beli)

    def test_frame_analysis_their_live_beli_can_set(self):
        """FrameAnalysis should accept their_live_beli as int."""
        fa = FrameAnalysis(their_live_beli=2100000)
        self.assertEqual(fa.their_live_beli, 2100000)

    def test_frame_analysis_has_other_defaults(self):
        """FrameAnalysis should have all expected default fields."""
        fa = FrameAnalysis()
        self.assertEqual(fa.detections, [])
        self.assertEqual(fa.elapsed_ms, 0.0)
        self.assertEqual(fa.frame_size, (0, 0))
        self.assertEqual(fa.active_tab, "")
        self.assertIsNone(fa.their_live_beli)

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