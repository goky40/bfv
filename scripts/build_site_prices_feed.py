"""Build compact multi-game ``prices.json`` directly from live sources for GitHub Pages + Android.

Sources:
  - BFV: public Supabase ``prices?game=bfv`` endpoint (hourly synced from bloxfruitsvalues.com
    with verified admin overrides). Falls back to existing ``web/public/data/prices.json``.
  - MM2: https://gameful.com/murder-mystery-2/value-list
  - Adopt Me: https://adoptmevalues.gg/value-list

Never writes secrets or overwrites a healthy game list with a truncated/empty scrape.
Optionally upserts MM2 + Adopt Me rows into Supabase ``public.game_catalog_items`` when
``--sync-supabase`` is passed and ``SUPABASE_URL`` + ``SUPABASE_SERVICE_ROLE_KEY`` are set.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bfv.games import get_game_spec  # noqa: E402
from bfv.games_scraper import (  # noqa: E402
    GameItem,
    _http_get,
    parse_item_page,
    parse_sitemap_slugs,
    parse_value_list_seed_slugs,
)

DEFAULT_OUTPUT = ROOT / "web" / "public" / "data" / "prices.json"
DEFAULT_ICONS_ROOT = ROOT / "web" / "public" / "icons"
PUBLIC_ICONS_BASE = "https://goky40.github.io/bfv/icons"
DEFAULT_BFV_ENDPOINT = "https://rmwvzgikfcelwdgbvsmg.supabase.co/functions/v1/prices?game=bfv"
MIN_HEALTHY_ITEMS = {"bfv": 50, "mm2": 40, "adoptme": 40}
_JUNK_CATEGORIES = {"", "category", "text", "tags", "reference"}
_ALLOWED_ICON_HOSTS = ("https://gameful.com/", "https://adoptmevalues.gg/")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clean_category(game_id: str, raw: str) -> str:
    val = (raw or "").strip()
    if val.lower() in _JUNK_CATEGORIES:
        return "Pet" if game_id == "adoptme" else "Weapon"
    return val


def _round_num(num: float) -> int | float:
    r = round(float(num or 0.0), 4)
    return int(r) if abs(r - round(r)) < 1e-6 else r


def item_to_compact_dict(item: GameItem) -> dict[str, object]:
    """Serialize a scraped ``GameItem`` into the compact schema shared by Web + Android."""
    row: dict[str, object] = {
        "s": item.slug.strip().lower(),
        "n": item.name.strip() or item.slug,
        "c": _clean_category(item.game_id, item.category),
        "r": item.rarity.strip(),
        "v": _round_num(item.value),
        "d": item.demand.strip(),
        "t": item.trend.strip() or "Stable",
    }
    if item.game_id == "mm2":
        row["lo"] = _round_num(item.value_low)
        row["hi"] = _round_num(item.value_high)
    elif item.game_id == "adoptme" and item.variants:
        clean_vars = {
            k.upper(): _round_num(v) for k, v in item.variants.items() if float(v or 0.0) > 0.0
        }
        if clean_vars:
            row["vs"] = clean_vars
    img = (item.image_url or "").strip()
    if img.startswith("https://"):
        row["img"] = img
    return row


def fetch_bfv_compact(endpoint: str = DEFAULT_BFV_ENDPOINT, timeout: float = 15.0) -> list[dict[str, object]]:
    """Fetch public BFV catalog rows from the Edge Function."""
    req = urllib.request.Request(
        endpoint,
        headers={"Accept": "application/json", "User-Agent": "BFV-Site-Feed/1.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    rows = data.get("games", {}).get("bfv", [])
    if not isinstance(rows, list):
        return []
    return [r for r in rows if isinstance(r, dict) and r.get("s")]


def _fetch_item_polite(url: str, timeout: float = 15.0) -> tuple[str | None, str]:
    import time

    for attempt in range(3):
        try:
            return _http_get(url, timeout=timeout), ""
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 502, 503, 504) and attempt < 2:
                time.sleep(1.2 * (attempt + 1))
                continue
            return None, f"HTTP_{exc.code}"
        except (OSError, urllib.error.URLError, ValueError) as exc:
            if attempt < 1:
                time.sleep(0.5)
                continue
            return None, type(exc).__name__
    return None, "RETRY_EXHAUSTED"


def scrape_external_game(
    game_id: str,
    max_items: int = 200,
    max_workers: int = 6,
    timeout: float = 15.0,
    existing_slugs: set[str] | None = None,
    refresh_top: int = 0,
) -> list[GameItem]:
    """Scrape priced items directly from the game's live source value list.

    When ``max_items == 0``, discovers all slugs on the value list (and sitemap fallback).
    When ``refresh_top > 0`` and ``existing_slugs`` is provided, only refreshes the top
    ranked slice plus any newly discovered slugs missing from the existing cache.
    """
    spec = get_game_spec(game_id)
    list_html = _http_get(spec.value_list_url, timeout=max(timeout, 25.0))
    slugs = parse_value_list_seed_slugs(game_id, list_html)
    if not slugs:
        xml = _http_get(spec.sitemap_url, timeout=max(timeout, 25.0))
        slugs = parse_sitemap_slugs(game_id, xml)
    if max_items > 0:
        slugs = slugs[:max_items]
    if not slugs:
        raise RuntimeError(f"No slugs discovered on {spec.value_list_url}")

    if refresh_top > 0 and existing_slugs:
        target_slugs = [
            slug for idx, slug in enumerate(slugs) if idx < refresh_top or slug not in existing_slugs
        ]
    else:
        target_slugs = slugs

    items_by_slug: dict[str, GameItem] = {}
    err_counts: dict[str, int] = {}
    unpriced = 0
    total = len(target_slugs)
    done = 0
    with ThreadPoolExecutor(max_workers=max(1, min(max_workers, 8))) as pool:
        futs = {
            pool.submit(_fetch_item_polite, f"{spec.item_url_prefix}{slug}", timeout): slug
            for slug in target_slugs
        }
        for fut in as_completed(futs):
            slug = futs[fut]
            done += 1
            body, err = fut.result()
            if body is None:
                err_counts[err] = err_counts.get(err, 0) + 1
            else:
                try:
                    item = parse_item_page(game_id, slug, body)
                    if item is not None and item.value > 0:
                        items_by_slug[item.slug] = item
                    else:
                        unpriced += 1
                except ValueError:
                    err_counts["PARSE_ERR"] = err_counts.get("PARSE_ERR", 0) + 1
            if done == total or done % 200 == 0:
                print(
                    f"[{game_id}] {done}/{total} checked ({len(items_by_slug)} priced, "
                    f"{unpriced} unpriced, errs={err_counts})",
                    flush=True,
                )

    return sorted(items_by_slug.values(), key=lambda x: (-x.value, x.name.lower()))


def load_existing_feed(path: Path) -> dict[str, list[dict[str, object]]]:
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return {}
    games = raw.get("games")
    if not isinstance(games, dict):
        return {}
    out: dict[str, list[dict[str, object]]] = {}
    for gid in ("bfv", "mm2", "adoptme"):
        rows = games.get(gid)
        if isinstance(rows, list):
            out[gid] = [r for r in rows if isinstance(r, dict) and r.get("s")]
    return out


def build_feed_payload(
    existing: dict[str, list[dict[str, object]]],
    bfv_rows: list[dict[str, object]] | None,
    mm2_items: list[GameItem] | None,
    adoptme_items: list[GameItem] | None,
    updated_at: str | None = None,
    merge_existing_external: bool = False,
) -> tuple[dict[str, object], dict[str, str]]:
    """Merge fresh scrapes with healthy fallbacks; never replace good data with empty scrapes."""
    games: dict[str, list[dict[str, object]]] = {}
    notes: dict[str, str] = {}

    candidates: dict[str, list[dict[str, object]] | None] = {
        "bfv": bfv_rows,
        "mm2": [item_to_compact_dict(it) for it in mm2_items] if mm2_items is not None else None,
        "adoptme": (
            [item_to_compact_dict(it) for it in adoptme_items]
            if adoptme_items is not None
            else None
        ),
    }

    for gid in ("bfv", "mm2", "adoptme"):
        fresh = candidates[gid]
        prev = existing.get(gid, [])
        min_ok = MIN_HEALTHY_ITEMS[gid]
        if merge_existing_external and gid in ("mm2", "adoptme") and prev and fresh:
            merged: dict[str, dict[str, object]] = {str(r["s"]).lower(): dict(r) for r in prev if r.get("s")}
            for row in fresh:
                slug = str(row.get("s") or "").lower()
                if not slug:
                    continue
                old_img = str(merged.get(slug, {}).get("img") or "")
                new_img = str(row.get("img") or "")
                item_row = dict(row)
                if old_img.startswith(PUBLIC_ICONS_BASE) and new_img.startswith(_ALLOWED_ICON_HOSTS):
                    item_row["img"] = old_img
                merged[slug] = item_row
            rows_sorted = sorted(merged.values(), key=lambda x: (-float(x.get("v") or 0), str(x.get("n") or "").lower()))
            games[gid] = rows_sorted
            notes[gid] = f"merged ({len(rows_sorted)}; refreshed={len(fresh)})"
        elif fresh is not None and len(fresh) >= min_ok:
            games[gid] = fresh
            notes[gid] = f"fresh ({len(fresh)})"
        elif prev:
            games[gid] = prev
            notes[gid] = f"kept_previous ({len(prev)}; fresh={0 if fresh is None else len(fresh)})"
        elif fresh:
            games[gid] = fresh
            notes[gid] = f"partial_initial ({len(fresh)})"
        else:
            games[gid] = []
            notes[gid] = "empty"

    payload: dict[str, object] = {
        "schema": 1,
        "updated_at": updated_at or _now_iso(),
        "game": "all",
        "sources": {
            "bfv": "https://bloxfruitsvalues.com/value-list",
            "mm2": get_game_spec("mm2").value_list_url,
            "adoptme": get_game_spec("adoptme").value_list_url,
        },
        "counts": {gid: len(games[gid]) for gid in ("bfv", "mm2", "adoptme")},
        "games": games,
    }
    return payload, notes


def sync_supabase_external(items: list[GameItem], supabase_url: str, service_key: str) -> int:
    """Upsert MM2/Adopt Me rows to ``public.game_catalog_items`` (only used when env keys exist)."""
    if not items or not supabase_url or not service_key:
        return 0
    now_ts = _now_iso()
    rows = [
        {
            "game_id": it.game_id,
            "slug": it.slug,
            "name": it.name,
            "rarity": it.rarity,
            "value": round(float(it.value or 0.0), 4),
            "value_low": round(float(it.value_low or 0.0), 4),
            "value_high": round(float(it.value_high or 0.0), 4),
            "demand": it.demand,
            "trend": it.trend or "Stable",
            "variants": it.variants if it.game_id == "adoptme" else {},
            "updated_at": now_ts,
        }
        for it in items
        if it.value > 0
    ]
    endpoint = f"{supabase_url.rstrip('/')}/rest/v1/game_catalog_items?on_conflict=game_id,slug"
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(rows, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={
            "apikey": service_key,
            "Authorization": f"Bearer {service_key}",
            "Content-Type": "application/json",
            "User-Agent": "BFV-Site-Feed/1.0",
            "Prefer": "resolution=merge-duplicates,return=minimal",
        },
    )
    with urllib.request.urlopen(req, timeout=25.0) as resp:
        if resp.status not in (200, 201, 204):
            raise RuntimeError(f"Supabase upsert HTTP {resp.status}")
    return len(rows)


def _download_thumb(url: str, dest: Path, timeout: float = 12.0) -> bool:
    if dest.exists() and dest.stat().st_size >= 200:
        return True
    thumb_url = url.replace("w=512", "w=96") if "w=512" in url else url
    req = urllib.request.Request(
        thumb_url,
        headers={"User-Agent": "Mozilla/5.0", "Accept": "image/webp,image/*,*/*;q=0.8"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return False
            data = resp.read()
        if len(data) < 200:
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f"{dest.name}.tmp.{os.getpid()}")
        tmp.write_bytes(data)
        tmp.replace(dest)
        return True
    except (OSError, urllib.error.URLError, ValueError):
        return False


def mirror_external_icons(
    payload: dict[str, object],
    icons_root: Path = DEFAULT_ICONS_ROOT,
    max_workers: int = 10,
) -> tuple[int, int]:
    """Self-host tiny 96px WebP icons on GitHub Pages to bypass source CORP: same-origin."""
    import re

    slug_re = re.compile(r"^[a-z0-9\-]+$")
    games = payload.get("games")
    if not isinstance(games, dict):
        return 0, 0
    jobs: list[tuple[dict[str, object], str, str, Path]] = []
    for gid in ("mm2", "adoptme"):
        rows = games.get(gid)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            slug = str(row.get("s") or "").strip().lower()
            img = str(row.get("img") or "").strip()
            if not slug_re.match(slug):
                continue
            dest = icons_root / gid / f"{slug}.webp"
            if img.startswith(f"{PUBLIC_ICONS_BASE}/{gid}/") and dest.exists():
                continue
            if img.startswith(_ALLOWED_ICON_HOSTS):
                jobs.append((row, gid, slug, dest))

    ok = 0
    fail = 0
    if jobs:
        with ThreadPoolExecutor(max_workers=max(1, min(max_workers, 12))) as pool:
            futs = {
                pool.submit(_download_thumb, str(row["img"]), dest): (row, gid, slug)
                for row, gid, slug, dest in jobs
            }
            for fut in as_completed(futs):
                row, gid, slug = futs[fut]
                if fut.result():
                    row["img"] = f"{PUBLIC_ICONS_BASE}/{gid}/{slug}.webp"
                    ok += 1
                else:
                    fail += 1
    return ok, fail


def write_feed_atomic(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
    tmp.write_text(json.dumps(payload, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Build live site multi-game prices.json feed")
    ap.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Output JSON path")
    ap.add_argument("--max-items", type=int, default=200, help="Fallback max items per external game")
    ap.add_argument("--mm2-max-items", type=int, default=0, help="Max MM2 items (0 = ALL items)")
    ap.add_argument("--adoptme-max-items", type=int, default=300, help="Max Adopt Me items (0 = ALL)")
    ap.add_argument(
        "--refresh-top",
        type=int,
        default=0,
        help="When >0, refresh only top N ranked items plus any newly discovered missing slugs",
    )
    ap.add_argument("--workers", type=int, default=6, help="Concurrent HTTP workers per game")
    ap.add_argument("--bfv-url", default=DEFAULT_BFV_ENDPOINT, help="Public BFV prices endpoint")
    ap.add_argument(
        "--mirror-icons-only",
        action="store_true",
        help="Mirror icons from existing output prices.json without re-scraping item pages",
    )
    ap.add_argument(
        "--skip-icons",
        action="store_true",
        help="Skip downloading self-hosted WebP icons",
    )
    ap.add_argument(
        "--sync-supabase",
        action="store_true",
        help="Also upsert scraped MM2/Adopt Me rows into Supabase using env vars",
    )
    return ap.parse_args()


def main() -> int:
    args = parse_args()
    if args.mirror_icons_only:
        payload = json.loads(args.output.read_text(encoding="utf-8"))
        ok, fail = mirror_external_icons(payload, DEFAULT_ICONS_ROOT, max_workers=args.workers)
        write_feed_atomic(args.output, payload)
        print(f"ICONS_MIRROR_OK ok={ok} fail={fail}")
        return 0

    existing = load_existing_feed(args.output)
    mm2_existing_slugs = {str(r["s"]).lower() for r in existing.get("mm2", []) if r.get("s")}
    adopt_existing_slugs = {str(r["s"]).lower() for r in existing.get("adoptme", []) if r.get("s")}

    bfv_rows: list[dict[str, object]] | None = None
    try:
        bfv_rows = fetch_bfv_compact(args.bfv_url)
    except (OSError, urllib.error.URLError, ValueError, json.JSONDecodeError) as exc:
        print(f"WARN bfv fetch failed: {type(exc).__name__}: {exc}")

    mm2_items: list[GameItem] | None = None
    try:
        mm2_items = scrape_external_game(
            "mm2",
            max_items=args.mm2_max_items,
            max_workers=args.workers,
            existing_slugs=mm2_existing_slugs,
            refresh_top=args.refresh_top,
        )
    except (OSError, urllib.error.URLError, ValueError, RuntimeError) as exc:
        print(f"WARN mm2 scrape failed: {type(exc).__name__}: {exc}")

    adoptme_items: list[GameItem] | None = None
    try:
        adoptme_items = scrape_external_game(
            "adoptme",
            max_items=args.adoptme_max_items,
            max_workers=args.workers,
            existing_slugs=adopt_existing_slugs,
            refresh_top=args.refresh_top,
        )
    except (OSError, urllib.error.URLError, ValueError, RuntimeError) as exc:
        print(f"WARN adoptme scrape failed: {type(exc).__name__}: {exc}")

    payload, notes = build_feed_payload(
        existing,
        bfv_rows,
        mm2_items,
        adoptme_items,
        merge_existing_external=(args.refresh_top > 0 or bool(existing.get("mm2"))),
    )
    counts = payload["counts"]
    assert isinstance(counts, dict)
    if sum(int(v) for v in counts.values()) == 0:
        print("ERROR: all games empty and no existing feed to preserve.")
        return 1

    if not args.skip_icons:
        ok, fail = mirror_external_icons(payload, DEFAULT_ICONS_ROOT, max_workers=args.workers)
        print(f"ICONS_MIRROR_OK ok={ok} fail={fail}")
    write_feed_atomic(args.output, payload)
    size_kb = args.output.stat().st_size / 1024.0
    print(f"PRICES_FEED_OK {args.output} ({size_kb:.1f} KB) :: {notes}")

    if args.sync_supabase:
        supa_url = os.environ.get("SUPABASE_URL", "").strip()
        supa_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
        if supa_url and supa_key:
            to_push = [
                *(mm2_items if mm2_items and len(mm2_items) >= MIN_HEALTHY_ITEMS["mm2"] else []),
                *(
                    adoptme_items
                    if adoptme_items and len(adoptme_items) >= MIN_HEALTHY_ITEMS["adoptme"]
                    else []
                ),
            ]
            try:
                pushed = sync_supabase_external(to_push, supa_url, supa_key)
                print(f"SUPABASE_SYNC_OK rows={pushed}")
            except (OSError, urllib.error.URLError, ValueError, RuntimeError) as exc:
                print(f"WARN supabase backup sync skipped: {type(exc).__name__}: {exc}")
        else:
            print("SUPABASE_SYNC_SKIPPED missing env vars")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
