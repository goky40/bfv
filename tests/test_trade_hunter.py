from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from bfv.account_menu import AccountControlMenu
from bfv.advisor import InventoryTracker, TradeAdvisor
from bfv.behavior_ai import TradeBehaviorAI
from bfv.market_feed_learner import LiveMarketFeedLearner, market_key, parse_market_key
from bfv.models import CashBenchmark, DetectedFruit, FruitItem
from bfv.scraper import PriceCatalog
from bfv.trade_hunter import (
    AITradeHunter,
    MAX_ADAPTIVE_WEIGHT,
    MIN_ADAPTIVE_WEIGHT,
    ParsedTradeListing,
    TradeSlotItem,
    ask_local_ai_coach_ollama,
    build_sanitized_coach_prompt,
    generate_built_in_coach_plan,
    parse_pasted_trade_ads_with_ollama,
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
            self.assertIn("DO NOT OFFER", prompt)
            self.assertIn("DO NOT LOWBALL", prompt)
            self.assertIn("discord_ads", prompt)
            self.assertIn("chat_replies", prompt)

    def test_parse_live_html_separates_perm_and_physical_and_wildcards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cat = self._build_catalog(tdir)
            wd = FruitItem(
                name="West Dragon", slug="west-dragon", category="Fruits",
                physical_value=2_880_000_000, perm_value=5_640_000_000, beli_price=15_000_000, demand=10,
            )
            ed = FruitItem(
                name="East Dragon", slug="east-dragon", category="Fruits",
                physical_value=2_600_000_000, perm_value=5_640_000_000, beli_price=15_000_000, demand=10,
            )
            venom = FruitItem(
                name="Venom", slug="venom", category="Fruits",
                physical_value=100_000_000, perm_value=2_450_000_000, beli_price=3_000_000, demand=8,
            )
            cat._items.extend([wd, ed, venom])
            cat._items_by_slug.update({it.slug: it for it in (wd, ed, venom)})
            cat._alias_map.update({it.name.lower(): it for it in (wd, ed, venom)})

            html = """
            <article data-card="listing">
              <a href="/users/SomeSecretHandle">SomeSecretHandle</a>
              <span>4 seconds ago</span>
              <a href="/trades/11111111-2222-3333-4444-555555555555">Make offer</a>
              <div data-slot="ad-side">
                <a data-testid="slot-tile" href="/bloxfruits/items/1">West Dragon 2.88B</a>
                <a data-testid="slot-tile" href="/bloxfruits/items/13">×3 Venom , Count 3 100M</a>
              </div>
              <div data-slot="ad-side">
                <a data-testid="slot-tile" href="/bloxfruits/items/2"><span>P</span> Permanent East Dragon 5.64B</a>
              </div>
            </article>
            <article data-card="listing">
              <span>11 seconds ago</span>
              <a href="/trades/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee">Make offer</a>
              <div data-slot="ad-side">
                <a data-testid="slot-tile" href="/bloxfruits/items/3">Kitsune 480M</a>
              </div>
              <div data-slot="ad-side">
                <div>Looking for Offers No value</div>
              </div>
            </article>
            """
            hunter = AITradeHunter(tdir / "weights.json")
            parsed = hunter.parse_live_trades_payload(html, cat)
            self.assertEqual(len(parsed), 2)

            lst1 = parsed[0]
            self.assertEqual(lst1.listing_id, "11111111-2222-3333-4444-555555555555")
            self.assertTrue(lst1.has_perm)
            self.assertEqual(lst1.mode, "mixed")
            self.assertEqual(len(lst1.offer_slots), 2)
            self.assertFalse(lst1.offer_slots[0].is_perm)
            self.assertEqual(lst1.offer_slots[1].qty, 3)
            self.assertFalse(lst1.offer_slots[1].is_perm)
            self.assertEqual(len(lst1.want_slots), 1)
            self.assertTrue(lst1.want_slots[0].is_perm)
            self.assertEqual(lst1.want_slots[0].unit_value(), 5_640_000_000)
            self.assertIn("Perm East Dragon", lst1.want_text())

            lst2 = parsed[1]
            self.assertEqual(lst2.wildcards, ["Offers"])
            self.assertIn("Offers", lst2.want_text())

    def test_perm_listing_never_matches_physical_bag_and_uses_perm_value(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cat = self._build_catalog(tdir)
            ed = FruitItem(
                name="East Dragon", slug="east-dragon", category="Fruits",
                physical_value=2_600_000_000, perm_value=5_640_000_000, beli_price=15_000_000, demand=10,
            )
            kit = cat.get_by_slug("kitsune")
            assert kit is not None
            hunter = AITradeHunter(tdir / "weights.json")

            # Listing offers Physical Kitsune (480M) + Physical East Dragon (2.6B) vs wants Perm East Dragon (5.64B)
            # Even if flipping profit sign for WIN check, owning Physical east-dragon must NOT satisfy Perm east-dragon!
            perm_wanted = ParsedTradeListing(
                they_offer=[(ed, 1), (kit, 2)],
                they_want=[(ed, 1)],
                mode="mixed",
                offer_slots=[
                    TradeSlotItem(item=ed, qty=1, is_perm=False),
                    TradeSlotItem(item=kit, qty=2, is_perm=False),
                ],
                want_slots=[TradeSlotItem(item=ed, qty=1, is_perm=True)],
                has_perm=True,
            )
            # With physical east-dragon only in bag -> MUST NOT be CAN_DO_NOW!
            m_phys = hunter.match_listings_to_bag(
                [perm_wanted], stock={"east-dragon": 1}, win_only=False
            )
            self.assertEqual(len(m_phys), 1)
            self.assertNotEqual(m_phys[0].status, "CAN_DO_NOW")
            self.assertEqual(m_phys[0].they_want_bfv, 5_640_000_000)
            self.assertEqual(m_phys[0].beli_limit_pct, 100.0)

    def test_live_market_learner_dedup_perm_isolation_and_advisor_oversupply(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cat = self._build_catalog(tdir)
            ice = FruitItem(
                name="Ice", slug="ice", category="Fruits",
                physical_value=1_500_000, perm_value=450_000_000, beli_price=350_000, demand=5, trend="Stable",
            )
            bud = cat.get_by_slug("buddha")
            assert bud is not None
            cat._items.append(ice)
            cat._items_by_slug["ice"] = ice

            learner = LiveMarketFeedLearner(tdir)
            listings = []
            # 6 distinct listings offering Physical Ice (high supply) + 1 duplicate ID
            for i in range(6):
                listings.append(
                    ParsedTradeListing(
                        they_offer=[(ice, 1)],
                        they_want=[(bud, 1)],
                        mode="physical",
                        listing_id=f"phys-ice-{i}",
                        offer_slots=[TradeSlotItem(item=ice, qty=1, is_perm=False)],
                        want_slots=[TradeSlotItem(item=bud, qty=1, is_perm=False)],
                        has_perm=False,
                    )
                )
            listings.append(listings[0])  # duplicate UUID
            # 3 Perm listings wanting Perm Ice (high demand for Perm Ice, NOT Physical!)
            for i in range(3):
                listings.append(
                    ParsedTradeListing(
                        they_offer=[(bud, 1)],
                        they_want=[(ice, 1)],
                        mode="mixed",
                        listing_id=f"perm-ice-{i}",
                        offer_slots=[TradeSlotItem(item=bud, qty=1, is_perm=False)],
                        want_slots=[TradeSlotItem(item=ice, qty=1, is_perm=True)],
                        has_perm=True,
                    )
                )

            res = learner.ingest_listings(listings)
            self.assertEqual(res["added"], 9)
            self.assertEqual(res["total_unique"], 9)
            self.assertTrue(learner.is_live_oversupplied("ice", is_perm=False))
            self.assertFalse(learner.is_live_oversupplied("ice", is_perm=True))
            self.assertGreater(
                learner.demand_pressure("ice", is_perm=True),
                learner.demand_pressure("ice", is_perm=False),
            )
            trace_txt = learner.trace_path.read_text(encoding="utf-8")
            self.assertEqual(len(trace_txt.splitlines()), 9)
            first_rec = json.loads(trace_txt.splitlines()[0])
            self.assertNotIn("username", first_rec)
            self.assertIn(market_key("ice", False), learner.item_stats)
            self.assertIn(market_key("ice", True), learner.item_stats)

            # Verify TradeAdvisor flags Live Market Oversupply in Physical mode ONLY, not Perm!
            bai = TradeBehaviorAI(tdir / "bai.json")
            bai.market_learner = learner
            inv = InventoryTracker(tdir / "inv.json")
            inv._stock = {"buddha": 1}
            adv = TradeAdvisor(catalog=cat, inventory=inv, behavior_ai=bai)
            t_ice = DetectedFruit((800, 200, 80, 80), ice, 1, confidence=0.95, method="hybrid")
            a_phys = adv.advise([], [t_ice], mode="physical")
            self.assertTrue(any("Live Market Oversupply" in w for w in a_phys.trap_warnings))
            a_perm = adv.advise([], [t_ice], mode="perm")
            self.assertFalse(any("Live Market Oversupply" in w for w in a_perm.trap_warnings))

    def test_behavior_ai_trains_from_live_market_without_polluting_personal_stats(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cat = self._build_catalog(tdir)
            dough = cat.get_by_slug("dough")
            trex = cat.get_by_slug("t-rex")
            assert dough is not None and trex is not None

            learner = LiveMarketFeedLearner(tdir)
            bai = TradeBehaviorAI(tdir / "bai.json")
            bai.market_learner = learner
            listings = [
                ParsedTradeListing(
                    they_offer=[(dough, 1)],
                    they_want=[(trex, 2)],  # sellers asking 40M for 30M Dough (~1.33 -> clamped 1.30)
                    mode="physical",
                    listing_id=f"ask-{i}",
                    offer_slots=[TradeSlotItem(item=dough, qty=1, is_perm=False)],
                    want_slots=[TradeSlotItem(item=trex, qty=2, is_perm=False)],
                )
                for i in range(4)
            ]
            res = bai.train_from_live_market(listings, cat)
            self.assertEqual(res["added"], 4)
            self.assertEqual(bai.completed_wins, 0)
            self.assertEqual(bai.rejected_pitches, 0)
            self.assertGreater(bai.market_ask_ratios.get("dough:physical", 1.0), 1.1)
            self.assertNotIn("dough:perm", bai.market_ask_ratios)

    def test_account_menu_live_trace_populates_listings_table_without_nameerror(self) -> None:
        _ = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            (tdir / "cache" / "accounts").mkdir(parents=True, exist_ok=True)
            (tdir / "logs").mkdir(parents=True, exist_ok=True)
            inv = InventoryTracker(tdir / "cache" / "my_inventory.json")
            inv._stock = {"t-rex": 1}
            inv.save()
            cat = self._build_catalog(tdir)
            dough = cat.get_by_slug("dough")
            trex = cat.get_by_slug("t-rex")
            assert dough is not None and trex is not None

            sample_listing = ParsedTradeListing(
                they_offer=[(dough, 1)],
                they_want=[(trex, 1)],
                mode="physical",
                listing_id="qt-live-trace-1",
                url="https://bloxfruitsvalues.com/trades/qt-live-trace-1",
                offer_slots=[TradeSlotItem(item=dough, qty=1, is_perm=False)],
                want_slots=[TradeSlotItem(item=trex, qty=1, is_perm=False)],
            )

            win = AccountControlMenu(base_dir=tdir, catalog_getter=lambda: cat)
            try:
                with patch.object(
                    win.trade_hunter,
                    "fetch_live_trade_listings",
                    return_value=([sample_listing], "Loaded 1 live trade(s) (+1 new • 1 traced)"),
                ):
                    win.btn_live_trace.setChecked(True)
                    deadline = time.monotonic() + 3.0
                    while time.monotonic() < deadline:
                        QApplication.processEvents()
                        if win.tbl_listings.rowCount() >= 1:
                            break
                        time.sleep(0.02)

                    self.assertEqual(win.tbl_listings.rowCount(), 1)
                    self.assertIn("Bag verified", win.lbl_live_status.text())
                    self.assertFalse(win._live_trace_busy)
            finally:
                win.btn_live_trace.setChecked(False)
                win.close()

    def test_parse_live_html_data_item_r_regular_and_pumped_badges(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cat = self._build_catalog(tdir)
            html = """
            <article data-card="listing">
              <span>2 seconds ago</span>
              <a href="/trades/bead0001-0000-0000-0000-000000000001">Make offer</a>
              <div data-slot="ad-side">
                <a data-testid="slot-tile" href="/bloxfruits/items/3" data-item="Kitsune">
                  <span>R</span> Regular ×1 Kitsune 480M
                  <img src="/media/kit/kitsune.webp" />
                </a>
              </div>
              <div data-slot="ad-side">
                <a data-testid="slot-tile" href="/bloxfruits/items/7">
                  Pumped Dough 30M
                </a>
              </div>
            </article>
            """
            hunter = AITradeHunter(tdir / "weights.json")
            parsed = hunter.parse_live_trades_payload(html, cat)
            self.assertEqual(len(parsed), 1)
            lst = parsed[0]
            self.assertEqual(lst.mode, "physical")
            self.assertFalse(lst.has_perm)
            self.assertEqual(lst.offer_slots[0].item.slug, "kitsune")
            self.assertEqual(lst.offer_slots[0].item.name, "Kitsune")
            self.assertFalse(lst.offer_slots[0].is_perm)
            self.assertEqual(lst.offer_slots[0].icon_url, "https://bloxfruitsvalues.com/media/kit/kitsune.webp")
            self.assertEqual(lst.want_slots[0].item.slug, "dough")

    def test_crowd_behavior_analyzer_learns_upgrades_markups_and_perm_spread(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cat = self._build_catalog(tdir)
            dough = cat.get_by_slug("dough")
            trex = cat.get_by_slug("t-rex")
            portal = cat.get_by_slug("portal")
            kit = cat.get_by_slug("kitsune")
            assert dough and trex and portal and kit
            kit_perm = FruitItem(
                name="Kitsune", slug="kitsune", category="Fruits",
                physical_value=480_000_000, perm_value=1_000_000_000, beli_price=8_000_000, demand=10,
            )

            learner = LiveMarketFeedLearner(tdir)
            bai = TradeBehaviorAI(tdir / "bai.json")
            bai.market_learner = learner

            listings = [
                # Consolidation upgrade: 2x T-Rex + Portal (50M) -> Dough (30M) wait or 2x Portal + T-Rex (40M) -> Dough (30M) (+33% markup on wanted)
                ParsedTradeListing(
                    they_offer=[(trex, 1), (portal, 1)],
                    they_want=[(dough, 1)],
                    mode="physical",
                    listing_id="u1",
                    offer_slots=[TradeSlotItem(trex, 1, False), TradeSlotItem(portal, 1, False)],
                    want_slots=[TradeSlotItem(dough, 1, False)],
                ),
                # Normal seller asking +50%
                ParsedTradeListing(
                    they_offer=[(trex, 1)],
                    they_want=[(dough, 1)],
                    mode="physical",
                    listing_id="s1",
                    offer_slots=[TradeSlotItem(trex, 1, False)],
                    want_slots=[TradeSlotItem(dough, 1, False)],
                ),
                # Perm seller asking 2x Kitsune phys (960M) vs Perm Kitsune (1B) -> -4%
                ParsedTradeListing(
                    they_offer=[(kit_perm, 1)],
                    they_want=[(kit, 2)],
                    mode="mixed",
                    listing_id="p1",
                    offer_slots=[TradeSlotItem(kit_perm, 1, True)],
                    want_slots=[TradeSlotItem(kit, 2, False)],
                    has_perm=True,
                ),
                # Open offers listing
                ParsedTradeListing(
                    they_offer=[(kit, 1)],
                    they_want=[],
                    wildcards=["Offers"],
                    mode="physical",
                    listing_id="o1",
                    offer_slots=[TradeSlotItem(kit, 1, False)],
                    want_slots=[],
                ),
            ]
            res = bai.train_from_live_market(listings, cat)
            ins = res.get("crowd_insights") or {}
            self.assertEqual(ins.get("analyzed_trades"), 4)
            self.assertGreater(ins.get("upgrade_pct", 0.0), 0.0)
            self.assertGreater(ins.get("open_offer_pct", 0.0), 0.0)
            self.assertNotEqual(ins.get("avg_normal_ask_markup_pct"), ins.get("avg_perm_ask_markup_pct"))
            self.assertIn("Crowd Behavior (4 traced)", bai.market_behavior_summary)

    def test_account_menu_can_do_only_hides_missing_renders_icons_and_has_trade_link(self) -> None:
        _ = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            (tdir / "cache" / "accounts").mkdir(parents=True, exist_ok=True)
            (tdir / "logs").mkdir(parents=True, exist_ok=True)
            inv = InventoryTracker(tdir / "cache" / "my_inventory.json")
            inv._stock = {"t-rex": 1}
            inv.save()

            cat = self._build_catalog(tdir)
            dough = cat.get_by_slug("dough")
            trex = cat.get_by_slug("t-rex")
            kit = cat.get_by_slug("kitsune")
            yeti = cat.get_by_slug("yeti")
            assert dough and trex and kit and yeti

            doable_win = ParsedTradeListing(
                they_offer=[(dough, 1)],
                they_want=[(trex, 1)],
                mode="physical",
                listing_id="deal-can-do-1",
                url="https://bloxfruitsvalues.com/trades/deal-can-do-1",
                offer_slots=[TradeSlotItem(dough, 1, False)],
                want_slots=[TradeSlotItem(trex, 1, False)],
            )
            missing_trade = ParsedTradeListing(
                they_offer=[(yeti, 1)],
                they_want=[(kit, 1)],
                mode="physical",
                listing_id="deal-missing-2",
                url="https://bloxfruitsvalues.com/trades/deal-missing-2",
                offer_slots=[TradeSlotItem(yeti, 1, False)],
                want_slots=[TradeSlotItem(kit, 1, False)],
            )

            win = AccountControlMenu(base_dir=tdir, catalog_getter=lambda: cat)
            try:
                self.assertTrue(win.chk_lst_can_do.isChecked())
                self.assertTrue(win.chk_lst_win.isChecked())
                win._on_hunter_live_finished(
                    [doable_win, missing_trade],
                    "Loaded 2 live trade(s)",
                )
                # Strictly hides MISSING_ITEMS; only doable WIN appears!
                self.assertEqual(win.tbl_listings.rowCount(), 1)
                self.assertIn("CAN_DO_NOW", win.tbl_listings.item(0, 0).text())
                self.assertIsNotNone(win.tbl_listings.cellWidget(0, 1))
                self.assertIsNotNone(win.tbl_listings.cellWidget(0, 2))
                act_w = win.tbl_listings.cellWidget(0, 5)
                self.assertIsNotNone(act_w)
                btns = act_w.findChildren(type(win.btn_scan_live))
                open_btns = [b for b in btns if "Open" in b.text()]
                self.assertEqual(len(open_btns), 1)
                self.assertEqual(open_btns[0].toolTip(), "https://bloxfruitsvalues.com/trades/deal-can-do-1")
            finally:
                win.close()

    def test_open_offers_wildcard_auto_solves_from_bag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cat = self._build_catalog(tdir)
            dough = cat.get_by_slug("dough")
            kit = cat.get_by_slug("kitsune")
            assert dough and kit
            hunter = AITradeHunter(tdir / "weights.json")
            open_dough = ParsedTradeListing(
                they_offer=[(dough, 1)],
                they_want=[],
                wildcards=["Offers"],
                mode="physical",
                listing_id="open-dough-1",
                url="https://bloxfruitsvalues.com/trades/open-dough-1",
                offer_slots=[TradeSlotItem(dough, 1, False)],
                want_slots=[],
            )
            open_kit = ParsedTradeListing(
                they_offer=[(kit, 1)],
                they_want=[],
                wildcards=["Offers"],
                mode="physical",
                listing_id="open-kit-2",
                url="https://bloxfruitsvalues.com/trades/open-kit-2",
                offer_slots=[TradeSlotItem(kit, 1, False)],
                want_slots=[],
            )
            stock = {"t-rex": 1, "fruit-8": 1, "shadow": 1, "dough": 2}
            matches = hunter.match_listings_to_bag(
                [open_dough, open_kit],
                stock=stock,
                win_only=True,
                can_do_only=True,
                beli_ok_only=True,
                catalog=cat,
            )
            # Bag can offer T-Rex (20M, $2.7M) + Fruit8 (6M, $900k) = 26M ($3.6M Beli -> 22% <= 40%) for 30M Dough & cannot afford Kitsune (480M)
            self.assertEqual(len(matches), 1)
            m = matches[0]
            self.assertEqual(m.status, "AUTO_OFFER")
            self.assertTrue(m.beli_ok)
            self.assertGreater(m.profit_bfv, 0)
            self.assertTrue(len(m.suggested_offer_slots) >= 1)
            self.assertTrue(all(s.item.slug != "dough" for s in m.suggested_offer_slots))  # no mirror!

    def test_built_in_coach_plan_and_ollama_fallback_without_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cat = self._build_catalog(tdir)
            hunter = AITradeHunter(tdir / "weights.json")
            bai = TradeBehaviorAI(tdir / "bai.json")
            opps = hunter.hunt_bag_opportunities(
                stock={"t-rex": 1, "shadow": 1, "portal": 1},
                catalog=cat,
                behavior_ai=bai,
                limit=5,
            )
            rep = hunter.build_self_learning_report(bai, cat)
            plan = generate_built_in_coach_plan(opps, rep, strategy="balanced")
            self.assertIn("Built-In AI Trading Plan", plan)
            self.assertNotIn("C:\\", plan)

            with patch("httpx.get", side_effect=RuntimeError("offline")):
                ok, out = ask_local_ai_coach_ollama(opps, rep)
                self.assertFalse(ok)
                self.assertIn("Built-In AI Trading Plan", out)

    def test_account_menu_auto_paste_hidden_and_auto_offer_widget(self) -> None:
        _ = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            (tdir / "cache" / "accounts").mkdir(parents=True, exist_ok=True)
            (tdir / "logs").mkdir(parents=True, exist_ok=True)
            inv = InventoryTracker(tdir / "cache" / "my_inventory.json")
            inv._stock = {"t-rex": 1, "fruit-8": 1}
            inv.save()
            cat = self._build_catalog(tdir)
            dough = cat.get_by_slug("dough")
            assert dough is not None

            open_dough = ParsedTradeListing(
                they_offer=[(dough, 1)],
                they_want=[],
                wildcards=["Offers"],
                mode="physical",
                listing_id="open-ui-1",
                url="https://bloxfruitsvalues.com/trades/open-ui-1",
                offer_slots=[TradeSlotItem(dough, 1, False)],
                want_slots=[],
            )
            win = AccountControlMenu(base_dir=tdir, catalog_getter=lambda: cat)
            try:
                self.assertTrue(win.paste_card.isHidden())
                win.btn_toggle_paste.setChecked(True)
                self.assertFalse(win.paste_card.isHidden())
                win.btn_toggle_paste.setChecked(False)
                self.assertTrue(win.paste_card.isHidden())

                win._on_hunter_live_finished([open_dough], "Loaded 1 live trade")
                self.assertEqual(win.tbl_listings.rowCount(), 1)
                self.assertIn("AUTO BAG", win.tbl_listings.item(0, 0).text())
                self.assertIsNotNone(win.tbl_listings.cellWidget(0, 2))
            finally:
                win.close()

    def test_win_or_fair_mode_includes_fair_trades_and_hides_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cat = self._build_catalog(tdir)
            dough = cat.get_by_slug("dough")
            trex = cat.get_by_slug("t-rex")
            buddha = cat.get_by_slug("buddha")
            gas = cat.get_by_slug("gas")
            yeti = cat.get_by_slug("yeti")
            assert dough and trex and buddha and gas and yeti

            win_lst = ParsedTradeListing(
                they_offer=[dough],
                they_want=[trex],
                listing_id="win1",
                offer_slots=[TradeSlotItem(dough, 1)],
                want_slots=[TradeSlotItem(trex, 1)],
            )
            fair_lst = ParsedTradeListing(
                they_offer=[dough],
                they_want=[trex, buddha],
                listing_id="fair1",
                offer_slots=[TradeSlotItem(dough, 1)],
                want_slots=[TradeSlotItem(trex, 1), TradeSlotItem(buddha, 1)],
            )
            loss_lst = ParsedTradeListing(
                they_offer=[trex],
                they_want=[dough],
                listing_id="loss1",
                offer_slots=[TradeSlotItem(trex, 1)],
                want_slots=[TradeSlotItem(dough, 1)],
            )
            missing_lst = ParsedTradeListing(
                they_offer=[gas],
                they_want=[yeti],
                listing_id="miss1",
                offer_slots=[TradeSlotItem(gas, 1)],
                want_slots=[TradeSlotItem(yeti, 1)],
            )

            hunter = AITradeHunter(tdir / "weights.json")
            stock = {"t-rex": 1, "buddha": 1, "dough": 1}

            strict_wins = hunter.match_listings_to_bag(
                [win_lst, fair_lst, loss_lst, missing_lst],
                stock=stock,
                win_only=True,
                allow_fair=False,
                can_do_only=True,
                catalog=cat,
            )
            self.assertEqual([m.listing.listing_id for m in strict_wins], ["win1"])

            win_or_fair = hunter.match_listings_to_bag(
                [fair_lst, loss_lst, missing_lst, win_lst],
                stock=stock,
                win_only=True,
                allow_fair=True,
                can_do_only=True,
                catalog=cat,
            )
            self.assertEqual([m.listing.listing_id for m in win_or_fair], ["win1", "fair1"])
            self.assertEqual(win_or_fair[1].status, "CAN_DO_NOW")
            self.assertEqual(win_or_fair[1].profit_bfv, 0)

            # Open offers where bag only has an equal-value dough (30M) for T-Rex + Buddha (30M) -> excluded in WIN-only, included in WIN/Fair
            open_equal = ParsedTradeListing(
                they_offer=[trex, buddha],
                they_want=[],
                wildcards=["Offers"],
                listing_id="open_eq",
                offer_slots=[TradeSlotItem(trex, 1), TradeSlotItem(buddha, 1)],
                want_slots=[],
            )
            self.assertEqual(
                hunter.match_listings_to_bag(
                    [open_equal],
                    stock={"dough": 1},
                    win_only=True,
                    allow_fair=False,
                    can_do_only=True,
                    catalog=cat,
                ),
                [],
            )
            auto_fair = hunter.match_listings_to_bag(
                [open_equal],
                stock={"dough": 1},
                win_only=True,
                allow_fair=True,
                can_do_only=True,
                catalog=cat,
            )
            self.assertEqual(len(auto_fair), 1)
            self.assertEqual(auto_fair[0].status, "AUTO_OFFER")
            self.assertEqual(auto_fair[0].profit_bfv, 0)

    def test_account_menu_win_fair_all_buttons_and_bag_selector(self) -> None:
        from PySide6.QtWidgets import QHeaderView

        _ = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            acc_dir = tdir / "cache" / "accounts"
            acc_dir.mkdir(parents=True, exist_ok=True)
            (tdir / "logs").mkdir(parents=True, exist_ok=True)

            (acc_dir / "accounts.json").write_text(
                json.dumps(
                    [
                        {"user_id": "111", "username": "small_acc", "display_name": "Small"},
                        {"user_id": "222", "username": "big_acc", "display_name": "Big"},
                    ]
                ),
                encoding="utf-8",
            )
            inv1 = InventoryTracker(acc_dir / "inv_111.json")
            inv1._stock = {"shadow": 1}
            inv1.save()
            inv2 = InventoryTracker(acc_dir / "inv_222.json")
            inv2._stock = {"shadow": 1, "buddha": 1, "t-rex": 1, "dough": 1}
            inv2.save()

            cat = self._build_catalog(tdir)
            shadow = cat.get_by_slug("shadow")
            dough = cat.get_by_slug("dough")
            trex = cat.get_by_slug("t-rex")
            buddha = cat.get_by_slug("buddha")
            gas = cat.get_by_slug("gas")
            yeti = cat.get_by_slug("yeti")
            kit = cat.get_by_slug("kitsune")
            assert shadow and dough and trex and buddha and gas and yeti and kit

            win_small = ParsedTradeListing(
                they_offer=[dough],
                they_want=[shadow],
                listing_id="w_small",
                offer_slots=[TradeSlotItem(dough, 1)],
                want_slots=[TradeSlotItem(shadow, 1)],
            )
            win_big = ParsedTradeListing(
                they_offer=[gas],
                they_want=[dough],
                listing_id="w_big",
                offer_slots=[TradeSlotItem(gas, 1)],
                want_slots=[TradeSlotItem(dough, 1)],
            )
            fair_deal = ParsedTradeListing(
                they_offer=[dough],
                they_want=[trex, buddha],
                listing_id="f_deal",
                offer_slots=[TradeSlotItem(dough, 1)],
                want_slots=[TradeSlotItem(trex, 1), TradeSlotItem(buddha, 1)],
            )
            miss_deal = ParsedTradeListing(
                they_offer=[yeti],
                they_want=[gas],
                listing_id="m_deal",
                offer_slots=[TradeSlotItem(yeti, 1)],
                want_slots=[TradeSlotItem(gas, 1)],
            )

            win = AccountControlMenu(base_dir=tdir, catalog_getter=lambda: cat)
            try:
                self.assertTrue(win.btn_mode_win.isChecked())
                self.assertFalse(win.btn_mode_fair.isChecked())
                self.assertFalse(win.btn_mode_all.isChecked())

                # Select small bag (uid:111 -> only buddha)
                idx1 = win.combo_hunter_bag.findData("uid:111")
                self.assertGreaterEqual(idx1, 0)
                win.combo_hunter_bag.setCurrentIndex(idx1)
                win._on_hunter_live_finished([win_small, win_big, fair_deal, miss_deal], "4 live")
                self.assertEqual(win.tbl_listings.rowCount(), 1)
                self.assertIn("CAN_DO_NOW", win.tbl_listings.item(0, 0).text())

                # Switch bag selector to big bag (uid:222 -> buddha, t-rex, dough)
                idx2 = win.combo_hunter_bag.findData("uid:222")
                self.assertGreaterEqual(idx2, 0)
                win.combo_hunter_bag.setCurrentIndex(idx2)
                self.assertEqual(win.tbl_listings.rowCount(), 2)

                # Switch to WIN or Fair mode -> adds fair_deal (total 3, miss_deal still hidden)
                win.btn_mode_fair.setChecked(True)
                self.assertEqual(win.tbl_listings.rowCount(), 3)
                statuses = [win.tbl_listings.item(r, 0).text() for r in range(win.tbl_listings.rowCount())]
                self.assertTrue(any("FAIR" in s for s in statuses))

                # Switch to All Market -> reveals miss_deal too (total 4)
                win.btn_mode_all.setChecked(True)
                self.assertEqual(win.tbl_listings.rowCount(), 4)

                # Verify column resize modes prevent icon columns from being squished
                hdr = win.tbl_listings.horizontalHeader()
                self.assertEqual(hdr.sectionResizeMode(1), QHeaderView.ResizeMode.Stretch)
                self.assertEqual(hdr.sectionResizeMode(2), QHeaderView.ResizeMode.Stretch)
                self.assertEqual(hdr.sectionResizeMode(5), QHeaderView.ResizeMode.Fixed)
            finally:
                win.close()

    def test_ollama_messy_ad_parser_arabic_franco_fallback_and_offline_safety(self) -> None:
        class _Resp:
            def __init__(self, status_code: int, payload: dict) -> None:
                self.status_code = status_code
                self._payload = payload

            def json(self) -> dict:
                return self._payload

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cat = self._build_catalog(tdir)

            # 1) Standard English ad hits fast regex without calling Ollama
            fast_res, fast_src = parse_pasted_trade_ads_with_ollama("Trading Dough for T-Rex + Buddha", cat)
            self.assertEqual(fast_src, "regex")
            self.assertEqual(len(fast_res), 1)
            self.assertEqual([x[0].slug for x in fast_res[0].they_offer], ["dough"])

            # 2) Arabic/Franco messy ad triggers Ollama JSON fallback & resolves valid catalog items
            mock_tags = _Resp(200, {"models": [{"name": "qwen2.5-coder:7b"}]})
            mock_gen = _Resp(
                200,
                {
                    "response": json.dumps(
                        {
                            "listings": [
                                {"offer": ["Dough", "T-Rex"], "want": ["Gas"], "mode": "physical"},
                                {"offer": ["UnknownFruit"], "want": ["Dough"], "mode": "physical"},
                            ]
                        }
                    )
                },
            )
            with patch("httpx.get", return_value=mock_tags), patch("httpx.post", return_value=mock_gen):
                oll_res, oll_src = parse_pasted_trade_ads_with_ollama("معايا دوج وتريكس عايز جاز", cat)
                self.assertEqual(oll_src, "ollama:qwen2.5-coder:7b")
                self.assertEqual(len(oll_res), 1)  # invalid item safely dropped
                self.assertEqual(sorted(x[0].slug for x in oll_res[0].they_offer), ["dough", "t-rex"])
                self.assertEqual([x[0].slug for x in oll_res[0].they_want], ["gas"])

            # 3) Offline Ollama degrades safely without raising
            with patch("httpx.get", side_effect=RuntimeError("offline")):
                off_res, off_src = parse_pasted_trade_ads_with_ollama("3andi 2 dough 3ayz gas", cat)
                self.assertEqual(off_res, [])
                self.assertTrue(off_src.startswith("error:"))

    def test_market_key_and_parse_market_key_roundtrip_and_normalization(self) -> None:
        # Test normalization
        self.assertEqual(market_key("  Kitsune ", is_perm=True), "kitsune:perm")
        self.assertEqual(market_key("KITSUNE", is_perm=False), "kitsune:physical")

        # Test roundtrip
        slug, is_perm = parse_market_key("dough:perm")
        self.assertEqual(slug, "dough")
        self.assertTrue(is_perm)

        slug, is_perm = parse_market_key("t-rex:physical")
        self.assertEqual(slug, "t-rex")
        self.assertFalse(is_perm)

        # Test no suffix
        slug, is_perm = parse_market_key(" Dough ")
        self.assertEqual(slug, "dough")
        self.assertFalse(is_perm)

    def test_scraper_single_item_prefers_image_key_over_banner_and_ui_rejects_banner(self) -> None:
        from io import BytesIO
        from PIL import Image
        from PySide6.QtWidgets import QLabel
        from bfv.scraper import _KNOWN_SITE_BANNER_IMAGE, _parse_single_item_page

        _ = QApplication.instance() or QApplication([])
        html_body = (
            '<title>Celestial Pain Value in Blox Fruits</title>'
            '<meta name="description" content="Celestial Pain is worth 1.23B" />'
            f'<img src="/media/{_KNOWN_SITE_BANNER_IMAGE}?w=256&format=webp" />'
            '<script>self.__next_f.push([1,"\\"imageKey\\":\\"e1/e1ac0dcbb727a9d56c68a10c46f02dc0.webp\\""])</script>'
        )
        parsed = _parse_single_item_page("celestial-pain", html_body)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed.image_path, "e1/e1ac0dcbb727a9d56c68a10c46f02dc0.webp")
        self.assertIn("e1/e1ac0dcbb727a9d56c68a10c46f02dc0.webp", parsed.image_url)

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            icons_dir = tdir / "cache" / "icons"
            icons_dir.mkdir(parents=True, exist_ok=True)
            (tdir / "logs").mkdir(parents=True, exist_ok=True)
            cat = self._build_catalog(tdir)

            # Save a valid square local icon for yellow-lightning -> must load from disk with 0 network
            sq_buf = BytesIO()
            Image.new("RGBA", (64, 64), (255, 220, 40, 255)).save(sq_buf, format="PNG")
            (icons_dir / "yellow-lightning.png").write_bytes(sq_buf.getvalue())

            # Save a corrupt 256x64 wide banner for celestial-pain -> UI must reject it
            ban_buf = BytesIO()
            Image.new("RGBA", (256, 64), (90, 20, 120, 255)).save(ban_buf, format="PNG")
            (icons_dir / "celestial-pain.png").write_bytes(ban_buf.getvalue())

            cp = FruitItem(
                slug="celestial-pain",
                name="Celestial Pain",
                category="Skins",
                physical_value=1_230_000_000,
                image_url="https://bloxfruitsvalues.com/media/e1/e1ac0dcbb727a9d56c68a10c46f02dc0.webp?w=256",
            )
            yl = FruitItem(
                slug="yellow-lightning",
                name="Yellow Lightning",
                category="Skins",
                physical_value=300_000_000,
            )

            class _ImgResp:
                status_code = 200
                content = sq_buf.getvalue()

            win = AccountControlMenu(base_dir=tdir, catalog_getter=lambda: cat)
            try:
                with patch("bfv.ui.tabs.hunter_tab.httpx.get", return_value=_ImgResp()) as mock_get:
                    # 1) Valid square local icon loads immediately with 0 HTTP calls
                    pm_yl = win._load_slot_pixmap(yl, size=24)
                    self.assertIsNotNone(pm_yl)
                    self.assertEqual(mock_get.call_count, 0)

                    # 2) Wide banner on disk is rejected, and calling _fetch_and_cache_icon_bg repairs it
                    win._fetch_and_cache_icon_bg(
                        "celestial-pain",
                        "https://bloxfruitsvalues.com/media/e1/e1ac0dcbb727a9d56c68a10c46f02dc0.webp?w=256",
                        cp,
                    )
                    pm_cp = win._load_slot_pixmap(cp, size=24)
                    self.assertIsNotNone(pm_cp)

                # 3) All-mode listing shows clear "Need ..." instead of raw MISSING_ITEMS and renders slot chips
                miss_deal = ParsedTradeListing(
                    they_offer=[cp],
                    they_want=[yl, yl],
                    listing_id="cp-test-1",
                    offer_slots=[TradeSlotItem(cp, 1, False)],
                    want_slots=[TradeSlotItem(yl, 2, False)],
                )
                win.btn_mode_all.setChecked(True)
                win._on_hunter_live_finished([miss_deal], "1 live")
                status_txt = win.tbl_listings.item(0, 0).text()
                self.assertIn("Need", status_txt)
                self.assertNotIn("MISSING_ITEMS", status_txt)
                want_w = win.tbl_listings.cellWidget(0, 2)
                assert want_w is not None
                labels = [lbl.text() for lbl in want_w.findChildren(QLabel)]
                self.assertTrue(any("×2" in t for t in labels))
            finally:
                win.close()

    def test_hub_listings_integration_and_in_app_trade_browser_routing(self) -> None:
        from bfv.trades_browser import TradesBrowserWindow

        _ = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            acc_dir = tdir / "cache" / "accounts"
            acc_dir.mkdir(parents=True, exist_ok=True)
            (tdir / "logs").mkdir(parents=True, exist_ok=True)
            (acc_dir / "accounts.json").write_text(
                json.dumps([{"user_id": "111", "username": "hub_user", "display_name": "HubUser"}]),
                encoding="utf-8",
            )
            inv = InventoryTracker(acc_dir / "inv_111.json")
            inv._stock = {"shadow": 1}
            inv.save()

            cat = self._build_catalog(tdir)
            win = AccountControlMenu(base_dir=tdir, catalog_getter=lambda: cat)
            try:
                idx = win.combo_hunter_bag.findData("uid:111")
                if idx >= 0:
                    win.combo_hunter_bag.setCurrentIndex(idx)

                hub_rows = [
                    {
                        "id": 42,
                        "mode": "physical",
                        "offering_json": [{"slug": "dough", "name": "Dough", "qty": 1, "unit_bfv": 30_000_000}],
                        "wanting_json": [{"slug": "shadow", "name": "Shadow", "qty": 1, "unit_bfv": 6_500_000}],
                        "open_to_offers": False,
                        "notes": "Quick hub deal",
                        "seller": {"display_name": "SellerOne", "roblox_username": "SellerRbx"},
                    }
                ]
                win._on_hub_trades_finished(hub_rows, "Loaded 1 BFV Hub listing(s)")
                self.assertEqual(win.tbl_listings.rowCount(), 1)
                self.assertIn("CAN_DO_NOW", win.tbl_listings.item(0, 0).text())

                act_w = win.tbl_listings.cellWidget(0, 5)
                assert act_w is not None
                btns = act_w.findChildren(type(win.btn_scan_live))
                offer_btns = [b for b in btns if "⚡" in b.text()]
                self.assertEqual(len(offer_btns), 1)

                with patch.object(win, "_open_in_app_trades_browser") as mock_open:
                    win._open_trade_listing_url("https://bloxfruitsvalues.com/trades/abc-123", "Trading Shadow")
                    mock_open.assert_called_once_with(
                        "https://bloxfruitsvalues.com/trades/abc-123",
                        quick_offer_text="Trading Shadow",
                    )
                self.assertTrue(callable(TradesBrowserWindow))
            finally:
                win.close()


if __name__ == "__main__":
    unittest.main()
