from __future__ import annotations

import asyncio
import html
import json
import logging
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import Any
from collections.abc import Callable

import httpx
from PIL import Image

from .models import FruitItem, PriceChange, format_value, normalize_name, parse_value

_log = logging.getLogger(__name__)
BASE_URL = "https://bloxfruitsvalues.com"
_KNOWN_SITE_BANNER_IMAGE = "a1/a1653fee76848028980835519727c777.webp"


def _is_banner_dimensions(width: int, height: int) -> bool:
    """Reject wide banner logos (e.g., 256x64 site header) or tiny corrupt thumbnails."""
    return width <= 0 or height <= 0 or width >= height * 2 or width < 16 or height < 16


LIST_ENDPOINTS = [
    ("Fruits", f"{BASE_URL}/value-list/fruits"),
    ("Skins", f"{BASE_URL}/value-list/skins"),
    ("Limiteds", f"{BASE_URL}/value-list/limiteds"),
    ("Gamepasses", f"{BASE_URL}/value-list/gamepasses"),
]
SITEMAP_URL = f"{BASE_URL}/sitemaps/bloxfruits.xml"
STOCK_URL = f"{BASE_URL}/stock"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

# Authoritative in-game Blox Fruits Dealer Beli prices (prevents website RSC table shifts
# where neighboring fruits' Beli values were swapped on bloxfruitsvalues.com).
CANONICAL_FRUIT_BELI: dict[str, int] = {
    "rocket": 5_000,
    "spin": 7_500,
    "blade": 30_000,
    "spring": 60_000,
    "bomb": 80_000,
    "smoke": 100_000,
    "spike": 180_000,
    "flame": 250_000,
    "ice": 350_000,
    "sand": 420_000,
    "dark": 500_000,
    "eagle": 550_000,
    "diamond": 600_000,
    "light": 650_000,
    "rubber": 750_000,
    "ghost": 940_000,
    "magma": 960_000,
    "quake": 1_000_000,
    "buddha": 1_200_000,
    "love": 1_300_000,
    "creation": 1_400_000,
    "spider": 1_500_000,
    "sound": 1_700_000,
    "phoenix": 1_800_000,
    "portal": 1_900_000,
    "lightning": 2_100_000,
    "pain": 2_300_000,
    "blizzard": 2_400_000,
    "gravity": 2_500_000,
    "mammoth": 2_700_000,
    "t-rex": 2_700_000,
    "dough": 2_800_000,
    "shadow": 2_900_000,
    "venom": 3_000_000,
    "gas": 3_200_000,
    "spirit": 3_400_000,
    "tiger": 5_000_000,
    "yeti": 5_000_000,
    "magnet": 6_000_000,
    "kitsune": 8_000_000,
    "control": 9_000_000,
    "east-dragon": 15_000_000,
    "west-dragon": 15_000_000,
}


def _decode_rsc(body: str) -> str:
    chunks = re.findall(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)', body, re.S)
    parts: list[str] = []
    for c in chunks:
        try:
            parts.append(json.loads('"' + c + '"'))
        except (json.JSONDecodeError, ValueError):
            continue
    return "".join(parts)


def _build_aliases(name: str, slug: str) -> list[str]:
    aliases: set[str] = set()
    norm = normalize_name(name)
    if norm:
        aliases.add(norm)
    slug_norm = normalize_name(slug)
    if slug_norm:
        aliases.add(slug_norm)
    # Compact without spaces (e.g. "trex" for "T-Rex")
    compact = norm.replace(" ", "")
    if len(compact) >= 3:
        aliases.add(compact)
    # Handle Dragon variants and known in-game naming quirks
    words = norm.split()
    if len(words) == 2 and words[1] == "dragon":
        aliases.add(f"dragon {words[0]}")
    # Common in-game shorthand: "Hellfire (Gas)" normalizes to "hellfire gas"
    # Also add first word for unique skin prefixes? No, avoid colliding with base fruits.
    return sorted(aliases)


def _valuation_status(raw_value: str, numeric_value: int) -> str:
    raw = re.sub(r"\s+", "", str(raw_value or "")).upper()
    if numeric_value > 0:
        return "priced"
    if raw in {"O/C", "C/C"}:
        return "offer_only"
    return "unpriced"


