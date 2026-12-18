# BFV Hub — Stock Images Diagnosis & Fix Report (`bfv_stock_images_report.md`)

**Date:** 2026-12-14 20:24 Africa/Cairo (`+02:00`)  
**Main Commit:** `67e5fcc20415c4fea98e43bed8778c110d267b14` (`ce960df..67e5fcc main -> main`)  
**Live Deployment (`gh-pages`):** `73dd4bd5f39131a7cdefa7b437d3adb61bb6a26a` (`https://goky40.github.io/bfv/#/stock`)

---

## 1. Exact Root Cause

Inspection of `web/src/components/FruitIcon.tsx`, `web/src/pages/StockPage.tsx`, `web/public/icons/`, `public.catalog_items`, and `public.stock_snapshots` on Supabase project `rmwvzgikfcelwdgbvsmg` revealed:

1. **Zero `onError` fallback chain in `FruitIcon.tsx`:**
   - All `93/93` rows in `public.catalog_items` currently store external `icon_url` URLs (`https://bloxfruitsvalues.com/media/...`).
   - Whenever an external `bloxfruitsvalues.com/media/...` load failed or was blocked in the browser, `FruitIcon.tsx` immediately executed `style.display = "none"` and hid the image instead of falling back to the local bundled `./icons/${slug}.png` assets (all 93 PNGs already exist in `web/public/icons/` and `web/dist/icons/`).
   - Leading-slash relative paths (`/icons/...`) were also not normalized to `./icons/...` for GitHub Pages subpath hosting (`/bfv/`).
2. **Duplicate placeholder URL in `catalog_items.icon_url` for common Stock fruits:**
   - `28/93` rows in `public.catalog_items` — including **9 of the 11 fruits currently live in `stock_snapshots`** (`rocket`, `spin`, `blade`, `spring`, `bomb`, `flame`, `rubber`, `magma`, `love`) — share the identical duplicate placeholder URL `https://bloxfruitsvalues.com/media/a1/a1653fee76848028980835519727c777.webp?w=256&format=webp&v=unmarked-v1`.
   - Meanwhile, `web/public/icons/` contains all 93 distinct, verified PNGs (11 unique MD5 hashes for all 11 current Normal/Mirage stock fruits: `rocket.png`, `spin.png`, `blade.png`, `spring.png`, `bomb.png`, `flame.png`, `rubber.png`, `magma.png`, `love.png`, `buddha.png`, `sound.png`).
3. **Strict exact-string slug lookup in `StockPage.tsx`:**
   - `resolveSnapshotEntries()` performed case-sensitive lookups (`rawBySlug.get(slug)`, `catalogMap.get(slug)`) without trimming, lowercasing, stripping `-fruit`, or falling back to `./icons/${resolvedSlug}.png`.

---

## 2. Files Modified & Resolution Chain

- **`web/src/components/FruitIcon.tsx`**
  - Added `normalizeIconUrl(rawUrl)`:
    - Filters out the known duplicate placeholder URL (`a1653fee76848028980835519727c777`) so local verified `./icons/${slug}.png` is used immediately instead of the broken placeholder.
    - Converts any leading-slash relative path (`/icons/...`) to `./icons/...` so assets resolve cleanly under GitHub Pages `base: "./"` (`/bfv/`).
    - Converts protocol-relative `//...` to `https:...`.
  - Built an ordered, deduplicated fallback candidate list with `attemptIdx` state (reset automatically whenever `slug` or `iconUrl` changes):
    1. `normalizeIconUrl(iconUrl)` (if valid and non-placeholder)
    2. `./icons/${cleanSlug}.png?v=2`
    3. `./icons/${strippedSlug}.png?v=2` (`cleanSlug.replace(/-fruit$/, "")`)
    4. Graceful styled initials badge (`<span>` showing 2-letter uppercase initials) if all image candidates fail.
- **`web/src/pages/StockPage.tsx`**
  - Updated `resolveSnapshotEntries()` to build case-insensitive slug (`bySlugLower`) and item name (`byNameLower`) lookups from `catalog`, strip optional `-fruit` suffixes, resolve `slug` + `iconUrl` cleanly (`cat?.icon_url || \`./icons/${resolvedSlug}.png\``), and pass both to `<FruitIcon />` in both Dealer Grids and Stock History pills.
- **`docs/AGENT_HANDOFF.md`**
  - Documented the root cause, fix, and verification status.

---

## 3. Build, Assets & Deployment Verification

- **Unit Tests:** `.venv\Scripts\python.exe -m unittest discover -s tests` → **`Ran 73 tests in 0.355s — OK`**.
- **Web Production Build (`web/`):** `npm run build` (`tsc && vite build && node scripts/obfuscate.mjs`) → **Exit code `0`**:
  - `90 modules transformed`
  - `dist/index.html` (`0.45 kB`)
  - `dist/assets/index-CUrGMmK4.css` (`21.51 kB`)
  - `dist/assets/index-Ryj420QN.js` (`648.32 kB` → **`Obfuscated index-Ryj420QN.js (3425 KB)`**)
- **`web/dist/icons/` Check:** Confirmed **`DIST_ICONS_PNG=93`** PNG files present in `web/dist/icons/` (matching all 93 items in `catalog_items`).
- **Git `main` Push:** `ce960df..67e5fcc  main -> main` (`67e5fcc20415c4fea98e43bed8778c110d267b14`).
- **GitHub Pages (`gh-pages`) Deploy:** `172bd6b..73dd4bd  HEAD -> gh-pages` (`73dd4bd5f39131a7cdefa7b437d3adb61bb6a26a`) — live at `https://goky40.github.io/bfv/#/stock`.
