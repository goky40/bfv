"""Unit tests for scripts/build_site_prices_feed.py."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from bfv.games_scraper import GameItem
from scripts.build_site_prices_feed import (
    build_feed_payload,
    item_to_compact_dict,
    load_existing_feed,
    write_feed_atomic,
)


class TestBuildSitePricesFeed(unittest.TestCase):
    def test_compact_dict_normalizes_categories_and_https_images(self) -> None:
        mm2 = GameItem(
            slug="harvester",
            name="Harvester",
            game_id="mm2",
            category="",
            rarity="Ancient",
            value=343.0,
            value_low=270.0,
            value_high=343.0,
            demand="3/10",
            trend="Stable",
            image_url="https://gameful.com/media/1a/test.webp",
        )
        d_mm2 = item_to_compact_dict(mm2)
        self.assertEqual(d_mm2["c"], "Weapon")
        self.assertEqual(d_mm2["lo"], 270)
        self.assertEqual(d_mm2["hi"], 343)
        self.assertEqual(d_mm2["img"], "https://gameful.com/media/1a/test.webp")

        adopt = GameItem(
            slug="shadow-dragon",
            name="Shadow Dragon",
            game_id="adoptme",
            category="Category",
            rarity="Legendary",
            value=632.5,
            demand="7/10",
            trend="Stable",
            image_url="http://insecure.example/x.png",
            variants={"fr": 632.5, "nfr": 1196.25, "bad": 0.0},
        )
        d_ad = item_to_compact_dict(adopt)
        self.assertEqual(d_ad["c"], "Pet")
        self.assertNotIn("img", d_ad)
        self.assertEqual(d_ad["vs"], {"FR": 632.5, "NFR": 1196.25})

    def test_build_payload_preserves_healthy_fallback_on_empty_scrape(self) -> None:
        existing = {
            "bfv": [{"s": f"f{i}", "n": f"F{i}", "v": 100} for i in range(60)],
            "mm2": [{"s": f"m{i}", "n": f"M{i}", "v": 10} for i in range(45)],
            "adoptme": [{"s": f"a{i}", "n": f"A{i}", "v": 5} for i in range(45)],
        }
        payload, notes = build_feed_payload(
            existing=existing,
            bfv_rows=None,
            mm2_items=[],
            adoptme_items=[
                GameItem(slug=f"p{i}", name=f"Pet {i}", game_id="adoptme", value=1.0 + i)
                for i in range(50)
            ],
            updated_at="2026-12-31T00:00:00Z",
        )
        self.assertEqual(payload["counts"], {"bfv": 60, "mm2": 45, "adoptme": 50})
        self.assertTrue(notes["bfv"].startswith("kept_previous"))
        self.assertTrue(notes["mm2"].startswith("kept_previous"))
        self.assertTrue(notes["adoptme"].startswith("fresh"))

        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "data" / "prices.json"
            write_feed_atomic(out, payload)
            loaded = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(loaded["schema"], 1)
            self.assertEqual(len(load_existing_feed(out)["adoptme"]), 50)


if __name__ == "__main__":
    unittest.main()