def _extract_list_items_from_rsc(rsc: str, default_category: str) -> list[FruitItem]:
    items: list[FruitItem] = []
    decoder = json.JSONDecoder()
    seen_slugs: set[str] = set()

    for m in re.finditer(r'\{"id":"[^"]+","name":"[^"]+","pictureRead":', rsc):
        start = m.start()
        try:
            obj, _ = decoder.raw_decode(rsc, start)
        except (json.JSONDecodeError, ValueError):
            continue
        if not isinstance(obj, dict):
            continue
        name = str(obj.get("name", "")).strip()
        href = str(obj.get("href", "")).strip()
        if not name or "/items/" not in href:
            continue
        slug = href.split("/items/")[-1].split("#")[0].split("?")[0].strip().lower()
        if not slug or slug in seen_slugs:
            continue
        seen_slugs.add(slug)

        val_str = str(obj.get("value", "0") or "0")
        val_int = parse_value(val_str)

        perm_str = ""
        perm_int = 0
        perm_demand = 0
        perm_robux_price = 0
        faces = obj.get("faces")
        if isinstance(faces, dict):
            perm_obj = faces.get("Permanent")
            if isinstance(perm_obj, dict):
                if perm_obj.get("value"):
                    perm_str = str(perm_obj["value"])
                    perm_int = parse_value(perm_str)
                try:
                    perm_demand = int(perm_obj.get("demand") or 0)
                except (ValueError, TypeError):
                    perm_demand = 0
                perm_facts = perm_obj.get("facts")
                if isinstance(perm_facts, list):
                    for pf in perm_facts:
                        if isinstance(pf, dict) and pf.get("label") == "Robux Price" and pf.get("figure"):
                            perm_robux_price = parse_value(str(pf["figure"]))

        if perm_demand <= 0:
            try:
                perm_demand = int(obj.get("permDemand") or obj.get("perm_demand") or 0)
            except (ValueError, TypeError):
                perm_demand = 0

        rarity = ""
        r_obj = obj.get("rarity")
        if isinstance(r_obj, dict):
            rarity = str(r_obj.get("text", "") or "")

        trend = ""
        t_obj = obj.get("trend")
        if isinstance(t_obj, dict):
            trend = str(t_obj.get("text", "") or "")

        demand = 0
        try:
            demand = int(obj.get("demand") or 0)
        except (ValueError, TypeError):
            demand = 0

        category = default_category
        beli_price = 0
        robux_price = 0
        facts = obj.get("facts")
        if isinstance(facts, list):
            for f in facts:
                if not isinstance(f, dict):
                    continue
                lbl = f.get("label")
                fig = f.get("figure")
                if lbl == "Category" and fig:
                    category = str(fig)
                elif lbl == "Beli Price" and fig:
                    beli_price = parse_value(str(fig))
                elif lbl == "Robux Price" and fig:
                    robux_price = parse_value(str(fig))
        if robux_price <= 0:
            robux_price = parse_value(obj.get("robuxPrice") or obj.get("robux_price") or perm_robux_price)
        if slug in CANONICAL_FRUIT_BELI:
            beli_price = CANONICAL_FRUIT_BELI[slug]

        value_min = parse_value(obj.get("valueMin") or obj.get("value_min") or 0)
        value_max = parse_value(obj.get("valueMax") or obj.get("value_max") or 0)

        image_path = str(obj.get("image", "") or "").lstrip("/")
        image_url = (
            f"{BASE_URL}/media/{image_path}?w=256&format=webp&v=unmarked-v1"
            if image_path
            else ""
        )

        items.append(
            FruitItem(
                slug=slug,
                name=name,
                category=category,
                rarity=rarity,
                physical_value=val_int,
                physical_str=format_value(val_int) if val_int > 0 else val_str,
                valuation_status=_valuation_status(val_str, val_int),
                perm_value=perm_int,
                perm_str=format_value(perm_int) if perm_int > 0 else perm_str,
                beli_price=beli_price,
                demand=demand,
                trend=trend,
                image_path=image_path,
                image_url=image_url,
                aliases=_build_aliases(name, slug),
                robux_price=robux_price,
                perm_demand=perm_demand,
                value_min=value_min,
                value_max=value_max,
            )
        )
    return items


