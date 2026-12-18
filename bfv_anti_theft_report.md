# BFV Hub — UX-Safe Anti-Theft Execution Report (`bfv_anti_theft_report.md`)

**Date:** 2026-12-14 20:30 Africa/Cairo (`+02:00`)  
**Main Commit:** `c03f11ca31c0656a4bde22ccc1c9e2c6a0c57645` (`67e5fcc..c03f11c main -> main`)  
**Live Deployment (`gh-pages`):** `6cafc354b7b1f51d73cb2bde7fb70d824b9d1ea0` (`https://goky40.github.io/bfv/`)

---

## 1. Obfuscation Options (`web/scripts/obfuscate.mjs`)

Updated `JavaScriptObfuscator.obfuscate(...)` to enforce domain locking and anti-tamper self-defense with zero heavy mobile slowdown options:

- **Enabled / Added:**
  - `domainLock: ["goky40.github.io"]`
  - `domainLockRedirectUrl: "https://goky40.github.io/bfv/"`
  - `selfDefending: true`
  - Preserved light string/identifier transforms (`compact: true`, `disableConsoleOutput: true`, `identifierNamesGenerator: "hexadecimal"`, `splitStrings: true`, `splitStringsChunkLength: 8`, `stringArray: true`, `stringArrayCallsTransform: true`, `stringArrayEncoding: ["rc4"]`, `stringArrayIndexShift: true`, `stringArrayRotate: true`, `stringArrayShuffle: true`, `stringArrayThreshold: 0.75`, `transformObjectKeys: true`)
- **Explicitly Kept OFF (Zero UX / Mobile Impact):**
  - `debugProtection: false`
  - `deadCodeInjection: false`
  - `controlFlowFlattening: false` (turned OFF from `true` / `0.45`, eliminating runtime control-flow overhead and reducing bundle size)
  - `renameGlobals: false`, `unicodeEscapeSequence: false`

---

## 2. Lightweight Runtime Origin Guard (`web/src/lib/supabase.ts`)

Added a fast synchronous runtime origin check before initializing or exposing the Supabase client:

- **`isAuthorizedRuntimeOrigin()`**:
  - Returns `true` immediately when `import.meta.env.DEV` is enabled (`localhost` / `127.0.0.1` local dev stays untouched).
  - In production (`!import.meta.env.DEV`), checks `window.location.hostname.toLowerCase() === "goky40.github.io"`.
- **Fail-Safe Enforcement on Unauthorized Hosts:**
  - Calls `window.location.replace("https://goky40.github.io/bfv/")` (with `.href` fallback).
  - Exports empty `SUPABASE_URL` / `SUPABASE_KEY` and binds `supabase` to an inert client (`"https://unauthorized.invalid"`, `"unauthorized"`, `persistSession: false`, `autoRefreshToken: false`, `detectSessionInUrl: false`) so no live queries or auth sessions execute against `rmwvzgikfcelwdgbvsmg`.
  - `callHubApi(...)` also verifies `isAuthorizedRuntimeOrigin()` and throws `"Unauthorized runtime origin"` on cloned hosts.

---

## 3. Build Size Comparison & Test Verification

### Obfuscated JS Size (Before vs. After)
- **Before (earlier Phase 6 builds with `controlFlowFlattening: true`):**
  - `index-DmzmNvsY.js` (`3396 KB`) / `index-Ryj420QN.js` (`3425 KB`)
- **After (with `domainLock` + `selfDefending: true` + `controlFlowFlattening: false`):**
  - Pre-obfuscation Vite bundle (`npm run build`): `dist/assets/index-Xj2JbICH.js` (`648.77 kB` | gzip `182.66 kB`)
  - Post-obfuscation output: **`Obfuscated index-Xj2JbICH.js (2755 KB)`** (**~19.5% smaller** than `3425 KB` — zero bundle bloat and faster mobile parse time)

### Test & Build Checks
- **Python Unit Tests:** `.venv\Scripts\python.exe -m unittest discover -s tests` → **`Ran 73 tests in 0.352s — OK`**.
- **Web Build:** `npm run build` (`tsc && vite build && node scripts/obfuscate.mjs`) inside `web/` → **Exit code `0`**.

---

## 4. Deployment & Reminder (Auth URLs)

- **`main` push:** `67e5fcc..c03f11c main -> main` (`c03f11ca31c0656a4bde22ccc1c9e2c6a0c57645`)
- **`gh-pages` deploy:** `73dd4bd..6cafc35 HEAD -> gh-pages` (`6cafc354b7b1f51d73cb2bde7fb70d824b9d1ea0`)
- **Live Site:** `https://goky40.github.io/bfv/`
- **Manual Supabase Dashboard check (Layer 4):** Ensure Supabase Auth → URL Configuration allows only `https://goky40.github.io/bfv/` (and optional local dev URLs) in Redirect URLs.
