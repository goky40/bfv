from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path

from bfv.behavior_ai import TradeBehaviorAI
from bfv.models import CashBenchmark, FruitItem
from bfv.scraper import PriceCatalog
from bfv.trade_hunter import (
    AITradeHunter,
    MAX_ADAPTIVE_WEIGHT,
    MIN_ADAPTIVE_WEIGHT,
    build_sanitized_coach_prompt,
)


def _mk(
    slug: str,
    name: str,
    val: int,
    beli: int,
    *,
    demand: int = 7,
    trend: str = "Stable",
    category: str = "Fruits",
) -> FruitItem:
    return FruitItem(
        name=name,
        slug=slug,
        category=category,
        rarity="Mythical",
        physical_value=val,
        perm_value=0,
        beli_price=beli,
        demand=demand,
        trend=trend,
        aliases=[name.lower(), slug],
    )


class TestTradeHunter(unittest.TestCase):
    def _build_catalog(self, tmp: Path) -> PriceCatalog:
        cat = PriceCatalog(cache_dir=tmp / "cache")
        items = [
            _mk("flame", "Flame", 1_000_000, 250_000, demand=4),
            _mk("buddha", "Buddha", 10_000_000, 1_200_000, demand=9, trend="Doing Well"),
            _mk("portal", "Portal", 10_000_000, 1_900_000, demand=9, trend="Doing Well"),
            _mk("shadow", "Shadow", 6_500_000, 2_900_000, demand=5),
            _mk("mammoth", "Mammoth", 10_000_000, 2_700_000, demand=6),
            _mk("t-rex", "T-Rex", 20_000_000, 2_700_000, demand=7),
            _mk("dough", "Dough", 30_000_000, 2_800_000, demand=9, trend="Overpaid"),
            _mk("gas", "Gas", 65_000_000, 3_200_000, demand=8, trend="Doing Well"),
            _mk("yeti", "Yeti", 140_000_000, 5_000_000, demand=9, trend="Overpaid"),
            _mk("kitsune", "Kitsune", 480_000_000, 8_000_000, demand=10, trend="Overpaid"),
        ]
        # Add 28 extra fruits for 38-item performance test
        for i in range(28):
            items.append(
                _mk(f"fruit-{i}", f"Fruit{i}", 2_000_000 + i * 500_000, 500_000 + i * 50_000)
            )
        cat._items = items
        cat._items_by_slug = {it.slug: it for it in items}
        cat._alias_map = {al: it for it in items for al in it.aliases}
        return cat

    def test_hunt_bag_opportunities_safety_and_speed_38_fruits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cat = self._build_catalog(tdir)
            hunter = AITradeHunter(tdir / "weights.json")
            # Extreme weights should still NEVER bypass profit > 0 or Beli 40%
            hunter.weights.target_weights["dough"] = 99.0
            hunter.weights.trend_weights["Overpaid"] = 99.0
            bai = TradeBehaviorAI(tdir / "bai.json")
            stock = {it.slug: 2 for it in cat.all_items()[:36]}
            bench = CashBenchmark(kitsune_bfv=480_000_000, anchor_price_egp=95.0, usdt_to_egp=55.0)

            t0 = time.perf_counter()
            opps = hunter.hunt_bag_opportunities(
                stock=stock,
                catalog=cat,
                behavior_ai=bai,
                mode="physical",
                min_win_pct=4.0,
                min_profit_worth=1_000_000,
                bench=bench,
                limit=15,
            )
            elapsed = time.perf_counter() - t0
            self.assertLess(elapsed, 0.5)
            self.assertTrue(len(opps) >= 1)
            for opp in opps:
                self.assertGreater(opp.profit_bfv, 0)
                self.assertTrue(opp.beli_ok)
                self.assertLessEqual(opp.beli_diff_pct, opp.beli_limit_pct + 1e-6)
                self.assertIn("Trading ", opp.ad_text)

    def test_parse_pasted_ads_mock_rsc_and_match_listings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cat = self._build_catalog(tdir)
            hunter = AITradeHunter(tdir / "weights.json")

            pasted = (
                "Trading Dough for T-Rex + Shadow\n"
                "LF Kitsune offering Yeti + Gas\n"
                "Trading Flame for Kitsune\n"
            )
            parsed = hunter.parse_pasted_trade_ads(pasted, cat)
            self.assertEqual(len(parsed), 3)

            # Also verify mock RSC payload parsing
            mock_rsc = 'self.__next_f.push([1,"{\\"offer\\":[\\"Dough\\"],\\"want\\":[\\"T-Rex\\",\\"Portal\\"]}"])'
            rsc_parsed = hunter.parse_live_trades_payload(mock_rsc, cat)
            self.assertEqual(len(rsc_parsed), 1)
            self.assertEqual(rsc_parsed[0].they_offer[0][0].slug, "dough")

            # Bag has T-Rex (missing Shadow -> NEAR_MATCH), Kitsune (CAN_DO_NOW but losing!)
            stock = {"t-rex": 1, "kitsune": 1}
            matches_win = hunter.match_listings_to_bag(parsed, stock=stock, win_only=True)
            # Flame for Kitsune is losing (-479M) so filtered out when win_only=True!
            self.assertTrue(all(m.profit_bfv > 0 for m in matches_win))
            statuses = {m.status for m in matches_win}
            self.assertIn("NEAR_MATCH", statuses)

            # With Shadow added, Dough for T-Rex + Shadow becomes CAN_DO_NOW
            stock_ready = {"t-rex": 1, "shadow": 1}
            matches_ready = hunter.match_listings_to_bag(parsed, stock=stock_ready, win_only=True, can_do_only=True)
            self.assertEqual(len(matches_ready), 1)
            self.assertEqual(matches_ready[0].status, "CAN_DO_NOW")

    def test_self_learning_bounds_post_trade_validation_and_reset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cat = self._build_catalog(tdir)
            hunter = AITradeHunter(tdir / "weights.json")

            for _ in range(30):
                hunter.weights.record_feedback("dough", 12.0, "Overpaid", accepted=True)
            self.assertLessEqual(hunter.weights.target_weights["dough"], MAX_ADAPTIVE_WEIGHT)

            for _ in range(30):
                hunter.weights.record_feedback("shadow", 12.0, "Declining", accepted=False)
            self.assertGreaterEqual(hunter.weights.target_weights["shadow"], MIN_ADAPTIVE_WEIGHT)

            # Missing history returns explicit note without fabricating numbers
            note_empty = hunter.weights.evaluate_post_trade_outcomes([], [], cat)
            self.assertIn("Insufficient history", note_empty)

            # With history snapshot showing Dough increased from 25M -> 30M
            now_ts = time.time()
            trades = [
                {
                    "ts": now_ts - 86400,
                    "mode": "physical",
                    "received_items": [{"slug": "dough", "unit_bfv": 25_000_000, "trend": "Overpaid"}],
                }
            ]
            snaps = [{"ts": now_ts, "items": {"dough": {"physical_value": 30_000_000}}}]
            note_ok = hunter.weights.evaluate_post_trade_outcomes(trades, snaps, cat)
            self.assertIn("Validated 1 item", note_ok)

            hunter.weights.reset_weights()
            self.assertEqual(hunter.weights.target_weights, {})
            self.assertEqual(hunter.weights.weight_for("dough", "Overpaid", 12.0), 1.0)

    def test_sanitized_coach_prompt_has_no_account_ids_or_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cat = self._build_catalog(tdir)
            hunter = AITradeHunter(tdir / "weights.json")
            bai = TradeBehaviorAI(tdir / "bai.json")
            opps = hunter.hunt_bag_opportunities(
                stock={"t-rex": 1, "buddha": 1},
                catalog=cat,
                behavior_ai=bai,
                limit=5,
            )
            rep = hunter.build_self_learning_report(bai, cat)
            prompt = build_sanitized_coach_prompt(opps, rep, strategy="balanced")
            self.assertNotIn("C:\\", prompt)
            self.assertNotIn("user_id", prompt.lower())
            self.assertNotIn("@", prompt)


if __name__ == "__main__":
    unittest.main()
