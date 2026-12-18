# التقرير الفني الكامل لمشروع موقع BFV Hub (والتكامل مع تطبيق سطح المكتب)

تاريخ الفحص: `2026-12-14` (`Africa/Cairo +02:00`)

---

## 1. شجرة الملفات الكاملة (`Project Tree` بدون `node_modules` و `.git` وملفات التشغيل الخاصة)

### أ) مشروع الموقع (`web/`)
```text
web/
├── index.html
├── package.json
├── package-lock.json
├── tsconfig.json
├── vite.config.ts
├── scripts/
│   └── obfuscate.mjs
├── public/
│   ├── badges/
│   │   ├── crown_admin.png
│   │   └── crown_mod.png
│   └── icons/                  (93 أيقونة PNG للعناصر والفواكه والسكنات والجيم باس)
└── src/
    ├── main.tsx
    ├── App.tsx
    ├── styles.css
    ├── vite-env.d.ts
    └── lib/
        ├── bfvMath.ts
        ├── i18n.ts
        ├── supabase.ts
        └── types.ts
```

### ب) هيكل المستودع العام (`bfv/` — المصدر المتتبّع فقط)
```text
bfv/
├── .github/
│   └── copilot-instructions.md
├── assets/                     (صور واجهة التوثيق فقط: menu_*.png)
├── bfv/                        (حزمة تطبيق سطح المكتب Windows Python/PySide6)
│   ├── __init__.py
│   ├── account_menu.py
│   ├── accounts.py
│   ├── advisor.py
│   ├── auto_trainer.py
│   ├── behavior_ai.py
│   ├── capture.py
│   ├── config.py
│   ├── detector.py
│   ├── diagnostics.py
│   ├── economy.py
│   ├── i18n.py
│   ├── logic_auditor.py
│   ├── market_intel.py
│   ├── ml_model.py
│   ├── models.py
│   ├── nl_commands.py
│   ├── overlay.py
│   ├── overlay_recorder.py
│   ├── sandbox_browser.py
│   ├── scraper.py
│   ├── search_helper.py
│   ├── smart_audio.py
│   ├── trade_awareness.py
│   ├── trade_flight_recorder.py
│   ├── trade_hunter.py
│   ├── trade_ledger.py
│   └── web_sync.py
├── docs/                       (الوثائق الهندسية وسجل التسليم)
├── tests/                      (11 ملف اختبارات وحدة `unittest` — 68 اختباراً)
├── web/                        (تطبيق الويب React + TypeScript + Vite)
├── main.py                     (نقطة دخول تطبيق سطح المكتب والأوفرلاي)
├── live_runner.py
├── doctor.py
├── train_ml.py
├── build_exe.bat               (بناء النسخة التنفيذية BFV-Overlay.exe)
├── run.bat / menu.bat / doctor.bat / train_ml.bat
├── requirements.txt
├── README.md
└── AGENTS.md
```

---

## 2. التقنيات المستخدمة (`Tech Stack`)

### واجهة الويب (`web/`)
- **الإطار الأساسي:** **React 19** (`^19.0.0`) + **TypeScript** (`^5.7.3`) مبني بـ **Vite 6** (`^6.2.0` + `@vitejs/plugin-react`).
  - *ليس Vanilla HTML/JS؛ هو SPA مبني بـ React + TypeScript + Vite.*
- **التنسيق (`Styling`):** **CSS مخصص (`web/src/styles.css`)** بثيم داكن (`Dark Mode`) مع CSS Variables وGrid/Flexbox وAnimations (`@keyframes bfv-marquee-*`)، و**لا يوجد Tailwind CSS** أو أي مكتبة UI خارجية (لا Bootstrap ولا MUI).
- **الحماية والتشفير عند البناء:** سكربت `web/scripts/obfuscate.mjs` يعتمد على `javascript-obfuscator` (`^5.12.0`) بعد `vite build` مع ضبط `sourcemap: false` و`minify: "esbuild"` في `vite.config.ts`.
- **الاستضافة والنشر (`Hosting`):** **GitHub Pages** على فرع `gh-pages` (`https://goky40.github.io/bfv/`) مع `base: "./"` وملف `.nojekyll`.
- **الباك إند وقاعدة البيانات (`Backend`):** **Supabase** (`@supabase/supabase-js` `^2.57.0`):
  - مصادقة Google OAuth (`supabase.auth.signInWithOAuth`).
  - قاعدة بيانات PostgreSQL مع Row Level Security (`RLS`) وTriggers وRPCs.
  - Supabase Realtime (WebSockets للـ Presence المتصلين، الشات العام، الماسنجر الخاص، الإشعارات الفورية، طلبات الصداقة، والشنط/العروض).
  - Supabase Edge Function (`hub-api` مكتوبة بـ TypeScript / Deno).

