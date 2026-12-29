"""Unit tests for the pure calculator engine, chat-safe overlay geometry & screenshot reveal."""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from bfv.calc_engine import (
    CalcSlot,
    build_calc_share_url,
    compute_mixed_beli_check_and_fillers,
    evaluate_calculator_trade,
    matches_item_query,
)
from bfv.models import CashBenchmark, FruitItem
from bfv.overlay import VK_CONTROL, VK_SHIFT, LiveOverlayWindow, OverlayState


def _make_item(
    slug: str,
    name: str,
    phys: int,
    beli: int = 0,
    perm: int = 0,
    category: str = "Fruits",
    demand: int = 7,
) -> FruitItem:
    return FruitItem(
        slug=slug,
        name=name,
        category=category,
        rarity="Mythical",
        physical_value=phys,
        physical_str=str(phys),
        perm_value=perm,
        perm_str=str(perm),
        beli_price=beli,
        demand=demand,
        trend="Stable",
    )


class TestCalcEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.kit = _make_item("kitsune", "Kitsune", 150_000_000, beli=8_000_000, perm=2_000_000_000, demand=10)
        self.dough = _make_item("dough", "Dough", 30_000_000, beli=2_800_000, perm=1_000_000_000, demand=9)
        self.buddha = _make_item("buddha", "Buddha", 10_000_000, beli=1_200_000, demand=8)
        self.quake = _make_item("quake", "Quake", 1_000_000, beli=1_000_000, demand=4)
        self.spider = _make_item("spider", "Spider", 1_500_000, beli=1_500_000, demand=4)
        self.pass_item = _make_item("dark-blade", "Dark Blade", 350_000_000, beli=0, category="Gamepasses", demand=9)
        self.catalog = [self.kit, self.dough, self.buddha, self.quake, self.spider, self.pass_item]
        self.bench = CashBenchmark(kitsune_bfv=150_000_000, anchor_price_egp=100.0, usdt_to_egp=50.0)

    def test_verdict_and_cash_diff(self) -> None:
        res_win = evaluate_calculator_trade([CalcSlot(self.dough)], [CalcSlot(self.kit)], self.bench)
        self.assertEqual(res_win.verdict, "BIG_WIN")
        self.assertEqual(res_win.diff_bfv, 120_000_000)
        self.assertAlmostEqual(res_win.get_egp, 100.0, places=2)
        self.assertAlmostEqual(res_win.get_usdt, 2.0, places=2)

        res_fair = evaluate_calculator_trade([CalcSlot(self.dough)], [CalcSlot(self.dough)], self.bench)
        self.assertEqual(res_fair.verdict, "FAIR")
        self.assertEqual(res_fair.diff_bfv, 0)

        res_loss = evaluate_calculator_trade([CalcSlot(self.kit)], [CalcSlot(self.dough)], self.bench)
        self.assertEqual(res_loss.verdict, "BIG_LOSS")

    def test_share_url_encoding(self) -> None:
        url = build_calc_share_url(
            [CalcSlot(self.kit, mode="physical"), CalcSlot(self.dough, mode="perm")],
            [CalcSlot(self.pass_item, mode="perm")],  # special item coerced to physical ('p')
        )
        self.assertTrue(url.endswith("/#/calculator?g=kitsune:p,dough:m&t=dark-blade:p"))

    def test_beli_40pct_and_fillers_and_bypass(self) -> None:
        fail_res = compute_mixed_beli_check_and_fillers(
            [CalcSlot(self.kit)], [CalcSlot(self.dough)], self.catalog
        )
        self.assertFalse(fail_res.beli_ok)
        self.assertEqual(fail_res.lower_side, "get")
        self.assertGreater(fail_res.min_beli_needed, 0)
        self.assertTrue(len(fail_res.suggested_fillers) >= 1)

        bypass_perm = compute_mixed_beli_check_and_fillers(
            [CalcSlot(self.kit, mode="perm")], [CalcSlot(self.dough)], self.catalog
        )
        self.assertTrue(bypass_perm.beli_ok)
        self.assertEqual(bypass_perm.bypass_reason, "perm_or_special")

        bypass_pass = compute_mixed_beli_check_and_fillers(
            [CalcSlot(self.pass_item)], [CalcSlot(self.dough)], self.catalog
        )
        self.assertTrue(bypass_pass.beli_ok)
        self.assertEqual(bypass_pass.bypass_reason, "perm_or_special")

    def test_arabic_item_search(self) -> None:
        self.assertTrue(matches_item_query(self.kit, "كيتسوني"))
        self.assertTrue(matches_item_query(self.dough, "العجين"))
        self.assertFalse(matches_item_query(self.buddha, "كيتسوني"))


class TestOverlaySafetyAndHotkeys(unittest.TestCase):
    def test_win32_ctrl_and_shift_constants_not_swapped(self) -> None:
        self.assertEqual(VK_SHIFT, 0x10)
        self.assertEqual(VK_CONTROL, 0x11)

    def test_screenshot_reveal_and_chat_rect(self) -> None:
        from PySide6.QtWidgets import QApplication

        QApplication.instance() or QApplication([])
        ov = LiveOverlayWindow()
        ov.resize(1920, 1080)
        self.assertFalse(ov.is_screenshot_reveal_active())
        ov.state = OverlayState(allow_overlay_screenshots=True, avoid_roblox_chat=True)
        self.assertTrue(ov.is_screenshot_reveal_active())
        cx, cy, cw, ch = ov._roblox_chat_rect()
        self.assertEqual((cx, cy), (0.0, 0.0))
        self.assertGreaterEqual(cw, 300.0)
        self.assertGreaterEqual(ch, 260.0)
        ov.deleteLater()


if __name__ == "__main__":
    unittest.main()
