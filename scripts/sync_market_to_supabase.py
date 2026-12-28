#!/usr/bin/env python3
"""Sync live Blox Fruits stock and catalog values to Supabase.

Usage:
    python scripts/sync_market_to_supabase.py --mode stock [--dry-run]
    python scripts/sync_market_to_supabase.py --mode catalog [--dry-run]
    python scripts/sync_market_to_supabase.py --mode both [--dry-run]
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from bfv.models import FruitItem
from bfv.scraper import PriceCatalog, fetch_live_stock


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _supabase_headers(service_role_key: str, *, prefer: str | None = None) -> dict[str, str]:
    headers = {
        "apikey": service_role_key,
        "Authorization": f"Bearer {service_role_key}",
        "Content-Type": "application/json",
    }
    if prefer:
        headers["Prefer"] = prefer
    return headers


def _require_supabase_env() -> tuple[str, str]:
    url = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not url or not key:
        raise RuntimeError(
            "Missing SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY environment variables."
        )
    return url, key


def _chunked(rows: list[dict[str, Any]], size: int = 100) -> list[list[dict[str, Any]]]:
    return [rows[i : i + size] for i in range(0, len(rows), size)]


def _scrape_live_catalog() -> list[FruitItem]:
    with tempfile.TemporaryDirectory(prefix="bfv_catalog_sync_") as tmpdir:
        catalog = PriceCatalog(
            cache_dir=tmpdir,
            refresh_interval_sec=None,
            schedule_label="ci",
        )
        return catalog.fetch_live_sync(download_icons=False)


def _fetch_existing_catalog_map(
    client: httpx.Client, supabase_url: str, service_key: str
) -> dict[str, dict[str, Any]]:
    headers = _supabase_headers(service_key)
    out: dict[str, dict[str, Any]] = {}
    offset = 0
    limit = 1000
    while True:
        resp = client.get(
            f"{supabase_url}/rest/v1/catalog_items",
            params={
                "select": "slug,arabic_name,icon_url,value_7d_ago",
                "limit": str(limit),
                "offset": str(offset),
            },
            headers=headers,
        )
        resp.raise_for_status()
        batch = resp.json()
        if not isinstance(batch, list) or not batch:
            break
        for row in batch:
            slug = str(row.get("slug") or "").strip().lower()
            if slug:
                out[slug] = row
        if len(batch) < limit:
            break
        offset += limit
    return out


def _fetch_oldest_7d_values(
    client: httpx.Client,
    supabase_url: str,
    service_key: str,
    since_iso: str,
    target_slugs: set[str],
) -> dict[str, int]:
    headers = _supabase_headers(service_key)
    oldest: dict[str, int] = {}
    offset = 0
    limit = 1000
    while True:
        resp = client.get(
            f"{supabase_url}/rest/v1/catalog_value_history",
            params={
                "select": "item_slug,physical_value,recorded_at",
                "recorded_at": f"gte.{since_iso}",
                "order": "recorded_at.asc",
                "limit": str(limit),
                "offset": str(offset),
            },
            headers=headers,
        )
        resp.raise_for_status()
        batch = resp.json()
        if not isinstance(batch, list) or not batch:
            break
        for row in batch:
            slug = str(row.get("item_slug") or "").strip().lower()
            if slug and slug not in oldest:
                oldest[slug] = int(row.get("physical_value") or 0)
        if len(oldest) >= len(target_slugs) or len(batch) < limit:
            break
        offset += limit
    return oldest


def run_stock_sync(dry_run: bool) -> dict[str, Any]:
    stock_data = fetch_live_stock()
    summary: dict[str, Any] = {
        "mode": "stock",
        "dry_run": dry_run,
        "source": stock_data.get("source"),
        "fetched_at": stock_data.get("fetched_at"),
        "normal": {
            "cycle_start": stock_data["normal"]["cycle_start"],
            "cycle_end": stock_data["normal"]["cycle_end"],
            "count": len(stock_data["normal"]["items"]),
            "items": stock_data["normal"]["items"],
        },
        "mirage": {
            "cycle_start": stock_data["mirage"]["cycle_start"],
            "cycle_end": stock_data["mirage"]["cycle_end"],
            "count": len(stock_data["mirage"]["items"]),
            "items": stock_data["mirage"]["items"],
        },
    }
    if dry_run:
        return summary

    supabase_url, service_key = _require_supabase_env()
    rpc_results: dict[str, Any] = {}
    with httpx.Client(timeout=httpx.Timeout(20.0, connect=8.0)) as client:
        headers = _supabase_headers(service_key)
        for stock_type in ("normal", "mirage"):
            block = stock_data[stock_type]
            items = block.get("items", [])
            slugs = [str(it["slug"]) for it in items if it.get("slug")]
            if not slugs:
                raise RuntimeError(
                    f"Refusing to sync empty '{stock_type}' stock snapshot."
                )
            resp = client.post(
                f"{supabase_url}/rest/v1/rpc/bfv_sync_stock_snapshot",
                headers=headers,
                json={
                    "p_stock_type": stock_type,
                    "p_item_slugs": slugs,
                    "p_raw_items": items,
                    "p_cycle_start": block["cycle_start"],
                    "p_cycle_end": block["cycle_end"],
                },
            )
            resp.raise_for_status()
            rpc_results[stock_type] = resp.json()
    summary["rpc_snapshot_ids"] = rpc_results
    return summary


def run_catalog_sync(dry_run: bool) -> dict[str, Any]:
    items = _scrape_live_catalog()
    if not items:
        raise RuntimeError("Catalog scraper returned 0 items.")

    sample_rows = [
        {
            "slug": it.slug,
            "name": it.name,
            "category": it.category,
            "rarity": it.rarity,
            "physical_value": it.physical_value,
            "perm_value": it.perm_value,
            "beli_price": it.beli_price,
            "robux_price": it.robux_price,
            "perm_demand": it.perm_demand,
            "value_min": it.value_min,
            "value_max": it.value_max,
            "demand": it.demand,
            "trend": it.trend,
            "valuation_status": it.valuation_status,
        }
        for it in items[:5]
    ]
    summary: dict[str, Any] = {
        "mode": "catalog",
        "dry_run": dry_run,
        "count": len(items),
        "sample_first_5": sample_rows,
    }
    if dry_run:
        return summary

    supabase_url, service_key = _require_supabase_env()
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    since_7d_iso = (now_dt - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    target_slugs = {it.slug for it in items}

    with httpx.Client(timeout=httpx.Timeout(30.0, connect=8.0)) as client:
        existing_map = _fetch_existing_catalog_map(client, supabase_url, service_key)
        oldest_7d_map = _fetch_oldest_7d_values(
            client, supabase_url, service_key, since_7d_iso, target_slugs
        )

        upsert_rows: list[dict[str, Any]] = []
        history_rows: list[dict[str, Any]] = []
        for it in items:
            prev = existing_map.get(it.slug, {})
            arabic_name = str(prev.get("arabic_name") or "")
            existing_icon = str(prev.get("icon_url") or "")
            fresh_icon = str(it.image_url or "")
            placeholder_hash = "a1653fee76848028980835519727c777"
            if fresh_icon and placeholder_hash not in fresh_icon:
                icon_url = fresh_icon
            elif existing_icon and placeholder_hash not in existing_icon:
                icon_url = existing_icon
            else:
                icon_url = ""

            if it.slug in oldest_7d_map:
                value_7d_ago = oldest_7d_map[it.slug]
            elif prev.get("value_7d_ago"):
                value_7d_ago = int(prev["value_7d_ago"])
            else:
                value_7d_ago = it.physical_value

            upsert_rows.append(
                {
                    "slug": it.slug,
                    "name": it.name,
                    "arabic_name": arabic_name,
                    "category": it.category,
                    "rarity": it.rarity,
                    "physical_value": it.physical_value,
                    "perm_value": it.perm_value,
                    "beli_price": it.beli_price,
                    "demand": it.demand,
                    "trend": it.trend,
                    "icon_url": icon_url,
                    "robux_price": it.robux_price,
                    "perm_demand": it.perm_demand,
                    "value_min": it.value_min,
                    "value_max": it.value_max,
                    "value_7d_ago": value_7d_ago,
                    "valuation_status": it.valuation_status,
                    "updated_at": now_iso,
                }
            )
            history_rows.append(
                {
                    "item_slug": it.slug,
                    "physical_value": it.physical_value,
                    "perm_value": it.perm_value,
                    "demand": it.demand,
                    "trend": it.trend,
                    "recorded_at": now_iso,
                }
            )

        upsert_headers = _supabase_headers(
            service_key, prefer="resolution=merge-duplicates,return=minimal"
        )
        for chunk in _chunked(upsert_rows, 100):
            resp = client.post(
                f"{supabase_url}/rest/v1/catalog_items",
                params={"on_conflict": "slug"},
                headers=upsert_headers,
                json=chunk,
            )
            resp.raise_for_status()

        insert_headers = _supabase_headers(service_key, prefer="return=minimal")
        for chunk in _chunked(history_rows, 100):
            resp = client.post(
                f"{supabase_url}/rest/v1/catalog_value_history",
                headers=insert_headers,
                json=chunk,
            )
            resp.raise_for_status()

    summary["synced_at"] = now_iso
    summary["history_snapshots_inserted"] = len(history_rows)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Sync Blox Fruits live stock and catalog values to Supabase."
    )
    parser.add_argument(
        "--mode",
        choices=["stock", "catalog", "both"],
        required=True,
        help="Sync target: stock, catalog, or both.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run scraper and print JSON summary without writing to Supabase.",
    )
    args = parser.parse_args(argv)

    out: dict[str, Any] = {"timestamp": _utc_now_iso()}
    if args.mode in ("stock", "both"):
        out["stock"] = run_stock_sync(dry_run=args.dry_run)
    if args.mode in ("catalog", "both"):
        out["catalog"] = run_catalog_sync(dry_run=args.dry_run)

    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