### تطبيق سطح المكتب المربوط بالموقع (`bfv/`)
- **Python 3.12** + **PySide6** + **PySide6-WebEngine** + **RapidOCR (`rapidocr_onnxruntime`)** + **OpenCV** + **DXcam** + **httpx** + **PyInstaller 6.22.3** (`BFV-Overlay.exe`).

---

## 3. ملفات البنية الأساسية وطريقة جلب البيانات والأسعار

### أ) `web/package.json`
```json
{
  "name": "bfv-hub-web",
  "private": true,
  "version": "1.0.0",
  "type": "module",
  "scripts": {
    "dev": "vite",
    "build": "tsc && vite build && node scripts/obfuscate.mjs",
    "preview": "vite preview"
  },
  "dependencies": {
    "@supabase/supabase-js": "^2.57.0",
    "react": "^19.0.0",
    "react-dom": "^19.0.0"
  },
  "devDependencies": {
    "@types/react": "^19.0.10",
    "@types/react-dom": "^19.0.4",
    "@vitejs/plugin-react": "^4.3.4",
    "javascript-obfuscator": "^5.12.0",
    "typescript": "^5.7.3",
    "vite": "^6.2.0"
  }
}
```

### ب) `web/index.html`
```html
<!doctype html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0" />
    <title>BFV Hub — Live Blox Fruits Trading, Bags & Verified Sellers</title>
  </head>
  <body>
    <div id="root"></div>
    <script type="module" src="/src/main.tsx"></script>
  </body>
</html>
```

### ج) `web/vite.config.ts` و `web/tsconfig.json`
- `vite.config.ts`: يفعّل `react()` ويضبط `base: "./"` (مناسب لـ GitHub Pages subpath)، و`build: { sourcemap: false, minify: "esbuild" }`.
- `tsconfig.json`: `target: "ES2022"`, `moduleResolution: "bundler"`, `jsx: "react-jsx"`, `strict: true`, `noEmit: true`.

### د) آلية جلب البيانات والأسعار الحالية في الكود
1. **في الموقع (`web/src/App.tsx` + `web/src/lib/supabase.ts`):**
   - يتم الاتصال بـ Supabase عبر المفتاح العام (`NEXT/VITE Publishable Key`) ودالة `loadPublicData` تجلب بالتوازي:
     - `catalog_items`: كل الفواكه والسكنات والـ Limiteds والـ Gamepasses بأسعارها الحية (`physical_value`, `perm_value`, `beli_price`, `demand`, `trend`, `icon_url`).
     - `site_settings` (`id = 1`): سعر المرجع الحي (`anchor_price_egp` لكيتسوني، و`usdt_to_egp`) وإعدادات فلتر الشات التلقائي.
     - `profiles`, `bag_snapshots`, `market_listings`, `scammer_blacklist`, `app_releases` (أحدث نسخة EXE ورابط تحميلها).
     - وعند تسجيل الدخول تُجلب: `scam_reports`, `friendships`, `notifications`، وتُفتح قنوات Realtime (`bfv-chat-*`, `bfv-dm-*`, `bfv-market-live`, `bfv-notif-*`, `bfv-online-presence`).
   - التحويل النقدي في `web/src/lib/bfvMath.ts`: يحسب سعر كل عنصر ديناميكياً من `kitsuneBfv` و`anchorEgp` و`usdtEgp` (`computeCashValuation`).
2. **في تطبيق سطح المكتب (`bfv/scraper.py` + `bfv/web_sync.py`):**
   - يجلب الأسعار الرسمية الحية من صفحات `https://bloxfruitsvalues.com/value-list/{fruits,skins,limiteds,gamepasses}` وملف الخريطة `sitemap` عبر `httpx` (تحليل Next.js RSC payloads)، ولا توجد قيم كاش ثابتة.
   - يرسل الشنطة المنقّاة (`slug` + `qty` + بصمة الجهاز المشفرة SHA-256) إلى `hub-api` عبر `POST`.

