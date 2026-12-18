# BFV Hub — Stock Check Diagnostic Report (`bfv_stock_check_report.md`)

**Date:** 2026-12-14 20:07 Africa/Cairo (`+02:00`)  
**Supabase Project:** `rmwvzgikfcelwdgbvsmg`  
**Mode:** Read-only verification (no source files modified)

---

## 1. Supabase `public.stock_snapshots` Inspection

Checked schema, row counts, and current rows directly on project `rmwvzgikfcelwdgbvsmg`:

- **Table Schema (`public.stock_snapshots`):**
  - `id` (`bigint`)
  - `stock_type` (`text`)
  - `item_slugs` (`ARRAY`)
  - `raw_items` (`jsonb`)
  - `cycle_start` (`timestamp with time zone`)
  - `cycle_end` (`timestamp with time zone`)
  - `is_current` (`boolean`)
  - `created_at` (`timestamp with time zone`)
- **Live Counts & RPC Status:**
  - `public.stock_snapshots`: **`0` rows** (no rows with `is_current = true` for `normal` or `mirage`)
  - `public.catalog_value_history`: **`0` rows**
  - `public.catalog_items`: **`93` rows**
  - RPC `public.bfv_sync_stock_snapshot`: **Present (`true`)**

**Conclusion:** The `#/stock` page renders empty on `https://goky40.github.io/bfv/#/stock` strictly because `public.stock_snapshots` currently contains `0` rows (the GitHub Actions workflow `.github/workflows/sync-bfv.yml` is only on local `main` and has not yet been pushed/run on `origin/main`).

---

## 2. Live Scraper `--dry-run` Output

Executed:
`.venv\Scripts\python.exe scripts/sync_market_to_supabase.py --mode stock --dry-run`

- **Exit code:** `0`
- **Source:** `https://bloxfruitsvalues.com/stock`
- **Fetched at:** `2026-12-14T18:07:27Z`

```json
{
  "timestamp": "2026-12-14T18:07:26Z",
  "stock": {
    "mode": "stock",
    "dry_run": true,
    "source": "https://bloxfruitsvalues.com/stock",
    "fetched_at": "2026-12-14T18:07:27Z",
    "normal": {
      "cycle_start": "2026-12-14T16:00:00Z",
      "cycle_end": "2026-12-14T20:00:00Z",
      "count": 7,
      "items": [
        { "slug": "rocket", "name": "Rocket", "beli_price": 5000 },
        { "slug": "spin", "name": "Spin", "beli_price": 7500 },
        { "slug": "blade", "name": "Blade", "beli_price": 30000 },
        { "slug": "flame", "name": "Flame", "beli_price": 250000 },
        { "slug": "rubber", "name": "Rubber", "beli_price": 750000 },
        { "slug": "magma", "name": "Magma", "beli_price": 960000 },
        { "slug": "love", "name": "Love", "beli_price": 1300000 }
      ]
    },
    "mirage": {
      "cycle_start": "2026-12-14T18:00:00Z",
      "cycle_end": "2026-12-14T20:00:00Z",
      "count": 8,
      "items": [
        { "slug": "rocket", "name": "Rocket", "beli_price": 5000 },
        { "slug": "spin", "name": "Spin", "beli_price": 7500 },
        { "slug": "blade", "name": "Blade", "beli_price": 30000 },
        { "slug": "spring", "name": "Spring", "beli_price": 60000 },
        { "slug": "bomb", "name": "Bomb", "beli_price": 80000 },
        { "slug": "flame", "name": "Flame", "beli_price": 250000 },
        { "slug": "buddha", "name": "Buddha", "beli_price": 1200000 },
        { "slug": "sound", "name": "Sound", "beli_price": 1700000 }
      ]
    }
  }
}
```

---

## 3. Compatibility Comparison: Scraper & Sync Script vs `web/src/pages/StockPage.tsx`

| Field / Flow | `sync_market_to_supabase.py` (`bfv_sync_stock_snapshot`) | `useStock.ts` & `StockPage.tsx` | Match Status |
|---|---|---|---|
| Query & Realtime | Writes `stock_type` (`normal` \| `mirage`) and sets `is_current = true` | Fetches `stock_snapshots` ordered by `created_at DESC`, subscribes to `postgres_changes`, picks `is_current` row per type | ✅ Exact match |
| Timers (`cycle_start`, `cycle_end`) | ISO-8601 UTC (`4h` Normal / `2h` Mirage) | `computeNextCycleEndMs(cycle_end, 4\|2, nowMs)` renders live `HH:MM:SS` in Local & UTC | ✅ Exact match |
| Item Slugs (`item_slugs`) | `[it["slug"] ...]` (`rocket`, `spin`, `blade`, `flame`, `rubber`, `magma`, `love`, `spring`, `bomb`, `buddha`, `sound`) | Joins `snapshot.item_slugs` against `catalogMap` (`catalog_items` currently has 93 items) | ✅ Exact match |
| Raw Items (`raw_items`) | `[{ slug, name, beli_price }]` | `resolveSnapshotEntries` maps `raw_items` by `slug`, falling back to `raw?.name` and `raw?.beli_price` | ✅ Exact match |
| `robux_price` & BFV / Cash | `/stock` dry-run items include `slug`, `name`, `beli_price` (no `robux_price` from `/stock`) | `StockPage.tsx` falls back to `cat?.robux_price \|\| 0` (hides Robux field if `<= 0`) and takes `bfvValue`, `demand`, `icon_url`, `arabic_name` from `catalog_items` | ✅ Safe (`catalog_items` fallback works cleanly; running `--mode catalog` refreshes `robux_price` too) |

---

## 4. Next Action Needed (Manual on GitHub)

No code changes are needed. To populate `#/stock` and `catalog_value_history`:

1. Push local `main` (5 commits ahead of `origin/main`) via **GitHub Desktop** (`Push origin`) so `.github/workflows/sync-bfv.yml` is present on GitHub.
2. Open **GitHub → Actions → `sync-bfv.yml` → Run workflow → `both`**.
3. Reload `https://goky40.github.io/bfv/#/stock` (or leave it open for Realtime update).
