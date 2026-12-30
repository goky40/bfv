"""Gameful multi-game value scraper & thread-safe isolated catalog for MM2 and Adopt Me.

Sources (same Gameful platform as bloxfruitsvalues.com):
  - MM2: https://gameful.com/murder-mystery-2/value-list
  - Adopt Me: https://adoptmevalues.gg/value-list
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
import html as html_lib
import json
import os
from pathlib import Path
import re
import threading
import time
import urllib.error
import urllib.request

from bfv.games import EXTERNAL_GAME_IDS, game_paths, get_game_spec
from bfv.models import normalize_name

CATALOG_CACHE_VERSION = 1
_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_RSC_CHUNK_RE = re.compile(r'self\.__next_f\.push\(\[1,"((?:\\.|[^"\\])*)"\]\)')
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.S | re.I)
_META_DESC_RE = re.compile(r'<meta[^>]+name="description"[^>]+content="([^"]+)"', re.I)
_NUM_RE = re.compile(r"([0-9][0-9,]*(?:\.[0-9]+)?)")
_SITEMAP_LOC_RE = re.compile(r"<loc>([^<]+)</loc>")
_LD_JSON_RE = re.compile(
    r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', re.S | re.I
)
_ITEM_SLUG_RE = re.compile(r"/(?:murder-mystery-2|adoptme)/items/([a-z0-9\-]+)", re.I)
_VARIANT_LABELS = ("NP", "R", "F", "FR", "N", "NR", "NF", "NFR", "M", "MR", "MF", "MFR")
_VARIANT_ALIASES = {"NNP": "N", "MNP": "M", "RNP": "NP"}
_VARIANT_CELL_RE = re.compile(
    r'data-testid="variant-cell"\s+data-variant="([A-Z]+)"[^>]*>(.*?)</label>',
    re.S,
)
_DEMAND_CHART_RE = re.compile(r"Demand\s+(\d+\s*/\s*10)", re.I)


@dataclass
class GameItem:
    slug: str
    name: str
    game_id: str
    category: str = ""
    rarity: str = ""
    value: float = 0.0
    value_low: float = 0.0
    value_high: float = 0.0
    value_str: str = "0"
    demand: str = ""
    trend: str = ""
    image_url: str = ""
    variants: dict[str, float] = field(default_factory=dict)

    def value_for_variant(self, variant: str = "default") -> float:
        key = (variant or "default").strip().upper()
        if key in ("", "DEFAULT", "BASE"):
            return float(self.value)
        if key in self.variants:
            return float(self.variants[key])
        if key == "FR" and "FR" not in self.variants:
            return float(self.value)
        return float(self.value)


def format_game_value(value: float, game_id: str) -> str:
    """Format MM2 values as clean integers/decimals and Adopt Me values as Ride Pots (RP)."""
    val = float(value or 0.0)
    if val <= 0:
        return "0"
    if game_id == "adoptme":
        if val >= 100:
            s = f"{val:,.2f}".rstrip("0").rstrip(".")
        elif val >= 1:
            s = f"{val:.2f}".rstrip("0").rstrip(".")
        else:
            s = f"{val:.3f}".rstrip("0").rstrip(".")
        return f"{s} RP"
    if val >= 1000:
        return f"{val:,.0f}" if abs(val - round(val)) < 1e-6 else f"{val:,.2f}".rstrip("0").rstrip(".")
    if val < 0.01:
        return f"{val:.4f}".rstrip("0").rstrip(".")
    return f"{int(round(val))}" if abs(val - round(val)) < 1e-6 else f"{val:.2f}".rstrip("0").rstrip(".")


def _to_float(raw: object) -> float:
    if raw is None:
        return 0.0
    if isinstance(raw, (int, float)):
        return float(raw)
    m = _NUM_RE.search(str(raw))
    if not m:
        return 0.0
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return 0.0


def _decode_rsc(body: str) -> str:
    parts: list[str] = []
    for raw in _RSC_CHUNK_RE.findall(body):
        try:
            parts.append(json.loads(f'"{raw}"'))
        except json.JSONDecodeError:
            continue
    return "".join(parts)


def _extract_ld_image_and_name(body: str) -> tuple[str, str]:
    image_url = ""
    name = ""
    for block in _LD_JSON_RE.findall(body):
        if '"image"' not in block and '"@type"' not in block:
            continue
        try:
            data = json.loads(block)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and str(data.get("@type", "")).lower() in ("product", "thing", "article"):
            if not image_url and isinstance(data.get("image"), str):
                image_url = data["image"].strip()
            if not name and isinstance(data.get("name"), str):
                name = data["name"].strip()
    if not image_url:
        m = re.search(r'"image":"(https?://[^"]+/media/[^"]+)"', body)
        if m:
            image_url = html_lib.unescape(m.group(1))
    return image_url, name


def _extract_data_label(body: str, label: str) -> str:
    m = re.search(
        rf'data-label="{re.escape(label)}"[^>]*>(.*?)</(?:span|div|dd)>',
        body,
        re.S | re.I,
    )
    if not m:
        return ""
    txt = re.sub(r"<[^>]+>", " ", m.group(1))
    return re.sub(r"\s+", " ", html_lib.unescape(txt)).strip()


def _extract_title_value(body: str, game_label_re: str) -> tuple[str, float]:
    name = ""
    val = 0.0
    m_t = _TITLE_RE.search(body)
    if m_t:
        title = html_lib.unescape(m_t.group(1)).strip()
        m_full = re.match(
            rf"^(.+?)\s+Value\s+in\s+{game_label_re}:\s*([0-9][0-9,]*(?:\.[0-9]+)?)",
            title,
            re.I,
        )
        if m_full:
            return m_full.group(1).strip(), _to_float(m_full.group(2))
        m_nm = re.match(rf"^(.+?)\s+Value\s+in\s+{game_label_re}", title, re.I)
        if m_nm:
            name = m_nm.group(1).strip()

    m_desc = _META_DESC_RE.search(body)
    if m_desc:
        desc = html_lib.unescape(m_desc.group(1))
        m_worth = re.search(r"\bis\s+worth\s+([0-9][0-9,]*(?:\.[0-9]+)?)", desc, re.I)
        if m_worth:
            val = _to_float(m_worth.group(1))
    return name, val


def _extract_adoptme_variants(body: str, rsc: str, base_val: float) -> dict[str, float]:
    variants: dict[str, float] = {}
    # Primary source: exact SSR variant-cell labels for THIS pet page (no cross-pet bleed).
    for m in _VARIANT_CELL_RE.finditer(body):
        raw_lbl = m.group(1).strip().upper()
        lbl = _VARIANT_ALIASES.get(raw_lbl, raw_lbl)
        txt = re.sub(r"<[^>]+>", " ", m.group(2))
        num = _to_float(txt)
        if lbl in _VARIANT_LABELS and num > 0:
            variants[lbl] = round(num, 4)

    # Check explicit Regular / No-Potion labels in HTML variant cells too.
    if base_val > 0 and "FR" not in variants:
        variants["FR"] = round(base_val, 4)

    # Secondary fallback (used when unit-testing synthetic RSC payloads without HTML cells).
    if len(variants) <= 1:
        decoder = json.JSONDecoder()
        for variant_group in ("Regular", "Neon", "Mega"):
            marker = f'"value variant={variant_group}":'
            idx = rsc.find(marker)
            if idx == -1:
                continue
            try:
                block, _ = decoder.raw_decode(rsc, idx + len(marker))
            except json.JSONDecodeError:
                continue
            if not isinstance(block, dict):
                continue
            keys = block.get("keys")
            if not isinstance(keys, list):
                continue
            for entry in keys:
                if not isinstance(entry, dict):
                    continue
                raw_lbl = str(entry.get("label") or "").strip().upper()
                lbl = _VARIANT_ALIASES.get(raw_lbl, raw_lbl)
                num = _to_float(entry.get("number") or entry.get("value"))
                if lbl in _VARIANT_LABELS and num > 0:
                    variants.setdefault(lbl, round(num, 4))
    return variants


def _extract_mm2_item_stats(rsc: str, name: str, title_val: float) -> tuple[float, float, float, str]:
    """Match ``mid/low/high/demand`` strictly inside JSON objects belonging to ``name``."""
    mid = title_val
    low = 0.0
    high = 0.0
    demand = ""

    # Look only inside trade/item objects whose `"name"` matches this exact item (no bleed).
    escaped = re.escape(name)
    pat = re.compile(
        rf'"name":"{escaped}"[^{{}}]{{0,180}}?"mid":"([0-9.,]+)","low":"([0-9.,]+)","high":"([0-9.,]+)"'
        rf'(?:,"figures":\[[^\]]*\])?(?:,"demand":(\d+))?',
        re.I,
    )
    m_obj = pat.search(rsc)
    if m_obj:
        parsed_mid = _to_float(m_obj.group(1))
        if mid <= 0:
            mid = parsed_mid
        if abs(parsed_mid - mid) <= max(1.0, 0.25 * mid):
            low = _to_float(m_obj.group(2))
            high = _to_float(m_obj.group(3))
            if m_obj.group(4) is not None:
                d_num = int(m_obj.group(4))
                demand = f"{d_num}/10"
    return mid, low, high, demand


def _clean_rsc_string(rsc: str, key: str) -> str:
    m = re.search(rf'"{re.escape(key)}":"([^"{{}}]+)"', rsc)
    return html_lib.unescape(m.group(1)).strip() if m else ""


def parse_value_list_seed_slugs(game_id: str, html_text: str) -> list[str]:
    """Return ordered item slugs embedded in a Gameful value-list page (top-ranked first)."""
    get_game_spec(game_id)
    seen: set[str] = set()
    ordered: list[str] = []

    for block in _LD_JSON_RE.findall(html_text):
        if "ItemList" not in block:
            continue
        try:
            obj = json.loads(block)
        except json.JSONDecodeError:
            continue
        for entry in obj.get("itemListElement", []) if isinstance(obj, dict) else []:
            url = str((entry or {}).get("url") or "")
            m = _ITEM_SLUG_RE.search(url)
            if m:
                slug = m.group(1).lower()
                if slug not in seen:
                    seen.add(slug)
                    ordered.append(slug)

    for m in _ITEM_SLUG_RE.finditer(html_text):
        slug = m.group(1).lower()
        if slug not in seen:
            seen.add(slug)
            ordered.append(slug)
    return ordered


def parse_sitemap_slugs(game_id: str, xml_text: str) -> list[str]:
    spec = get_game_spec(game_id)
    prefix = spec.item_url_prefix
    seen: set[str] = set()
    slugs: list[str] = []
    for loc in _SITEMAP_LOC_RE.findall(xml_text):
        if loc.startswith(prefix):
            slug = loc[len(prefix):].strip("/").split("?")[0].lower()
            if slug and "/" not in slug and slug not in seen:
                seen.add(slug)
                slugs.append(slug)
    return slugs


def parse_mm2_item_page(slug: str, body: str) -> GameItem | None:
    """Parse a single Murder Mystery 2 item page from gameful.com."""
    rsc = _decode_rsc(body)
    name, title_val = _extract_title_value(body, r"Murder\s+Mystery\s+2(?:\s*\(MM2\))?")
    image_url, ld_name = _extract_ld_image_and_name(body)
    name = name or ld_name or slug.replace("-", " ").title()

    mid, low, high, demand = _extract_mm2_item_stats(rsc, name, title_val)

    rarity = _clean_rsc_string(rsc, "rarity") or _extract_data_label(body, "rarity")
    trend = _extract_data_label(body, "trend")
    if not trend:
        m_tr = re.search(r'"trend":"([a-z\- ]+)"', rsc, re.I)
        if m_tr and m_tr.group(1).lower() not in ("flat", "trend"):
            trend = m_tr.group(1).replace("-", " ").title()

    if not demand:
        demand = _extract_data_label(body, "demand")
    category = _clean_rsc_string(rsc, "category") or "Weapon"

    if mid <= 0 and not rarity:
        return None

    return GameItem(
        slug=slug.lower(),
        name=name,
        game_id="mm2",
        category=category,
        rarity=rarity,
        value=round(mid, 4),
        value_low=round(low, 4),
        value_high=round(high, 4),
        value_str=format_game_value(mid, "mm2"),
        demand=demand,
        trend=trend or "Stable",
        image_url=image_url,
    )


def parse_adoptme_item_page(slug: str, body: str) -> GameItem | None:
    """Parse a single Adopt Me item page from adoptmevalues.gg."""
    rsc = _decode_rsc(body)
    name, title_val = _extract_title_value(body, r"Adopt\s+Me!?")
    image_url, ld_name = _extract_ld_image_and_name(body)
    name = name or ld_name or slug.replace("-", " ").title()

    variants = _extract_adoptme_variants(body, rsc, title_val)
    base_val = title_val
    if base_val <= 0:
        for k in ("FR", "NP", "R", "F", "NFR", "MFR"):
            if variants.get(k, 0.0) > 0:
                base_val = variants[k]
                break

    rarity = _extract_data_label(body, "rarity")
    if not rarity:
        for m_r in re.finditer(r'"rarity":"([A-Za-z \-]+)"', rsc):
            cand = m_r.group(1).strip()
            if cand.lower() not in ("tier", "text", "rarity"):
                rarity = cand
                break

    trend = _extract_data_label(body, "trend")
    if not trend:
        m_tr = re.search(r'"trend":"([a-z\- ]+)"', rsc, re.I)
        if m_tr and m_tr.group(1).lower() not in ("flat", "trend"):
            trend = m_tr.group(1).replace("-", " ").title()

    demand = _extract_data_label(body, "demand")
    if not demand:
        m_dc = _DEMAND_CHART_RE.search(body)
        if m_dc:
            demand = m_dc.group(1).replace(" ", "")
    category = _clean_rsc_string(rsc, "category") or _extract_data_label(body, "category") or "Pet"
    if category.lower() in ("text", "tags", "reference"):
        category = "Pet"

    if base_val <= 0 and not variants and not rarity:
        return None

    return GameItem(
        slug=slug.lower(),
        name=name,
        game_id="adoptme",
        category=category,
        rarity=rarity,
        value=round(base_val, 4),
        value_low=round(variants.get("NP", base_val), 4),
        value_high=round(variants.get("MFR", base_val), 4),
        value_str=format_game_value(base_val, "adoptme"),
        demand=demand,
        trend=trend or "Stable",
        image_url=image_url,
        variants=variants,
    )


def parse_item_page(game_id: str, slug: str, body: str) -> GameItem | None:
    if game_id == "mm2":
        return parse_mm2_item_page(slug, body)
    if game_id == "adoptme":
        return parse_adoptme_item_page(slug, body)
    raise ValueError(f"GameCatalog scraper supports {EXTERNAL_GAME_IDS}, got {game_id!r}")


def _http_get(url: str, timeout: float = 15.0) -> str:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": _DEFAULT_UA, "Accept": "text/html,application/xml;q=0.9,*/*;q=0.8"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


class GameCatalog:
    """Thread-safe, disk-cached live value catalog isolated to one game (``mm2`` or ``adoptme``)."""

    def __init__(self, base_dir: Path | str, game_id: str) -> None:
        if game_id not in EXTERNAL_GAME_IDS:
            raise ValueError(f"GameCatalog expects one of {EXTERNAL_GAME_IDS}, got {game_id!r}")
        self.game_id = game_id
        self.spec = get_game_spec(game_id)
        self.paths = game_paths(base_dir, game_id)
        self._lock = threading.RLock()
        self._items: dict[str, GameItem] = {}
        self._lookup_cooldowns: dict[str, float] = {}
        self.last_updated: float = 0.0
        self.is_syncing: bool = False
        self.last_error: str = ""
        self.load_cache()

    def load_cache(self) -> int:
        p = self.paths.prices_file
        if not p.exists():
            return 0
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, ValueError):
            return 0
        if not isinstance(raw, dict):
            return 0
        if raw.get("game_id") != self.game_id or int(raw.get("version", 0) or 0) != CATALOG_CACHE_VERSION:
            return 0
        loaded: dict[str, GameItem] = {}
        for row in raw.get("items", []):
            if not isinstance(row, dict) or not row.get("slug"):
                continue
            slug = str(row["slug"]).lower()
            variants_raw = row.get("variants") if isinstance(row.get("variants"), dict) else {}
            variants = {str(k).upper(): _to_float(v) for k, v in variants_raw.items() if _to_float(v) > 0}
            val = _to_float(row.get("value"))
            loaded[slug] = GameItem(
                slug=slug,
                name=str(row.get("name") or slug.replace("-", " ").title()),
                game_id=self.game_id,
                category=str(row.get("category") or ""),
                rarity=str(row.get("rarity") or ""),
                value=val,
                value_low=_to_float(row.get("value_low")),
                value_high=_to_float(row.get("value_high")),
                value_str=str(row.get("value_str") or format_game_value(val, self.game_id)),
                demand=str(row.get("demand") or ""),
                trend=str(row.get("trend") or ""),
                image_url=str(row.get("image_url") or ""),
                variants=variants,
            )
        with self._lock:
            self._items = loaded
            self.last_updated = float(raw.get("updated_at", 0.0) or 0.0)
        return len(loaded)

    def save_cache(self) -> None:
        self.paths.root_dir.mkdir(parents=True, exist_ok=True)
        with self._lock:
            items = sorted(self._items.values(), key=lambda x: (-x.value, x.name.lower()))
            payload = {
                "version": CATALOG_CACHE_VERSION,
                "game_id": self.game_id,
                "source": self.spec.value_list_url,
                "updated_at": self.last_updated,
                "count": len(items),
                "items": [asdict(it) for it in items],
            }
        tmp = self.paths.prices_file.with_name(f"prices.tmp.{os.getpid()}")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.paths.prices_file)

    def all_items(self) -> list[GameItem]:
        with self._lock:
            return sorted(self._items.values(), key=lambda x: (-x.value, x.name.lower()))

    def get(self, slug: str) -> GameItem | None:
        with self._lock:
            return self._items.get((slug or "").strip().lower())

    def fetch_item_on_demand(self, name_or_slug: str, cooldown_s: float = 300.0) -> GameItem | None:
        """Fetch a single item page politely if missing from cache (handles MM2 -knife/-gun slugs)."""
        slug = normalize_name(name_or_slug or "").replace(" ", "-")
        if not slug or len(slug) < 2:
            return None
        existing = self.get(slug)
        if existing is not None:
            return existing
        if self.game_id == "mm2" and (self.get(f"{slug}-knife") is not None and self.get(f"{slug}-gun") is not None):
            return self.get(f"{slug}-knife")
        now = time.monotonic()
        with self._lock:
            last_try = self._lookup_cooldowns.get(slug, 0.0)
            if (now - last_try) < cooldown_s:
                return None
            if len(self._lookup_cooldowns) > 256:
                self._lookup_cooldowns.clear()
            self._lookup_cooldowns[slug] = now

        candidates = [slug]
        if self.game_id == "mm2" and not slug.endswith(("-knife", "-gun")):
            candidates.extend([f"{slug}-knife", f"{slug}-gun"])

        found_items: list[GameItem] = []
        for cand in candidates:
            if self.get(cand) is not None:
                found_items.append(self.get(cand))  # type: ignore[arg-type]
                continue
            try:
                body = _http_get(f"{self.spec.item_url_prefix}{cand}", timeout=12.0)
                item = parse_item_page(self.game_id, cand, body)
            except (OSError, urllib.error.URLError, ValueError):
                item = None
            if item is not None:
                found_items.append(item)
                # Stop after exact base slug hit (no need for extra HTTP calls).
                if cand == slug:
                    break
        if found_items:
            with self._lock:
                for it in found_items:
                    self._items[it.slug] = it
                self.last_updated = time.time()
            self.save_cache()
            return found_items[0]
        return None

    def search(self, query: str, rarity: str = "", limit: int = 120) -> list[GameItem]:
        q = normalize_name(query or "")
        rar = (rarity or "").strip().lower()
        out: list[GameItem] = []
        for it in self.all_items():
            if rar and rar != "all" and rar not in it.rarity.lower():
                continue
            if not q or q in normalize_name(it.name) or q in it.slug.replace("-", " "):
                out.append(it)
                if len(out) >= limit:
                    break
        return out

    def rarities(self) -> list[str]:
        with self._lock:
            vals = sorted({it.rarity for it in self._items.values() if it.rarity})
        return vals

    def sync_now(
        self,
        max_items: int = 160,
        max_workers: int = 6,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> int:
        """Fetch top-ranked items from Gameful value-list + item pages and cache atomically."""
        with self._lock:
            if self.is_syncing:
                return len(self._items)
            self.is_syncing = True
            self.last_error = ""

        try:
            list_html = _http_get(self.spec.value_list_url, timeout=20.0)
            slugs = parse_value_list_seed_slugs(self.game_id, list_html)
            if not slugs:
                xml = _http_get(self.spec.sitemap_url, timeout=20.0)
                slugs = parse_sitemap_slugs(self.game_id, xml)
            if max_items > 0:
                slugs = slugs[:max_items]
            if not slugs:
                self.last_error = "No items found on source value-list."
                return 0

            fetched: dict[str, GameItem] = {}
            total = len(slugs)
            done = 0
            with ThreadPoolExecutor(max_workers=max(1, min(max_workers, 8))) as pool:
                futs = {
                    pool.submit(_http_get, f"{self.spec.item_url_prefix}{slug}", 15.0): slug
                    for slug in slugs
                }
                for fut in as_completed(futs):
                    slug = futs[fut]
                    done += 1
                    try:
                        body = fut.result()
                        item = parse_item_page(self.game_id, slug, body)
                        if item is not None:
                            fetched[item.slug] = item
                    except (OSError, urllib.error.URLError, ValueError):
                        pass
                    if on_progress and (done == total or done % 10 == 0):
                        on_progress(done, total, f"{len(fetched)} priced items")

            if fetched:
                with self._lock:
                    self._items.update(fetched)
                    self.last_updated = time.time()
                self.save_cache()
            else:
                self.last_error = "Fetched 0 valid items from source."
            return len(fetched)
        except (OSError, urllib.error.URLError, ValueError) as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            return 0
        finally:
            with self._lock:
                self.is_syncing = False