---

## 4. نقاط الاتصال (`API Endpoints`) والـ JSON وخدمات الخادم

### أ) هل يوجد Cloudflare Workers؟
- **لا.** لا يوجد حالياً أي `Cloudflare Workers` أو `wrangler.toml` أو `wrangler.jsonc` مربوط بالمشروع.

### ب) نقاط اتصال Supabase المرتبطة حالياً (`Project ID: rmwvzgikfcelwdgbvsmg`)
- **Base URL:** `https://rmwvzgikfcelwdgbvsmg.supabase.co`
- **PostgREST Tables (`public` schema مع `RLS`):**
  - `catalog_items`, `site_settings`, `profiles`, `bag_snapshots`, `market_listings`, `chat_messages`, `friendships`, `notifications`, `scam_reports`, `scammer_blacklist`, `seller_reviews`, `app_releases`, `wallet_transactions`
- **PostgreSQL RPCs المستدعاة مباشرة من الويب (`supabase.rpc(...)`):**
  - `bfv_mark_dm_read(p_room_key)` — تعليم رسائل الخاص والإشعارات كمقروءة.
  - `bfv_mod_delete_chat(p_message_id, p_room_key)` — حذف/مسح الشات (أدمن/مشرف).
  - `bfv_admin_update_chat_settings(...)` — تعديل فلتر الروابط والشتائم (أدمن فقط).
  - `bfv_admin_broadcast(p_title, p_body, p_target_uid)` — إرسال إشعار عام أو لعضو محدد (أدمن فقط).
  - `bfv_admin_set_display_name(p_target_uid, p_new_name)` — تعديل/إعادة ضبط اسم العضو لجوجل (أدمن فقط).
- **Supabase Edge Function (`hub-api`):**
  - **URL:** `POST https://rmwvzgikfcelwdgbvsmg.supabase.co/functions/v1/hub-api`
  - **Actions المتاحة:**
    - `sync_bag` (من تطبيق الويندوز باستخدام `x-bfv-sync-token`)
    - `check_session`, `manage_device`, `generate_sync_token`
    - `start_roblox_verify`, `confirm_roblox_verify` (يتواصل مع Roblox API العام)
    - `admin_list_members`, `admin_set_rates`, `admin_set_role`, `admin_update_catalog`, `admin_ban`, `admin_adjust_wallet`

### ج) نقاط اتصال خارجية ومصادر أخرى
- **Roblox Public Users API (من داخل Edge Function `hub-api` فقط للتحقق من البايو):**
  - `POST https://users.roblox.com/v1/usernames/users`
  - `GET https://users.roblox.com/v1/users/{roblox_user_id}`
- **Blox Fruits Values (من تطبيق سطح المكتب `bfv/scraper.py`):**
  - `GET https://bloxfruitsvalues.com/value-list/fruits`
  - `GET https://bloxfruitsvalues.com/value-list/skins`
  - `GET https://bloxfruitsvalues.com/value-list/limiteds`
  - `GET https://bloxfruitsvalues.com/value-list/gamepasses`
  - `GET https://bloxfruitsvalues.com/sitemaps/bloxfruits.xml`
- **GitHub Pages & Releases (للموقع وتحميل التطبيق):**
  - الموقع المباشر: `https://goky40.github.io/bfv/`
  - رابط تحميل النسخة التنفيذية (`v2.2.0`): `https://github.com/goky40/bfv/releases/download/v2.2.0/BFV-Overlay.exe`
- **ربط تسجيل دخول تطبيق سطح المكتب محلياً (`bfv/web_sync.py`):**
  - خادم Loopback مؤقت أثناء تسجيل الدخول فقط: `POST http://127.0.0.1:<ephemeral_port>/callback`
- **ملفات JSON في المشروع (ملفات بنية وتكوين عامة):**
  - `web/package.json`, `web/package-lock.json`, `web/tsconfig.json` (بالإضافة إلى `config.json` وملفات الكاش المحلية في `cache/` المستبعدة من Git للخصوصية).