def _parse_single_item_page(slug: str, body: str) -> FruitItem | None:
    rsc = _decode_rsc(body)

    # Extract display name from <title> ("Hellfire Gas Value in Blox Fruits ...")
    name = ""
    m_title = re.search(r"<title[^>]*>(.*?)</title>", body, re.S | re.I)
    if m_title:
        raw_t = html.unescape(m_title.group(1)).strip()
        m_name = re.match(r"^(.+?)\s+Value\s+in\s+Blox\s+Fruits", raw_t, re.I)
        if m_name:
            name = m_name.group(1).strip()
    if not name:
        name = slug.replace("-", " ").title()

    # Extract physical value from meta description first (very reliable)
    val_str = "0"
    m_desc = re.search(r'<meta\s+name="description"\s+content="([^"]+)"', body, re.I)
    if m_desc:
        desc_text = html.unescape(m_desc.group(1))
        m_val = re.search(r"\bis\s+worth\s+((?:[0-9][0-9.,]*[KMBT]?)|(?:O/C|C/C))\b", desc_text, re.I)
        if m_val:
            val_str = m_val.group(1)

    if val_str == "0":
        m_v = re.search(r'"value":"((?:[0-9][0-9.,]*[KMBT]?)|(?:O/C|C/C))"', rsc, re.I)
        if m_v:
            val_str = m_v.group(1)

    val_int = parse_value(val_str)

    # Extract Permanent value if available
    perm_str = ""
    perm_int = 0
    m_perm = re.search(r'"Permanent":\{"value":"([0-9][0-9.,]*[KMBT]?)"', rsc)
    if m_perm:
        perm_str = m_perm.group(1)
        perm_int = parse_value(perm_str)

    # Extract rarity & category from facts
    category = "Fruits"
    m_cat = re.search(r'"label":"Category","figure":"([^"]+)"', rsc)
    if m_cat:
        category = m_cat.group(1)

    rarity = ""
    m_rar = re.search(r'"rarity":\{"text":"([^"]+)"', rsc)
    if m_rar:
        rarity = m_rar.group(1)

    demand = 0
    m_dem = re.search(r'"demand":(\d+)', rsc)
    if m_dem:
        demand = int(m_dem.group(1))

    trend = ""
    m_tr = re.search(r'"trend":\{"text":"([^"]+)"', rsc)
    if m_tr:
        trend = m_tr.group(1)

    beli_price = 0
    m_beli = re.search(r'"label":"Beli Price","figure":"([^"]+)"', rsc)
    if m_beli:
        beli_price = parse_value(m_beli.group(1))
    if slug in CANONICAL_FRUIT_BELI:
        beli_price = CANONICAL_FRUIT_BELI[slug]

    robux_price = 0
    m_rbx = re.search(r'"label":"Robux Price","figure":"([^"]+)"', rsc)
    if m_rbx:
        robux_price = parse_value(m_rbx.group(1))

    perm_demand = 0
    m_pdem = re.search(r'"Permanent":\{.*?"demand":(\d+)', rsc, re.S)
    if m_pdem:
        perm_demand = int(m_pdem.group(1))

    value_min = 0
    m_vmin = re.search(r'"valueMin":([0-9]+|"[^"]+")', rsc)
    if m_vmin:
        value_min = parse_value(m_vmin.group(1).strip('"'))

    value_max = 0
    m_vmax = re.search(r'"valueMax":([0-9]+|"[^"]+")', rsc)
    if m_vmax:
        value_max = parse_value(m_vmax.group(1).strip('"'))

    # Extract primary image path: prefer RSC imageKey / JSON-LD / item-image testId,
    # matching .webp/.png/.jpg so PNG items never fall through to unrelated page images,
    # while avoiding the site-wide 256x64 navbar banner (a1/a1653fee...).
    image_path = ""
    for pat, hay in (
        (r'"imageKey":"([0-9a-f]{2}/[0-9a-f]{32}\.(?:webp|png|jpe?g))"', rsc),
        (r'"image":"https?://[^"]+/media/([0-9a-f]{2}/[0-9a-f]{32}\.(?:webp|png|jpe?g))', body),
        (r'data-testid="item-image"[^>]*\bsrc="/media/([0-9a-f]{2}/[0-9a-f]{32}\.(?:webp|png|jpe?g))', body),
    ):
        m_img = re.search(pat, hay, re.I)
        if m_img and m_img.group(1) != _KNOWN_SITE_BANNER_IMAGE:
            image_path = m_img.group(1)
            break

    if not image_path:
        for m_img in re.finditer(r"/media/([0-9a-f]{2}/[0-9a-f]{32}\.(?:webp|png|jpe?g))", body, re.I):
            cand_path = m_img.group(1)
            if cand_path != _KNOWN_SITE_BANNER_IMAGE:
                image_path = cand_path
                break

    image_url = (
        f"{BASE_URL}/media/{image_path}?w=256&format=webp&v=unmarked-v1"
        if image_path
        else ""
    )

    return FruitItem(
        slug=slug,
        name=name,
        category=category,
        rarity=rarity,
        physical_value=val_int,
        physical_str=format_value(val_int) if val_int > 0 else val_str,
        valuation_status=_valuation_status(val_str, val_int),
        perm_value=perm_int,
        perm_str=format_value(perm_int) if perm_int > 0 else perm_str,
        beli_price=beli_price,
        demand=demand,
        trend=trend,
        image_path=image_path,
        image_url=image_url,
        aliases=_build_aliases(name, slug),
        robux_price=robux_price,
        perm_demand=perm_demand,
        value_min=value_min,
        value_max=value_max,
    )


