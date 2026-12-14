from __future__ import annotations

import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from bfv.models import FruitItem
from bfv.scraper import _extract_list_items_from_rsc, _parse_single_item_page, parse_stock_payload
from scripts.sync_market_to_supabase import main as sync_main


def _wrap_next_rsc(payload_str: str) -> str:
    escaped = json.dumps(payload_str)
    return f"<html><script>self.__next_f.push([1,{escaped}])</script></html>"


class StockAndSyncTests(unittest.TestCase):
    def test_fruit_item_optional_fields_default_zero_and_roundtrip(self) -> None:
        item = FruitItem(slug="kitsune", name="Kitsune")
        self.assertEqual(item.robux_price, 0)
        self.assertEqual(item.perm_demand, 0)
        self.assertEqual(item.value_min, 0)
        self.assertEqual(item.value_max, 0)

        legacy_dict = {
            "slug": "dough",
            "name": "Dough",
            "physical_value": 30_000_000,
        }
        restored = FruitItem.from_dict(legacy_dict)
        self.assertEqual(restored.robux_price, 0)
        self.assertEqual(restored.perm_demand, 0)

        rich = FruitItem(
            slug="west-dragon",
            name="West Dragon",
            robux_price=5000,
            perm_demand=9,
            value_min=2_800_000_000,
            value_max=3_000_000_000,
        )
        roundtrip = FruitItem.from_dict(rich.to_dict())
        self.assertEqual(roundtrip.robux_price, 5000)
        self.assertEqual(roundtrip.perm_demand, 9)
        self.assertEqual(roundtrip.value_min, 2_800_000_000)
        self.assertEqual(roundtrip.value_max, 3_000_000_000)

    def test_extract_list_items_parses_robux_and_perm_demand(self) -> None:
        rsc_obj = {
            "id": "1",
            "name": "West Dragon",
            "pictureRead": "x",
            "href": "/items/west-dragon",
            "value": "2.88B",
            "demand": 8,
            "trend": {"text": "Overpaid"},
            "rarity": {"text": "Mythical"},
            "facts": [
                {"label": "Category", "figure": "Fruits"},
                {"label": "Beli Price", "figure": "15000000"},
            ],
            "faces": {
                "Permanent": {
                    "value": "5.64B",
                    "demand": 9,
                    "facts": [{"label": "Robux Price", "figure": "5000"}],
                }
            },
        }
        items = _extract_list_items_from_rsc(
            json.dumps(rsc_obj, separators=(",", ":")), "Fruits"
        )
        self.assertEqual(len(items), 1)
        it = items[0]
        self.assertEqual(it.slug, "west-dragon")
        self.assertEqual(it.robux_price, 5000)
        self.assertEqual(it.perm_demand, 9)
        self.assertEqual(it.value_min, 0)
        self.assertEqual(it.value_max, 0)

    def test_parse_single_item_page_optional_fields(self) -> None:
        html = (
            "<html><head><title>Fruit Notifier Value in Blox Fruits</title>"
            '<meta name="description" content="Fruit Notifier is worth 2.64B"></head>'
            "<body>"
            + _wrap_next_rsc(
                '{"label":"Category","figure":"Gamepasses"},{"label":"Robux Price","figure":"2700"}'
            )
            + "</body></html>"
        )
        it = _parse_single_item_page("fruit-notifier", html)
        self.assertIsNotNone(it)
        assert it is not None
        self.assertEqual(it.robux_price, 2700)
        self.assertEqual(it.category, "Gamepasses")

    def test_parse_stock_payload_normal_and_mirage(self) -> None:
        dealers_payload = json.dumps(
            [
                {
                    "id": "blox-fruit-dealer",
                    "name": "Normal Stock",
                    "where": "All Seas",
                    "everyMinutes": 240,
                    "current": {
                        "startsAt": "2026-12-14T16:00:00.000Z",
                        "endsAt": "2026-12-14T20:00:00.000Z",
                    },
                    "items": [
                        {"name": "Rocket", "price": {"amount": "5000", "unit": "Beli"}},
                        {"name": "T-Rex", "price": {"amount": "2700000", "unit": "Beli"}},
                    ],
                },
                {
                    "id": "mirage-dealer",
                    "name": "Mirage Stock",
                    "where": "Mirage Island",
                    "everyMinutes": 120,
                    "current": {
                        "startsAt": "2026-12-14T16:00:00.000Z",
                        "endsAt": "2026-12-14T18:00:00.000Z",
                    },
                    "items": [
                        {"name": "Buddha", "price": {"amount": "1200000", "unit": "Beli"}, "robuxPrice": 1650}
                    ],
                },
            ],
            separators=(",", ":"),
        )
        parsed = parse_stock_payload(
            _wrap_next_rsc(dealers_payload),
            fetched_at=datetime(2026, 12, 14, 17, 0, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(parsed["normal"]["cycle_start"], "2026-12-14T16:00:00Z")
        self.assertEqual(parsed["normal"]["cycle_end"], "2026-12-14T20:00:00Z")
        self.assertEqual(len(parsed["normal"]["items"]), 2)
        self.assertEqual(parsed["normal"]["items"][1]["slug"], "t-rex")
        self.assertEqual(parsed["mirage"]["cycle_end"], "2026-12-14T18:00:00Z")
        self.assertEqual(parsed["mirage"]["items"][0]["robux_price"], 1650)

    def test_sync_cli_dry_run_does_not_require_supabase_env(self) -> None:
        mock_stock = {
            "source": "https://bloxfruitsvalues.com/stock",
            "fetched_at": "2026-12-14T17:00:00Z",
            "normal": {
                "cycle_start": "2026-12-14T16:00:00Z",
                "cycle_end": "2026-12-14T20:00:00Z",
                "items": [{"slug": "rocket", "name": "Rocket", "beli_price": 5000}],
            },
            "mirage": {
                "cycle_start": "2026-12-14T16:00:00Z",
                "cycle_end": "2026-12-14T18:00:00Z",
                "items": [{"slug": "ice", "name": "Ice", "beli_price": 350000}],
            },
        }
        with patch("scripts.sync_market_to_supabase.fetch_live_stock", return_value=mock_stock):
            rc = sync_main(["--mode", "stock", "--dry-run"])
            self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