def _normalize_iso_utc(raw_ts: str | None, fallback_dt: datetime) -> str:
    """Parse an ISO-8601 timestamp string into canonical UTC ISO-8601 ('...Z')."""
    if raw_ts:
        txt = str(raw_ts).strip()
        if txt.endswith("Z"):
            txt = txt[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(txt).astimezone(timezone.utc)
            return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        except (ValueError, TypeError):
            return ""
    return fallback_dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _default_stock_cycle(now_utc: datetime, hours: int) -> tuple[datetime, datetime]:
    """Compute aligned UTC stock cycle boundaries (4h for normal, 2h for mirage)."""
    start_hour = (now_utc.hour // hours) * hours
    start_dt = now_utc.replace(hour=start_hour, minute=0, second=0, microsecond=0)
    return start_dt, start_dt + timedelta(hours=hours)


def _stock_slug(name: str, obj: dict[str, Any]) -> str:
    raw_key = str(obj.get("valueKey") or obj.get("slug") or "").strip().lower()
    if raw_key:
        if "/items/" in raw_key:
            raw_key = raw_key.split("/items/")[-1]
        raw_key = raw_key.strip("/#? ")
        if raw_key:
            return raw_key
    return normalize_name(name).replace(" ", "-")


def _parse_dealer_stock_block(obj: dict[str, Any], cycle_hours: int, now_utc: datetime) -> dict[str, Any]:
    cur = obj.get("current") if isinstance(obj.get("current"), dict) else {}
    rotations = obj.get("rotations") if isinstance(obj.get("rotations"), list) else []
    now_rot = next(
        (r for r in rotations if isinstance(r, dict) and r.get("state") == "now"),
        {},
    )
    fallback_start, fallback_end = _default_stock_cycle(now_utc, cycle_hours)
    cycle_start = _normalize_iso_utc(cur.get("startsAt") or now_rot.get("startsAt"), fallback_start)
    cycle_end = _normalize_iso_utc(cur.get("endsAt") or now_rot.get("endsAt"), fallback_end)

    raw_list = obj.get("items")
    if not isinstance(raw_list, list) or not raw_list:
        raw_list = now_rot.get("items") if isinstance(now_rot.get("items"), list) else []

    parsed_items: list[dict[str, Any]] = []
    seen_slugs: set[str] = set()
    for entry in raw_list:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        if not name:
            continue
        slug = _stock_slug(name, entry)
        if not slug or slug in seen_slugs:
            continue
        seen_slugs.add(slug)

        beli_price = 0
        robux_price = 0
        price_obj = entry.get("price")
        if isinstance(price_obj, dict):
            amount_val = parse_value(price_obj.get("amount"))
            unit_str = str(price_obj.get("unit") or "").strip().lower()
            if "robux" in unit_str:
                robux_price = amount_val
            else:
                beli_price = amount_val
        else:
            beli_price = parse_value(entry.get("beli_price") or entry.get("beliPrice") or 0)

        if robux_price <= 0:
            robux_price = parse_value(entry.get("robuxPrice") or entry.get("robux_price") or 0)
        if beli_price <= 0 and slug in CANONICAL_FRUIT_BELI:
            beli_price = CANONICAL_FRUIT_BELI[slug]

        row: dict[str, Any] = {
            "slug": slug,
            "name": name,
            "beli_price": beli_price,
        }
        if robux_price > 0:
            row["robux_price"] = robux_price
        parsed_items.append(row)

    return {
        "cycle_start": cycle_start,
        "cycle_end": cycle_end,
        "items": parsed_items,
    }


def parse_stock_payload(body: str, fetched_at: datetime | None = None) -> dict[str, Any]:
    """Parse Next.js RSC HTML from bloxfruitsvalues.com/stock into normal & mirage blocks."""
    now_utc = (fetched_at or datetime.now(timezone.utc)).astimezone(timezone.utc)
    rsc = _decode_rsc(body)
    decoder = json.JSONDecoder()

    dealers: dict[str, dict[str, Any]] = {}
    for m in re.finditer(r'\{"id":"(blox-fruit-dealer|mirage-dealer)"', rsc):
        try:
            obj, _ = decoder.raw_decode(rsc, m.start())
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(obj, dict) and obj.get("id"):
            dealers[str(obj["id"])] = obj

    norm_start, norm_end = _default_stock_cycle(now_utc, 4)
    mir_start, mir_end = _default_stock_cycle(now_utc, 2)

    normal_block = (
        _parse_dealer_stock_block(dealers["blox-fruit-dealer"], 4, now_utc)
        if "blox-fruit-dealer" in dealers
        else {
            "cycle_start": _normalize_iso_utc(None, norm_start),
            "cycle_end": _normalize_iso_utc(None, norm_end),
            "items": [],
        }
    )
    mirage_block = (
        _parse_dealer_stock_block(dealers["mirage-dealer"], 2, now_utc)
        if "mirage-dealer" in dealers
        else {
            "cycle_start": _normalize_iso_utc(None, mir_start),
            "cycle_end": _normalize_iso_utc(None, mir_end),
            "items": [],
        }
    )

    return {
        "source": STOCK_URL,
        "fetched_at": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "normal": normal_block,
        "mirage": mirage_block,
    }


async def fetch_live_stock_async(timeout: float = 15.0) -> dict[str, Any]:
    """Fetch and parse live Normal (4h) and Mirage (2h) Blox Fruits Dealer stocks."""
    last_err: Exception | None = None
    async with httpx.AsyncClient(
        headers=HEADERS,
        timeout=httpx.Timeout(timeout, connect=min(8.0, timeout)),
        follow_redirects=True,
    ) as client:
        for attempt in range(2):
            try:
                resp = await client.get(STOCK_URL)
                if resp.status_code == 200 and resp.text:
                    return parse_stock_payload(resp.text)
                last_err = RuntimeError(f"HTTP {resp.status_code} from {STOCK_URL}")
            except (httpx.HTTPError, OSError, ValueError) as exc:
                last_err = exc
            await asyncio.sleep(0.4 * (attempt + 1))
    raise RuntimeError(f"Failed to fetch live stock from {STOCK_URL}: {last_err}")


def fetch_live_stock(timeout: float = 15.0) -> dict[str, Any]:
    """Synchronous wrapper returning live Normal (4h) and Mirage (2h) stock data."""
    return asyncio.run(fetch_live_stock_async(timeout=timeout))


class PriceCatalog:
    """Thread-safe live catalog of Blox Fruits prices & official icons."""

    def __init__(
        self,
        cache_dir: Path | str = "cache",
        refresh_interval_sec: int | None = 86_400,
        schedule_label: str = "daily",
        on_updated: Callable[[list[FruitItem], str], None] | None = None,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.icons_dir = self.cache_dir / "icons"
        self.prices_file = self.cache_dir / "prices.json"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.icons_dir.mkdir(parents=True, exist_ok=True)

        self.refresh_interval_sec = refresh_interval_sec
        self.schedule_label = schedule_label
        self.on_updated = on_updated

        self._lock = threading.RLock()
        self._items_by_slug: dict[str, FruitItem] = {}
        self._alias_map: dict[str, FruitItem] = {}
        self.recent_changes: list[PriceChange] = []
        self.last_updated: float = 0.0
        self.status_text: str = "Loading cache..."

        self._stop_event = threading.Event()
        self._refresh_event = threading.Event()
        self._thread: threading.Thread | None = None

        self.load_cache()

    def load_cache(self) -> int:
        if not self.prices_file.exists():
            return 0
        try:
            data = json.loads(self.prices_file.read_text(encoding="utf-8"))
            raw_items = data.get("items", [])
            items = [FruitItem.from_dict(d) for d in raw_items]
            repaired = False
            for it in items:
                canon = CANONICAL_FRUIT_BELI.get(it.slug)
                if canon is not None and it.beli_price != canon:
                    it.beli_price = canon
                    repaired = True
            updated_ts = float(data.get("updated_at", 0.0))
            if repaired:
                self._save_cache(items, updated_ts)
            self._set_items(items, updated_ts, "Cached")
            return len(items)
        except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
            _log.debug("Price cache load skipped: %s", exc)
            return 0

    def _save_cache(self, items: list[FruitItem], updated_at: float) -> None:
        payload = {
            "source": f"{BASE_URL}/value-list",
            "updated_at": updated_at,
            "count": len(items),
            "items": [it.to_dict() for it in items],
        }
        tmp = self.prices_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.prices_file)

    def _append_price_history(
        self, items: list[FruitItem], updated_at: float, previous: dict[str, FruitItem]
    ) -> None:
        """Append compact changed-price events, or one compact catalog snapshot per day."""
        path = self.cache_dir / "price_history.jsonl"
        now = datetime.fromtimestamp(updated_at)
        changed = []
        for item in items:
            old = previous.get(item.slug)
            if old is None or any((
                old.physical_value != item.physical_value,
                old.perm_value != item.perm_value,
                old.demand != item.demand,
                old.trend != item.trend,
                old.valuation_status != item.valuation_status,
            )):
                changed.append({
                    "slug": item.slug,
                    "physical_bfv": item.physical_value,
                    "perm_bfv": item.perm_value,
                    "demand": item.demand,
                    "trend": item.trend,
                    "valuation_status": item.valuation_status,
                })
        try:
            from .market_intel import update_compact_price_history

            update_compact_price_history(self.cache_dir, items, updated_at)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            _log.debug("Compact price history update failed: %s", exc)
        try:
            if changed:
                records = [{"ts": round(updated_at, 3), "catalog_updated_at": round(updated_at, 3),
                            "kind": "price_change", "item": row} for row in changed]
            else:
                last_date = ""
                if path.exists():
                    with path.open("rb") as f:
                        f.seek(0, 2)
                        size = f.tell()
                        f.seek(max(0, size - 8192))
                        lines = f.read().decode("utf-8", errors="ignore").splitlines()
                    for line in reversed(lines):
                        try:
                            last_date = str(json.loads(line).get("date", ""))
                            break
                        except (json.JSONDecodeError, ValueError, AttributeError):
                            continue
                if last_date == now.strftime("%Y-%m-%d"):
                    return
                records = [{
                    "ts": round(updated_at, 3), "catalog_updated_at": round(updated_at, 3),
                    "date": now.strftime("%Y-%m-%d"), "kind": "daily_snapshot",
                    "items": [{"slug": it.slug, "physical_bfv": it.physical_value,
                               "perm_bfv": it.perm_value, "demand": it.demand,
                               "trend": it.trend, "valuation_status": it.valuation_status}
                              for it in items],
                }]
            with path.open("a", encoding="utf-8", newline="\n") as f:
                for record in records:
                    f.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
                f.flush()
        except OSError:
            # Historical analytics must never prevent a successful catalog refresh.
            return

    def _set_items(self, items: list[FruitItem], updated_at: float, status: str) -> None:
        with self._lock:
            self._items_by_slug = {}
            self._alias_map = {}
            for it in items:
                # Re-verify local icon path
                icon_png = self.icons_dir / f"{it.slug}.png"
                if icon_png.exists():
                    it.local_icon = str(icon_png)
                self._items_by_slug[it.slug] = it
                for a in it.aliases or _build_aliases(it.name, it.slug):
                    self._alias_map[a] = it
            self.last_updated = updated_at
            self.status_text = status

        if self.on_updated:
            try:
                self.on_updated(items, status)
            except Exception as exc:
                _log.debug("Catalog on_updated callback failed: %s", exc)

    def all_items(self) -> list[FruitItem]:
        with self._lock:
            return list(self._items_by_slug.values())

    def alias_map(self) -> dict[str, FruitItem]:
        with self._lock:
            return dict(self._alias_map)

    def get_by_slug(self, slug: str) -> FruitItem | None:
        with self._lock:
            return self._items_by_slug.get(slug.lower())

    async def fetch_live_async(self, download_icons: bool = True) -> list[FruitItem]:
        items_by_slug: dict[str, FruitItem] = {}

        async with httpx.AsyncClient(
            headers=HEADERS,
            timeout=httpx.Timeout(15.0, connect=8.0),
            follow_redirects=True,
        ) as client:
            # 1. Fetch the 3 main list pages + sitemap concurrently
            async def get_text(url: str) -> str:
                for attempt in range(2):
                    try:
                        r = await client.get(url)
                        if r.status_code == 200:
                            return r.text
                    except (httpx.HTTPError, OSError) as exc:
                        _log.debug("Fetch retry %d failed for %s: %s", attempt + 1, url, exc)
                    await asyncio.sleep(0.4 * (attempt + 1))
                return ""

            tasks = [get_text(u) for _, u in LIST_ENDPOINTS] + [get_text(SITEMAP_URL)]
            results = await asyncio.gather(*tasks)

            for (cat, _), html_body in zip(LIST_ENDPOINTS, results[:-1], strict=True):
                if not html_body:
                    continue
                rsc = _decode_rsc(html_body)
                for it in _extract_list_items_from_rsc(rsc, cat):
                    items_by_slug[it.slug] = it

            sitemap_xml = results[-1]
            sitemap_slugs: list[str] = []
            if sitemap_xml:
                for m in re.finditer(r"<loc>https?://[^/]+/items/([^<]+)</loc>", sitemap_xml):
                    slug = m.group(1).strip().strip("/").lower()
                    if slug:
                        sitemap_slugs.append(slug)

            # 2. Fetch remaining items from sitemap concurrently (polite semaphore)
            missing_slugs = [s for s in sitemap_slugs if s not in items_by_slug]
            sem = asyncio.Semaphore(6)

            async def fetch_one(slug: str) -> FruitItem | None:
                async with sem:
                    body = await get_text(f"{BASE_URL}/items/{slug}")
                    if not body:
                        return None
                    return _parse_single_item_page(slug, body)

            if missing_slugs:
                extra = await asyncio.gather(*(fetch_one(s) for s in missing_slugs))
                for it in extra:
                    if it is not None:
                        items_by_slug[it.slug] = it

            # 3. Download missing OR updated (reworked) official icons as RGBA PNG
            if download_icons:
                with self._lock:
                    prev_image_paths = {
                        slug: old.image_path for slug, old in self._items_by_slug.items()
                    }
                icon_sem = asyncio.Semaphore(8)

                async def ensure_icon(it: FruitItem) -> None:
                    dest = self.icons_dir / f"{it.slug}.png"
                    if it.image_path == _KNOWN_SITE_BANNER_IMAGE:
                        it.image_path = ""
                        it.image_url = ""

                    is_bad_cached = False
                    if dest.exists():
                        if dest.stat().st_size <= 200:
                            is_bad_cached = True
                        else:
                            try:
                                with Image.open(dest) as cached_im:
                                    if _is_banner_dimensions(cached_im.width, cached_im.height):
                                        is_bad_cached = True
                            except OSError:
                                is_bad_cached = True
                        if is_bad_cached:
                            it.local_icon = ""

                    image_changed = (
                        bool(it.image_path)
                        and prev_image_paths.get(it.slug, "") != it.image_path
                    )
                    if dest.exists() and not is_bad_cached and not image_changed:
                        it.local_icon = str(dest)
                        return
                    if not it.image_url:
                        return
                    async with icon_sem:
                        try:
                            r = await client.get(it.image_url)
                            if r.status_code == 200 and len(r.content) > 100:
                                img = Image.open(BytesIO(r.content)).convert("RGBA")
                                if _is_banner_dimensions(img.width, img.height):
                                    return
                                img.save(dest, format="PNG")
                                it.local_icon = str(dest)
                        except (httpx.HTTPError, OSError, ValueError) as exc:
                            _log.debug("Icon download failed for %s: %s", it.slug, exc)

                await asyncio.gather(*(ensure_icon(it) for it in items_by_slug.values()))

        items = sorted(items_by_slug.values(), key=lambda x: (-x.physical_value, x.name))

        # Inherit base fruit Beli price for Skins/Limiteds (e.g. 'Hellfire Gas' -> Gas Beli price)
        fruit_beli_by_name = {
            normalize_name(it.name): it.beli_price
            for it in items
            if it.category == "Fruits" and it.beli_price > 0
        }
        for it in items:
            if it.beli_price <= 0 and it.category in {"Limiteds", "Skins"}:
                words = normalize_name(it.name).split()
                for n_tail in (2, 1):
                    if len(words) >= n_tail:
                        tail = " ".join(words[-n_tail:])
                        if tail in fruit_beli_by_name:
                            it.beli_price = fruit_beli_by_name[tail]
                            break

        if items:
            # Compute market price diff against previous cached catalog
            with self._lock:
                old_map = dict(self._items_by_slug)
            changes: list[PriceChange] = []
            for it in items:
                old = old_map.get(it.slug)
                if old is not None and old.physical_value > 0 and it.physical_value != old.physical_value:
                    changes.append(
                        PriceChange(
                            slug=it.slug,
                            name=it.name,
                            old_value=old.physical_value,
                            new_value=it.physical_value,
                            delta=it.physical_value - old.physical_value,
                        )
                    )
            changes.sort(key=lambda c: -abs(c.delta))
            with self._lock:
                self.recent_changes = changes

            now = time.time()
            self._save_cache(items, now)
            self._append_price_history(items, now, old_map)
            self._set_items(items, now, f"Live ({len(items)} items)")
        return items

    def fetch_live_sync(self, download_icons: bool = True) -> list[FruitItem]:
        return asyncio.run(self.fetch_live_async(download_icons=download_icons))

    def start_background_sync(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._sync_loop, daemon=True, name="PriceSync")
        self._thread.start()

    def trigger_refresh(self) -> None:
        self._refresh_event.set()

    def stop(self) -> None:
        self._stop_event.set()
        self._refresh_event.set()

    def is_cache_fresh(self) -> bool:
        """Return True if we already have cached items within the configured schedule."""
        with self._lock:
            has_items = len(self._items_by_slug) > 0
            updated = self.last_updated
        if not has_items or updated <= 0:
            return False
        if self.refresh_interval_sec is None:
            # 'manual' mode: existing cache is always considered fresh until user presses F9
            return True
        return (time.time() - updated) < self.refresh_interval_sec

    def _sync_loop(self) -> None:
        while not self._stop_event.is_set():
            # Skip network request if cache is still fresh (unless user explicitly pressed F9)
            manual_trigger = self._refresh_event.is_set()
            self._refresh_event.clear()

            if manual_trigger or not self.is_cache_fresh():
                try:
                    self.status_text = "Syncing live prices..."
                    self.fetch_live_sync(download_icons=True)
                except Exception as e:
                    self.status_text = f"Sync error (using cache): {e}"
            else:
                age_min = max(0, int((time.time() - self.last_updated) / 60))
                if age_min < 60:
                    age_txt = f"{age_min}m ago"
                elif age_min < 1440:
                    age_txt = f"{age_min // 60}h ago"
                else:
                    age_txt = f"{age_min // 1440}d ago"
                self.status_text = f"Cached ({self.schedule_label} • {age_txt})"

            # Compute exact remaining time until next scheduled sync
            if self.refresh_interval_sec is None:
                # Manual mode: sleep indefinitely until F9 or quit
                self._refresh_event.wait()
            else:
                elapsed = max(0.0, time.time() - self.last_updated)
                wait_sec = max(10.0, self.refresh_interval_sec - elapsed)
                self._refresh_event.wait(timeout=wait_sec)
