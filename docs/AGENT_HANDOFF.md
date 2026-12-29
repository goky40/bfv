# سجل التسليم والحالة الجارية (`AGENT_HANDOFF`)

## Release v3.0.0 — Phased Clean-Code Refactor Complete (Phases 0–7) — Done (EXE Rebuilding after hotfix), 2026-12-29 02:42 Africa/Cairo (+02:00)

- **Hotfix (2026-12-29 02:42):** أثناء فصل `bfv/detector.py` في Phase 4 سقط decorator `@staticmethod` فوق `TradeWindowMixin.detect_trade_window` وتراكم مرتين فوق `FruitDetector.detect_items_tab` مما تسبب في `CAPTURE_LOOP_ERROR: TradeWindowMixin.detect_trade_window() got multiple values for argument 'prev_box'` عند تشغيل `run.bat`. تم:
  - استعادة `@staticmethod` على `bfv/detector/trade_window.py::detect_trade_window` وإزالة `@staticmethod` المكرر من `bfv/detector/core.py::detect_items_tab`.
  - إجراء فحص AST شامل لكل الدوال والفئات والـ decorators في `account_menu`, `overlay`, `advisor`, `detector`, `main` مقابل `473d625` (النتيجة: `0` فروق أخرى).
  - تحديث `live_runner.py` لمراقبة `bfv_dir.rglob("*.py")` بدلاً من `glob("*.py")` ليشمل الحزم الفرعية الجديدة (`advisor/`, `detector/`, `ui/`).
  - إضافة `_check_detector_smoke()` إلى `scripts/smoke_check.py` والتحقق الحي عبر `python.exe -u main.py` لمدة `7s` (`STDERR_EMPTY=True`, التقط `dxcam` بنجاح عند `19.6ms`, بدون أي `CAPTURE_LOOP_ERROR`).
- **Deep Soak Test & Bug Fix (2026-12-29 02:47):**
  - اكتشاف وإصلاح عطل صامت حقيقي في `bfv/trade_ledger.py`: لم تكن الخاصية `TradeLedger.total_trades` معرّفة، فكان `main.py` و`bfv/account_menu.py` يرسلان `verified_trades_count=0` دائماً عند مزامنة الشنطة مع BFV Hub عبر `getattr(..., "total_trades", 0)`. تمت إضافة `@property def total_trades(self) -> int:` محمية بـ `self._lock`.
  - اجتياز فحوصات Deep Soak (`6/6`) + Round 2: `calc_engine`, `advisor`, `detector` (`20` إطار مختلط), `overlay` (`5` سيناريوهات رسم تشمل `chat-safe`, `shield`, `screenshot reveal`, `960x600`), `account_menu` (`6` تبويبات + `EN/AR` + `CashPriceMenuDialog` + `AccountEconomyDialog`), `TradeCalculatorWidget` (`swap/AR/EN/clear`), `market_intel`, `economy`, `nl_commands`, `web_sync`, `config`, وتشغيل حي `15s` لـ `main.py --debug` (`MAIN_15S_ALIVE=True`, `STDERR_EMPTY=True`).
  - **معلّق حتى إيقاف التيست:** إعادة بناء ورفع `dist\BFV-Overlay.exe v3.0.0` وتحديث `public.app_releases` على Supabase.
- **Treasure Bag Protection & Massive CPU/RAM Optimization (2026-12-29 03:04):**
  - **حماية الشنطة من الحذف الخاطئ:** في `bfv/detector/core.py::_detect_treasure_scroll_pos()` كان شريط الإطار/الإضاءة الساطع يُرجِع `"single_page"` حتى مع وجود `>= 5` فواكه في حقيبة قابلة للـ scroll (`21 → 8` حذف `13` نوع). تم قصر `"single_page"` على `0 < visible_cards <= 4` فقط، وتشديد `single_page_complete` في `main.py::_tick_treasure_sweep()` ليشترط `streak >= 8` و`1 <= seen <= 4` و`count_distinct() <= 6`. عادت الشنطة وحُفظت وتزامنت بالكامل (`40` نوع / `401` فاكهة) بدون أي حذف خاطئ.
  - **خفض الـ CPU من `14.3%–44.7%` إلى `0.81%`:**
    1. إزالة `last_raw_box_count >= 2` من `is_active` في `main.py` وتخطي `find_card_boxes()` على `4K` كامل برّه `Trade` و`Treasure` و`F6` (`145–175 ms` → **`13.2–26.9 ms`**).
    2. إضافة `OPENBLAS_NUM_THREADS=1`, `OMP_NUM_THREADS=1`, `MKL_NUM_THREADS=1`, `NUMEXPR_NUM_THREADS=1`, و`cv2.setNumThreads(1)` في `main.py` و`bfv/auto_trainer.py`.
    3. رفع عتبة إعادة التدريب التلقائي في `bfv/auto_trainer.py` من `disk_newer >= 4` إلى `>= 25` مع تأخير بداية `15s` (ويبقى `F4` فوري دائماً).
  - **القياس الحي بعد الـ hot-reload (دلتا `4s` على `12` cores):** `main.py` هبط من **`14.3%–44.7%` CPU / `432–616 MB` / `52–59` threads** إلى **`0.81%` CPU / `296.3 MB` / `26` threads**؛ `live_runner.py`: **`0.03%` CPU**!
  - **الفحوصات:** `ruff=0`, `compileall=0`, `smoke_check=0`, `unittest`: `110/110 OK`.

- **ملخّص التحويل الكامل إلى معمارية معيارية نظيفة (Commits `473d625` → `2281594` + `v3.0.0`):**
  - **تم قبلها إغلاق `v2.3.0` بالكامل:** نشر GitHub Release `v2.3.0` (مع إصلاح `_is_overlay_busy`), حذف المسودة القديمة، تحديث `public.app_releases` (`id=4`), والتحقق الحي على الموقع (`111/111` أيقونات على `#/values` و`#/calculator`, `73/73` على `#/stock`, `0` أخطاء console/CSP, زر تحميل `v2.3.0`).
  - **Phase 0 (`473d625`):** أرشفة `19` ملفاً قديماً من الجذر إلى `backups/legacy_root/`، إضافة `pyproject.toml` (`ruff`), `scripts/smoke_check.py`, و`.github/workflows/ci.yml`. خط الأساس: `87` خطأ Ruff و`104` اختباراً.
  - **Phase 1 (`f271536`):** فصل محرك الحاسبة النقي `bfv/calc_engine.py` عن واجهة `bfv/ui/calculator_tab.py` (مع واجهة توافق `bfv/calculator_widget.py`)، إضافة `tests/test_calculator_and_chat_layout.py` (+6 اختبارات → `110`)، إصلاح `NameError` فعلي في `advisor.py` (`compute_cash_valuation`, `CashBenchmark`, `Any`) و`7` أخطاء `B023` في `trade_hunter.py`، والوصول إلى **`0` أخطاء Ruff** (من `87` → `0`).
  - **Phase 2 (`9881388`):** تقسيم `bfv/account_menu.py` (`4,805L` → `1,545L`) إلى `bfv/ui/{launcher_store.py, theme.py, cash_dialog.py, economy_dialog.py}` و`bfv/ui/tabs/{strategy_tab.py, market_tab.py, hotkeys_tab.py, hunter_tab.py}` مع الحفاظ على 100% من الواجهة العامة وإعادة التصدير.
  - **Phase 3 (`a331a2a`):** استخراج `bfv/platform_win32.py` (`92L`) و`bfv/ui/overlay_panels.py` (`1,511L`) وتقليص `bfv/overlay.py` (`2,280L` → `819L`) مع إصلاح ثوابت `DEFAULT_HOTKEY_MAPPING`، وتقسيم `main.py::_capture_tick()` (`1,226L` → `158L`) وإزالة التكرار عبر `_reset_trade_session_state` و`_tick_record_completed_trade`. اختبار حي لـ `live_runner.py` (`5s`): يعمل بثبات.
  - **Phase 4 (`39785e5`):** تحويل `bfv/advisor.py` (`3,356L`) إلى حزمة `bfv/advisor/` (`beli_rules.py`, `inventory.py`, `roadmap.py`, `tactical_ai.py`, `core.py`, `__init__.py`) وتحويل `bfv/detector.py` (`2,739L`) إلى حزمة `bfv/detector/` (`features.py`, `stabilizer.py`, `toasts.py`, `trade_window.py`, `core.py`, `__init__.py`).
  - **Phase 5 (`95d9418`):** تضييق **`52`** كتلة `except Exception:` واسعة (`152` → `100`) وتقليص `silent pass` (`94` → `67`) عبر `scraper.py`, `web_sync.py`, `trade_flight_recorder.py`, `behavior_ai.py`, `auto_trainer.py`, `trade_hunter.py`, `capture.py`, و`main.py` مع إضافة تسجيل تشخيصي `logging` / `self.tracer.log`.
  - **Phase 6 (`2281594`, deployed `gh-pages` `498a1f0`):** تقسيم `web/src/App.tsx` (`2,826L` → `2,211L`) إلى صفحات كسولة (`BagsPage.tsx`, `GlobalChatPanel.tsx`, `SafetyPage.tsx`, `AdminPage.tsx`) واستخراج `CreateTradeModal.tsx` من `TradesPage.tsx` (`1,527L` → `1,262L`). هبطت الحزمة الرئيسية `index.js` من **`2,892 KB` → `1,386 KB` مشوّشة (`333.68 KB` خام / `105.03 KB` gzip)** مع CSP صارم بدون `'unsafe-eval'` والحفاظ على `111/111` أيقونة.
  - **Phase 7 (`v3.0.0`):** رفع `APP_VERSION` إلى `"3.0.0"` في `bfv/web_sync.py` و`pyproject.toml`، تحديث `docs/modules.md` و`docs/AGENT_HANDOFF.md`، إعادة بناء `dist\BFV-Overlay.exe`، ونشر GitHub Release `v3.0.0` وتحديث Supabase `public.app_releases`.
- **الفحوصات المنفذة فعلياً (بعد موافقة المستخدم الصريحة على تشغيل الاختبارات في كل مرحلة):**
  - `ruff check main.py live_runner.py doctor.py bfv scripts tests`: `All checks passed!` (`EXIT=0`).
  - `compileall`: `EXIT=0`.
  - `scripts/smoke_check.py`: `SMOKE_OK: 58 modules imported, main refs & offscreen Qt windows OK`.
  - `python -m unittest discover -s tests`: `Ran 110 tests — OK`.
  - `web/`: `npx tsc --noEmit --noUnusedLocals --noUnusedParameters` (`EXIT=0`) + `npm run build` (`vite build 1.57s` + `obfuscate.mjs` `EXIT=0`, `NO_EVAL_OR_SERVICE_ROLE_OK`, `111` أيقونة).
- **غير مفحوص تلقائياً (يُنصح بتجربته يدوياً داخل Roblox):**
  - فتح صندوق الشات داخل Roblox للتأكد من موضع لوحة `Ctrl+V` وعدم تغطية الشات (`avoid_roblox_chat=True`).
  - تجربة التقاط صورة (`PrtSc` أو `Win+Shift+S`) للتأكد من ظهور الأوفرلاي تلقائياً (`auto_reveal_for_screenshots=True`).

## Hotfix: Restore `_is_overlay_busy` Fixing `run.bat` Startup Crash — Done, 2026-12-29 02:14 Africa/Cairo (+02:00)

- **السبب الجذري:** أثناء تنظيف الكود في `579544d` تم حذف الدالة `_is_overlay_busy` من `main.py` بينما لا تزال تُمرّر إلى `AutoMLTrainer(..., is_busy_fn=self._is_overlay_busy)` في `main.py:227`، ما سبب `AttributeError` عند تشغيل `run.bat`.
- **الإصلاح:** استعادة `_is_overlay_busy(self, *args, **kwargs) -> bool: return False` في `main.py`.
- **الفحوصات المنفذة فعلياً:**
  - `.\.venv\Scripts\python.exe -m py_compile main.py`: نجاح (`EXIT=0`).
  - اختبار تشغيل حي عبر `main.py` لمدة `4.5s`: بقي يعمل بدون أخطاء (`PYTHON_MAIN_RC: None`).
  - اختبار تشغيل حي عبر `.venv\Scripts\pythonw.exe live_runner.py` (نفس مسار `run.bat`) لمدة `5s`: `live_runner.py` والعملية الفرعية `main.py` عملا بثبات ثم أُغلِقا بـ `taskkill /T /F` لترك الجهاز نظيفاً.
- **معلّق:** إعادة بناء `dist\BFV-Overlay.exe` بعد هذا الـ hotfix ثم رفع ونشر GitHub Release `v2.3.0` (المسودة الحالية غير منشورة) وتحديث جدول `public.app_releases` على Supabase ليظهر `v2.3.0` في زر التحميل على الموقع.

## Backup, Full Clean-Code/Perf Pass, Screenshot Visibility & Final v2.3.0 Release — Code Deployed, EXE Rebuild Pending, 2026-12-29 02:06 Africa/Cairo (+02:00)

- **النسخة الاحتياطية الكاملة (`backups/2026-12-29_pre_clean/` — مستبعدة عبر `.gitignore`):**
  - `bfv_git_all_branches_tags.bundle` (`32.96 MB`, تم التحقق عبر `git bundle verify`: سليم ويشمل كل الفروع والـ tags الـ 36).
  - `bfv_workspace_source_and_web.zip` (`11.50 MB`, `254` ملفاً شاملاً الكود و`web/` وكل `111` أيقونة بدون بيانات تشغيل خاصة أو أسرار).
  - `supabase_public_backup.json` (`91 KB`, لقطة عامة من `catalog_items`, `app_releases`, `site_settings`, `current_stock_snapshots` بدون أي بيانات مستخدمين/PII) + `BACKUP_MANIFEST.md` بـ SHA-256 لكل ملف.
- **إظهار البرنامج والـ Overlay في لقطات الشاشة (`Screenshots`):**
  - `bfv/sandbox_browser.py`: إزالة `SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)` بالكامل ليظهر متصفح Sandbox طبيعياً دائماً في أي صورة شاشة.
  - `bfv/account_menu.py`: إزالة تعريفات `WDA_EXCLUDEFROMCAPTURE` / `_u32` الميتة، وإضافة خيار **`📸 Show in Screenshots`** (`allow_overlay_screenshots`).
  - `bfv/overlay.py` + `bfv/config.py` + `bfv/i18n.py` + `main.py`:
    - **تفعيل `auto_reveal_for_screenshots = True` افتراضياً:** يلتقط `PrtSc` (`VK_SNAPSHOT`), `Win+Shift+S`, ونوافذ `Snipping Tool` / `ScreenClippingHost` / `ShareX` / `Lightshot` / `Greenshot` ويقلب `SetWindowDisplayAffinity` فوراً إلى `WDA_NONE` لمدة `3.5s` مع إيقاف إعادة تحليل الإطار مؤقتاً لمنع تلوّث OCR.
    - **خيار يدوي `allow_overlay_screenshots` (من `Alt+A` أو أيقونة الـ Tray):** يُبقي الأوفرلاي ظاهراً في كل أدوات التصوير/التسجيل (OBS/Discord إلخ) مع تجميد نظيف لإعادة التحليل حتى يتم إيقافه.
- **إصلاحات Clean Code وتسريع الأداء (Desktop):**
  - **إصلاح عطل فعلي في `bfv/overlay.py` (`_poll_hotkeys`):** كان كودا `ctrl_down` (`0x10`) و`shift_down` (`0x11`) معكوسَين! تم تصحيح الثوابت (`VK_SHIFT = 0x10`, `VK_CONTROL = 0x11`).
  - `bfv/overlay.py`: تخزين مؤقت لـ `QFontMetrics` الـ 4 (`_fm_badge`, `_fm_hud_big`, `_fm_hud_small`, `_fm_tiny`) بدلاً من إنشاء `26` كائن `QFontMetrics` داخل كل دورة رسم، ومطابقة `sig_names` مع جميع حقول `_build_render_signature`، وإزالة الاستيرادات غير المستخدمة.
  - `bfv/capture.py`: تمرير `mss` المستمر إلى `primary_screen_region(self._get_mss())` لتفادي فتح/إغلاق مقبض التقاط جديد بكل إطار عند `roblox_only=False`.
  - `bfv/calculator_widget.py`: إضافة كاش `_ICON_PIXMAP_CACHE` محدود (`512`) لتفادي إعادة قراءة الأيقونات من القرص عند التبديل بين الخانات.
  - تنظيف الاستيرادات/الدوال الميتة في `main.py`, `bfv/account_menu.py`, `bfv/market_intel.py`, `bfv/ml_model.py`, `bfv/smart_audio.py`, `bfv/trade_ledger.py`, `bfv/sandbox_browser.py`.
- **إصلاحات Clean Code وتسريع الأداء (Website `web/`):**
  - `web/src/components/AdminPriceAndRanksPanel.tsx`: إزالة استيراد `supabase` غير المستخدم (`tsc --noEmit --noUnusedLocals --noUnusedParameters` → `EXIT=0`).
  - `web/src/components/FruitIcon.tsx`: استبدال `loading="lazy"` بـ `loading="eager" decoding="async"` لمنع وميض/اختفاء الأيقونات الصغيرة في الشريط المتحرك وسجل الستوك.
  - `web/src/App.tsx`: تقسيم المسارات والنوافذ الثقيلة عبر `React.lazy` + `Suspense` (`StockPage`, `CalculatorPage`, `TradesPage`, `FullCatalogPriceEditorPanel`, `MemberRankEditorControls`, `RateTraderModal`).
  - `web/vite.config.ts` + `web/scripts/obfuscate.mjs`: فصل `vendor-react` (`12.1 KB`) و`vendor-supabase` (`226.6 KB`) وتخطي تشويشهما؛ هبطت الحزمة الرئيسية `index.js` من **`2,892 KB` → `1,461 KB`** (~50% أقل!) مع اختفاء تحذير Vite للحزم الكبيرة وبقاء كل حزم التطبيق مشوشة بـ `target: "browser-no-eval"` وCSP صارم بدون `'unsafe-eval'`.
- **الفحوصات المنفذة حتى الآن:**
  - `py_compile` على `33` ملف Python (`main.py`, `bfv/*.py`, `scripts/*.py`): نجاح (`EXIT=0`).
  - `npx tsc --noEmit --noUnusedLocals --noUnusedParameters`: نجاح (`EXIT=0`).
  - `web/`: `npm run build` (`vite build` في `1.77s` + `obfuscate.mjs`): نجاح (`EXIT=0`, `NO_EVAL_OR_SECRETS_IN_APP_CHUNKS`).

## Release v2.3.0 — Fix Website Icons (111/111), Publish v2.3.0, Add Native Desktop Calculator & Keep Overlay Clear of Roblox Chat — Done, 2026-12-29 01:59 Africa/Cairo (+02:00)

- **حالة سابقة تم تصحيحها:**
  - `hub-api` Edge Function منشور فعلياً على **`version: 7`** (`ACTIVE`, updated `2026-12-18 22:13 +02:00`).
  - Commit `d1e2342` (`2026-12-20`) ونشر `gh-pages` (`b080536`) كانا منفذَين مسبقاً (إضافة `favicon` وحقول `id/name` في صفحة الشنط وتعديلات `FruitIcon.tsx`/`AdminPriceAndRanksPanel.tsx`).
- **الأسباب الجذرية الأربعة والإصلاحات:**
  1. **الموقع لم يتحدث لآخر إصدار (`v2.2.1` → `v2.3.0`):**
     - رفع `APP_VERSION` في `bfv/web_sync.py` من `"2.2.1"` إلى `"2.3.0"`.
     - إعادة بناء `dist\BFV-Overlay.exe` (يتضمن كل تطويرات `bfd057b` منذ `16 ديسمبر` + الحاسبة المدمجة + إبعاد الأوفرلاي عن الشات).
     - نشر `web/dist/` إلى `gh-pages` (`6e3761e`)، ونشر GitHub Release `v2.3.0`، وتحديث جدول `public.app_releases` على Supabase ليظهر زر التحميل `v2.3.0`.
  2. **صور وأيقونات الموقع الناقصة/الخاطئة:**
     - **السبب:** (أ) `web/public/icons/` و`gh-pages/icons/` احتويا `93` أيقونة فقط مقابل `111` عنصر في `catalog_items` (`18` أيقونة `HTTP 404`)؛ (ب) `web/src/components/FruitIcon.tsx` كان يحجب كل روابط `bloxfruitsvalues.com/media/`؛ (ج) `bfv/scraper.py` في `_parse_single_item_page()` كان يطابق `\.webp` فقط دون `\.png` مما جعل عناصر `.png` تلتقط صور عناصر أخرى (`buddha`/`hellfire-gas`)؛ (د) `scripts/sync_market_to_supabase.py` كان يحتفظ بالـ `icon_url` القديم حتى لو كان بانر `a1653fee...` (`28` عنصراً).
     - **الإصلاح:**
       - `bfv/scraper.py`: توسيع regexes في `_parse_single_item_page()` لـ `\.(?:webp|png|jpe?g)` مع رفض `_KNOWN_SITE_BANNER_IMAGE` (أصبحت `Duplicate live URLs: 0`, `Empty/Banner URLs: 0`).
       - `scripts/sync_market_to_supabase.py`: تفضيل `it.image_url` الحي النظيف بدل التمسك بالـ `icon_url` القديم التالف.
       - تحديث `41` صفاً في `public.catalog_items` على Supabase (`empty_icons=0`, `placeholder_icons=0`, `png_icons=13`, `webp_icons=98`).
       - تنزيل/تحديث `49` أيقونة PNG في `web/public/icons/` (إجمالي `111/111`, `0` مفقودة، `0` مكررة بين العناصر الأصلية) ونشرها على `gh-pages` (`6e3761e`).
       - `web/src/components/FruitIcon.tsx`: إزالة حجب `bloxfruitsvalues.com/media/` مع إبقاء حجب `KNOWN_PLACEHOLDER_HASH`، رفع `?v=2` إلى `?v=3` لكسر كاش المتصفح، واستخدام `objectFit: "contain"` لتظهر بطاقات Frame Break كاملة دون قص.
  3. **إضافة حاسبة التداول `#/calculator` داخل برنامج سطح المكتب:**
     - إضافة وحدة `bfv/calculator_widget.py` (`TradeCalculatorWidget`, منطق W/F/L بـ 7 درجات مطابق لـ `web/src/lib/bfvMath.ts`, فحص `40% Beli` + حتى 3 إضافات مقترحة بنقرة واحدة، تسعير `EGP / $ USDT` حيّ، `Physical/Perm`، `⇄ Swap`، `🧹 Clear`، نسخ/فتح رابط الموقع `https://goky40.github.io/bfv/#/calculator?g=...&t=...`، دعم كامل EN/AR وحجم الخط).
     - دمج التبويب الجديد **`🧮 Calculator`** في `bfv/account_menu.py` (بين `Market & Prices` و`Hotkeys`) وتحديث `bfv/i18n.py` واختصار **`Open Trade Calculator (W/F/L)`** في System Tray داخل `main.py` وتوثيقها في `docs/modules.md`.
  4. **منع تغطية الأوفرلاي لصندوق الشات داخل Roblox:**
     - إضافة خيار `avoid_roblox_chat` (افتراضي `True`) في `bfv/config.py`، `bfv/i18n.py` (`chk_avoid_chat`), `bfv/account_menu.py`, `main.py`, و`bfv/overlay.py` (`OverlayState` + `_build_render_signature`).
     - تحديث `bfv/overlay.py`: حماية منطقة شات Roblox أعلى اليسار (`_roblox_chat_rect()`): نقل `_draw_hidden_pill` إلى أعلى اليمين، إبعاد `_draw_top_hud` و`_draw_market_alert_banner` عن زر الشات على الشاشات الأضيق، ونقل `_draw_ctrlv_space_monitor` إلى **أسفل اليسار تحت الشات وفوق شريط العناصر** (أو أسفل لوحة المستشار يميناً في الشاشات القصيرة).
- **الملفات المعدّلة/المضافة:** `bfv/scraper.py`, `scripts/sync_market_to_supabase.py`, `web/src/components/FruitIcon.tsx`, `bfv/calculator_widget.py` (جديد), `bfv/account_menu.py`, `bfv/i18n.py`, `bfv/config.py`, `bfv/overlay.py`, `main.py`, `bfv/web_sync.py`, `docs/modules.md`, `docs/AGENT_HANDOFF.md`.
- **الفحوصات المنفذة فعلياً:**
  - فحص الأيقونات الحي: `111/111` متوفرة في `web/public/icons/` و`web/dist/icons/`، `0` مفقودة، `0` بانر، `0` مكررة.
  - Supabase SQL verify: `total_items=111`, `empty_icons=0`, `placeholder_icons=0`.
  - `.\.venv\Scripts\python.exe -m py_compile ...`: نجاح (`EXIT=0`).
  - `web/`: `npm run build` (`tsc && vite build && node scripts/obfuscate.mjs`): نجاح (`Obfuscated index-DPOomJzn.js (2892 KB)`، CSP موجود بدون `'unsafe-eval'`، فحص الحزمة خالٍ من `new Function(` أو مفاتيح سرية).
  - PyInstaller onefile (`dist\BFV-Overlay.exe`): نجاح (`EXIT=0`).
- **غير مفحوص (يُوصى به محلياً):** لم تُشغَّل `unittest` أو `doctor.py` التزاماً بقواعد `AGENTS.md`؛ يُنصح المستخدم بتجربة الحاسبة وموضع `_draw_ctrlv_space_monitor` داخل Roblox أثناء فتح الشات، والتحقق من خيار `Keep Chat Clear` داخل `Alt+A`.

## BFV Hub Web — Fix Price-Mod Editor to Edit EGP & $ USDT Cash Prices (Never BFV Value) — Migration Live, hub-api Deploy Pending, 2026-12-18 22:07 Africa/Cairo (+02:00)

- **السبب الجذري (تعديل commit `55436c7d` الخاطئ):**
  - كان التعديل السابق يحوّل قيم `EGP` / `USDT` عكسياً إلى `physical_value` (قيمة BFV) عبر `computeBfvFromEgp` / `computeBfvFromUsdt` ويرسلها إلى `admin_update_catalog` / `submit_price_change_request` بينما كان `hub-api` يتجاهل حقلي `physical_value_egp` / `physical_value_usdt` تماماً، كما أن `changedItems` و`isDirty` لم يتحققا منهما.
- **مواءمة المخطط الحي على Supabase (`rmwvzgikfcelwdgbvsmg`):**
  - عند فحص `catalog_items` و`price_change_requests` مباشرة عبر `supabase_mcp` وُجد أن الأعمدة `custom_egp`, `custom_usdt`, `custom_perm_egp`, `custom_perm_usdt` و`old_/new_*egp/*usdt` موجودة مسبقاً من migration `20261216175524` (`bfv_cpanel_custom_egp_usdt_pricing`) وأن `requester_name` عمود `NOT NULL`. تمت مواءمة كل الملفات مع هذه الأعمدة مباشرةً بدون أي أعمدة مكررة.
- **التعديلات المنفذة:**
  - **SQL Migration (`bfv_catalog_cash_prices_rpcs` — مُطبَّق حياً ✅):**
    - ملف محلي: `supabase/migrations/20261218_catalog_cash_prices.sql`.
    - إضافة `request_kind` (`'cash_price' | 'bfv_value'`) على `public.price_change_requests`.
    - إضافة 3 دوال `SECURITY DEFINER` (`SET search_path TO ''`, `private_security.is_trusted_server_call()`, `EXECUTE` محصور على `service_role` فقط): `bfv_srv_admin_update_cash_prices`, `bfv_srv_submit_cash_price_request`, و`bfv_srv_review_cash_price_request` (تتعامل مع `custom_egp`/`custom_usdt`/`custom_perm_egp`/`custom_perm_usdt` فقط دون لمس `physical_value`/`perm_value`/`demand`/`trend`).
  - **Edge Function (`supabase/functions/hub-api/index.ts`):**
    - إضافة `admin_update_cash_prices` و`submit_cash_price_request`، وتحديث `admin_list_price_requests` و`admin_review_price_request`.
    - **معلّق:** النشر الحي لـ `hub-api` v7 (`npx supabase functions deploy hub-api --no-verify-jwt --project-ref rmwvzgikfcelwdgbvsmg`) لأن `index.ts` حجمه `40 KB` وتعذّر تمرير نصه الكامل داخل `call_mcp_tool` في هذه الجلسة. (الإصدار الحي الحالي `v6` سليم ولم يتأثر.)
  - **الواجهة الأمامية (`web/`):**
    - `web/src/lib/types.ts`: إضافة `custom_egp`/`custom_usdt`/`custom_perm_egp`/`custom_perm_usdt` و`request_kind` و`old_/new_*egp/*usdt`.
    - `web/src/lib/bfvMath.ts`: حذف `computeBfvFromEgp` / `computeBfvFromUsdt`، وإضافة `resolveItemCashValuation()` و`computeBagCashTotals()` وتحديث `evaluateTradeWFL()`.
    - `web/src/components/AdminPriceAndRanksPanel.tsx`: تحويل الجدول لتعديل **EGP (ج.م) و `$` USDT** فقط (عادي `Phys` ودائم `Perm` للفواكه، BFV للقراءة فقط، زر `↺` للرجوع للتلقائي، خيار `Auto EGP ↔ USDT`، وتصحيح كشف الصفوف المعدّلة، وعرض diff واضح للـ EGP/USDT في طابور الموافقة).
    - `web/src/pages/ValueListPage.tsx`, `web/src/pages/TradesPage.tsx`, `web/src/components/TradeListingCard.tsx`, `web/src/App.tsx`: ربط `resolveItemCashValuation` / `computeBagCashTotals`.
- **الفحوصات المنفذة فعلياً:**
  - `supabase_mcp:apply_migration (bfv_catalog_cash_prices_rpcs)`: `{"success":true}`.
  - `supabase_mcp:get_advisors (security)`: 0 تحذيرات جديدة على الدوال الـ 3 الجديدة أو `price_change_requests`.
  - `web/`: `npm run build` (`tsc && vite build && node scripts/obfuscate.mjs`): نجاح.
- **الخطوة المتبقية:**
  1. نشر `hub-api` v7 (`npx supabase functions deploy hub-api --no-verify-jwt --project-ref rmwvzgikfcelwdgbvsmg` أو نسخ المحتوى في Dashboard) ثم نشر `web/dist/` إلى `gh-pages`.

## BFV Hub Web — Full Catalog CPanel Price Editor, Price-Mod Approval Queue & RSPS Rank Badges/Glow — Done, 2026-12-16 19:48 Africa/Cairo (+02:00)

- **الهدف:** بناء جدول تعديل أسعار الموقع بالكامل في CPanel، وتفعيل نظام طلبات تعديل الأسعار للمشرفين (`price_mod` / `mod`) بموافقة وإشعار الأدمن مع إظهار هوية المرسل، وإضافة أيقونات وألوان وتوهج الأسماء بنظام رتب RSPS في الموقع كله.
- **التعديلات المنفذة:**
  - **Supabase (Migration `bfv_cpanel_price_requests_and_rsps_ranks` + `hub-api` `version: 6`):**
    - إضافة أعمدة `rank_badge`, `name_color`, `name_glow`, `rank_title` على `public.profiles` مع قصر تعديلها عبر `private_security.guard_profile_sensitive_columns()` ومنح `SELECT` للأعمدة العامة فقط (`anon`, `authenticated`).
    - ترقية `bfv_srv_admin_set_role()` لدعم دور `price_mod` بجانب `mod` و`member`، وإضافة `bfv_srv_admin_set_rank()` وتحديث `bfv_srv_admin_list_members()`.
    - إنشاء جدول `public.price_change_requests` مع RLS ودوال `bfv_srv_submit_price_request()` (تُرسل إشعاراً للأدمن فوراً مع اسم المقترِح)، و`bfv_srv_list_price_requests()`، و`bfv_srv_review_price_request()` (يطبق السعر على `catalog_items` عند الموافقة ويُشعر المشرف).
    - نشر `supabase/functions/hub-api/index.ts` (`version: 6`) بأكشنات `admin_update_catalog` (دعم التعديل الجماعي)، `admin_set_rank`، `submit_price_change_request`، `admin_list_price_requests`، و`admin_review_price_request`.
  - **الواجهة الأمامية (`web/`):**
    - `web/src/lib/ranks.ts`: تعريف 15 رتبة RSPS (`owner`, `co_owner`, `developer`, `web_dev`, `graphic_designer`, `admin`, `mod`, `forum_mod`, `price_mod`, `support`, `donor_1..4`, `chalice`) مع الألوان والتوهج.
    - `web/src/components/FruitIcon.tsx`: رسم أيقونات RSPS بكسل-آرت SVG (`RspsPixelBadge`) ومكوّن `StyledUserName` (الأيقونة + الاسم الملون المتوهج + اللقب) وترقية `RoleCrown`.
    - `web/src/components/AdminPriceAndRanksPanel.tsx`: إضافة `FullCatalogPriceEditorPanel` (جدول أسعار كل عناصر الموقع مع بحث وتعديل جماعي + طابور موافقات الأدمن مع تفاصيل المرسل) و`MemberRankEditorControls` (اختيار الرتبة واللون والتوهج واللقب ومعاينة فورية).
    - `web/src/App.tsx`، `web/src/lib/types.ts`، `web/src/components/TradeListingCard.tsx`، `web/src/pages/TradesPage.tsx`، `web/src/pages/ValueListPage.tsx`: ربط `PUBLIC_PROFILE_COLS` و`StyledUserName` وتبويب الأسعار للمشرفين (`price_mod`/`mod`) ولوحة الأدمن.
    - `docs/modules.md`: توثيق `ranks.ts` و`AdminPriceAndRanksPanel.tsx` و`StyledUserName`.
- **الفحوصات المنفذة بعد آخر تعديل:**
  - `supabase_mcp:get_advisors (security)`: 0 تنبيهات جديدة على الجدول والدوال المضافة.
  - `npm run build` داخل `web/` (`tsc && vite build && node scripts/obfuscate.mjs`): نجاح (`Obfuscated index-CnVddTj5.js (2879 KB)`, Exit code 0) + التحقق من وجود `Content-Security-Policy` بدون `'unsafe-eval'` في `web/dist/index.html`.
- **خطوة النشر للمستخدم فقط عند الطلب:** البنية والـ Edge Function حية على Supabase بالفعل، ولم يُشغَّل `git push` / نشر `gh-pages` تلقائياً التزاماً بقواعد المشروع (`AGENTS.md`).

## BFV Desktop + BFV Hub — In-App Trades/Chat Browser, 1-Click Hub Post/Offer & Hardened Agent Diff-Audit Rules — Done, 2026-12-16 06:30 Africa/Cairo (+02:00)

- **الهدف:** تمكين المستخدم من فتح `bloxfruitsvalues.com/trades` و`BFV Hub` والدردشة والرد على العروض من داخل التطبيق مع حفظ جلسته محلياً، وتمكين النشر المباشر وتقديم العروض على `BFV Hub` بضغطة واحدة من شنطته الموثّقة، مع ترقية قواعد Copilot وCline لسد فجوات المراجعة الذاتية.
- **التعديلات المنفذة:**
  - **قواعد الوكلاء:**
    - `.github/copilot-instructions.md` و`.clinerules/02-verify-until-right.md`: إلزام فحص الاستيرادات أعلى الملف، حظر استيراد `PySide6` داخل وحدات headless، إلزام إضافة/تحديث اختبار `unittest` يشغّل المسار المعدّل فعلياً، وإلزام مراجعة `git diff` قبل التسليم لمنع المتغيرات الميتة أو التعليقات غير المنفّذة.
  - **خادم BFV Hub (`Supabase` + `hub-api`):**
    - Migration `bfv_srv_publish_listing_and_submit_offer`: إضافة `public.bfv_srv_publish_listing` و`public.bfv_srv_submit_offer` (`SECURITY DEFINER`, `SET search_path TO ''`, قصر `EXECUTE` على `service_role` فقط، إعادة حساب `bag_verified` وفحص الروابط الخطر ومنع الحظر عبر `bfv_srv_check_session`).
    - `supabase/functions/hub-api/index.ts` (deployed live `version: 5`): إضافة `list_hub_trades` و`publish_hub_listing` و`submit_hub_offer` مع إعادة حساب الأسعار وشرط `40% Beli` على السيرفر من `catalog_items`.
  - **عميل سطح المكتب:**
    - `bfv/web_sync.py`: استخراج `_post_hub_api()` وإضافة `publish_listing()` و`submit_offer()` و`fetch_hub_listings()`.
    - `bfv/trades_browser.py`: إضافة `TradesBrowserWindow` (`QtWebEngine` بملف تعريف دائم تحت `cache/web_profiles/trades_browser` + دعم نوافذ OAuth المنبثقة وزر `📋 Copy Best Offer` دون قراءة أو لمس أي كوكيز برمجياً).
    - `bfv/account_menu.py`: إضافة أزرار `🏠 Scan BFV Hub` و`📤 Post to BFV Hub` (`_open_post_hub_dialog`) و`💬 Trade Browser (/trades & Chat)` وزر `⚡` لتقديم عرض مباشر على عروض Hub المتطابقة مع الشنطة، وتوجيه زر `🌐 Open` إلى المتصفح المدمج.
    - `docs/modules.md`: توثيق `trades_browser.py` في جدول حزمة `bfv/`.
  - **الاختبارات:**
    - `tests/test_web_sync.py`: إضافة `test_publish_listing_submit_offer_and_fetch_hub_listings`.
    - `tests/test_trade_hunter.py`: إضافة `test_hub_listings_integration_and_in_app_trade_browser_routing`.
- **الفحوصات المنفذة بعد آخر تعديل:**
  - `supabase_mcp:get_advisors (security)`: لا توجد أي تنبيهات جديدة على الدوال المضافة (محصورة على `service_role`).
  - اختبار حيّ على دالة `hub-api` المنشورة (`list_hub_trades`): `STATUS: 200`, `KEYS: ['ok', 'listings']`.
  - `.\.venv\Scripts\python.exe -m py_compile bfv/web_sync.py bfv/trades_browser.py bfv/account_menu.py tests/test_web_sync.py tests/test_trade_hunter.py`: نجاح.
  - `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`: **`Ran 104 tests in 12.905s — OK`**.

## BFV Desktop — Local-First Icon Fix (Reject `256x64` Site Banner), 1-Time Cache Backfill & Clear `Need ...` Status — Done, 2026-12-16 06:10 Africa/Cairo (+02:00)

- **السبب الجذري (بعد فحص تعديل Copilot الناقص):**
  - استخراج أيقونات السكنات/العناصر من الـ Sitemap في `_parse_single_item_page` كان يلتقط بانر شعار الموقع (`a1/a1653fee76848028980835519727c777.webp`, `256x64`) لعناصر مثل `Celestial Pain`؛ والمحاولة السابقة من Copilot استخدمت `QPixmap` (غير مستورد) داخل `bfv/scraper.py` وتركت مساراً مكرراً `/media//media/...` وتجاهلت `slot.icon_url` بمتغير ميت في `bfv/account_menu.py`.
  - زر `🌐 كل السوق (All)` عند تفعيله كان يظهر `[NORM] MISSING_ITEMS` بشكل غير مقروء مع خلط ملصق `×2` باسم الفاكهة التالية في نفس السطر الضيق.
- **التعديلات المنفذة:**
  - `bfv/scraper.py`:
    - إضافة `_KNOWN_SITE_BANNER_IMAGE` و`_is_banner_dimensions(w, h)` (بنفس `PIL.Image` دون `QPixmap`).
    - تحديث `_parse_single_item_page()` لتفضيل `"imageKey"` في `rsc` وJSON-LD و`data-testid="item-image"` (مع تجاهل البانر المعروف وإصلاح شريط `/media/`).
    - تحديث `ensure_icon()` لاكتشاف الأيقونات البانر (`w >= 2*h`) على القرص وإعادة تنزيل الأيقونة الصحيحة مرة واحدة فقط وحفظها، مع رفض حفظ أي بانر مستقبلاً.
  - `bfv/account_menu.py`:
    - تحديث `_load_slot_pixmap()` ليبحث **محلياً أولاً** بالـ `slug` وتطبيع الاسم (`normalize_name`) في `cache/icons/` بدون أي طلبات شبكة عند توفر الأيقونة، مع رفض أي ملف بانر فاسد.
    - إضافة `_fetch_and_cache_icon_bg()` وإشارة `_icon_cached` لملء الكاش المحلي (`cache/icons/{slug}.png`) **مرة واحدة فقط في الخلفية** عند نقص أيقونة أو تلفها عبر `slot.icon_url` / `item.image_url`.
    - تحديث `_build_trade_side_widget()` بصفين نظيفين (`setRowHeight=48`): صف علوي للشرائح (`icon + ×qty/P` ملتصق بكل أيقونة أو شارة أحرف أولى مؤقتة) وصف سفلي كامل العرض لاسم العرض والقيمة.
    - استبدال نص `MISSING_ITEMS` الظاهر للمستخدم بـ `Need <items>` مع تلميح يوضح العودة إلى `✅ WIN Only` لإخفاء الصفقات غير المتوفرة في الشنطة.
  - `tests/test_trade_hunter.py`: إضافة `test_scraper_single_item_prefers_image_key_over_banner_and_ui_rejects_banner` وإضافة `-> None` على `test_market_key_and_parse_market_key_roundtrip_and_normalization`.
- **الفحوصات المنفذة بعد آخر تعديل:**
  - `.\.venv\Scripts\python.exe -m py_compile bfv/scraper.py bfv/account_menu.py tests/test_trade_hunter.py`: نجاح.
  - `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`: **`Ran 102 tests in 12.590s — OK`**.
- **تنبيه عملي:** عند تشغيل البرنامج، اضغط `F9` (Refresh Prices) مرة واحدة لإعادة تحميل الأيقونات التي كانت محفوظة كبانر سابقاً (مثل `Celestial Pain`) إلى `cache/icons/`، أو ستتصحح تلقائياً لمرة واحدة عند ظهورها في `Live Trace`.

## Completed Full Map in `docs/modules.md` (`web/`, `market_feed_learner.py`, `nl_commands.py`, `sync-bfv.yml`) — Done, 2026-12-16 05:45 Africa/Cairo (+02:00)

- **الهدف:** استكمال خريطة الوحدات والملفات في `docs/modules.md` لتغطية جميع ملفات `bfv/` الفعلية ومكدس الويب والمزامنة بالكامل.
- **التعديلات المنفذة:**
  - `docs/modules.md`:
    - إضافة `market_feed_learner.py` و`nl_commands.py` في جدول حزمة `bfv/`.
    - إضافة قسم `موقع الويب والمزامنة (web/ + Supabase + GitHub Actions)` شاملاً `web/src/{pages,hooks,lib,components}/` و`supabase/functions/hub-api/index.ts` و`scripts/sync_market_to_supabase.py` و`.github/workflows/sync-bfv.yml` مع التذكير بقراءة `docs/security-architecture.md` أولاً.
    - تحديث قسم `أين تبدأ حسب نوع التغيير؟` بروابط `trade_hunter.py` و`market_feed_learner.py` و`nl_commands.py` و`web/` والمزامنة.
- **الفحوصات:** توثيق فقط (مراجعة بنية الملفات الموجودة فعلياً في `bfv/`, `web/src/`, `scripts/`, `supabase/`, `.github/workflows/`؛ لم تُعدّل أي ملفات برمجية أو تُشغّل اختبارات لعدم المساس بالكود).

## Added Mandatory Search & Verify-Until-Right Loop for Copilot & Cline — Done, 2026-12-16 05:40 Africa/Cairo (+02:00)

- **الهدف:** إلزام وكلاء VS Code (`Copilot` و`Cline`) بالبحث في الكود والمستندات قبل التعديل، والتحقق الذاتي وإعادة الإصلاح حتى تنجح جميع الاختبارات دون تخمين أو تساهل.
- **التعديلات المنفذة:**
  - `.github/copilot-instructions.md`: إضافة قسم `Mandatory Search & Verify-Until-Right Loop` (البحث أولاً + استخدام `fetch` MCP للمستندات + تشغيل `py_compile` و`unittest` أو `npm run build` وإصلاح أي فشل حتى 3 محاولات دون إضعاف أي اختبار).
  - `.clinerules/02-verify-until-right.md`: إضافة نفس بروتوكول التحقق الذاتي لـ Cline ومواءمة `.clinerules/01-project-context.md` معه دون تعارض.
- **ملاحظة:** تعديلات قواعد/توثيق فقط (لم تُعدّل ملفات الكود البرمجي).

## Enabled Official `fetch` MCP Server (`mcp-server-fetch`) for VS Code Copilot & Cline — Done, 2026-12-16 05:36 Africa/Cairo (+02:00)

- **ما تم تنفيذه:**
  - تثبيت الحزمة الرسمية `mcp-server-fetch` (`2026.12.11`) في بيئة Python 3.12 العامة (`--user`) دون المساس بـ `.venv`.
  - إضافة خادم `fetch` في `C:\Users\Joker\.copilot\mcp-config.json` (مع الإبقاء على `rea`) وكذلك في `C:\Users\Joker\.cline\data\settings\cline_mcp_settings.json`.
  - **التحقق المنفّذ:** اختبار مصافحة stdio JSON-RPC (`initialize` + `tools/list`) مع `mcp_server_fetch` ← أعاد `INIT_OK: {'name': 'mcp-fetch', 'version': '2026.12.11'}` والأداة `['fetch']`.

## Synced `.github/copilot-instructions.md` & `.clinerules/01-project-context.md` + Research Audit — Done, 2026-12-16 05:29 Africa/Cairo (+02:00)

- **السبب:** كان ملف `.github/copilot-instructions.md` قديماً ويذكر `"No Git repository"` و`"Patch 4 Focus"`، مما ظهر في لقطة شاشة VS Code Copilot عند بدء المحادثة.
- **التعديلات المنفذة:**
  - تحديث `.github/copilot-instructions.md` و`.clinerules/01-project-context.md` لتعكس البنية الحالية بدقة: Desktop (`main.py`, `bfv/*.py`, Ollama `qwen2.5-coder:7b`) + `web/` (React/TS/Vite/Supabase + `obfuscate.mjs` + `gh-pages` + `.github/workflows/sync-bfv.yml`) + حدود الأمان (`bfv/search_helper.py` بدون نقرات Roblox تلقائية) + قيود الخصوصية والاختبارات.
- **فحص أدوات البحث المحلية:**
  - `gemini` CLI `0.68.0` مثبّت على PATH لكن بدون ملف `oauth_creds.json` (يتطلب تسجيل دخول تفاعلي)، وتطبيق `Alt+Space` Gemini لا يوفر API/MCP لوكلاء VS Code. البدائل الفورية المتاحة بالفعل هي محركات البحث في FreeLLMAPI (`Firecrawl`, `Parallel`, `Keenable`) أو إضافة Web Fetch/Search MCP أو تسجيل الدخول في `gemini` CLI مرة واحدة.
- **ملاحظة:** لم يتم تعديل `main.py` أو `bfv/*.py` (لم تُشغّل اختبارات لعدم المساس بالكود البرمجي).

## Local Coding Fallback (`FreeLLMAPI` + `qwen2.5-coder:7b` + `VS Code`) — Done, 2026-12-16 05:00 Africa/Cairo (+02:00)

- **الهدف:** تجهيز مسار احتياطي محلي/مجاني جاهز عند نفاد كوته Antigravity بدون المساس بأي مفاتيح أو أسرار.
- **ما تم تنفيذه محلياً:**
  - استبدال `gemma4:e4b` على Ollama بـ `qwen2.5-coder:7b` (`4.7 GB` متوافق مع GTX 1070 8 GB VRAM).
  - إعادة ترتيب `FreeLLMAPI` (`freeapi.db` بعد أخذ نسخة احتياطية `freeapi.db.bak_pre_order_*` والتحقق من `PRAGMA integrity_check: ok`): وضع `qwen2.5-coder:7b` في أولوية `135` (مباشرةً بعد Google وOpenRouter وقبل مئات نماذج `aihorde`) مع إنشاء بروفايل مستقل `Local Coder` (أولوية `1`).
  - تشغيل `FreeLLMAPI.exe` (`http://127.0.0.1:31415/health` أعاد `200`).
  - إضافة `qwen2.5-coder:7b` بجانب `auto` في `oaicopilot.models` داخل إعدادات VS Code (`tool_calling=true`, `vision=false`) والتحقق من وجود `.clineignore` (يحجب `cache/`, `logs/`, `*.db`, `.env`).
- **خطوة يدوية متبقية للمستخدم فقط (بسبب حظر استخراج/نقل المفاتيح في `AGENTS.md`):**
  - في نافذة `FreeLLMAPI Desktop` المفتوحة (`Keys -> Agents -> Cline`) الضغط على `Connect` أو إدخال `Unified API key` محلياً في إعدادات إضافة `Cline` داخل VS Code (حيث إن محادثة Antigravity المدمجة نفسها لا تستخدم `127.0.0.1:31415`).

## BFV Desktop — Specialized Local Ollama (`qwen2.5-coder:7b`) for Trade Ads, Chat Replies & Arabic/Franco Ad Parser — Done, 2026-12-16 04:37 Africa/Cairo (+02:00)

- **السبب والتحول المعماري:**
  - تم استبدال `gemma4:e4b` محلياً بـ `qwen2.5-coder:7b` (`4.7 GB`) ليناسب `GTX 1070 8 GB VRAM`.
  - كان الدور السابق لـ Ollama يعيد صياغة خطة `Built-In` ويهلوس بعكس تحذيرات `No-Space`/`Never lowball`؛ وعند تجربة الحوار الحر بالعربي كان يترجم أسماء الفواكه حرفياً (مثل `Dough` -> دقيق).
  - الحل: استخدام وضع **`format: "json"`** في Ollama للتركيز فقط على نقاط قوته (توليد إعلانات Discord/BFV Hub، ردود شات Roblox، وتحويل إعلانات العربي/الفرانكو الفوضوية إلى JSON مفلتر بـ `PriceCatalog`)، مع توليد النصيحة العربية الحتمية (`_build_arabic_tactical_tip()`) من القياسات الدقيقة لمنع أي هلوسة.
- **التعديلات المنفذة:**
  - `bfv/trade_hunter.py`:
    - إضافة `_ollama_first_model()` (يعطي أولوية لـ `coder`) و`_build_arabic_tactical_tip()`.
    - ترقية `build_sanitized_coach_prompt()` و`ask_local_ai_coach_ollama()` لوضع `format: "json"` (`discord_ads`, `chat_replies`, `focus_note`) مع قواعد صارمة تمنع عكس قواعد `No-Space` و`Lowball` ومنع تسريب أي نسب داخل الإعلانات أو أي `PII`.
    - فصل `_parse_pasted_trade_ads_regex()` وإضافة `parse_pasted_trade_ads_with_ollama()` لتحويل إعلانات العربي/الفرانكو في صندوق اللصق عبر JSON وربطها بالـ `PriceCatalog`.
  - `bfv/account_menu.py`: تحديث نص زر المدرب (`🧠 Generate AI Coach & Chat Ads`) وربط `_on_match_pasted_ads()` بإشارة `_hunter_paste_done` و`_on_hunter_paste_finished()` لتشغيل محلل Ollama غير المتزامن كخيار احتياطي عندما لا يطابق Regex.
  - `tests/test_trade_hunter.py`: تحديث `test_sanitized_coach_prompt_has_no_account_ids_or_paths` وإضافة `test_ollama_messy_ad_parser_arabic_franco_fallback_and_offline_safety`.
- **الفحوصات المنفذة بعد آخر تعديل:**
  - `.\.venv\Scripts\python.exe -m py_compile bfv/trade_hunter.py bfv/account_menu.py tests/test_trade_hunter.py`: نجاح.
  - `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`: **`Ran 100 tests in 12.024s — OK`**.
  - اختبار حي مباشر مع `qwen2.5-coder:7b`:
    - `ask_local_ai_coach_ollama`: `COACH_OK: True` مع إعلانات Discord وردود Roblox ونصيحة عربية دقيقة بدون هلوسة.
    - `parse_pasted_trade_ads_with_ollama("معايا دوج وتريكس عايز جاز")`: أعاد `ollama:qwen2.5-coder:7b [('dough + t-rex', '->', 'gas')]`.

## BFV Desktop — Replace Dead `Export Project Roadmap` Tray Item with Live Daily Shortcuts — Done, 2026-12-16 03:21 Africa/Cairo (+02:00)

- **السبب:** وجود عنصر اختباري قديم فارغ باسم `Export Project Roadmap` في قائمة System Tray (`main.py`) يربك المستخدم دون فائدة (كان يطبع رسالة سجل فقط ولا يصدر أي كود أو ملفات).
- **التعديلات المنفذة:**
  - `main.py`: حذف `_export_roadmap` وعنصر `Export Project Roadmap` بالكامل، وبناء `_build_tray_menu()` و`_open_ai_hunter_from_tray()` مع تحديث حيّ عند فتح القائمة (`aboutToShow`):
    - حالة الشنطة الحالية (`🎒 Bag: X types / Y fruits` بدون أي أسماء حسابات أو بيانات خاصة).
    - `🎛️ Open Control Menu (Alt+A)` و`🏹 Open AI Trade Hunter (Live /trades)`.
    - تبديل `👁️ Overlay` (`F8`) و`💎 Price Mode: Physical/Perm` (`F10`) و`🖥️ Capture: Roblox Window/Full Screen` (`F7`).
    - `🔄 Refresh Prices (F9)` و`🎒 Fresh Scan Bag (F5)` و`🌐 Sync Bag to Web Hub` و`✖ Quit (F12)`.
  - `tests/test_runtime_warning_fixes.py`: إضافة اختبار `test_tray_menu_has_no_export_roadmap_and_includes_useful_shortcuts`.
- **الفحوصات المنفذة:**
  - `.\.venv\Scripts\python.exe -m py_compile main.py tests/test_runtime_warning_fixes.py`: نجاح.
  - `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`: **`Ran 99 tests in 16.666s — OK`**.

## BFV Desktop — Smart AI Picker Optimizer (`TOP_OF_BAG`, `SAME_TILE`, `SHARED_QUERY` & `PickerSearchAI`) — Done, 2026-12-16 03:14 Africa/Cairo (+02:00)

- **طلب المستخدم والتحليل:**
  1. سأل المستخدم هل تم تطوير نظام البحث عند وضع الفواكه من الاقتراح (`Ctrl+V`)، وهل البرنامج يقوم بعمل `Scroll` تلقائي، وهل توجد خوارزمية ذكية أسرع وأذكى من تكرار `Ctrl+V`.
  2. **حد الأمان المعتمد في المشروع (`docs/project-guide.md`):** البرنامج لا يحرّك الماوس ولا ينقر ولا يعمل `Scroll` تلقائياً داخل Roblox، وكشف `picker_scrolling` في `bfv/detector.py` هو كشف بصري سلبي لإيقاف تحذيرات `STUCK / No Space` الكاذبة أثناء تمرير المستخدم.
- **الخوارزميات المضافة في `bfv/search_helper.py` + `bfv/overlay.py` + `main.py`:**
  - `estimate_bag_grid_ranks()`: يحسب الترتيب المتوقع لكل فاكهة في شنطتك داخل قائمة `+ Search` (Limiteds/Skins/Gamepasses أولاً ثم تنازلياً حسب `Beli` ثم `BFV Value`) لتحديد الفواكه الظاهرة في أول صفوف الصفحة الأولى (`rank <= 6`).
  - `optimize_fill_steps()` + `_find_shared_queries()`:
    - يضع فواكه **قمة الشنطة (`TOP_OF_BAG`)** أولاً قبل لمس خانة البحث لتضغطها مباشرةً **بدون `Ctrl+V` وبدون `Scroll`**.
    - يدمج النسخ المتكررة (`SAME_TILE`) لتنقر نفس البطاقة مجدداً دون إعادة نسخ/مسح.
    - يكتشف الاستعلامات المشتركة الآمنة (`SHARED_QUERY` مثل `light` لـ `Lightning + Light` أو `dragon` لـ `West + East Dragon`) لعرض فاكهتين ببحث واحد فقط.
    - يحسب `searches_needed`، `naive_searches`، و`searches_saved` في `FillQueueSnapshot`.
  - `PickerSearchAI` (`cache/picker_search_ai.json`): يتعلّم تلقائياً من زمن وضع كل فاكهة وحدوث `picker_scrolling` أثناء البحث، ويرقّي الاستعلام المختصر تلقائياً إلى الاسم الكامل عند رصد احتكاك/سكرول.
  - `bfv/overlay.py` و`main.py`: ربط `PickerSearchAI` بـ `TradeFillQueue`، وتحديث شريط المتابعة وجانب `+ Search` بعناوين واضحة (`⚡ AI PICKER — NO Ctrl+V` / `👆 TOP #N` / `👆 Click again` / `⚡ Shared` أو `[F1]` الذي يمسح ويكتب بالنيابة عن `Ctrl+V` حتى لو الكيبورد عربي).
- **التعديلات والتحقق:**
  - الملفات المعدّلة: `bfv/search_helper.py`، `bfv/overlay.py`، `main.py`، `tests/test_live_trade_ai_and_picker.py`.
  - `.\.venv\Scripts\python.exe -m py_compile main.py bfv/search_helper.py bfv/overlay.py tests/test_live_trade_ai_and_picker.py`: نجاح.
  - `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`: **`Ran 98 tests in 15.231s — OK`** (شاملة اختباري `test_smart_picker_grid_rank_top_of_bag_and_duplicate_skip` و`test_smart_picker_shared_query_and_self_learning_scroll_ai`).

## BFV Desktop — Clear `WIN Only` / `WIN or Fair` Filter Buttons, Bag Selector & Readable Icon Columns — Done, 2026-12-16 02:31 Africa/Cairo (+02:00)

- **السبب الجذري (من فحص لقطة المستخدم `media_1797380498278_c8d6ee4b.jpg` والبيئة المحلية):**
  1. الشنطة النشطة وقت اللقطة كانت لمتصفح/نافذة حساب فرعي يحتوي `6 types / 19 fruits` فقط بينما توجد شنطة محفوظة أخرى تحتوي `35 types / 374 fruits`؛ ولم يكن هناك محدّد واضح لاختيار أي شنطة تُطابق بها الصفقات (`Active Window` مقابل حساب محفوظ معيّن مقابل `All Saved Bags Combined`).
  2. أزرار التصفية الصغيرة (`chk_lst_can_do` و`chk_lst_win`) لم تفصل بصرياً بين وضع **"أنفذه بمكسب فقط (WIN)"** ووضع **"أنفذه بمكسب أو مساوي (WIN/Fair ±5%)"**، ولم تكن `match_listings_to_bag()` / `_solve_bag_offer_for_target()` تدعم صفقات `Fair` عند تفعيل ذلك.
  3. أعمدة `They Offer` و`They Want` كانت تنضغط إلى ~45px (`hey Off` / `hey Wa`) لأن نصوص الأرباح و`Beli / Trend` كانت تستخدم `ResizeToContents` بعرض مفرط.
- **التعديلات المنفذة:**
  - `bfv/trade_hunter.py`:
    - إضافة `allow_fair: bool = False` إلى `_solve_bag_offer_for_target()` (يسمح بـ `hi_v = int(target_bfv * 1.04)` بدل `0.96`) و`match_listings_to_bag()` (يقبل الصفقات المتكافئة ضمن `max(1_500_000, int(they_offer_bfv * 0.05))` عندما `allow_fair=True` مع إبقاء الصفقات الرابحة في أعلى الترتيب).
  - `bfv/account_menu.py`:
    - إضافة شريط أزرار وضع حصري (`QButtonGroup`, `_lst_mode_group`) يضم 3 أزرار واضحة: `✅ أنفذه: مكسب فقط (WIN)` (الافتراضي)، `⚖️ أنفذه: مكسب أو مساوي (WIN/Fair)`، و`🌐 كل السوق (All)` مع ربطها وتزامنها مع `chk_lst_can_do` و`chk_lst_win`.
    - إضافة قائمة `🎒 Bag` (`combo_hunter_bag`) وعناصر `_list_hunter_bag_accounts()` / `_refresh_hunter_bag_combo()` / `_get_hunter_selected_stock()` لقراءة الحساب النشط أو أي شنطة محفوظة (`launcher_settings.json`, `profiles.json`, `inv_*.json`) أو دمج كل الشنط معاً (`All Saved Bags Combined`) وتطبيق ذلك على جدولي `Win Deals to Hunt` و`Live Listings & Ad Scanner`.
    - ضبط عروض أعمدة `tbl_listings` (`Status = 128px Interactive`, `They Offer` و`They Want` بوضع `Stretch` مع `minimumSectionSize(85)`, اختصار نص الربح والـ `Trend` مع `ToolTip` كامل، و`Action = 110px Fixed`).
    - الحفاظ على صيغ `Bag verified`, `CAN_DO_NOW`, و`AUTO BAG ✓` و`FAIR ✓` / `AUTO BAG FAIR` في عمود الحالة.
  - `tests/test_trade_hunter.py`: إضافة `test_win_or_fair_mode_includes_fair_trades_and_hides_missing` و`test_account_menu_win_fair_all_buttons_and_bag_selector`.
- **الفحوصات المنفذة بعد آخر تعديل:**
  - `.\.venv\Scripts\python.exe -m py_compile bfv/trade_hunter.py bfv/account_menu.py tests/test_trade_hunter.py`: نجاح (0 أخطاء).
  - `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`: `Ran 96 tests in 3.798s — OK`.
  - فحص أبعاد جدول `tbl_listings` على Qt offscreen بنافذة `960x820`: `COLS_LIVE [128, 193, 193, 94, 172, 110]` (`TBL_W 892`) — عمودا الأيقونات أصبحا `193px` لكل منهما.
- **ملاحظات والخطوة التالية:** لم يتم تعديل `bfv/models.py`، ولم تُعدّل الحزم المنشورة (`git push` / بناء `.exe` جديد إلا عند طلب المستخدم).

## BFV Desktop — Automatic Bag Counter-Offers (`AUTO_OFFER`), Collapsible Paste & Instant Coach / Ollama Fix — Done, 2026-12-16 01:28 Africa/Cairo (+02:00)

- **السبب الجذري والمشاكل المعالجة (من لقطتي المستخدم):**
  1. مربع اللصق اليدوي `Quick Paste Ads` كان ظاهراً بشكل دائم ويوحي بالعمل اليدوي رغم أن `Live Trace` يطابق تلقائياً، كما كان `match_listings_to_bag()` يتجاهل عروض `Looking for Offers / Upgrade / Adds` (نحو 32% من إعلانات `/trades`) بدل اقتراح عرض مضاد رابح من شنطة المستخدم تلقائياً.
  2. دالة `ask_local_ai_coach_ollama()` كانت تنتهي بـ `ReadTimeout` لأن مهلة `12.0s` مع نموذج `gemma4:e4b` (مع التفكير الافتراضي) غير كافية وقت التحميل الأولي، كما لم يكن هناك خطة مدمجة فورية دون انتظار Ollama.
- **التعديلات المنفذة:**
  - `bfv/trade_hunter.py`:
    - إضافة `suggested_offer_slots` إلى `TradeListingMatch`، وبناء `_solve_bag_offer_for_target()` لحل عروض `Offers`/`Upgrade`/`Adds` المفتوحة تلقائياً من الشنطة النشطة (`status = "AUTO_OFFER"`, ربح مضمون + التزام `40%/100% Beli` + منع الفواكه المرآتية).
    - إضافة `generate_built_in_coach_plan()` لخطة تداول ذكية فورية 0ms من بيانات الشنطة والسوق الحيّ، وتحديث `ask_local_ai_coach_ollama()` بمهلة `45.0s` وخيارات `"think": False, "options": {"num_predict": 240, "temperature": 0.4}` مع بقاء الخطة المدمجة كـ fallback عند أي تعطل.
  - `bfv/account_menu.py`:
    - إخفاء `self.paste_card` افتراضياً خلف زر تبديل اختياري `📋 Paste Ad`، وتفعيل الجلب التلقائي مرة واحدة عند فتح تبويب `🏹 AI Hunter` (`_on_main_tab_changed`)، وتمرير `catalog=cat` لعرض صفقات `AUTO BAG ✓` بأيقونات فواكه شنطتك الحقيقية وزر `🌐 Open`.
    - إضافة أيقونة الفاكهة المستهدفة في عمود `Target` بجدول `Win Deals to Hunt`، وإظهار الخطة المدمجة فوراً عند ضغط `🧠 Generate AI Coach Plan` مع تعزيزها لاحقاً برد Ollama إن وُجد.
  - `tests/test_trade_hunter.py`: إضافة 3 اختبارات (`test_open_offers_wildcard_auto_solves_from_bag`, `test_built_in_coach_plan_and_ollama_fallback_without_timeout`, `test_account_menu_auto_paste_hidden_and_auto_offer_widget`).
- **الفحوصات المنفذة:**
  - `py_compile`: نجاح.
  - `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`: `Ran 94 tests in 3.554s — OK`.
  - اختبار حيّ مع الشنطة الفعلية و`/trades`: استخرج `3` صفقات `AUTO_OFFER` رابحة من أصل `20` إعلاناً (`Green Lightning +50M`, `Hellfire Gas + Gas +40M`, `Venom +20M`).
  - اختبار Ollama الحيّ (`gemma4:e4b`): `OLLAMA_OK: True`, استجابة كاملة بطول `1374` حرفاً بدون `ReadTimeout`.

## BFV Desktop — Bag-Verified Live Deals (Icons, Direct Links, No `MISSING`) & Crowd Behavior AI — Done, 2026-12-16 01:21 Africa/Cairo (+02:00)

- **السبب الجذري والمشاكل المعالجة (من لقطة المستخدم):**
  1. وجود بادئات شارات مثل `R Regular Kitsune` و`Pumped Dough` بدون قراءة سمة `data-item="..."` تسبب في عدم مطابقة بعض الفواكه الحقيقية وظهورها كعناصر غير مسعرة (`Open / Offers` مع `NEAR (-1x R Regular Kitsune)`).
  2. افتراضية إلغاء `Only What I Own` أظهرت صفقات `MISSING_ITEMS` و`NEAR` بدل الاقتصار على صفقات الفوز المتوفرة فعلاً في شنطة المستخدم، مع استبدال الكاش كل 22 ثانية بدل تجميع الصفقات المتتبعة.
  3. غياب أيقونات الفواكه (`QPixmap`) وغياب زر فتح رابط الصفقة المباشر (`https://bloxfruitsvalues.com/trades/<id>`) في جدول العروض الحية.
  4. حاجة الذكاء الاصطناعي إلى تدريب سلوكي فعلي على تدفق `/trades` (تحليل الترقية/التجزئة/العروض المفتوحة/متوسط زيادة البائعين في Normal مقابل Perm).
- **التعديلات المنفذة:**
  - `bfv/trade_hunter.py`:
    - تحديث `_parse_slot_tile()` لقراءة `data-item="..."` أولاً، واستخراج `<img src="...">` إلى `TradeSlotItem.icon_url`, وتنظيف شارات `R Regular`, `P Permanent`, و`Pumped`, مع ضمان بقاء `R Regular` في وضع `physical` (`is_perm=False`).
    - تشديد `match_listings_to_bag()` لاستبعاد العروض غير المسعرة (`they_want_bfv <= 0` / بدون `want_slots`) عندما يكون `win_only=True`.
    - إضافة `_format_live_market_summary()` لتضمين ملخص السلوك الجماعي في `SelfLearningReport`.
  - `bfv/market_feed_learner.py` و`bfv/behavior_ai.py`:
    - إضافة `crowd_insights` ودالة `analyze_crowd_behavior()` في `LiveMarketFeedLearner` لتحليل سجل `live_trades_trace.jsonl` بالكامل وحساب نسب `Upgrades%`, `Downgrades%`, `Open Offers%`, ومتوسط طلب البائعين المنفصل بين `Normal` و`Perm`.
    - حفظ `market_behavior_summary` وتحديث `train_from_live_market()` في `TradeBehaviorAI`.
  - `bfv/account_menu.py`:
    - تفعيل فلاتر `Only What I Own (Can Do Now)` و`WIN Only` و`Beli 40% OK` افتراضياً لإخفاء `MISSING_ITEMS` و`NEAR` وعرض الصفقات الموثقة المتوفرة في الشنطة فقط، مع تجميع الصفقات الفريدة في `_traced_listings_map` (حتى 150 صفقة بالجلسة).
    - إضافة `_load_slot_pixmap()` و`_build_trade_side_widget()` لعرض أيقونات الفواكه الحقيقية (`24×24`) وشارة `P` للدائم و`×qty` في عمودي `They Offer` و`They Want`.
    - إضافة زري `🌐 Open` (يفتح رابط الصفقة الفعلي بالمتصفح) و`🔗` (ينسخ الرابط والرسالة) في عمود `Action`، وشريط `lbl_crowd_behavior` الحيّ، وعرض عدد فواكه الشنطة المتحققة.
  - `tests/test_trade_hunter.py`: تحديث اختبار `Live Trace` وإضافة 3 اختبارات جديدة (`test_parse_live_html_data_item_r_regular_and_pumped_badges`, `test_crowd_behavior_analyzer_learns_upgrades_markups_and_perm_spread`, `test_account_menu_can_do_only_hides_missing_renders_icons_and_has_trade_link`).
- **الفحوصات المنفذة:**
  - `py_compile` على الملفات المعدّلة: نجاح.
  - `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`: `Ran 91 tests in 2.836s — OK`.
  - تدريب فعلي على سجل `/trades` الحي: `652` صفقة متتبعة، `UNPARSED_BADGE_HITS: []`, `Upgrades 26% • Downgrades 18% • Open Offers 32% • Seller Ask: Normal +10.7% (274 samples) | Perm +11.2% (50 samples)`.

## BFV Desktop — Fix Missing `import threading` in `account_menu.py` — Done, 2026-12-15 23:00 Africa/Cairo (+02:00)

- **السبب الجذري الحقيقي:** عند اختبار الضغط الفعلي على `Live Trace` داخل واجهة Qt، اتضح أن ملف `bfv/account_menu.py` لم يكن يحتوي على `import threading` في أعلى الملف (كان يوجد فقط استيراد محلي `_threading` داخل دالة أخرى)، فكان يحدث `NameError: name 'threading' is not defined` بصمت داخل `_on_hunt_live_trades()` و`_on_live_trace_tick()` و`_on_ask_local_coach()` مما يمنع تشغيل خيط الجلب نهائياً!
- **التعديلات المنفذة:**
  - `bfv/account_menu.py`: إضافة `import threading` في استيرادات أعلى الملف.
  - `tests/test_trade_hunter.py`: إضافة اختبار Qt headless `test_account_menu_live_trace_populates_listings_table_without_nameerror` للتحقق من مسار النقر الكامل وتعبئة `tbl_listings` بدون أي أخطاء.
- **الفحوصات المنفذة:**
  - `py_compile` على `bfv/account_menu.py` و`tests/test_trade_hunter.py`: نجاح.
  - اختبار Qt حيّ حقيقي (`QT_QPA_PLATFORM=offscreen` + تفعيل `btn_live_trace`): سحب فعلياً `20` صفقة وعرضها في الجدول فوراً (`QT_LIVE_ROWS: 20`, `QT_LIVE_STATUS: Loaded 20 live trade(s) (+20 new • 40 traced)`).
  - `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`: `Ran 88 tests in 0.912s — OK`.

## BFV Desktop — Fix Live Trace Table Visibility & Filter UX (`account_menu.py`) — Done, 2026-12-15 22:57 Africa/Cairo (+02:00)

- **السبب الجذري (من لقطة المستخدم):**
  1. الضغط على `🔍 Match Against My Bag` ومربع اللصق فارغ كان يمسح `self._hunter_listings_cache` ويُظهر `⚠ Could not parse any fruit listings`.
  2. خيارا `WIN Only` و`Beli 40% OK` كانا مفعلين افتراضياً، مما يخفي معظم إعلانات السوق الحيّ لأن أغلبها يطلب أرباحاً أو `Offers`/`Adds` بدون رسالة تشرح وجود صفقات مخفية بالفلتر.
  3. زر `Live Trace (ON)` لم يكن يطبع رسالة تحميل فورية، ومهلة السحب `8.0s` كانت ضيقة لصفحة HTML بحجم ~1.5 MB.
- **التعديلات المنفذة:**
  - `bfv/trade_hunter.py`: رفع مهلة `fetch_live_trade_listings` الافتراضية إلى `timeout_sec = 15.0`.
  - `bfv/account_menu.py`:
    - جعل `WIN Only` و`Beli 40% OK` غير مفعّلين افتراضياً حتى تظهر كل الصفقات الحية فوراً (`[NORM]` / `[PERM]` / `[MIXED]`)، مع بقاء الفلاتر اختيارية في أي وقت.
    - إظهار `⏳ Live Trace ON — fetching live /trades...` فور تفعيل الزر، وتمرير `timeout_sec=15.0` و`force=True`.
    - حماية `_on_match_pasted_ads()` من مسح الكاش عند فراغ مربع النص (تعيد مطابقة الصفقات الحية الموجودة مع الحقيبة الحالية).
    - عرض شارة النوع `[PERM]`/`[MIXED]`/`[NORM]`، وعرض `Open / Offers` بدل نسبة مضللة للعروض المفتوحة، ورسالة واضحة عند تصفية كل الصفقات (`Fetched X trade(s) — 0 match active filters`).
- **الفحوصات المنفذة:**
  - `py_compile` على `bfv/trade_hunter.py` و`bfv/account_menu.py`: نجاح.
  - `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`: `Ran 87 tests in 0.676s — OK`.

## BFV Desktop — Live `/trades` Tracer & Perm/Physical Market Brain — Done, 2026-12-15 22:50 Africa/Cairo (+02:00)

- **الهدف:** تتبّع تدفق الإعلانات الحيّ (`Offering` / `Looking For`) من `https://bloxfruitsvalues.com/trades` (مكافئ لزر `Live` في الموقع) لتعلّم ضغط العرض والطلب ونِسَب تسعير البائعين (`ask_ratio`) لحظياً، مع فصل صارم ومستقل تماماً بين الفواكه الدائمة (`Perm`) والعادية (`Normal / Physical`) على مستوى كل خانة وبحفظ بيانات مُعقّمة 100% (بدون أي أسماء مستخدمين).
- **التعديلات المنفذة:**
  - `bfv/market_feed_learner.py` (جديد):
    - إنشاء `LiveMarketFeedLearner` + `market_key(slug, is_perm)` + `parse_market_key(key)` بفصل مفاتيح `slug:perm` و`slug:physical`.
    - إزالة التكرار عبر معرف الإعلان UUID (`seen_ids` بحد 2000)، وحفظ سجل تتبّع مُعقّم `cache/live_trades_trace.jsonl` (بحد 1500 سطر بدون أي PII/أسماء حسابات) وملخص السوق `cache/live_market_intel.json`.
    - حساب ضغط الطلب `demand_pressure()`, ومعامل السيولة `market_liquidity_multiplier()`, وفائض العرض المباشر `is_live_oversupplied()`, ونسب طلب البائعين `expected_seller_ask_ratio()`.
  - `bfv/trade_hunter.py`:
    - إضافة `TradeSlotItem` مع `is_perm` و`value_hint` و`unit_value()` المستقل (`perm_value` vs `physical_value`)، وتوسيع `ParsedTradeListing` بحقول `offer_slots`, `want_slots`, `wildcards`, `listing_id`, `has_perm` مع توافق عكسي كامل.
    - ترقية `parse_live_trades_payload()` لمحلّل HTML مزدوج الطور: الطور 1 يقرأ كروت `<article data-card="listing">` الحية ويميز شارة `P` / `Permanent` في كل خانة ويستخرج الكمية (`×N` / `Count N`) والقيمة والـ wildcards (`Offers`/`Adds`/`Upgrade`/`Downgrade`/`Overpay`) مع الحفاظ على محلّل RSC في الطور 2.
    - ترقية `match_listings_to_bag()` لمطابقة كل خانة حسب نوعها الحقيقي (`perm:slug` مقابل `slug` العادي) وتطبيق حد Beli `100%` عند وجود أي عنصر دائم (`has_perm=True`).
    - إضافة `live_market_summary` في `SelfLearningReport`.
  - `bfv/behavior_ai.py`, `bfv/advisor.py`, `main.py`, `bfv/account_menu.py`:
    - إضافة `train_from_live_market()` و`market_ask_ratios` في `TradeBehaviorAI`، وتحديث `learned_pay_ratio(..., mode)` و`combo_conversion_ev(..., mode)` للاستفادة من ضغط السوق الحي بدون تلويث إحصائيات صفقات المستخدم الشخصية.
    - تنبيه `🌐 Live Market Oversupply` في `TradeAdvisor._advise_core()` عند رصد فائض عرض حي لنفس الوضع (`physical` أو `perm`).
    - إضافة زر `🔴 Live Trace (OFF)` / `🟢 Live Trace (ON)` ومؤقت `QTimer(22000ms)` في تبويب **AI Hunter -> Live Listings & Ad Scanner** مع ربط `LiveMarketFeedLearner` في `main.py` و`account_menu.py` وتنظيفه في `closeEvent`.
  - `tests/test_trade_hunter.py`: إضافة 4 اختبارات وحدة جديدة (`test_parse_live_html_separates_perm_and_physical_and_wildcards`, `test_perm_listing_never_matches_physical_bag_and_uses_perm_value`, `test_live_market_learner_dedup_perm_isolation_and_advisor_oversupply`, `test_behavior_ai_trains_from_live_market_without_polluting_personal_stats`).
- **الفحوصات المنفذة:**
  - `.\.venv\Scripts\python.exe -m py_compile bfv/market_feed_learner.py bfv/trade_hunter.py bfv/behavior_ai.py bfv/advisor.py bfv/account_menu.py main.py tests/test_trade_hunter.py`: نجاح.
  - `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`: `Ran 87 tests in 0.769s — OK`.
  - اختبار جلب حي مزدوج اللقطة على `https://bloxfruitsvalues.com/trades` (قراءة فقط): `20 unique (14 Normal • 0 Perm • 6 Mixed)`, `Hot Normal: Werewolf (2W/0O), Dough (4W/1O)`, `Hot Perm: Perm Kitsune (2W/0O)`, `Oversupplied: Fiend Yeti (6O/0W), Arcsteel Magnet (4O/0W)`.
- **غير منفذ / الخطوة التالية:**
  - الميزات تعمل محلياً عبر `run.bat` / `main.py`؛ لم يُنفّذ `git commit`/`git push` أو إعادة بناء `BFV-Overlay.exe` حتى يطلب المستخدم ذلك.

## BFV Desktop — Superhuman Trade-Logic & Self-Training AI Engine — Done, 2026-12-15 22:38 Africa/Cairo (+02:00)

- **السبب الجذري (Root Cause):**
  1. **مغالطة الفاكهة المتطابقة (Mirror-Fruit Fallacy):** دوال `_remaining_pool()` و`_snipe_affordable_targets()` و`_compute_target_reachability()` في `bfv/advisor.py` لم تكن تستبعد فواكه `their_offer` — مما جعل النظام يحسب فواكه يملكها المستخدم من نفس نوع عرض الخصم ضمن القوة الشرائية أو يقترح إرجاع نفس الفاكهة للخصم (مثل احتساب `Venom` في سيناريو `Magnet + 3× Venom` مقابل حقيبة فيها `Venom`).
  2. **غياب محرك تدريب فعلي على سجل التريدات والمنطق التفاوضي:** الاعتماد فقط على قواعد/شرائح ثابتة بدون تعلم أوزان نموذج منطقي (`8-feature logistic model`) من تاريخ الجلسات، وبدون كشف فخ التجزئة (`1→4 Downgrade Trap`)، أو استنتاج نية الخصم الاستراتيجية (`BUNDLE_UPGRADE` / `MULTI_DUMP`), أو خطة تفاوض من خطوتين، أو حماية الحقيبة ذاتياً عند بدء حساب فارغ/ناقص.
- **التعديلات المنفذة:**
  - `bfv/behavior_ai.py`:
    - إضافة `LOGIC_FEATURE_NAMES` ونموذج `TradeLogicModel` (انحدار لوجستي من 8 ميزات بتنظيم MAP L2 نحو أوليات نظرية الألعاب `PRIOR_WEIGHTS`/`PRIOR_BIAS` وقيود رتابة صارمة لـ `win_margin` و`lowball_excess` و`mirror_overlap`).
    - إضافة `_extract_offer_features()` و`predict_offer_accept_prob()` (دمج التوزيع التجريبي بالشرائح مع احتمال `TradeLogicModel` حسب عدد العينات المتدربة).
    - ترقية `combo_conversion_ev()` بعقوبة صريحة للتطابق المرآتي (`mirror_mult=0.05`) ومعامل ضغط/تجزئة الخانات (`slot_mult`: مكافأة للدمج `4→1` وعقوبة للتجزئة `1→4`).
    - إضافة `train_from_episodes(episodes_path, catalog)` بتدريب آمن بدون أي بيانات شخصية/أسماء حسابات ومعرفات جلسات غير مكررة (`trained_episode_ids` بحد 600، متوافق عكسياً في `load()`/`save()`).
  - `bfv/advisor.py`:
    - إضافة `opponent_intent` و`negotiation_plan` إلى `TradeAdvice`.
    - إضافة `InventoryTracker.ensure_at_least_from_trade_offer()` لرفع حد المخزون الموثق تلقائياً من كروت اليسار أثناء التريد بدون تقليص أي كميات أكبر محفوظة.
    - استبعاد `their_slugs` عبر `exclude_slugs` في `_remaining_pool()` و`_snipe_affordable_targets()` و`_compute_target_reachability()` و`_estimate_bag_top4_bfv()`، وإبراز تحذير `Mirror: ... on both sides (cancels out!)`.
    - إضافة `_deduce_opponent_intent()` (`BUNDLE_UPGRADE`, `MULTI_DUMP`, `HIGH_TIER_SINGLE`) و`_detect_downgrade_trap()` (تحذير `⚠ DOWNGRADE TRAP` بدل `✅ ACCEPT WIN` عند تجزئة فاكهة قوية لـ `1→N` بربح هزيل أقل من 8% أو 15% عند ضعف الطلب).
    - إضافة خطة تفاوض ثنائية الخطوات (`negotiation_plan`: الثبات مع `CONCEDING`, التصعيد المحسوب مع `CALC_STRICT`, الانسحاب مع `BAIT_PRESSURE`/`FLEXER`, مكافأة الدمج).
  - `bfv/accounts.py`, `main.py`, `bfv/trade_hunter.py`, `bfv/account_menu.py`, `bfv/overlay.py`:
    - تنبيه `⚠ Active bag has 0 fruits` في `check_cross_account_rescue()` عند امتلاك حساب آخر لمخزون وحصول الحساب النشط على 0.
    - ربط `_startup_train_logic_ai()` بالخلفية عند التشغيل + تدريب `train_from_episodes()` عند ضغط `F4 / Train AI` + استدعاء `ensure_at_least_from_trade_offer(your_offer)` أثناء التريد في `main.py`.
    - إظهار `Logic AI Model` في تقرير التعلّم الذاتي (`SelfLearningReport` و`lbl_learning_report`) وتضمين `opponent_intent`/`negotiation_plan` في `_build_render_signature`.
  - `tests/test_live_trade_ai_and_picker.py`: إضافة 5 اختبارات جديدة (`test_mirror_fruit_excluded_from_pool_and_reachability`, `test_downgrade_trap_flags_small_profit_1_to_4_split`, `test_offline_episode_replay_trainer_learns_and_is_idempotent`, `test_two_step_negotiation_plan_for_calc_strict_and_conceding`, `test_self_healing_inventory_floor_from_trade_offer`).
- **الفحوصات المنفذة:**
  - `.\.venv\Scripts\python.exe -m py_compile bfv/behavior_ai.py bfv/advisor.py bfv/accounts.py bfv/trade_hunter.py bfv/account_menu.py bfv/overlay.py main.py tests/test_live_trade_ai_and_picker.py`: نجاح.
  - `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`: `Ran 83 tests in 0.561s — OK`.
  - تدريب محلي مُعقّم على سجل الجلسات (`cache/trade_dataset/episodes.jsonl`): `ok=true`, `episodes_scanned=165`, `labeled_samples=85`, `train_accuracy=0.5059`, `brier_score=0.3153`, `summary="ML Logic: 51% acc (85 trades) • Priors + Live History"`.
- **غير منفذ / الخطوة التالية:**
  - التغييرات محلية وتعمل فوراً مع `run.bat` / `main.py`؛ لم يُنفّذ `git commit`/`git push` أو إعادة بناء `BFV-Overlay.exe` حتى يطلب المستخدم ذلك.

## BFV Desktop — Chat-Safe `TREASURE TRADE` Detection (`Pass C1/C2`) — Done, 2026-12-15 22:16 Africa/Cairo (+02:00)

- **السبب الجذري (Root Cause):** فتح صندوق شات Roblox في أعلى يسار الشاشة يغطي الركن العلوي الأيسر من نافذة `TREASURE TRADE` ويغمّق ضلعيها العلوي والأيسر فيفشل فحص `Pass A` (`edges[0] >= 0.60, edges[1] >= 0.80`) و`Pass B` (شريط العنوان الأسود يلتصق بخلفية الشات)، كما قد يسبب تفعيل `left_picker_open` بالخطأ أو رفض كروت الصف العلوي الأيسر تحت التعتيم الشفاف.
- **التعديلات المنفذة:**
  - `bfv/detector.py`:
    - تحديث `detect_trade_window(frame_bgr, prev_box=None)` بإضافة `dim_gmask` و`_validate_box_chat_safe` وممرّي `Pass C1` (إعادة تحقق سريع من `prev_box` بالاعتماد على الضلعين السفلي والأيمن والنصف الأيمن من شريط العنوان) و`Pass C2` (اكتشاف النافذة حتى لو كان الشات مفتوحاً مسبقاً سواء بشفافية أو باللون الأسود الكامل).
    - حفظ `_last_detected_trade_box` في `FruitDetector` وتمريره في `analyze_frame`.
    - إضافة `allow_dimmed=False` إلى `_prepare_trade_slot()`، ورصد `chat_top_left_occluded` داخل `_analyze_trade_window()` لمنع تفعيل `left_picker_open` خطأً ما لم يظهر خط البحث الأصفر `has_yline`، مع السماح باستعادة إضاءة خانات الصف العلوي الأيسر تحت شفافية الشات.
  - `tests/test_live_trade_ai_and_picker.py`: إضافة اختبار `test_trade_window_detection_survives_roblox_chat_overlay` (شات شفاف، شات معتم أسود 100%، استعادة كرت صف علوي أيسر معتم، وحالة سلبية لمنع الإنذار الكاذب).
- **الفحوصات المنفذة:**
  - `py_compile` على `bfv/detector.py` و`tests/test_live_trade_ai_and_picker.py`: نجاح.
  - `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`: `Ran 78 tests in 0.547s — OK`.

## BFV Desktop — Real-Time Opponent Behavior Inference Algorithm (`infer_realtime_behavior`) — Done, 2026-12-15 22:08 Africa/Cairo (+02:00)

- **الهدف:** إضافة خوارزمية استنتاج سلوكي لحظي (< 0.05ms/tick) تقرأ حركات الخصم الدقيقة ثانية بثانية (سحب القيمة/الطُعم، ضغط Ready على خسارة، التوقف لحساب القيمة، التنازل والإضافة، الإضافات العشوائية غير العارفة بالسعر، الاستعراض) وتحوّلها فوراً إلى تصنيف سلوكي + نسبة وعي بالسعر (0–100%) + توجيه مضاد ومعدل هامش ربح ديناميكي.
- **التعديلات المنفذة:**
  - `bfv/behavior_ai.py`: إضافة `RealTimeBehaviorState`، وتوسيع `ActiveSessionState` بإشارات حية (`ready_toggle_count`, `ready_spam_under_val`, `bait_drop_count`, `concession_count`, `calc_pause_count`, `value_blind_swaps`, `fast_win_ready`, `last_top_their_slug`)، وبناء `infer_realtime_behavior()` (تحسب `price_awareness_pct` و`win_push_delta` وتصنّف 10 أنماط أولها `BAIT_PRESSURE`, `RETURNING_DECLINED`, `FLEXER`, `CONCEDING`, `UNAWARE_CASUAL`, `CALC_STRICT`)، وحفظ عداد `archetype_counts` في `trade_behavior_ai.json`.
  - `bfv/advisor.py`: إضافة `_estimate_bag_top4_bfv()`، وتمرير `RealTimeBehaviorState` إلى `_attach_tactical_ai()` لتفعيل تنبيهات فورية لـ `BAIT_PRESSURE` (`🐍 BAIT / PRESSURE TRICK`) و`FLEXER` (`🎭 FLEX / SHOWCASE`) و`CONCEDING` (`📈 Conceding!`) و`UNAWARE_CASUAL` (`💡 Opponent looks unaware`).
  - `bfv/trade_hunter.py` و`bfv/account_menu.py`: إضافة ملخص `Opponent Archetypes Seen` لتقرير التعلّم الذاتي.
  - `tests/test_live_trade_ai_and_picker.py`: إضافة اختبار `test_realtime_behavior_algorithm_archetypes_and_tactics` للأنماط الأربعة الأساسية (`BAIT_PRESSURE`, `CONCEDING`, `CALC_STRICT`, `UNAWARE_CASUAL`).
- **الفحوصات المنفذة:**
  - `py_compile`: نجاح على جميع الملفات المعدّلة.
  - `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`: `Ran 77 tests in 0.475s — OK`.

## BFV Desktop — AI Quick Chair-Bounce, Repeat-Visitor Detection & Discovery Audit — Done, 2026-12-15 21:57 Africa/Cairo (+02:00)

- **الهدف والسبب:** تدريب `TradeBehaviorAI` على التفرقة بين الرفض اللحظي عند عودة نفس العرض/الشخص بعد رفض سابق (`repeat_skip`) وبين الجلوس والقيام السريع من الكرسي (`seat_bounce`) لطلب لاعب مجاور أو رؤية الافتتاحية مسبقاً، وإبراز ذلك حياً في التوصية وعلى شارة المزاج في Case 0 والتريد الجاري.
- **التعديلات المنفذة:**
  - `bfv/behavior_ai.py`: إضافة عدادات `seat_bounces` و`repeat_skips` (مخزنة في `trade_behavior_ai.json`) وذاكرة لقاءات مؤقتة بالذاكرة فقط (`_recent_encounters` لمدة 10 دقائق بدون أي أسماء حسابات/PII)، واكتشاف `seat_bounce` عند قيام الخصم الفارغ في `0.2–2.5s` و`repeat_skip` عند نطّ العرض المتكرر حتى في `< 1.5s` بدون تلويث `fruit_appeal`، وتحديث `live_opponent_profile()` و`status_summary()` لإظهار `🔁 Returning Offer` و`🪑 Quick Chair Bounces`.
  - `bfv/advisor.py`: تمرير `opponent_mood` في حالات الانتظار على الكرسي (`Case 0`) وليس أثناء وضع الفواكه فقط.
  - `bfv/trade_hunter.py` و`bfv/account_menu.py`: ترحيل `greedy_25_plus` داخل `AIHunterWeightsStore.load()` وإظهار `Quick Chair Bounces / Repeat Skips` في تقرير التعلّم الذاتي.
  - `tests/test_live_trade_ai_and_picker.py`: إضافة اختبار `test_behavior_ai_repeat_visitor_fast_jump_and_seat_bounce` لتأكيد رصد النطّة المتكررة (`0.6s`)، وارتدادات الكرسي السريعة، وعدم تلوّث `fruit_appeal`، وترحيل `AIHunterWeightsStore`.
- **الفحوصات المنفذة:**
  - `py_compile`: نجاح على `behavior_ai.py`, `advisor.py`, `trade_hunter.py`, `account_menu.py`, `test_live_trade_ai_and_picker.py`.
  - `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`: `Ran 76 tests in 0.555s — OK`.

## BFV Desktop — Behavioral AI & Lowball vs Fair-Reach Distinction — Done, 2026-12-15 21:53 Africa/Cairo (+02:00)

- **السبب الجذري (Root Cause):**
  - شريحة `greedy_25_plus` (`25%–99%`) في `bfv/behavior_ai.py` كانت تخلط بين العروض الجريئة الممكنة وعروض الـ Lowball البعيدة جداً عن السعر العادل، وتُعاقب سمعة فواكهك في `fruit_appeal` عند رفضها، كما تتجاهل الخروج السريع أقل من `2.8s`.
  - `bfv/advisor.py` كان يحجب تحذير `❌ Can't reach` بتركيبات Stage 3/4 أو يطبع `✅ ACCEPT WIN` فور فتح شرط الـ 40% Beli حتى عندما يكون عرضك `< 65%` من قيمة فاكهة الخصم والخصم لم يضغط `Ready!` بعد.
- **التعديلات المنفذة:**
  - `bfv/behavior_ai.py`: تقسيم الشريحة الرابعة إلى `greedy_25_40` (`25%–40%`) و`lowball_40_plus` (`40%–99%`, `prior=0.04`, `min_floor=0.02`) مع ترحيل تلقائي آمن عند `load()`، إضافة حماية منع تلوّث `fruit_appeal` عند رفض `>= 40%`, خفض حد احتساب الرفض عند الإلغاء/الخروج إلى `1.5s`, وإضافة `is_opponent_ready_on_win()` و`strict_value_targets()`.
  - `bfv/advisor.py`: إضافة `accept_prob` إلى `TradePattern`, وسم اقتراحات Stage 3/4 الضعيفة بـ `LOWBALL` (بحد أقصى 2) مع عنوان `❌ Bag < fair value ... — Lowball only if unaware`, إضافة `• Only if unaware` في `_compute_target_reachability`, وتفريق `_attach_tactical_ai()` بين `✅ ACCEPT WIN` (عند `>= 65%` أو ضغط الخصم `Ready!`) و`⚡ HUGE WIN IF ACCEPTED` مع نسبة العرض واحتمال القبول عندما يكون `< 65%`.
  - `bfv/overlay.py`: إدراج `live_ai_verdict`/`take_recommendation`/`accept_prob` في توقيع الرسم، إضافة لون شارة `LOWBALL`، وعرض نسبة القبول `~X%` على بطاقات الاقتراحات.
  - `bfv/trade_hunter.py` و`bfv/account_menu.py`: استثناء `lowball_40_plus` من `best_win_bucket` وعرض `Price-Aware Targets (Lowball Rejected)` في تقرير التعلّم الذاتي.
  - `tests/test_live_trade_ai_and_picker.py`: إضافة اختبارين لسيناريو `Yeti (70M)` ضد حقيبة صغيرة وحماية عدم تلوّث `fruit_appeal` وترحيل `greedy_25_plus`.
- **الفحوصات المنفذة:**
  - `py_compile` على الملفات الستة المعدّلة: نجاح.
  - `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`: `Ran 75 tests in 0.586s — OK`.
  - ملاحظة: تعديلات محلية جاهزة للتشغيل الفوري عبر `run.bat` أو `main.py`؛ لم يُبنَ ملف `BFV-Overlay.exe` أو يُرفع `git push` بعد.

## BFV Hub — Autonomous 24/7 Live Stock Sync (`pg_cron` + `pg_net`) & `#/stock` UI — Done, 2026-12-15 20:52 Africa/Cairo (+02:00)

- **السبب الجذري (Root Cause):** مؤقّت GitHub Actions (`*/15 * * * *`) في خطة التشغيل المجانية تعرّض للإسقاط/التأخير لأكثر من 4 ساعات متواصلة، بينما استمر العداد الأمامي في `#/stock` بالدوران للدورة التالية مع عرض بيانات قديمة من `14:19 UTC`.
- **التغييرات المنفذة:**
  - **Supabase Migrations `bfv_hub_v13_live_stock_cron` و`bfv_hub_v13b_fix_stock_parser_offset` (مطبّقة على `rmwvzgikfcelwdgbvsmg`):**
    - تفعيل إضافتي `pg_cron` و`pg_net`، وإضافة عمود `checked_at` إلى `public.stock_snapshots`.
    - تحديث `public.bfv_sync_stock_snapshot` لتحديث `checked_at` و`cycle_start`/`cycle_end`/`raw_items` حتى عندما تتطابق الفواكه بين فحصين.
    - إنشاء جدول الحالة المغلق `private_security.stock_sync_state` ودوال الاستخراج والجلب الداخلية في `private_security` (`parse_stock_price`, `extract_stock_shops_json`, `cron_fetch_live_stock`, `cron_process_live_stock`)، وجدولة مهمتي `bfv_stock_fetch_5m` (كل 5 دقائق عند `:01,:06,...`) و`bfv_stock_process_1m` (كل دقيقة).
    - إنشاء دالة `public.bfv_request_stock_refresh()` (محصورة على `authenticated, service_role` وبـ Rate Limit كل 60 ثانية عالمياً).
  - **واجهة `#/stock` (`web/src/lib/types.ts`, `web/src/hooks/useStock.ts`, `web/src/pages/StockPage.tsx`, `web/src/lib/i18n.ts`, `web/src/styles.css`):**
    - إضافة `checked_at` وعرض شارة الحالة (`● محدّث / Live` أو `⏳ جاري جلب الدورة الجديدة...`) ووقت `آخر تحقق` النسبي والمحلي في بطاقتي Normal وMirage.
    - إضافة فحص دوري كل 60 ثانية عند فتح الصفحة، وطلب تحديث فوري من الخادم (`bfv_request_stock_refresh`) عند انتهاء الدورة أو ضغط زر التحديث مع فترة تهدئة 90 ثانية.
  - **جدول GitHub Actions الاحتياطي (`.github/workflows/sync-bfv.yml`):** إزاحة الجدول عن الدقائق المزدحمة إلى `4,19,34,49 * * * *` للستوك و`7 * * * *` للكتالوج والتاريخ.
- **الفحوصات المنفذة:**
  - تجربة حية في Supabase (`cron_fetch_live_stock` + `cron_process_live_stock`): تحديث فوري لـ Normal (`4` عناصر: `rocket, spin, spike, creation`) وMirage (`8` عناصر: `rocket, spin, blade, smoke, flame, light, pain, gravity`).
  - `supabase_mcp:get_advisors` (`type: "security"`): `0` تحذيرات `anon_security_definer_function_executable` و`0` تحذيرات `function_search_path_mutable`.
  - `.\.venv\Scripts\python.exe -m unittest discover -s tests`: `Ran 73 tests — OK`.
  - `web/` `npm run build` (`tsc && vite build && node scripts/obfuscate.mjs`): نجاح بـ 0 أخطاء (`index-B84EGXzB.js`, `2779 KB`, `HAS_CSP=True`, `HAS_UNSAFE_EVAL=False`, `HAS_FUNCTION_CALL=False`).

## BFV Hub Security Hardening (`v12` / `v12b`) & Architecture Docs — Done, 2026-12-15 20:23 Africa/Cairo (+02:00)

- **السبب والمنفّذ:** إصلاح الثغرات المعمارية المكتشفة في الفحص الأمني (ثغرة `current_user` داخل `SECURITY DEFINER`, حقن `bag_verified` و`offers_count` وتحديثات `trade_offers` المباشرة، كشف `wallet_egp`/`wallet_usdt`/`ban_reason`، استدعاء دوال `bfv_admin_*` بدون بصمة جهاز الأدمن، غرف `deal:%`، تقييمات البلاغات غير الموثقة، وغياب CSP بدون `eval`).
- **التغييرات المنفذة:**
  - **Supabase SQL Migrations `bfv_hub_v12_security_hardening` و`bfv_hub_v12b_device_verified_admin_rpcs` (مطبّقة على `rmwvzgikfcelwdgbvsmg`):** إضافة `private_security.is_trusted_server_call()` و`public.bfv_has_unsafe_link()`، إصلاح `guard_profile_sensitive_columns()` و`guard_bag_source()`، إضافة تريجرات `trg_guard_market_listings` (`bfv_compute_bag_verified` + حماية `offers_count` والروابط) و`trg_guard_trade_offers` (قفل التعديلات المباشرة)، قصر `SELECT` على الأعمدة العامة في `profiles`، إزالة `deal:%` وفحص `offer_card_json` في `chat_messages`، تقييد `seller_reviews` بصفقة `completed` وفهرس فريد لـ `listing_id IS NULL`، إيقاف الوسم التلقائي `seller_tier = 'flagged'` من `report_count >= 2`، تجاهل `p_verified_trades` في `bfv_srv_sync_bag`، استبدال `bfv_admin_*` بدوال `bfv_srv_admin_*` ودوال `bfv_admin_v2_*` المحمية بالتحقق الثنائي (`app_metadata.role` + `site_role` + `bfv_srv_is_admin_device`)، وقصر `EXECUTE` وصلاحيات السياسات `TO authenticated`.
  - **Edge Function المحلي:** حفظ النسخة المشدّدة [`supabase/functions/hub-api/index.ts`](../supabase/functions/hub-api/index.ts) (CORS مقيّد، Rate Limiting، `p_verified_trades: 0`، وأفعال الأدمن الثلاثة عبر `verifyAdminAndDevice()`).
  - **الواجهة (`web/`):** تحديث `web/scripts/obfuscate.mjs` (`target: "browser-no-eval"`)، إضافة `referrer` في `web/index.html`، إضافة `buildOnlyCspPlugin()` في `web/vite.config.ts`، استعلام `PUBLIC_PROFILE_COLS` + استدعاء `hub-api` مع Fallback تلقائي إلى `bfv_admin_v2_*` لإجراءات الأدمن في `web/src/App.tsx`، إزالة التحذير المبني على `report_count >= 2` في `web/src/components/TradeListingCard.tsx`، وقصر `updateOfferStatus` على `"declined" | "withdrawn"` في `web/src/hooks/useTradesHub.ts`.
  - **التوثيق:** إنشاء [`docs/security-architecture.md`](security-architecture.md) وربطه في [`AGENTS.md`](../AGENTS.md) و[`README.md`](../README.md) و[`docs/project-guide.md`](project-guide.md).
- **الفحوصات المنفذة:**
  - `supabase_mcp` Security Advisors: `anon_security_definer_function_executable = 0`.
  - فحص REST مباشر على `rmwvzgikfcelwdgbvsmg`: `profiles?select=*` و`profiles?select=wallet_egp` -> `HTTP 401`، `profiles?select=id,display_name` -> `HTTP 200`، `rpc/bfv_admin_broadcast` -> `HTTP 404`، `rpc/bfv_srv_admin_list_members` -> `HTTP 401`.
  - `.\.venv\Scripts\python.exe -m unittest discover -s tests`: `73 tests — OK`.
  - `web/` `npm run build` (`tsc && vite build && obfuscate.mjs`): نجاح كامل، وجود `<meta http-equiv="Content-Security-Policy"` بدون `'unsafe-eval'` في `dist/index.html` وخلو `dist/assets/*.js` من `Function(`.
- **إجراءات يدوية متبقية للمالك في لوحة Supabase:**
  1. نشر [`supabase/functions/hub-api/index.ts`](../supabase/functions/hub-api/index.ts) إلى Supabase Edge Functions (`npx supabase login` ثم `npx supabase functions deploy hub-api --no-verify-jwt --project-ref rmwvzgikfcelwdgbvsmg` أو عبر Supabase Dashboard) لتفعيل CORS الصارم والـ Rate Limiting على `hub-api`.
  2. مراجعة `Authentication -> Providers` في لوحة Supabase لتعطيل المزوّدات غير المستخدمة (مثل Email/Facebook) إذا كان الدخول مقصوراً على Google OAuth.

## BFV Standalone EXE `v2.2.1` Release & Live Website Link — Done, 2026-12-15 14:46 Africa/Cairo (+02:00)

- **التحديث:** رفع `APP_VERSION` إلى `"2.2.1"` في `bfv/web_sync.py`، وبناء `dist\BFV-Overlay.exe` (`326,668,937 bytes` / `311.5 MB` — يشمل إصلاحات `import sys` في `overlay.py` ومحاذاة العربية RTL ومنع القص الأفقي في `account_menu.py`).
- **الفحوصات:** `unittest` (`73 tests in 0.355s — OK`) + `dist\BFV-Overlay.exe --smoke-test` (`SMOKE_EXIT=0`) + اختبار إقلاع فعلي (`EXE_BOOT_OK`) + فحص رابط التحميل المباشر (`HTTP 200`).
- **النشر الحي:**
  - GitHub Release: `https://github.com/goky40/bfv/releases/tag/v2.2.1` (`BFV-Overlay.exe`).
  - Supabase `public.app_releases` (`rmwvzgikfcelwdgbvsmg`): تحديث `is_latest = true` لإصدار `2.2.1` (`id=3`) بالرابط المباشر `https://github.com/goky40/bfv/releases/download/v2.2.1/BFV-Overlay.exe`.

## BFV Desktop Menu — Eliminate Horizontal Clipping & Unsupported Emojis (`HSCROLL_MAX == 0`) — Done, 2026-12-14 21:17 Africa/Cairo (+02:00)

- **السبب الجذري (Root Cause):** في `bfv/account_menu.py`، كان عرض بطاقات `tab_home` و`tab_strategy` يتجاوز عرض النافذة (`998–1264px` مقابل `876px` viewport) بسبب أزرار الشبكة والـ Checkboxes والعناوين الطويلة بدون `wordWrap` أو `QSizePolicy.Policy.Ignored`، مما سبّب شريط تمرير أفقي وقصّاً في الحافة اليسرى عند تفعيل RTL (مثل `افتراضي`، `حفظ التوكن`، `كل الأسعار والحاسبة`)، إضافة إلى ظهور رمز مربع مع رموز `🪜` و`🪟` في خط `Segoe UI`.
- **الإصلاح:**
  - `bfv/account_menu.py`: رفع حجم النافذة (`resize(920, 820)`, `min 860x720`)، تعطيل الـ Scroll الأفقي في `home_scroll` و`strat_scroll`، تفعيل `setWordWrap(True)` مع `QSizePolicy.Policy.Ignored` للنصوص الديناميكية الطويلة (`lbl_empire_*`, `lbl_server_meta`, `lbl_cash_rate`, `rm_title`, `lbl_strat_scope`)، ضبط أعمدة الشبكات والبطاقات بـ `setColumnStretch(..., 1)` + `setMinimumWidth(0)` + `Ignored` للأزرار والـ Checkboxes، واستبدال `🪜` / `🪟` بـ `📶` / `🖥️`.
  - `bfv/i18n.py`: تقصير بعض النصوص العربية الطويلة في الشريط العلوي (`header_title`, `btn_debug`, `chk_close_rbx`, `btn_all_prices`, `chk_debug_console`) لمنع أي قص.
  - `tests/test_i18n_and_language.py`: تأكيد `horizontalScrollBar().maximum() == 0` في تبويبي الحسابات والاستراتيجية بالوضع العربي RTL.
- **الفحوصات:** `py_compile` + `unittest` (`73 tests in 0.366s — OK`).

## BFV Overlay Hotfix — Missing `import sys` in `bfv/overlay.py` (`run.bat` Startup Crash) — Done, 2026-12-14 21:11 Africa/Cairo (+02:00)

- **السبب الجذري (Root Cause):** في `bfv/overlay.py` (سطر 289)، استُخدم `sys.executable` و`getattr(sys, "frozen", False)` دون استيراد `import sys`، مما سبّب `NameError: name 'sys' is not defined` فور تشغيل `main.py` عبر `run.bat` (وتوقف `live_runner.py` بعد 5 محاولات).
- **الإصلاح:** إضافة `import sys` أعلى `bfv/overlay.py`.
- **الفحوصات:** `py_compile` + `unittest` (`73 tests in 0.330s — OK`) + اختبار تشغيل `main.py --debug` لمدة 5 ثوانٍ (`STARTUP_OK_RUNNING`).

## BFV Desktop Menu — Arabic RTL Alignment & 3x3 Layout Fix — Done, 2026-12-14 21:08 Africa/Cairo (+02:00)

- **السبب الجذري (Root Cause):**
  - في `bfv/account_menu.py`: دالة `_apply_ui_language` كانت تترجم النصوص للعربية مع إبقاء اتجاه النافذة `LeftToRight`، مما سبّب انعكاس علامات مثل `+ إضافة حساب` و`اختصار Alt+A للقائمة` ومحاذات غير متسقة للـ Checkboxes والتبويبات.
  - قائمة الحسابات `self.scroll` أخذت تمدد `stretch=1` فوق `cash_card` و`opt_card` فدفعت صفوف الخيارات والأزرار السفلية للأسفل وتسببت في قص الصف الثاني من `toggles_grid`، كما كان `cash_inputs` مكدساً بـ 7 عناصر في صف واحد، و`toggles_grid` و`grid` بـ 4 أعمدة غير متساوية لـ 9 عناصر.
- **الإصلاح:**
  - `bfv/account_menu.py`: تفعيل `Qt.LayoutDirection.RightToLeft` في العربية (`LeftToRight` للإنجليزية) مع إبقاء حقول الأرقام والروابط والتوكن `LeftToRight`، وتحديد ارتفاع متوازن لـ `self.scroll` (`145–210px`)، وفصل خيارات العرض (`chk_show_cash`, `chk_goal_hud`) في صف مستقل داخل `cash_card`، وتنسيق الـ 9 خيارات والـ 9 أزرار في شبكتين متساويتين **3×3** (`idx // 3, idx % 3`)، وتعريب أزرار البطاقات والأوفرلاي في `bfv/i18n.py` و`refresh_ui()`.
  - `tests/test_i18n_and_language.py`: إضافة تحقق من تبدّل `layoutDirection()` بين `RightToLeft` و`LeftToRight`.
- **الفحوصات:** `py_compile` + `unittest` (`73 tests in 0.328s — OK`).

## BFV Hub — Auto Country Language Detection (AR / EN) — Done, 2026-12-14 21:01 Africa/Cairo (+02:00)

- **التعديلات:**
  - `web/src/lib/geoLang.ts` (جديد): كشف فوري للغة (`detectInitialLang`) بالاعتماد على التفضيل اليدوي المحفوظ (`bfv_hub_lang`) أو الكاش (`bfv_geo_lang`) أو المنطقة الزمنية العربية (`ARAB_TIMEZONES`) أو لغة/منطقة المتصفح (`navigator.languages`) لـ 22 دولة عربية (`ARAB_COUNTRY_CODES`)، مع فحص خلفي غير معيق لرمز الدولة عبر `https://api.country.is/` (`detectCountryLangAsync` بمهلة 2.5 ثانية).
  - `web/src/App.tsx`: تهيئة `lang` عبر `detectInitialLang()`، تحديث `document.documentElement.lang/dir`، وتحديث اللغة تلقائياً حسب البلد ما لم يختر المستخدم لغة يدوياً (`handleSelectLang`).
- **الفحوصات والبناء:** `unittest` (`73 tests OK`) + `web/` `npm run build` (`Obfuscated index-D7QnPqmw.js (2765 KB)`) + دفع `main` و`gh-pages`.

## BFV Hub — UX-Safe Anti-Theft Protection (`domainLock` + Runtime Origin Guard) — Done, 2026-12-14 20:30 Africa/Cairo (+02:00)

- **التعديلات:**
  - `web/scripts/obfuscate.mjs`: تفعيل `domainLock: ["goky40.github.io"]` و`domainLockRedirectUrl: "https://goky40.github.io/bfv/"` و`selfDefending: true` مع إبقاء `debugProtection: false` و`deadCodeInjection: false` و`controlFlowFlattening: false` لتفادي التضخم أو تقطيع متصفحات الموبايل.
  - `web/src/lib/supabase.ts`: إضافة `isAuthorizedRuntimeOrigin()` لحراسة بيئة التشغيل قبل تهيئة `supabase` أو تمرير `callHubApi` في الإنتاج (`!import.meta.env.DEV`) بحيث لا يتصل إلا من `goky40.github.io` ويعيد التوجيه إلى `https://goky40.github.io/bfv/` مع إبقاء وضع التطوير المحلي `DEV` عاملاً كالمعتاد.
- **الفحوصات والبناء:** `unittest` (`73 tests OK`) + `web/` `npm run build` (`Obfuscated index-Xj2JbICH.js (2755 KB)` مقارنة بـ `3425 KB` سابقاً) + دفع `main` و`gh-pages`.

## BFV Hub Hotfix — Stock & FruitIcon Fallback + Placeholder Filter — Done, 2026-12-14 20:24 Africa/Cairo (+02:00)

- **السبب الجذري (Root Cause):**
  - `web/src/components/FruitIcon.tsx` لم يكن يمتلك سلسلة fallback عند فشل `onError` للصور الخارجية (`catalog_items.icon_url` يشير في 93/93 صفاً إلى `bloxfruitsvalues.com/media/...`) بل كان يخفي الصورة فوراً بـ `display: "none"`؛ كما أن 28 صفاً في `catalog_items` (منها 9 من أصل 11 فاكهة في الستوك الحالي: `rocket`, `spin`, `blade`, `spring`, `bomb`, `flame`, `rubber`, `magma`, `love`) تشير إلى صورة placeholder مكررة (`a1653fee76848028980835519727c777.webp`) رغم وجود الأيقونات الحقيقية الـ 93 محلياً في `web/public/icons/`.
- **الإصلاح:**
  - `web/src/components/FruitIcon.tsx`: إضافة `normalizeIconUrl` لتطبيع المسارات النسبية (`/icons/...` → `./icons/...`) وتصفية رابط الـ placeholder المكرر، وبناء سلسلة fallback متدرجة (`iconUrl` المطبّع → `./icons/${slug}.png?v=2` → `./icons/${strippedSlug}.png?v=2` → شارة أحرف أنيقة) مع إعادة ضبط `attemptIdx` عند تغيّر العنصر.
  - `web/src/pages/StockPage.tsx`: تحسين `resolveSnapshotEntries` لمطابقة `slug`/`name` بدون حساسية لحالة الأحرف وبإزالة لاحقة `-fruit` وتمرير مسار `./icons/${resolvedSlug}.png` كـ fallback صريح.
- **الفحوصات والبناء:** `unittest` (`73 tests OK`) + `web/` `npm run build` (`Obfuscated index-Ryj420QN.js (3425 KB)`) + التأكد من وجود 93 ملف PNG في `web/dist/icons/` + رفع `main` و`gh-pages`.

## BFV Hub — Phase 6B (Special "Looking For" Intent Tokens) — Done, 2026-12-14 20:00 Africa/Cairo (+02:00)

- **المكوّنات الجديدة والمعدّلة:**
  - `web/src/lib/tradeIntents.ts` (جديد): تعريف شارات التفاوض (`__intent:offers`, `__intent:upgrade`, `__intent:downgrade`, `__intent:overpay`, `__intent:adds`) بدون أي تعديل في مخطط قاعدة البيانات.
  - `web/src/lib/bfvMath.ts`: تجاهل `__intent:*` بأمان في `computeBeliCheck` و`computeMixedBeliCheckAndFiller` و`evaluateTradeWFL` و`evaluateListingForMyBag` (قيمة 0 BFV و0 Beli ولا تُحسب كعناصر ناقصة في مطابقة `For You`).
  - `web/src/components/TradeListingCard.tsx`: عرض `__intent:*` داخل قسم `LOOKING FOR` كشارات دائرية ملونة مع الاسم أسفلها، وتجاوز حساب W/F/L و`/calculator` لها.
  - `web/src/pages/TradesPage.tsx`, `web/src/lib/i18n.ts`, `web/src/styles.css`: أزرار إضافة سريعة للشارات الخمس في نافذة إنشاء التريد (مع تفعيل `open_to_offers` تلقائياً عند اختيار `Offers`)، وفلتر Intent (`All / Offers / Upgrade / Downgrade / Overpay`) في تبويب `All Trades`.
- **الفحوصات والبناء:** `unittest` (`73 tests OK`) + `web/` `npm run build` (`tsc && vite build && obfuscate.mjs` → `Obfuscated index-DmzmNvsY.js (3396 KB)`).

## BFV Hub — Phase 6 (Trade Deal Room, Auto-DM Offer Cards, Two-Sided Confirm & Rating) — Done, 2026-12-14 19:56 Africa/Cairo (+02:00)

- **قاعدة البيانات (Supabase `rmwvzgikfcelwdgbvsmg`):**
  - تطبيق `bfv_hub_v11_phase6_trade_deal_room` (توسعة `trade_offers` بـ `seller_confirmed`, `bidder_confirmed`, `completed_at`, وحالة `completed` + `bfv_has_active_trade_between` مدمجة داخل `bfv_can_dm` لتجاوز قفل الرسائل الخاصة للصفقات النشطة + `bfv_accept_trade_offer` + `bfv_confirm_trade_deal` بملكية `postgres`).
- **الواجهة (`web/`):**
  - `web/src/lib/types.ts`: توسعة `TradeOfferRow`.
  - `web/src/hooks/useTradesHub.ts`: رفع الهوك في `App.tsx` وتمريره لـ `TradesPage` مع إضافة `acceptOfferWithDealRoom()`, `confirmTradeDeal()`, `hasActiveTradeWith()`, `getActiveDealsWith()`, و`submitTraderReview()`.
  - `web/src/components/MakeOfferModal.tsx`: إضافة خيار `alsoSendDmCard` (مفعّل افتراضياً) لإرسال `offer_card_json` في الماسنجر وفتح غرفة الصفقة فوراً.
  - `web/src/components/RateTraderModal.tsx` (جديد): نافذة تقييم `1–5 ★` تحفظ في `public.seller_reviews` مع حماية الروابط.
  - `web/src/pages/TradesPage.tsx`: ربط `acceptOfferWithDealRoom` + `confirmTradeDeal` (`Seller ✓` / `Bidder ✓`) + `Verified Completed` + `Rate Trader`.
  - `web/src/App.tsx`, `web/src/lib/i18n.ts`, `web/src/styles.css`: فتح الـ DM تلقائياً للصفقات النشطة (`canMessageUser`), شريط غرفة الصفقة داخل نافذة الـ DM (الحالة، نسخ اسم Roblox، القبول، التأكيد الثنائي `1/2`, والتقييم), عرض `offer_card_json`, وحماية رسائل الـ DM بـ `validateUserTextForScamLinks`.
- **الفحوصات والبناء:** `unittest` (73 tests OK) + `web/` `npm run build` (`tsc && vite build && obfuscate.mjs`) + commit على `main` + نشر `gh-pages`.

## BFV Hub Hotfix — ItemPickerModal Category Reset & 1s App Re-Render Fix — Done, 2026-12-14 19:41 Africa/Cairo (+02:00)

- **السبب الجذري (Root Cause):** وجود `onClose` داخل dependency array لـ `useEffect` في `ItemPickerModal.tsx` بالتوازي مع تحديث `nowMs` كل ثانية داخل `useStock.ts` في `App.tsx` كان يُعيد تصفير `catFilter` إلى `"ALL"` و`query` إلى `""` كل ثانية أثناء فتح نافذة الاختيار.
- **الإصلاح:**
  - `web/src/components/ItemPickerModal.tsx`: حفظ `onClose` في `useRef` وتقييد `useEffect` التصفير بـ `[isOpen]` فقط حتى لا تتصفر الفئة أو البحث أثناء فتح النافذة.
  - `web/src/hooks/useStock.ts` و`web/src/pages/StockPage.tsx`: نقل مؤقت `nowMs` (1 ثانية) إلى داخل `StockPage.tsx` فقط لمنع إعادة رسم `App.tsx` كل ثانية في باقي الصفحات.
- **الفحوصات:** إعادة بناء `web/` (`tsc && vite build && node scripts/obfuscate.mjs`) + النشر على `gh-pages`.

## BFV Trade Hub — Phase 4 (Trades Hub Pro, Make Offer, Bag Verified, Anti-Scam Firewall) — Done, 2026-12-14 19:26 Africa/Cairo (+02:00)

- **الفرع:** مكتمل على `feature/bfv-trade-hub` وجاهز للمراجعة والدمج في `main` والنشر.
- **حارس الروابط والاحتيال (`web/src/lib/antiScam.ts`):**
  - إنشاء `validateUserTextForScamLinks()` المعتمد على `checkSuspiciousLinks` بالإضافة إلى رصد النطاقات المشبوهة بدون `http(s)` (مثل `robiox.com`, `r0blox.com`, `roblox-trade.*`, `rbx-*`, `discord.gg/*`, والمختصرات `bit.ly`/`tinyurl.com`) مع السماح فقط بـ `roblox.com` و`bloxfruitsvalues.com`.
- **إدارة العروض والمحفوظات (`web/src/hooks/useTradesHub.ts`):**
  - ربط `saved_listings` (`toggleSaveListing`) و`trade_offers` (`submitOffer`, `updateOfferStatus`) مع اشتراك Supabase Realtime، وإضافة `verifyOfferingAgainstBag()` للتحقق من ملكية الشنطة الموثّقة (`bag_verified`).
- **مكونات وصفحة السوق (`web/src/components/TradeListingCard.tsx`, `web/src/components/MakeOfferModal.tsx`, `web/src/pages/TradesPage.tsx`):**
  - صفحة `#/trades` بـ 5 تبويبات فرعية (`All Trades`, `For You`, `Saved`, `My Trades`, `Verified Sellers`)، مع نافذة إنشاء الإعلان (استقبال مسودة الحاسبة `?draft_g=...&draft_t=...` ومسودة الشنطة `?draft_type=cash_sell`)، ونافذة `MakeOfferModal` المرتبطة بـ `ItemPickerModal` والـ Messenger DM (`activeDmUid`).
- **الربط والتصميم (`web/src/App.tsx`, `web/src/lib/i18n.ts`, `web/src/styles.css`, `web/src/lib/types.ts`):**
  - ربط `TradesPage` وتحديث زر `"💰 Sell / Offer"` في تبويب الشنطة لفتح مسودة الإعلان مباشرةً، وإضافة ترجمة `EN/AR` الكاملة والتنسيقات المتجاوبة.
- **الفحوصات المنفّذة فعلياً:**
  - `web/`: `npm run build` (`tsc && vite build && node scripts/obfuscate.mjs`) نجح بـ 0 أخطاء.
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v`: `Ran 73 tests — OK`.

## BFV Trade Hub — Phase 3 (Calculator Pro, Mixed W/F/L Math, 40% Beli Auto-Filler, ItemPickerModal) — Done, 2026-12-14 19:20 Africa/Cairo (+02:00)

- **الفرع:** مستمر على `feature/bfv-trade-hub` (دون دمج في `main` بعد).
- **محرك الحسابات (`web/src/lib/types.ts`, `web/src/lib/bfvMath.ts`):**
  - إضافة `CalcSlotItem`، و`TradeVerdict` (`BIG_WIN` / `WIN` / `SMALL_WIN` / `FAIR` / `SMALL_LOSS` / `LOSS` / `BIG_LOSS`)، ودالة `evaluateTradeWFL()` (دعم مختلط `Physical`/`Perm`، متوسط الطلب، وصافي الربح بالـ `BFV` و`EGP`/`USDT`).
  - إضافة `computeMixedBeliCheckAndFiller()`: يعفي تلقائياً صفقات `Perm` / `Gamepasses` / `Limiteds` / `Skins` (`bypassReason: "perm_or_special"`، `limitPct: 100`)، ويفحص حد `40% Beli` للفواكه العادية مع اقتراح أرخص 3 فواكه تسد الفجوة (`suggestedFillers`).
- **الواجهة الجديدة (`web/src/components/ItemPickerModal.tsx`, `web/src/pages/CalculatorPage.tsx`, `web/src/App.tsx`, `web/src/lib/i18n.ts`, `web/src/styles.css`):**
  - إنشاء نافذة `ItemPickerModal` القابلة لإعادة الاستخدام (تُستخدم أيضاً في المرحلة 4 لـ `#/trades`) مع بحث فوري EN/AR/Slug، فلاتر الفئات، ومبدّل `Physical / Perm` مع تعطيل `Perm` تلقائياً للعناصر الخاصة.
  - بناء `CalculatorPage` على `#/calculator`: جدول 4 خانات لكل طرف، تبديل `Physical/Perm` داخل الخانة، Swap Sides، Clear All، Copy Share Link (`#/calculator?g=...&t=...`)، استقبال `?add=<slug>`، وأزرار `Add Filler` بضغطة واحدة، وزر `Post as Trade` (`#/trades?draft_g=...&draft_t=...`).
- **الفحوصات المنفّذة فعلياً:**
  - `web/`: `npm run build` (`tsc && vite build && node scripts/obfuscate.mjs`) نجح بـ 0 أخطاء.
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v`: `Ran 73 tests — OK`.
- **الخطوة التالية:** المرحلة 4 (`#/trades` — Trades Hub الكامل مع `Make Offer` و`Saved`).

## BFV Trade Hub — Phase 2 (Hash Routing, Ctrl+K Search, Value List Pro, Live Stock Page) — Done, 2026-12-14 19:14 Africa/Cairo (+02:00)

- **الفرع:** مستمر على `feature/bfv-trade-hub` (دون دمج في `main` بعد).
- **البنية الجديدة للواجهة (`web/`):**
  - `web/src/hooks/useHashRoute.ts` (جديد): Hash Router خفيف بدون مكتبات خارجية يدعم `#/value-list`, `#/stock`, `#/calculator`, `#/trades`, `#/bags`, `#/chat`, `#/safety`, `#/admin` مع معاملات البحث (`?q=`, `?item=`, `?add=`) وأزرار الرجوع/التقدم وحماية تجزئة Google OAuth (`#access_token=`).
  - `web/src/hooks/useStock.ts` (جديد): جلب آخر لقطات `stock_snapshots` (العادي 4h والميراج 2h + آخر 10 تاريخياً) مع اشتراك Supabase Realtime، وحساب مؤقتات العد التنازلي كل ثانية مع fallback ذكي لتوقيت UTC، وإدارة اشتراكات `public.stock_alerts` عبر `toggleAlert()`.
  - `web/src/components/FruitIcon.tsx` (جديد): فصل `FruitIcon` و`RoleCrown` كمكوّن مشترك بدون تكرار.
  - `web/src/components/CommandSearch.tsx` (جديد): بحث سريع شامل يفتح بـ `Ctrl+K` / `Cmd+K` أو من شريط التبويبات للتنقل بالكيبورد (`ArrowUp/Down/Enter/Esc`) بين الصفحات وعناصر الكتالوج.
  - `web/src/pages/ValueListPage.tsx` (جديد): صفحة `#/value-list` المطوّرة بفئات (`All/Fruits/Skins/Limiteds/Gamepasses`)، التبديل بين `Physical/Perm`، فلاتر الحالة/الترند، الفرز، البحث بالعربي والإنجليزي والـ `slug`، التقييم بالكاش EGP/USDT، نسبة تغيّر آخر 7 أيام، شريط الطلب، وأزرار `Compare in Calculator` و`Find in Trades`.
  - `web/src/pages/StockPage.tsx` (جديد): صفحة `#/stock` بمؤقتي `Normal (4h)` و`Mirage (2h)` بالتوقيت المحلي وUTC، شبكة الفواكه الحية مع شارة `NEW` ومؤشر تأثير السوق (`demand >= 7` أو `>= 10M`) وأجراس `stock_alerts` ودرج إدارة التنبيهات وسجل آخر 10 لقطات.
  - `web/src/App.tsx`, `web/src/lib/i18n.ts`, `web/src/styles.css`: ربط التبويبات الجديدة + واجهة `#/calculator` التمهيدية للمرحلة 3 + ترجمة `EN/AR` كاملة وتنسيقات متجاوبة متوافقة مع الموبايل، مع الحفاظ التام على `Sellers`, `Bags`, `Chat`, `Safety`, `Admin`, `Messenger DM`, `Google Auth`, و`Desktop Sync`.
- **الفحوصات المنفّذة فعلياً:**
  - `web/`: `npm run build` (`tsc && vite build && node scripts/obfuscate.mjs`) نجح بـ 0 أخطاء (`81 modules`, obfuscated JS).
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v`: فحص سلامة مستمر (73 اختباراً ناجحاً).
- **الخطوة التالية:** المرحلة 3 (`#/calculator` — BFV Trade Calculator Pro).

## BFV Trade Hub — Phase 1 (Branch, Stock/Catalog Scraper, Supabase Sync Script & CI, Web Types) — Done, 2026-12-14 19:06 Africa/Cairo (+02:00)

- **الفرع وقواعد Git (`.gitignore`):**
  - إنشاء والانتقال إلى فرع `feature/bfv-trade-hub`.
  - إضافة `bfv_phase*_report.md` و `phase*_*.md` إلى `.gitignore` لمنع رفع تقارير ومواصفات المراحل المؤقتة.
- **السكرابر ونماذج البيانات (`bfv/models.py`, `bfv/scraper.py`):**
  - إضافة الحقول الاختيارية الافتراضية (`robux_price=0`, `perm_demand=0`, `value_min=0`, `value_max=0`) إلى `FruitItem` مع الحفاظ على التوافق العكسي الكامل و`to_dict()` / `from_dict()`.
  - إضافة `STOCK_URL`, `parse_stock_payload()`, `fetch_live_stock_async()`, و`fetch_live_stock()` لجلب وتفكيك بيانات الستوك الحي (`normal` دورة 4 ساعات و`mirage` دورة ساعتين بتوقيت ISO-8601 UTC) من `https://bloxfruitsvalues.com/stock`.
  - استخراج `robux_price` و`perm_demand` (و`value_min`/`value_max` إن ظهرت) في `_extract_list_items_from_rsc()` و`_parse_single_item_page()`.
- **مزامنة السوق والجدولة (`scripts/sync_market_to_supabase.py`, `.github/workflows/sync-bfv.yml`):**
  - سكربت مزامنة يدعم `--mode stock | catalog | both` و`--dry-run` مع الحفاظ على `arabic_name` و`icon_url` في `catalog_items` وتسجيل `catalog_value_history` وحساب `value_7d_ago` من أقدم لقطة خلال آخر 7 أيام، واستدعاء `bfv_sync_stock_snapshot` للستوك.
  - Workflow GitHub Actions مجدول كل 15 دقيقة للستوك (`*/15 * * * *`) وعلى رأس كل ساعة للكتالوج (`0 * * * *`) مع `workflow_dispatch`.
- **أنواع الواجهة (`web/src/lib/types.ts` فقط):**
  - توسعة `CatalogItem` و`MarketListingRow` و`NotificationRow` (`trade_offer`, `trade_accept`, `stock_alert`)، وإضافة `StockRawItem`, `StockSnapshotRow`, `StockAlertRow`, `TradeOfferRow`, `SavedListingRow`, `CatalogValueHistoryRow`.
- **الاختبارات والفحوصات المنفّذة فعلياً:**
  - `.venv\Scripts\python.exe -m py_compile` على الملفات المعدّلة: نجح (`PY_COMPILE_OK`).
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v`: `Ran 73 tests in 0.340s — OK` (يشمل الـ 68 اختباراً السابقة + 5 اختبارات جديدة في `tests/test_stock_and_sync.py`).
  - `scripts/sync_market_to_supabase.py --mode stock --dry-run`: نجح (`normal`: 7 عناصر، `mirage`: 8 عناصر).
  - `scripts/sync_market_to_supabase.py --mode catalog --dry-run`: نجح (`count`: 93 عنصراً).
  - `web/` `npm run build` (`tsc && vite build && node scripts/obfuscate.mjs`): نجح (`75 modules` + تشفير `index-Dkq-xKKD.js` بحجم `2893 KB`).
- **خطوات متبقية للمستخدم / المرحلة 2:**
  - إضافة `SUPABASE_URL` و`SUPABASE_SERVICE_ROLE_KEY` في GitHub Actions Secrets قبل أول تشغيل آلي للـ Workflow.
  - تنفيذ المرحلة 2 (واجهة `App.tsx` و`styles.css` لعرض الستوك الحي، رسم تطور الأسعار لـ 7 أيام، وعروض `/trades` و`Make Offer` و`Saved`).

## BFV Hub v2.2 (Treasure Full-Scroll Sync, Messenger + Notifications, Admin CPanel v8) — Done, 2026-12-14 18:15 Africa/Cairo (+02:00)

- **البرنامج (`bfv/detector.py`, `main.py`, `bfv/account_menu.py`):**
  - إزالة بوابة `vis_conf >= 0.42` داخل تبويب `treasure` وتوسيع `_ocr_queue` إلى `96` وإضافة `drain_treasure_ocr_results()` لدمج كل الفواكه المقروءة بالـ OCR حتى أثناء السكرول السريع دون الاقتصار على أول 8 فواكه.
  - إضافة مهلة 3 فريمات (`_treasure_miss_streak`) قبل اعتبار الخروج من `treasure`، وربط `_schedule_web_hub_sync()` التلقائي عند حفظ/اكتمال مسح الشنطة أو بعد إتمام أي صفقة، وتحديث نافذة `AccountControlMenu` حياً عند تغيّر المخزون.
  - إصلاح `account_stats_text` في `_on_sync_web_bag` وإضافة زر `☁️ Sync Bag to Website` داخل حوار الشنطة.
- **قاعدة البيانات والموقع (`Supabase` + `web/`):**
  - **الكتالوج والرتب:** تعديل قيم وصور الكتالوج من `👑 Admin CPanel`، تعيين/إزالة المشرفين (`site_role = mod | member`)، وعرض تيجان الأدمن الذهبي والمشرف الفضي (`crown_admin.png` / `crown_mod.png`).
  - **رقابة الشات والأسماء:** زر حذف الرسائل ومسح الغرف، فلتر الروابط والشتائم التلقائي (`trg_chat_messages_guard`) القابل للتعديل من CPanel، وقفل تعديل `display_name` للأعضاء ليبقى باسم جوجل إلا عند التعديل من الأدمن (`bfv_admin_set_display_name`).
  - **الماسنجر والإشعارات:** جرس `🔔 الإشعارات` الفوري + تنبيه منبثق + إشعارات جماعية من CPanel (`bfv_admin_broadcast`)، وماسنجر فيسبوك منفصل (`💬 الرسائل` + نافذة شات عائمة مستقلة عن الشات العام) مع حالة `🟢 Online / ⚫ Offline` و`✓ Sent / ✓✓ Seen`.
  - **الشنطة والعروض:** إزالة قيد أول 12 فاكهة، عرض اسم حساب Roblox، وعرض فواكه شنطتك للبيع باختيار **من شنطتك / الكتالوج** و**سعر الموقع / سعر على مزاجي** (مع تجميع Bundle).
- **الفحوصات المنفّذة فعلياً:**
  - `py_compile` على `main.py`, `bfv/detector.py`, `bfv/account_menu.py`: نجح (`exit code 0`).
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v`: `Ran 68 tests in 0.355s — OK`.
  - `web/`: `npm run build` (`tsc && vite build && node scripts/obfuscate.mjs`): نجح (`exit code 0`).

## BFV Hub v2.1 (Online Presence, Fruit Icons, Device ID/Gmail Manager, Admin Wallet, Auto-Sync & EXE Packager) — Done, 2026-12-14 16:45 Africa/Cairo (+02:00)

- **Supabase (`rmwvzgikfcelwdgbvsmg`):** تطبيق `bfv_hub_v2_wallet_devices_releases` (`wallet_egp`/`wallet_usdt` محمية بتريجر، `wallet_transactions`، `app_releases`، `device_code`/`device_label`/`platform_kind` في `user_devices`) + تحديث `hub-api` (v2).
- **الويب (`web/`):** إضافة `🟢 Online` عبر Realtime Presence، صور الـ 93 فاكهة في `web/public/icons/`، عرض `DEV-XXXXXXXX` والأجهزة المرتبطة بالـ Gmail (`PC / Mobile / Desktop App`) حتى مع VPN، لوحة الأدمن لتعديل الرصيد (`admin_adjust_wallet`)، وربط `?desktop_port=` للتطبيق، مع تشفير JS وتعطيل `sourcemap`.
- **تطبيق الويندوز (`bfv/web_sync.py`, `bfv/account_menu.py`, `main.py`, `build_exe.bat`):** زر `🔐 Sign in with Gmail` عبر loopback محلي، عرض `Gmail + Device ID + Wallet + Version`، ومزامنة تلقائية للشنطة عند التشغيل/تبديل الحساب، مع سكربت `build_exe.bat` لبناء `BFV-Overlay.exe`.
- **الفحوصات المنفّذة:** `PY_COMPILE_OK: 30`، `doctor.py: HEALTHY`، `unittest: Ran 68 tests in 0.481s — OK`، وبناء `web/` المشفّر.

## BFV Hub Web Platform + Supabase Backend + Desktop Bag/Anti-Scam Sync — Done (Built & Verified), 2026-12-14 16:08 Africa/Cairo (+02:00)

- **الحالة:** مكتمل ومُختبر محلياً وعلى Supabase، مع بقاء تفعيل Google OAuth من لوحة تحكم Supabase وتشغيل GitHub Pages من إعدادات المستودع (وتحديث الـ Push).
- **البنية الخلفية (Supabase Project `rmwvzgikfcelwdgbvsmg`):**
  - Migrations: `bfv_hub_core_schema`, `bfv_hub_security_hardening`, `bfv_hub_service_rpcs`.
  - جداول `public` مع RLS (`profiles`, `catalog_items`, `bag_snapshots`, `market_listings`, `chat_messages`, `scam_reports`, `seller_reviews`, `scammer_blacklist`) + تفعيل Realtime على `chat_messages`, `market_listings`, `bag_snapshots`.
  - مخطط `private_security` غير المكشوف (`user_identities`, `user_devices`, `ban_registry`, `app_secrets`) لتطبيع Gmail (`normalize_email`) وتخزين `google_sub` و`HMAC device_hash` وحظر الحسابات/الأجهزة بأمان بدون كشف أي PII.
  - تعبئة `public.catalog_items` بـ **93 عنصراً** من الكتالوج العام (`physical_value`, `perm_value`, `beli_price`, `demand`, `trend`, `arabic_name`).
  - Edge Function `hub-api` (`ACTIVE`, v1): `check_session`, `generate_sync_token`, `sync_bag`, `start_roblox_verify`, `confirm_roblox_verify`, `admin_ban`.
- **تطبيق الويب والنشر (`web/` + `.github/workflows/deploy-pages.yml`):**
  - واجهة Dark-mode ثنائية اللغة (`EN / العربية`) في `web/` تعرض: الكتالوج الحي + EGP/USDT + ملاك الفاكهة في الشنط، دليل البائعين والعروض + مطابق الشنطة (`CAN DO NOW` / `Beli OK`)، الشنط الحية + توليد توكن المزامنة + توثيق حساب Roblox بالبايو، الشات اللحظي مع فلتر روابط التصيّد، وفاحص النصابين + محكمة الأدلة والحظر المتسلسل للأدمن.
- **جسر تطبيق الويندوز (`bfv/web_sync.py` + `bfv/account_menu.py` + `bfv/i18n.py` + `tests/test_web_sync.py`):**
  - بطاقة `🌐 BFV Hub Web Sync` داخل `Accounts & Controls` مع إخفاء التوكن (`Password`) وحساب بصمة الجهاز المشفّرة `SHA-256` دون إرسال السيريال الخام أو أي كوكيز.
- **الفحوصات المنفّذة فعلياً:**
  - `web/`: `npm run build` (`tsc && vite build`): ناجح (`75 modules`, `dist/` جاهز).
  - `py_compile` على `main.py` وكل ملفات `bfv/*.py` و`tests/test_web_sync.py`.
  - `.venv\Scripts\python.exe doctor.py` و `.venv\Scripts\python.exe -m unittest discover -s tests -v`.

## Bilingual UI (English / Arabic Switcher) — Done (Code + Tests), 2026-12-13 20:24 Africa/Cairo (+02:00)

- **الحالة:** مكتمل ومُختبر.
- **الملفات المُنشأة/المعدّلة:**
  - `bfv/i18n.py` (جديد): قاموس ترجمة موحّد (`en` / `ar`) عبر `normalize_lang` و`tr` بدون أي خلط بين اللغتين.
  - `bfv/config.py`: إضافة `ui_language: str = "en"` إلى `DEFAULT_CONFIG` و`AppConfig` و`load_config`.
  - `bfv/account_menu.py`: إضافة محوّل اللغة `🌐 EN / 🌐 العربية` في الشريط العلوي ودالة `_apply_ui_language(lang, save=...)` لتبديل النصوص والتبويبات وشريط التعليمات فورياً وحفظ الاختيار في `config.json`.
  - `tests/test_i18n_and_language.py`: 3 اختبارات للقاموس والإعدادات والتبديل الحي في `AccountControlMenu`.
  - `docs/modules.md` و`docs/AGENT_HANDOFF.md`.
- **الفحوصات المنفّذة فعلياً:**
  - `py_compile` على `bfv/i18n.py` و`bfv/config.py` و`bfv/account_menu.py` و`tests/test_i18n_and_language.py`: `PY_COMPILE_OK`
  - `.venv\Scripts\python.exe doctor.py`: `RESULT: HEALTHY (2 warning(s), 0 failures)`
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v`: `Ran 65 tests in 0.294s — OK`

## GitHub Privacy Prep (.gitignore + Comment/Path Sanitization) — Done, 2026-12-13 20:09 Africa/Cairo (+02:00)

- **الحالة:** مكتمل وجاهز للرفع على GitHub دون المساس بأي بيانات محلية في `cache/` أو `logs/` أو `config.json`.
- **الملفات المُنشأة/المعدّلة:**
  - `.gitignore` (جديد): استبعاد `.venv/` و`cache/` و`logs/` و`debug_frames/` و`screenshots/` و`config.json` و`trace.log` و`overlay_events.jsonl` و`gemini_review_txt/` و`*.zip` و`*.png` و`*.bak*` والسكربتات المؤقتة في الجذر.
  - `bfv/accounts.py` و`bfv/overlay.py`: استبدال أمثلة التعليقات القديمة بأمثلة عامة (`"1234567890"`، `"PlayerOne"`، `"@PlayerOne"`).
  - `bfv-ai.ps1`: استبدال المسار المحلي الثابت بـ `$PSScriptRoot`.
- **الفحوصات المنفّذة فعلياً:**
  - `py_compile` على `bfv/accounts.py` و`bfv/overlay.py`: `PY_COMPILE_OK`
  - فحص الخصوصية على كل الملفات غير المستبعدة: `PRIVACY_SCAN_HITS=0`
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v`: `Ran 62 tests in 0.164s — OK`

## Smart Key Copier (Collision-Free Short Search Keys) — Done (Code + Tests), 2026-12-13 19:50 Africa/Cairo (+02:00)

- **الحالة:** مكتمل ومُختبر.
- **الملفات المعدّلة:**
  - `bfv/search_helper.py`: إضافة `smart_key: bool = False` في `compute_search_plan(...)` و`smart_key: bool = True` في `TradeFillQueue.activate(...)` لاكتشاف أقصر مفتاح بحث (`3..6` أحرف من بداية الكلمة يوفر `>= 2` حرفاً) بشرط خلوّه 100% من أي تطابق جزئي أو تقريبي (`_picker_fuzzy_collides`) مع باقي فواكه شنطتك (أو الكتالوج عند عدم مسح الشنطة)؛ مثلاً `mammo` بدل `mam` (لتفادي `Magma`)، و`bliz`، و`wes`/`west` لـ `West Dragon`، مع الرجوع تلقائياً للاسم الكامل عند وجود أي تعارض (مثل `gas` مع `Hellfire Gas`).
  - `tests/test_live_trade_ai_and_picker.py`: إضافة `test_smart_key_copier_discovers_unique_keys_without_collisions`.
- **الفحوصات المنفّذة فعلياً:**
  - `py_compile` على `bfv/search_helper.py` و`tests/test_live_trade_ai_and_picker.py`: `PY_COMPILE_OK`
  - `.venv\Scripts\python.exe doctor.py`: `RESULT: HEALTHY (2 warning(s), 0 failures)`
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v`: `Ran 62 tests in 0.131s — OK`

## Target Reachability Check (Strong Opponent Item) — Done (Code + Tests), 2026-12-13 19:43 Africa/Cairo (+02:00)

- **الحالة:** مكتمل ومُختبر.
- **الملفات المعدّلة:**
  - `bfv/advisor.py`: إضافة `_compute_target_reachability(...)` وربطها بـ `_attach_tactical_ai(...)` لحساب قيمة أقوى فاكهة في عرض الخصم مقابل أعلى `max_slots` فواكه في الشنطة النشطة وتوضيح هل يمكن الوصول إليها بربح + Beli OK (`🎯 Reachable: ...`) أو السبب الدقيق لعدم الوصول (فجوة قيمة `Need +...` أم قيد `40% Beli` مع اقتراح `TARGET` بديل إن وُجد)، وإصلاح شرط `your_t > 0` و`_beli_limit_for_items` بدلاً من `beli_limit_pct` غير الموجود.
  - `tests/test_live_trade_ai_and_picker.py`: إضافة `test_target_reachability_check_value_gap_and_beli_block`.
- **الفحوصات المنفّذة فعلياً:**
  - `py_compile` على `bfv/advisor.py` و`tests/test_live_trade_ai_and_picker.py`: `PY_COMPILE_OK`
  - `.venv\Scripts\python.exe doctor.py`: `RESULT: HEALTHY (3 warning(s), 0 failures)`
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v`: `Ran 61 tests in 0.137s — OK`

## TradeAwarenessEngine + Live Tactical Trade AI + Scroll/Picker Fix + Upgraded LogicAuditor — Done (Code + Tests), 2026-12-13 19:38 Africa/Cairo (+02:00)

- **الحالة:** مكتمل ومُختبر.
- **الملفات المُنشأة/المعدّلة:**
  - `bfv/trade_awareness.py` (جديد): `AwarenessSnapshot` و`TradeAwarenessEngine` (< 1ms/frame محلياً 100%) بـ 4 طبقات: إدراك المرحلة (`IDLE_WORLD` / `TREASURE_SCAN` / `TRADE_WAITING` / `TRADE_PICKER_SEARCHING` / `TRADE_PICKER_SCROLLING` / `TRADE_NEGOTIATING` / `TRADE_READY_LOCKED` / `TRADE_UNCERTAIN_READ`)، نية المستخدم (`MANUAL_OVERRIDE` / `OUT_OF_ORDER_FILL` / `SCROLLING_PICKER` / `FOLLOWING_QUEUE` / `WAITING_OPPONENT`)، إشارات الخصم (`BAIT_REMOVE` / `HESITATING` / `OVERPAY_TRAP` / `READY_ON_WIN`)، وثقة القراءة الذاتية (`0..100%`).
  - `bfv/models.py`: إضافة الحقل الاختياري `picker_scrolling: bool = False` إلى `FrameAnalysis`.
  - `bfv/detector.py`: كشف `picker_scrolling` في `FruitDetector` وحفظ `picker_scrolling` و`picker_empty_results` و`picker_query_text` في `DetectionStabilizer.update`.
  - `bfv/search_helper.py`: استبعاد شريط التمرير ومربع البحث في `poll_picker_tile_click`، إضافة مهلة سماح `1.2s` للـ Scroll، ربط `_base_beli` بـ `live_your_beli` في `activate`، مطابقة Beli خارج الترتيب (`out-of-order`) ومزامنة الفواكه الموجودة بالفعل في `sync_with_offer`، وتحسين موثوقية كتابة `F1` (`type_search_text_async`).
  - `bfv/advisor.py`: إضافة `live_ai_verdict` و`take_recommendation` في `TradeAdvice`، ربط `hunter_weights` الاختياري في `TradeAdvisor`، وتطبيق `_attach_tactical_ai` مع احترام `chat_enabled=False`.
  - `bfv/logic_auditor.py`: إضافة 7 كاشفات (`STALE_SEARCH_ALREADY_PLACED`, `OUT_OF_ORDER_PLACEMENT`, `PICKER_SCROLL_GUARD`, `SEARCH_STUCK_TIMEOUT`, `ADVISOR_VERDICT_CONTRADICTION`, `BASE_BELI_DRIFT`, `LOW_CONFIDENCE_PAUSE`) ودالة `build_sanitized_bug_report()`.
  - `bfv/overlay.py` و`bfv/account_menu.py` و`main.py`: عرض `live_ai_verdict` و`take_recommendation` و`awareness_status` داخل لوحة Advisor دون نوافذ عائمة إضافية، وإضافة زر `📋 Copy Sanitized Bug Report` وحالة `🧠 Awareness` في `🛠️ Debug & Backend`.
  - `tests/test_live_trade_ai_and_picker.py`: 4 اختبارات شاملة للوعي السياقي والـ Live Trade AI والـ Scroll/Out-of-Order و`LogicAuditor`.
  - `docs/modules.md` و`docs/AGENT_HANDOFF.md`.
- **الفحوصات المنفّذة فعلياً:**
  - `py_compile` على `main.py` وجميع ملفات `bfv/*.py`: `PY_COMPILE_OK: 27`
  - `.venv\Scripts\python.exe doctor.py`: `RESULT: HEALTHY (2 warning(s), 0 failures)`
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v`: `Ran 60 tests in 0.140s — OK`
- **الخطوة التالية للمستخدم:** اختبار حي داخل Roblox (تجربة `Scroll` في الـ Picker، ووضع فاكهة `#2` قبل `#1`، وتجربة `F1` للبحث، وزر `📋 Copy Sanitized Bug Report` في `🛠️ Debug & Backend`).

## AI Win Hunter + Live Listings Matcher + Self-Learning Loop — Done (Code + Tests), 2026-12-13 19:22 Africa/Cairo (+02:00)

- **Architecture & Files Changed (Scope-Locked):**
  - `bfv/trade_hunter.py` (new): `HuntOpportunity`, `ParsedTradeListing`, `TradeListingMatch`, `SelfLearningReport`, `AIHunterWeightsStore` (`cache/ai_hunter_weights.json`, bounded `[0.75 .. 1.25]`, atomic PID+thread write), `AITradeHunter` (`hunt_bag_opportunities`, `fetch_live_trade_listings`, `parse_live_trades_payload`, `parse_pasted_trade_ads`, `match_listings_to_bag`, `build_self_learning_report`), and `ask_local_ai_coach_ollama` (100% sanitized summary).
  - `bfv/behavior_ai.py`: added `record_hunter_feedback()` for manual `✓ Worked` / `✕ Rejected` feedback.
  - `main.py`: instantiated `self.trade_hunter`, hooked `_record_hunter_trade_outcome()` on completed trades, and passed `trade_hunter` + `behavior_ai` into `AccountControlMenu`.
  - `bfv/account_menu.py`: added Tab 5 **`🏹 AI Hunter`** with 3 sub-tabs (`🎯 Win Deals to Hunt`, `🌐 Live Listings & Ad Scanner`, `🧠 Self-Learning & Coach`), background threading for network/Ollama calls, and zero `super().__lt__`.
  - `tests/test_trade_hunter.py` (new): 4 isolated unit tests covering 38-fruit bag speed & hard safety invariants, pasted + mock RSC parsing & `CAN_DO_NOW` / `NEAR_MATCH`, self-learning bounds + post-trade market validation + reset, and sanitized Ollama prompt.
- **Live `/trades` Probe Result:**
  - `https://bloxfruitsvalues.com/trades` returned HTTP `200` (`CF: False`, 74 Next.js RSC chunks), with trade listings loaded client-side via JS rather than static SSR RSC. Safe degradation (`Quick Paste + Bag Hunter`) is active and clearly reported in the UI.
- **Checks Actually Run:**
  - `py_compile` on `main.py` and `bfv/*.py`: `PY_COMPILE_OK: 26`
  - `.venv\Scripts\python.exe doctor.py`: `HEALTHY (1 warning(s), 0 failures)` (historical hot-reload warning at `19:08:25`–`19:08:31`)
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v`: `Ran 56 tests in 0.132s` -> `OK`
- **Needs Live GUI Verification:** Open Tab 5 **`🏹 AI Hunter`** in `Alt+A`, test `🔄 Scan Live /trades`, paste a Discord trade ad in Quick Paste, test `✓`/`✕` feedback, and optionally test `🤖 Ask Local AI Coach (Ollama)` if Ollama is running locally.

---

## 4 Enhancements (Goal Step HUD, Cross-Account Roadmap, Quick Negotiation Copy, Daily P/L Chart) — Done, 2026-12-13 19:10 Africa/Cairo (+02:00)

- **Changed files:**
  - `bfv/config.py`: added `show_goal_step_hud: bool = True`, `cash_rates_locked: bool = True`, and `copy_negotiation: "Alt+C"` hotkey action (`HOTKEY_ACTIONS` / `DEFAULT_HOTKEYS`).
  - `bfv/overlay.py`: added `OverlayState.goal_step_text`, renders it cleanly inside `_draw_top_hud` `sub_line` (no extra window, elided inside existing `hud_w`), and wired `hotkey_copy_negotiation`.
  - `bfv/advisor.py`: added `other_account_bags` read-only cross-account transfer option to `TradeAdvisor.build_goal_roadmap()` (accounting for `1` trade from `max_trades_8h` quota and Beli 40%/90% check) and added `build_negotiation_message()`.
  - `bfv/economy.py`: added `compute_daily_pnl_series()` aggregating realized trade delta (`trades_<uid>.jsonl`) per day over the last 7 days, isolated per account and separate from Mark-to-Market.
  - `main.py` & `bfv/account_menu.py`: wired `_get_live_goal_step_text()`, `_copy_negotiation_message()` (strictly disabled when `chat_enabled=False` and blocked while `TradeFillQueue` is active), `chk_roadmap_cross_acc`, `chk_goal_hud`, `btn_copy_neg`, and `DailyPnlChartWidget` (`QPainter`) in `AccountEconomyDialog` and `📈 Market & Prices`.
  - `tests/test_runtime_warning_fixes.py` & `doctor.py`: added 4 unit tests covering all 4 features and made `doctor.py` `is_off_script` check dynamic against `BUNDLE UP`.
- **Checks actually run:**
  - `py_compile` on `main.py` and `bfv/*.py`: `PY_COMPILE_OK: 25`
  - `.venv\Scripts\python.exe doctor.py`: `HEALTHY (1 warning(s), 0 failures)` (warning is a transient hot-reload `AttributeError` at `19:08:25`–`19:08:31` before `main.py` finished saving `_copy_negotiation_message`).
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v`: `Ran 52 tests in 0.049s` -> `OK`.

---

## Runtime Warning Fixes & .bak Cleanup — Done (Code + Tests), 2026-12-13 18:25 Africa/Cairo (+02:00)

- **Task:** Deleted the 7 explicitly approved `.bak` files and fixed the 3 static/runtime warning sources (`ACTIVE_QUEUE_BLOCKED_REARM`, `BELI_SLOT_CHECKSUM_MISMATCH`, and `LAYOUT_OVERLAP` / HUD jitter).
- **Deleted files (7):** `main.py.bak_1797172018`, `main.py.bak_1797172035`, `main.py.bak_1797172339`, `main.py.bak_1797172375`, `main.py.bak_1797172457`, `main.py.bak_1797173543`, `tests/test_ready_and_completion.py.bak`.
- **Changed files:**
  - `main.py`: clears stale `self.fill_queue` immediately when `_force_rearm_queue` is set by block/depletion/cap before `logic_auditor.audit_trade_tick()`, and ensures `self.fill_queue.clear()` runs in `elif self._force_rearm_queue:` when no replacement exists.
  - `bfv/logic_auditor.py`: requires `bool(your_offer)` and `not any(d.is_retained for d in your_offer)` in `BELI_CHECKSUM_AUDIT`, and tolerates `$0` vs inherited base-fruit Beli for `Limiteds`/`Skins`/`Gamepasses` while still flagging real >`$150,000` Beli mismatches.
  - `bfv/overlay.py`: added `resolve_badge_rect()`, draws HUD before fruit badges so `_drawn_hud_rect` is available to `avoid_rects`, fixed `hud_w` overwrite in `_draw_top_hud`, and quantized `trade_rect` to 8px increments in `_draw_trade_calculator_hud` / `_draw_trade_advisor_panel`.
  - `bfv/search_helper.py` & `doctor.py`: `compute_search_plan()` now always outputs the full picker name (`_full_picker_query`) for `Ctrl+V` / `F1` instead of 3..5-char abbreviations.
  - `bfv/advisor.py` & `bfv/account_menu.py`: added `GoalRoadmap` + `TradeAdvisor.build_goal_roadmap()` and the **"🗺️ Goal Roadmap & Daily Profit Plan"** card inside `🎯 Strategy & Behavior` (shows multi-step Beli-safe trades from the active bag to any target item + daily 8h profit estimate + "Set as Live Goal").
  - `bfv/config.py`, `bfv/overlay.py`, & `config.json`: changed trade suggestion swap hotkeys to keyboard digits **`1`..`9`** (`select_1`..`select_9`), gated so bare digits only trigger during a trade (or F2 planner) and never while typing in `+ Search`.
  - `tests/test_runtime_warning_fixes.py`: added unit tests for `select_1..9` and `build_goal_roadmap()` (`Ran 47 tests in 0.035s` -> `OK`).
  - `docs/CRASH_AND_ISSUES_REPORT.md`: updated Section 5 with the completed fixes and live verification checklist.
- **Checks actually run:**
  - `py_compile` across `main.py` and `bfv/*.py`: `PY_COMPILE_OK`
  - `.venv\Scripts\python.exe doctor.py`: `HEALTHY (2 warning(s), 0 failures)` (warnings are historical entries in `logs/errors.jsonl` and `logs/logic_audit.jsonl`)
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v`: `Ran 45 tests in 0.036s` -> `OK`
- **Next (needs live Roblox session):** Visually verify in a live Roblox trade that `ACTIVE_QUEUE_BLOCKED_REARM`, `BELI_SLOT_CHECKSUM_MISMATCH`, and `LAYOUT_OVERLAP` no longer trigger, and verify the 4 tabs in `Alt+A`, AI instruction bar, and `🛠️ Debug & Backend`.

---

## Patch 4 & 5 & Hotkeys Customization - 2026-12-13 14:30 Africa/Cairo (+02:00)

- Task: Implemented per-account economy module (`bfv/economy.py`), buy/sell target weighting (`bfv/advisor.py`), account economy UI (`bfv/account_menu.py`), safe attribute initialization in `main.py`, Beli checksum validation, offer retention (`is_retained`), customizable global hotkeys with save/apply live, and a complete test suite under `tests/` with 36 passing tests.
- Changes: `bfv/economy.py`, `bfv/advisor.py`, `bfv/account_menu.py`, `main.py`, `bfv/models.py`, `bfv/overlay.py`, `bfv/config.py`, `doctor.py`, and `tests/*.py`.
- Checks: `.venv\Scripts\python.exe -m unittest discover -s tests -v` passed all 36 tests successfully. `.venv\Scripts\python.exe doctor.py` passed with 0 failures and HEALTHY status. Config JSON syntax validated.
- Next: Ready for Patch 6 or live user verification with custom hotkeys.

- Task: verified F-01/F-02, F-03/F-07, F-04/F-10 and F-11 locally; implemented confirmed items only. `your_live_beli` is currently read; `their_live_beli` remains deferred pending Q-3. Q-2/Q-3/Q-4 and roadmap steps 4/5 remain deferred.
- Changes: `main.py` retains our offer through partial Ready occlusion until a reduced offer is stable for 6 frames, preserves AntiSwap/completion watcher state during opponent-offer uncertainty, resets transient trade state on account switch, and only learns no-space from confirmed toast evidence. `bfv/accounts.py` blocks newest-log fallback when multiple Roblox PIDs are active. `bfv/models.py` recognizes declining/lowering trends. `bfv/config.py` no longer overwrites unreadable or invalid JSON with defaults. `bfv-ai.ps1` excludes private runtime folders, the Gemini bundle, and config.json.
- Files: `main.py`, `bfv/accounts.py`, `bfv/models.py`, `bfv/config.py`, `bfv-ai.ps1`, this handoff, and `gemini_review_txt/patch_1_review.txt`.
- Checks: system `python doctor.py` did not start because NumPy is unavailable in that interpreter. `.venv\Scripts\python.exe doctor.py` succeeded: HEALTHY, 0 failures, 2 warnings from existing diagnostic log checks. No separate tests or live GUI/game session were run. Private log details were not copied.
- Not verified: observe partial Ready behavior and account switching in a safe live session. Saving `main.py` or `bfv/*.py` may cause `live_runner.py` to restart the overlay. Next: send the review file to Gemini, then handle Q-2/Q-3/Q-4 in a separate pass.

---


## External AI logic-review brief ? Done, 2026-12-12 15:56 Africa/Cairo (+02:00)

- **Task:** Prepare a reusable Markdown brief for the user to give Gemini or another external AI for an independent review of BFV logic, accounting, market data, and architecture.
- **File added:** `docs/EXTERNAL_AI_LOGIC_REVIEW.md`. It distinguishes confirmed code behavior from proposed work, summarizes architecture and user-reported scenarios, lists focused review questions, defines privacy constraints, and specifies a report format and copy-ready kickoff prompt.
- **Decisions recorded:** no invented/manual prices; separate trade delta from account P/L and inventory revaluation; baseline old holdings at first reliable inventory scan; market prediction must be evidence-based and labeled uncertain.
- **Checks:** documentation was written as UTF-8. No runtime files inspected, no tests/GUI/game run, and no external AI was contacted.
- **Next:** user can attach this brief and the source repository/docs to Gemini; review its report against code before implementation.

## Per-account economy profile and complete Treasure valuation — In Progress — 2026-12-13 12:45 Africa/Cairo (+02:00)

### Patch 4 — Per-account economy and Buy/Sell Targets (2026-12-13 12:45 Africa/Cairo, +02:00)

- **Task:** Implement per-account economy system (`bfv/economy.py`, `cache/accounts/economy_<uid>.json`) with isolated profiles, baseline capture, and 4-account metrics (current inventory BFV, realized trade P/L, unrealized MTM, market signal summary) without manual price invention.
- **Changes:**
  - Created `bfv/economy.py` with `EconomyProfileStore` class and `compute_account_economy_summary()` function.
  - Economy profiles stored in `cache/accounts/economy_<uid>.json` with `schema_version: 1`, atomic saves via temp file + PID, and automatic fallback for corrupted JSON.
  - Account fields: `overrides` (inherit from `config.json`: `anchor_price_egp`, `usdt_to_egp`, `default_price_mode`, `min_win_pct`, `max_win_pct`, `min_profit_worth`), `targets` (`buy_targets`, `sell_targets`, `upgrade_goal_slug` from live catalog only), `baseline` (captured on first full trusted scan or manual with `estimated_first_scan` flag), `applied_trade_ids` to prevent duplication.
  - `main.py` updated to load and apply active account's economy settings after each context update.
  - `bfv/account_menu.py` updated with new tab/dialog for managing account economy and targets, displaying the 4 metrics separately, and baseline management.
  - `bfv/advisor.py` updated to respect `sell_targets` and `buy_targets` without breaking profit rules or Beli constraints.
  - `doctor.py` updated with smoke tests for `bfv/economy.py` (profile loading, baseline capture, economy summary computation).
  - All changes preserve `bfv/models.py` data contracts and separation of capture/logic/UI.
- **Checks:** Doctor smoke tests passed: economy profile loading, baseline capture, economy summary computation, and all core regressions (Beli limits, picker metadata preservation, search ambiguity, repeated queue counts).
- **Next:** Verify live account switching and target-based trade suggestions in a safe session; no manual prices invented; all account ledgers isolated from `config.json`.



---

## Overlay BFV and cash label font parity — Done, runtime verification pending — 2026-12-12 15:20 Africa/Cairo (+02:00)

- **المهمة:** جعل قيمة الفاكهة بصيغة `M` بنفس نوع وحجم خط أسعار EGP وUSDT ($) على شارات الفواكه داخل اللعبة.
- **التغيير:** سطر EGP / USDT في شارات المخزون والتبادل يستخدم الآن خط `BFV` نفسه (`_font_badge`)، مع الحفاظ على اللون الأخضر للسعر وألوان قيمة الفاكهة. كلا السطرين يتبعان `overlay_font_scale`.
- **الملفات المعدّلة:** `bfv/overlay.py`، `docs/configuration-and-data.md`، وهذا السجل.
- **الفحص الفعلي:** نجح تحليل Python AST لـ`bfv/overlay.py`. لا اختبارات أو `doctor.py` أو تشغيل GUI؛ لم يطلب المستخدم ذلك.
- **غير المتحقق بعد:** المعاينة البصرية داخل اللعبة، خصوصًا عند تصغير البطاقات حيث قد يُختصر نص السعر ليتسع.
- **الخطوة التالية:** التحقق من الشارات داخل اللعبة على بطاقات بأحجام مختلفة؛ لا يلزم تغيير إعداد القائمة.
- **تنبيه التشغيل:** حفظ `bfv/overlay.py` قد يجعل `live_runner.py` يعيد تشغيل الـOverlay.

---

## Font scale: EGP / USDT price section — Done, runtime verification pending — 2026-12-12 15:14 Africa/Cairo (+02:00)

- **المهمة:** إصلاح عناصر قسم أسعار EGP وUSDT ($) في نافذة الأسعار التي لم تكن تتبع حجم خط قائمة `Alt+A`.
- **السبب المؤكد من المصدر:** ملصقات معيار السعر، وملخص جدول الأسعار، ونتيجة التدقيق كانت تفرض `font-size: 12px` داخل تنسيق محلي؛ لذلك لم يكن تغيير الحجم العام في `CashPriceMenuDialog.apply_font_scale()` ظاهرًا عليها.
- **التغيير:** أزيلت أحجام الخط الثابتة من هذه الملصقات الثلاثة، فأصبحت تتبع تنسيق النافذة الديناميكي المبني على `menu_font_scale`. لم يتغير `overlay_font_scale` أو تحكم حجم النص داخل اللعبة.
- **الملفات المعدّلة:** `bfv/account_menu.py`، وهذا السجل.
- **الفحص الفعلي:** نجح تحليل Python AST لـ`bfv/account_menu.py`. لا اختبارات أو `doctor.py` أو تشغيل GUI؛ لم يطلب المستخدم ذلك.
- **غير المتحقق بعد:** تأكيد بصري داخل التطبيق عند تغيير `Menu text size` ثم فتح `📊 All Prices & Deal Audit` ومراجعة ملصقات EGP / USDT ($)، الجدول، ونتيجة التدقيق.
- **الخطوة التالية:** بعد حفظ الملف، افتح/أعد فتح قائمة `Alt+A` ونافذة الأسعار للتحقق بصريًا. حفظ ملف `bfv/*.py` قد يجعل `live_runner.py` يعيد تشغيل الـOverlay.

---

- **تاريخ آخر تحديث:** `2026-12-07`
- **الهدف الحالي:** توثيق معمارية المشروع ومسارات تنفيذه الفعلية، وتسجيل مراجعة صادقة ومطابقة للكود الحالي لكل المتطلبات السابقة والمشكلات الثلاث ذات الأولوية العالية، دون تعديل ملفات Python أو إيقاف التطبيق أو تشغيل الاختبارات.
- **حالة Git / GitHub:** المجلد الحالي **ليس مستودع Git** (لا يوجد مجلد `.git` ولا `remote`). بالتالي لا يوجد `commit` أو `PR` أو أرقام `Issues` حقيقية؛ يعمل هذا الملف مع [`docs/WORK_ITEM_TEMPLATE.md`](WORK_ITEM_TEMPLATE.md) كسجل تسليم محلي بأسلوب شبيه بـ GitHub PR.
- **منهج الفحص في هذا التحديث:** استُخدمت أداة **Context Mode** (`ctx_stats` و`ctx_search`) متبوعة بقراءة مقاطع محددة من ملفات المصدر (`main.py`, `live_runner.py`, `doctor.py`, `train_ml.py`, `bfv/*.py`, `bfv-ai.ps1`) وملفات التوثيق فقط، مع التزام كامل بعدم قراءة أو فهرسة `cache/` و`logs/` و`debug_frames/` و`screenshots/` و`.venv/` و`config.json`.

---

## 1. ملخص التسليم الحالي (بأسلوب PR محلي)

### ما اكتمل في مهمة التوثيق الحالية
- إنشاء [`docs/project-guide.md`](project-guide.md) كمرجع شامل للمطوّر والمساعد القادم يربط الوحدات بمسارات التنفيذ والعقود المشتركة في الكود.
- إنشاء سجل الحالة [`docs/AGENT_HANDOFF.md`](AGENT_HANDOFF.md) وقالب المهام [`docs/WORK_ITEM_TEMPLATE.md`](WORK_ITEM_TEMPLATE.md).
- تحديث [`AGENTS.md`](../AGENTS.md) لإلزام أي مساعد قادم بقراءة `docs/AGENT_HANDOFF.md` قبل البدء وتحديثه عند الانتهاء أو التوقف.
- تحديث [`README.md`](../README.md) لإضافة روابط مباشرة إلى الدليل العملي وسجل التسليم وقالب المهام، وتصحيح وصف [`bfv/logic_auditor.py`](../bfv/logic_auditor.py) و[`bfv/sandbox_browser.py`](../bfv/sandbox_browser.py) في [`docs/modules.md`](modules.md) ليطابق سلوك الشيفرة الفعلي.

### ما كان جاريًا في الكود قبل مهمة التوثيق وتوقّف الآن (ولماذا توقّف)
وفق سجل الجلسة ومطابقة الشيفرة الحالية على القرص، شهدت الجلسة قبل طلب التوثيق تعديلات في `bfv/scraper.py` و`bfv/advisor.py` و`bfv/logic_auditor.py` و`bfv/models.py` و`bfv/detector.py` و`bfv/trade_ledger.py` و`bfv/search_helper.py` و`main.py` و`doctor.py` لمعالجة شكاوى التبادل الحي (تعتيم `Ready!`، خصم المخزون، فحص فرق `Beli`، واختصارات البحث).
- **سبب التوقف عن تعديل الكود الآن:** طلب المستخدم صراحةً تنفيذ مراجعة وتوثيق وتسليم فقط دون تعديل منطق التطبيق أو تشغيل `doctor.py`، وحتى لا يفعّل `live_runner.py` إعادة تشغيل للـOverlay أثناء عمله.
- **نتيجة الفحص الثابت للكود الحالي:** رغم وجود محاولات المعالجة أعلاه في الكود، كشف الفحص الساكن للشيفرة عن **ثغرة مؤكدة تمنع عمل إحدى الإضافات الجديدة** (`DetectionStabilizer.update` يسقط حقلَي `picker_empty_results` و`picker_query_text`) إضافةً إلى فجوات محددة في القضايا الثلاث ذات الأولوية العالية مفصّلة في القسم 3 أدناه.

### ملخص الملفات المتأثرة
| الملف | نوع التغيير في مهمة التوثيق | ملاحظة عن حالة الكود على القرص |
|---|---|---|
| [`docs/project-guide.md`](project-guide.md) | **جديد** | الدليل المرجعي لفهم المعمارية والوحدات والعقود والديون التقنية. |
| [`docs/AGENT_HANDOFF.md`](AGENT_HANDOFF.md) | **جديد** | سجل الحالة الحالي، القضايا ذات الأولوية `P0`، ومصفوفة المتطلبات. |
| [`docs/WORK_ITEM_TEMPLATE.md`](WORK_ITEM_TEMPLATE.md) | **جديد** | قالب موحّد لتذاكر العمل المحلية شبيه بـ GitHub Issues. |
| [`AGENTS.md`](../AGENTS.md) | **محدّث** | إضافة قاعدة قراءة وتحديث `docs/AGENT_HANDOFF.md`. |
| [`README.md`](../README.md) | **محدّث** | إضافة روابط التوثيق والتسليم تحت قسم «ابدأ من هنا». |
| [`docs/modules.md`](modules.md) | **محدّث (تصحيح محدود)** | توضيح دور `logic_auditor.py` كحارس نشط ودور `sandbox_browser.py` كمشغّل افتراضي داخل قائمة الحسابات. |
| [`main.py`](../main.py), `bfv/*.py`, [`doctor.py`](../doctor.py) | **لم تُعدَّل في مهمة التوثيق** | تحتوي تعديلات سابقة من الجلسة تحتاج مراجعة/استكمال وفق البنود `P0-1` إلى `P0-3`. |

---

## 2. القرارات المهمة وأسبابها

1. **فصل الشات العام عن خانة `+ Search` داخل نافذة التبادل:** إعداد `chat_enabled=false` في [`bfv/config.py`](../bfv/config.py) (`L30`) يعطّل فقط اقتراحات مراسلة الطرف الآخر (`direction="ask_them"`) في [`bfv/advisor.py`](../bfv/advisor.py)، ولا يعطّل أبدًا استخدام خانة `+ Search` داخل التبادل أو طابور `Ctrl+V` / `F1`.
2. **أقصى أتمتة في التفكير والاختيار مع إبقاء الحساب والقرار النهائي بيد المستخدم:** وضع `ai_autopilot=true` يسمح لـ [`main.py`](../main.py) بتجهيز الاقتراح الأول في الحافظة وتخطي العناصر المتعثرة وإعادة التسليح تلقائيًا، لكن **اختيار الحساب يظل يدويًا بالكامل** (تُعرض مقارنات الحسابات في `check_cross_account_rescue` كاقتراح نصي فقط)، ولا ينفّذ التطبيق أي نقرات ماوس أو قبول صفقة آليًا داخل Roblox.
3. **لا خصم من المخزون إلا بدليل اكتمال، ولا استبعاد دائم بسبب `No Space`:**
   - امتلاء سعة المستلم (`Receiver cannot receive ...`) يقيّد العنصر داخل جلسة التبادل الجارية فقط (`_trade_blocked_slugs` / `_trade_max_slug_qty` في `main.py`) ويُصفّر فور إغلاق نافذة التبادل.
   - تحديث ملف المخزون الدائم عبر `TradeLedger.record_trade` مشروط في [`bfv/trade_ledger.py`](../bfv/trade_ledger.py) (`TradeCompletionTracker`) برصد رسالة `"Trade completed!"` (أو ضغط المستخدم `Alt+S`) وليس بمجرد إغلاق النافذة أو ضغط `Ready!`.
4. **عزل الجلسات والخصوصية:** لا يقرأ الكود كوكيز المتصفح أو رموز التوثيق؛ يربط [`bfv/accounts.py`](../bfv/accounts.py) نافذة اللعبة بمعرّف ملفها المحلي فقط لعزل المخزون والسجل، وتُعامل جميع مجلدات `cache/` و`logs/` و`debug_frames/` و`screenshots/` كبيانات تشغيل خاصة محظور تضمينها في التوثيق أو سياق الذكاء الاصطناعي.
5. **تجنّب تعديل ملفات Python أثناء مهام التوثيق:** لأن [`live_runner.py`](../live_runner.py) يراقب `main.py` و`bfv/*.py` ويعيد تشغيل الـOverlay تلقائيًا خلال ~1 ثانية من أي تعديل ناجح التصريف.

---

## 3. المشكلات الحديثة ذات الأولوية القصوى (`P0`)

هذه القضايا الثلاث هي أعلى الأولويات للمساعد التالي بناءً على بلاغات المستخدم وفحص الكود الحالي:

### `P0-1` — اختفاء أو عدم ظهور قيمة الطرف الآخر عند ضغطه موافق (`Ready!`)
- **بلاغ المستخدم:** عند ضغط الطرف المقابل على موافق (`Ready!`)، قد تختفي قيمة فاكهته في لحظة اتخاذ القرار مما يعرّض المستخدم لقبول صفقة خاسرة دون رؤية القيمة.
- **المسار المسؤول في الكود:**
  - [`bfv/detector.py`](../bfv/detector.py): `_check_ready_strip` (`L1516-L1569`)، `_prepare_trade_slot` (`L1376-L1408`)، `_analyze_trade_window` (`L1904-L1909`)، `DetectionStabilizer.update` (`L2355-L2582`).
  - [`main.py`](../main.py): بناء `your_offer` و`their_offer` (`L958-L980`) وتقييم `AntiSwapGuard` (`L1122-L1132`).
  - [`bfv/overlay.py`](../bfv/overlay.py): رسم شارات البطاقات الفردية `paintEvent` / `_draw_fruit_badge` (`L510-L519`, `L604-L660`) ورسم إجمالي الخصم `THEM:` في `_draw_trade_calculator_hud` (`L866-L900`).
- **ما يثبته الكود الحالي (الأسباب الجذرية المؤكدة والمتبقية):**
  1. **اعتماد فك التعتيم على `side_is_ready`:** عندما يضغط لاعب `Accept`، تعتّم اللعبة خاناته؛ الدالة `_prepare_trade_slot` لا تحاول تفتيح الخانة إلا إذا كانت `side_ready=True`. إذا تأخر `_check_ready_strip` لإطار واحد (مثل انشغال قفل `_ocr_lock` بخيط آخر مع نسبة خضراء حدّية `< 0.022`)، ترفض `_is_occupied_trade_slot` البطاقة المعتمة (`center_v < 95` أو `top_bar V < 90`) فتسقط من الكشف.
  2. **حماية القوائم الفارغة فقط لا السقوط الجزئي:** في [`main.py`](../main.py) (`L975-L977`)، الشرط `if their_ready and not their_offer and self._last_their_offer:` لا يستعيد عرض الخصم إلا إذا أصبحت `their_offer` **فارغة تمامًا (`0` عناصر)**. إذا كان الخصم يعرض فاكهتين أو أكثر وحجب رقم العد التنازلي الكبير (`10..1`) في منتصف النافذة إحدى الخانات القريبة من المنتصف، تبقى `their_offer` غير فارغة فينخفض `their_total` بصمت بمقدار الفاكهة المحجوبة!
  3. **انفصال `their_offer` عن `analysis.detections` في الرسم وغياب حالة «غير مؤكدة»:** حتى عندما يحتفظ `main.py` بـ `_last_their_offer` لحساب `trade_verdict`، فإنه لا يحدّث `analysis.detections` ولا يضع علامة عدم يقين؛ لذا تختفي شارة السعر المرسومة فوق بطاقة الخصم في `bfv/overlay.py:510-518`، أو بالعكس قد تُعرض قيمة محتفَظ بها من إطار سابق وكأنها قراءة حية مؤكدة دون تنبيه بصري.
- **معيار القبول المطلوب:**
  - لا تُعرض قيمة قديمة كأنها قراءة حية مؤكدة بصمت.
  - عند تحوّل `their_ready` إلى `True` (أو أثناء العد التنازلي)، إما أن تُقرأ جميع الخانات المعتمة بثقة، أو يُحتفظ بآخر عرض صالح للخصم (لكل خانة لا للقائمة الفارغة فقط) مع وسم واضح في الواجهة مثل `[LOCKED / غير مؤكدة جزئيًا]` فوق الإجمالي والبطاقة، وألا توحي الواجهة أبدًا بأن الصفقة رابحة/آمنة عند نقص قراءة أي خانة مشغولة لدى الخصم.

---

### `P0-2` — بقاء عنصر منتهٍ من المخزون في الاقتراحات / توصية غير مناسبة للموافقة
- **بلاغ المستخدم:** استمر عنصر استُنفد من المخزون بالظهور ضمن الاقتراحات، كما ظهرت توصية لم تكن صالحة لضغط زر الموافقة (`Accept`).
- **المسار المسؤول في الكود:**
  - [`bfv/detector.py`](../bfv/detector.py): فحص البحث الفارغ في `_analyze_trade_window` (`L1840-L1899`) وإعادة بناء `FrameAnalysis` في `DetectionStabilizer.update` (`L2566-L2582`).
  - [`main.py`](../main.py): مزامنة البحث الفارغ (`L984-L1020`)، تتبع إغلاق التبادل ورسالة الاكتمال (`L787-L828`, `L1150-L1176`)، وتمرير المخزون الكامل `reconcile_full_sweep` (`L875-L891`).
  - [`bfv/advisor.py`](../bfv/advisor.py): `InventoryTracker` (`L322-L499`)، `_beli_limit_for_items` و`compute_beli_diff_pct` (`L40-L75`)، `_select_diverse_patterns` (`L680-L692`)، `_find_best_win_candidates` (`L1230-L1335`)، و`advise` (`L1830-L1920`).
  - [`bfv/logic_auditor.py`](../bfv/logic_auditor.py): `audit_trade_tick` (`L182-L265`).
- **ما يثبته الكود الحالي (الأسباب الجذرية المؤكدة والمتبقية):**
  1. **عطل برمجي مؤكد في `DetectionStabilizer.update` ([`bfv/detector.py`](../bfv/detector.py) `L2566-L2582`):** يعيد `DetectionStabilizer.update` إنشاء كائن `FrameAnalysis` جديد لكنه **ينسى تمرير** `picker_empty_results=raw.picker_empty_results` و`picker_query_text=raw.picker_query_text`. وبما أن `main.py` يقرأ دائمًا مخرج `self.stabilizer.update(...)` (`main.py:701`)، فإن شرط التنظيف الذاتي عند ظهور بحث فارغ (`if analysis.picker_empty_results:` في `main.py:984`) **لا يتفعّل أبدًا في التشغيل الحي**!
  2. **حدود مصدر حقيقة المخزون:** يعتمد `InventoryTracker` على ملف محلي محفوظ، ولا يعرف بنفاد فاكهة إلا إذا: (أ) التقط `detect_trade_outcome_toast` رسالة `"Trade completed!"` بنجاح بعد انتهاء العد التنازلي، أو (ب) ضغط المستخدم `Alt+S`، أو (ج) فتح `Items -> TREASURE` ومرّر القائمة كاملة من أعلى لأسفل (`>= 8` أنواع)، أو (د) بحث عن الفاكهة داخل `+ Search` (بعد إصلاح العطل رقم 1 أعلاه). إذا فُقدت رسالة `"Trade completed!"` أو استُهلكت الفاكهة خارج التبادل، يظل العدد القديم في المخزون.
  3. **صلاحية الموافقة (`Beli` مقابل `BFV`) وتبدّل الخانات:** يرفض الكود الحالي في `_select_diverse_patterns` (`bfv/advisor.py:684-688`) و`LogicAuditor` (`bfv/logic_auditor.py:197-209`) الأنماط التي لا تحقق `beli_ok`، لكن `_beli_limit_for_items` (`bfv/advisor.py:40-49`) يفترض حاليًا أن **أي** عنصر `Limiteds` أو `Gamepasses` يرفع سقف فرق `Beli` إلى `100%` (بعد أن كان الكود الأقدم يفترض `90%` لسكن واحد كما يظهر أثره في نص اختبار `doctor.py:313`). هذا الافتراض يحتاج تحققًا حيًا داخل اللعبة لكل فئات العناصر الخاصة حتى لا يُقترح عرض تقفله اللعبة عند `90%` أو `40%`.
- **معيار القبول المطلوب:**
  - تمرير جميع حقول `FrameAnalysis` عبر `DetectionStabilizer.update` دون إسقاط، والتحقق من أن ظهور نتيجة بحث فارغة لعنصر مبحوث عنه يصفّر/يحدّث كميته المتاحة فورًا ويعيد تسليح الاقتراح والحافظة.
  - عند أي تغيّر في خانات أي من الطرفين أو تغيّر `Ready!`، تُبطَل أو تُعاد مزامنة توصية الحافظة القديمة فورًا بحيث لا تقترح المنظومة كمية غير متاحة ولا تبقي توصية مبنية على عرض قديم أو مخالفة لقفل `Accept` الفعلي في اللعبة.

---

### `P0-3` — بحث `Auto Swap` بالاختصار أو جزء الاسم وترتيب المطابقة والالتباس
- **بلاغ المستخدم:** البحث في نظام التبديل الآلي (`Auto Swap`) عند استخدام الاسم يظهر في اللعبة مرتبًا حسب القيمة نفسها وتظهر الفواكه/العناصر الأعلى قيمة التي تتشابه في الاسم قبل الفاكهة المطلوبة؛ والمطلوب تطوير طريقة البحث بالاختصار/الاسم بحيث تعطي الأولوية للتطابق الدقيق ثم البادئة/الاختصار مع إظهار الالتباس بدل اختيار نتيجة خاطئة.
- **المسار المسؤول في الكود:**
  - [`bfv/search_helper.py`](../bfv/search_helper.py): `compute_search_plan` و`search_query_for_item` (`L105-L228`)، و`TradeFillQueue.activate` / `snapshot` (`L355-L420`, `L780-L820`).
  - [`bfv/detector.py`](../bfv/detector.py): `_match_text_to_item` (`L822-L850`) لمطابقة نصوص OCR والأسماء مع الكتالوج.
  - [`bfv/scraper.py`](../bfv/scraper.py): `_build_aliases` (`L89-L108`).
- **ما يثبته الكود الحالي (الأسباب الجذرية المؤكدة والمتبقية):**
  1. **سلوك `compute_search_plan` مع واجهة بحث Roblox:** خانة `+ Search` داخل اللعبة نفسها تطابق أي جزء نصي (`substring`) ثم ترتّب البطاقات المطابقة تنازليًا حسب القيمة/الندرة داخل اللعبة. الدالة الحالية `compute_search_plan` (`bfv/search_helper.py:125-218`) تفضّل توليد مقطع من **3 أحرف** (`len_pen = abs(len(sub) - 3)`) وتقيس التصادمات أولًا على `owned_stock` المحفوظ فقط:
     - إذا كان `owned_stock` غير محدّث بالكامل (مثل امتلاك المستخدم سكنًا أو فاكهة أعلى قيمة غير مسجلة في `owned_stock`)، يختار الكود اختصارًا قصيرًا من 3 أحرف (مثل `"lig"` أو `"por"` أو `"pai"` أو `"dia"`) فتظهر العناصر الأعلى قيمة قبل الفاكهة المطلوبة **دون** ظهور `collision_hint`!
     - عندما يكون اسم الفاكهة الأساسي محتوىً بالكامل داخل اسم عنصر أعلى قيمة (مثل `Light` داخل `Lightning` و`Green Lightning` و`Starlight`، أو `Gas` داخل `Hellfire (Gas)`، أو `Spirit` داخل `Super Spirit Pain`)، لا يستطيع أي substring نصي وحده منع واجهة Roblox من إظهار العنصر الأعلى أولًا؛ لذا يجب كشف هذا الالتباس صراحةً (سواء من الكتالوج أو المخزون) وتوضيح رقم/موضع البطاقة أو تجنّب الإيحاء بأن البطاقة `#1` هي الهدف دائمًا (`bfv/search_helper.py:884` يكتب `"Click tile #1"` متى كان `collision_hint` فارغًا!).
  2. **ترتيب المطابقة النصية داخل Python (`_match_text_to_item` في `bfv/detector.py:822-L850`):** ينفّذ حاليًا تطابقًا حرفيًا في `_alias_map` ثم يقفز مباشرة إلى `rapidfuzz.process.extractOne` بعتبة `74.0` دون ترتيب صريح لـ (تطابق كامل ← بادئة/اختصار/اسم بديل ← تشابه تقريبي) ودون فحص هامش الفرق مع ثاني أقرب نتيجة لكشف الالتباس، ولا توجد دالة بحث/استعلام موحّدة في الكتالوج تطبّق هذه الأولويات.
- **معيار القبول المطلوب:**
  - في أي مطابقة نصية/بحث داخل الكود: الأولوية الصارمة هي **(1) التطابق الكامل، ثم (2) البادئة / الاختصار المميّز / الاسم البديل، ثم (3) التشابه التقريبي**، دون استخدام قيمة العنصر كمعيار صلة نصية، ومع كشف الالتباس عند تقارب أكثر من عنصر بدل اختيار نتيجة خاطئة تلقائيًا.
  - في توليد استعلام `+ Search` لطابور `Auto Swap`: اختيار المقطع الأكثر عزلًا ضد **كامل الكتالوج والمخزون معًا** (وليس الاعتماد على خلو `owned_stock` وحده لإخفاء التحذير)، وعدم عرض توجيه `"Click tile #1"` إذا كان هناك احتمال التباس مع عنصر أعلى قيمة في اللعبة بل إظهار تنبيه التباس واضح باسم وسعر العنصر المقصود.

---

## 4. مصفوفة المتطلبات التاريخية ومطابقتها مع الكود

> **قاعدة قراءة الجداول أدناه:** تم الفصل الصارم بين `Code status` (ما تثبته الشيفرة الساكنة الموجودة حاليًا) و`Runtime status` (حالة التحقق الحي داخل اللعبة — وهي `Not verified` في مهمة التوثيق هذه لعدم تشغيل التطبيق أو الاختبارات أو فحص سجلات/صور التشغيل).

### المحور الأول: الرؤية، OCR، التعرّف على الفواكه، والمخزون
| البند / المتطلب | Code status | Runtime status | الدليل في الكود | ما ينقص / المخاطر | الخطوة التالية ومعيار القبول |
|---|---|---|---|---|---|
| كشف شبكات `Treasure` و`TREASURE TRADE` ودمج Template + ML + OCR | `Implemented` | `Not verified` | [`bfv/detector.py`](../bfv/detector.py) (`analyze_frame`, `_analyze_trade_window`, `_fuse`, `read_card_ocr`, `read_trade_slot_ocr`) و[`bfv/ml_model.py`](../bfv/ml_model.py) | تغيّر DPI أو إضاءة `Ready!`/أرقام العد التنازلي قد يضعف الكشف (`P0-1`). | معالجة حالات الحجب الجزئي وتعتيم `Ready!` مع تمييز القراءات غير المؤكدة. |
| تثبيت النتائج ومنع اهتزاز البطاقات والكميات + ذاكرة البطاقات | `Partial` | `Not verified` | [`bfv/detector.py`](../bfv/detector.py) (`DetectionStabilizer` `L2303-L2582`، و`card_memory.npz` `_cache_lookup`) | **عطل مؤكد:** `DetectionStabilizer.update` يسقط `picker_empty_results` و`picker_query_text` (`L2566-L2582`). كما أن الاحتفاظ المؤقت لـ `grace_frames=4` قد يبقي بطاقة لعدة إطارات بعد سحبها السريع. | إصلاح تمرير حقول `FrameAnalysis` في `DetectionStabilizer.update` وضمان عدم عدّ البطاقات غير المؤكدة كصفقة آمنة. |
| عزل تبويب `Treasure` ومنع خلط عناصر `Wardrobe` أو التبادل مع المخزون | `Implemented` | `Not verified` | [`bfv/detector.py`](../bfv/detector.py) (`detect_items_tab` `L1999+`) و[`main.py`](../main.py) (`L848-L875`: يحفظ فقط عند `active_tab == "treasure"` وبثقة `>= 0.78` من `ocr`/`hybrid`) | إذا لم يفتح المستخدم `Treasure` بعد استهلاك فاكهة خارج التبادل، يبقى المخزون قديمًا. | الحفاظ على شرط `active_tab == "treasure"` وإكمال مسارات التحديث الذاتي (`P0-2`). |
| مصدر حقيقة المخزون وتحديث العدد الفعلي بعد المسح أو النفاد | `Partial` | `Not verified` | [`bfv/advisor.py`](../bfv/advisor.py) (`InventoryTracker`: `update_from_detections`, `apply_completed_trade`, `reconcile_full_sweep`, `sync_item_max_stock`) | المسح الجزئي لـ `Treasure` لا يحذف العناصر الغائبة (حماية مقصودة تتطلب رؤية أعلى وأسفل التمرير و`>= 8` أنواع في `main.py:878`)، ومزامنة البحث الفارغ معطّلة بسبب `DetectionStabilizer`. | إصلاح `DetectionStabilizer` وتزويد المستخدم بمؤشر واضح لعمر آخر مزامنة كاملة للمخزون. |

### المحور الثاني: الحسابات، القيم، منطق الاقتراحات، وسير التبادل
| البند / المتطلب | Code status | Runtime status | الدليل في الكود | ما ينقص / المخاطر | الخطوة التالية ومعيار القبول |
|---|---|---|---|---|---|
| دلالات `YOUR` و`THEM`، حزم 1–4 خانات، واقتراح هدف جزئي (`Target Sniping`) | `Implemented` | `Not verified` | [`bfv/advisor.py`](../bfv/advisor.py) (`evaluate_trade`, `advise`, `_snipe_affordable_targets` `L1480-L1630`) | يعتمد نجاح `TARGET` على دقة المخزون المحفوظ ودقة قواعد `Beli` للهدف المختار. | التحقق من عدم اقتراح هدف يفشل في شرط `Accept` داخل اللعبة. |
| الفصل بين قيمة اللعبة (`Beli`) وقيمة السوق (`BFV`) والطلب/الاتجاه | `Partial` | `Not verified` | [`bfv/scraper.py`](../bfv/scraper.py) (`CANONICAL_FRUIT_BELI` `L38-L86`)، [`bfv/advisor.py`](../bfv/advisor.py) (`_trade_beli_price`, `_beli_limit_for_items`, `compute_beli_diff_pct`)، [`bfv/overlay.py`](../bfv/overlay.py) | `_beli_limit_for_items` يفترض حاليًا سقف `100%` لأي عنصر خاص (`Limiteds`/`Gamepasses`) و`40%` للفواكه الفيزيائية مع `math.ceil`. يحتاج تحققًا حيًا على مختلف فئات الـ Skins لتأكيد عدم وجود حالات `90%` في تحديث اللعبة الحالي. | توثيق القاعدة المؤكدة من اللعبة لكل فئة عناصر خاصة ومنع أي توصية تخالفها (`P0-2`). |
| العروض الافتتاحية من المخزون، وفصل تعطيل الشات (`chat_enabled`) عن `+ Search` | `Implemented` | `Not verified` | [`bfv/config.py`](../bfv/config.py) (`chat_enabled`)، [`bfv/advisor.py`](../bfv/advisor.py) (`_suggest_opening_offers` `L1340+`, `L1705-L1755`) | عند `chat_enabled=false` تختفي توصيات `ask_them` وتستمر العروض الافتتاحية وطابور `+ Search`. | الحفاظ على هذا الفصل كقاعدة تجربة مستخدم ثابتة. |
| أتمتة التفكير (`ai_autopilot`) مع بقاء اختيار الحساب والقبول بيد المستخدم | `Implemented` | `Not verified` | [`main.py`](../main.py) (`ai_autopilot` `L181`, `L1026`, `L1234`, `L1263`)، [`bfv/search_helper.py`](../bfv/search_helper.py) | لا توجد نقرات ماوس آلية أو ضغط `Accept` آلي في الكود، واختيار الحساب يدوي فقط. | الالتزام بعدم إضافة أي نقر آلي داخل اللعبة مستقبلاً. |
| رصد سعة الطرف الآخر (`No Space`) واستبعاد العنصر مؤقتًا لهذا التبادل فقط | `Partial` | `Not verified` | [`bfv/detector.py`](../bfv/detector.py) (`detect_trade_error_toast` `L1750+`)، [`main.py`](../main.py) (`_trade_blocked_slugs`, `_trade_max_slug_qty` `L1002-L1060`)، [`bfv/overlay.py`](../bfv/overlay.py) (`_draw_ctrlv_space_monitor`) | عند `ai_autopilot`، إذا تعثّر دخول عنصر بعد نقرتين لمدة `>= 1.0s` (`main.py:1026`) يفترض الكود امتلاء السعة تلقائيًا حتى لو كان السبب نفاد العنصر من حقيبة المستخدم أو نقرة خاطئة. كما تحتاج حالة الواجهة تمييزًا أوضح بين «لم يُفحص بعد» و«مؤكد دخوله» و«مرفوض للسعة». | التمييز بين رفض السعة الفعلي (برسالة حمراء) وبين نفاد المخزون أو عدم النقر، وعرض الحالة بدقة قبل إعلان الجاهزية. |
| تسلسل `Ctrl+V` / `F1` والتحقق من دخول الفاكهة قبل نسخ التالية (أثناء فتح `+ Search`) | `Partial` | `Not verified` | [`bfv/search_helper.py`](../bfv/search_helper.py) (`TradeFillQueue.sync_with_offer`, `poll_picker_tile_click`)، [`main.py`](../main.py) (`L928-L974`) | يعتمد التحقق أثناء بقاء `+ Search` مفتوحًا على زيادة رقم `Value: $X` المقروء بـ OCR (`your_live_beli`)، وللعناصر ذات `$0 Beli` (مثل Skins) ينتظر مهلة زمنية بعد نقرة الماوس؛ إذا نقر المستخدم بطاقة أعلى قيمة بالخطأ بسبب التباس البحث (`P0-3`) يتغير `Beli` بغير العنصر المتوقع. | ربط التحقق بمطابقة فرق `Beli` المتوقع للعنصر الحالي مع كشف الالتباس في البحث (`P0-3`). |

### المحور الثالث: تسجيل الصفقات والتعلّم من السلوك
| البند / المتطلب | Code status | Runtime status | الدليل في الكود | ما ينقص / المخاطر | الخطوة التالية ومعيار القبول |
|---|---|---|---|---|---|
| التدريب البصري الخلفي (`AutoMLTrainer`) وفحص `Self-Audit` | `Implemented` | `Not verified` | [`bfv/auto_trainer.py`](../bfv/auto_trainer.py)، [`bfv/ml_model.py`](../bfv/ml_model.py)، [`train_ml.py`](../train_ml.py) | **خطر منهجي مؤكد:** `audit_ml_models` يقيّم الدقة على نفس عينات التدريب المحفوظة (وليس Holdout مستقل)، وتسمية العينات المجمعة تعتمد على OCR فقد ترث أخطاءه. | عدم اعتبار أرقام `Self-Audit` دقة تعميم حقيقية، وإضافة تقسيم تحقق مستقل مستقبلاً. |
| شرط تسجيل الصفقة المكتملة ومنع الخصم عند الإلغاء | `Implemented` | `Not verified` | [`bfv/trade_ledger.py`](../bfv/trade_ledger.py) (`TradeCompletionTracker`, `TradeLedger.record_trade`)، [`bfv/detector.py`](../bfv/detector.py) (`detect_trade_outcome_toast`) | يعتمد حصريًا على قراءة `"Trade completed!"` (أو `Alt+S`) ويلغي التسليح عند `"Trade cancelled!"`. لكن إذا سقطت خانة أثناء العد التنازلي قبل التسليح أو فاتت اللقطة النصية، لن تُسجَّل الصفقة (`P0-1`/`P0-2`). | تثبيت قراءة الخانات تحت `Ready!` والتأكد من التقاط شريط النتيجة بعد إغلاق النافذة. |
| التعلّم السلوكي (`TradeBehaviorAI`) وكاشف نفسية المفاوض اللحظي | `Implemented` | `Not verified` | [`bfv/behavior_ai.py`](../bfv/behavior_ai.py) (`TradeBehaviorAI`, `live_opponent_profile`) | نموذج إحصائي بايزي محلي (`cache/trade_behavior_ai.json`) يعدّل تفضيل العروض الرابحة فقط؛ تصنيفات `Eager` / `Calculator Check` / `Flexer` مبنية على قواعد زمنية استرشادية (Heuristics) لا نموذج تعلم عميق. | الإبقاء عليه مقيدًا بصفقات `WIN` فقط ومراجعة عتبات الثواني عند الحاجة. |
| مسجل جلسات التداول (`TradeFlightRecorder`) ورادار العروض المحلي (`Server Meta Radar`) | `Implemented` | `Not verified` | [`bfv/trade_flight_recorder.py`](../bfv/trade_flight_recorder.py) (`max_frames=120`, `max_episodes=500`, `get_server_meta_radar`) | محلي وقابل للإيقاف عبر `record_trade_dataset=false` ومحدود الحجم، لكن اللقطات المحفوظة في `cache/trade_dataset/frames/` تتضمن صورة نافذة التبادل كاملة (بما فيها أسماء اللاعبين الظاهرة على الشاشة)، و`account_label` يُكتب في `episodes.jsonl`. | تنبيه المستخدم إلى أن `cache/trade_dataset/` بيانات محلية خاصة لا تُشارَك خامًا، والنظر لاحقًا في طمس شريط الأسماء عند الحفظ إن رغب المستخدم. |

### المحور الرابع: الحماية، الثبات، التشخيص، والتحديث الحي
| البند / المتطلب | Code status | Runtime status | الدليل في الكود | ما ينقص / المخاطر | الخطوة التالية ومعيار القبول |
|---|---|---|---|---|---|
| درع التحذير عند موافقة الخصم على خسارة (`AntiSwapGuard`) | `Partial` | `Not verified` | [`bfv/trade_ledger.py`](../bfv/trade_ledger.py) (`AntiSwapGuard.update` `L109-L145`)، [`bfv/overlay.py`](../bfv/overlay.py) (`_draw_shield_banner`) | يتفعّل فقط عندما يكون `their_ready=True` والخسارة `>= max(3M, 25% من عرضك)`. إذا اختفت قراءة فاكهة المستخدم أو الخصم عند `Ready!` (`P0-1`) تتأثر دقة الشرط، كما لا يراقب حاليًا سحب فاكهة قبل ضغط `Ready!`. | ربطه بحل `P0-1` وإظهار تحذير أيضًا عند نقص ثقة القراءة أثناء `Ready!`. |
| مدقق المنطق الحي (`LogicAuditor`) وسجل الاستثناءات والصحة (`HealthMonitor`) | `Implemented` | `Not verified` | [`bfv/logic_auditor.py`](../bfv/logic_auditor.py)، [`bfv/diagnostics.py`](../bfv/diagnostics.py)، [`doctor.py`](../doctor.py) | جميع السجلات (`logs/errors.jsonl`, `logs/logic_audit.jsonl`, `trace.log`) محلية ومحدودة بالتدوير (`2–5 MB` و`30` صورة شاذة)؛ **لا تُرسل تلقائيًا** للمساعد وتحتاج مشاركة منقحة يدويًا عند الطلب. | توضيح خطوات تنقية أي مقتطف سجل قبل مشاركته إذا لزم التشخيص. |
| مشرف التحديث الحي (`run.bat` + `live_runner.py`) | `Implemented` | `Not verified` | [`run.bat`](../run.bat)، [`live_runner.py`](../live_runner.py) (`L10-L109`) | يعمل عن طريق إنهاء وإعادة تشغيل عملية `main.py` عند تعديل `main.py` أو `bfv/*.py` (وليس حقن دوال في الذاكرة)، لذا يسبب انقطاعًا قصيرًا (~1–2 ثانية) وتصفير حالة الجلسة الجارية. | تجنّب حفظ تعديلات Python أثناء وجود المستخدم وسط صفقة حية. |

### المحور الخامس: ملفات الحسابات، الواجهة، والصوت
| البند / المتطلب | Code status | Runtime status | الدليل في الكود | ما ينقص / المخاطر | الخطوة التالية ومعيار القبول |
|---|---|---|---|---|---|
| عزل المخزون وسجل الصفقات لكل حساب + مقترح المقارنة بين الحسابات | `Implemented` | `Not verified` | [`bfv/accounts.py`](../bfv/accounts.py) (`RobloxAccountManager`, `analyze_empire`, `check_cross_account_rescue`)، [`main.py`](../main.py) (`L579-L638`) | يكتشف الحساب من عملية النافذة وسجل Roblox المحلي لعزل ملفات `inv_<uid>.json` و`trades_<uid>.jsonl` فقط؛ اختيار الحساب الفعلي يبقى بيد المستخدم. | الحفاظ على عدم التبديل القسري للحساب وعدم تصدير أي معرّفات خارج الجهاز. |
| قائمة التحكم بالحسابات والخيارات (`Alt+A` / `menu.bat`) والمتصفح المعزول | `Implemented` | `Not verified` | [`bfv/account_menu.py`](../bfv/account_menu.py) (`AccountControlMenu`)، [`bfv/sandbox_browser.py`](../bfv/sandbox_browser.py) | تتضمن مربعات تفعيل حية لـ `AI Autopilot`, `Alt+A`, `Smart Audio`, `Flight Recorder`, `Chat Ask`, `Diagnostic Trace` وتكتبها في `config.json` مع تفعيل `_check_config_hot_reload`. تحتفظ `cache/browser_sessions/` بملفات متصفح محلية خاصة لا يجوز لمسها. | عدم تعديل أو قراءة `cache/browser_sessions/` مطلقًا. |
| النبضات الصوتية الهادئة القابلة للإيقاف (`SmartAudioCue`) | `Implemented` | `Not verified` | [`bfv/smart_audio.py`](../bfv/smart_audio.py) (`SmartAudioCue`، مطال ~`10%–17%`)، [`bfv/config.py`](../bfv/config.py) (`smart_audio_enabled`) | تعمل على 3 أحداث فقط (`win_ready`, `no_space`, `scam_alert`) مع فترات تهدئة لمنع الإزعاج، وقابلة للإيقاف الفوري من `config.json` أو `Alt+A`. | الإبقاء على الصوت اختياريًا ومنخفض المطال. |

---

## 5. مطابقة خارطة المراحل القديمة (`Legacy Roadmap`)

| المرحلة القديمة | Code status | Runtime status | مرجع الكود الحالي | ملاحظات التحقق والحدود |
|---|---|---|---|---|
| **Phase 1A — Anti-Swap / Accept Shield** | `Partial` | `Not verified` | [`bfv/trade_ledger.py`](../bfv/trade_ledger.py) (`AntiSwapGuard` `L100-L145`) | يرصد حاليًا حالة `their_ready=True` على صفقة خاسرة بفارق كبير؛ لا يرصد سحب عنصر قبل `Ready!` ويتأثر بـ `P0-1`. |
| **Phase 1B — Trade Ledger** | `Implemented` | `Not verified` | [`bfv/trade_ledger.py`](../bfv/trade_ledger.py) (`TradeLedger`, `quota_status`) | يحسب الصفقات المسجلة وصافي الربح اليومي؛ حد `max_trades_8h` (افتراضيًا `5` في `8` ساعات) هو إعداد محلي قابل للتغيير في `config.json` وليس قفلًا مقروءًا من خادم اللعبة. |
| **Phase 1C — Inventory Sync** | `Partial` | `Not verified` | [`bfv/trade_ledger.py`](../bfv/trade_ledger.py) (`TradeCompletionTracker`) و[`bfv/advisor.py`](../bfv/advisor.py) (`apply_completed_trade`, `sync_item_max_stock`) | الخصم بعد `"Trade completed!"` موجود، لكن التنظيف الذاتي عند البحث الفارغ معطّل بسبب إسقاط الحقول في `DetectionStabilizer.update` (`P0-2`). |
| **Phase 2A — حد أدنى للمكسب (`min_profit_worth`)** | `Implemented` | `Not verified` | [`bfv/config.py`](../bfv/config.py) (`L33`)، [`bfv/advisor.py`](../bfv/advisor.py) (`worth_warning` `L1950-L1958`) | يظهر كتحذير استرشادي (`LOW PROFIT ...`) ولا يحجب الاقتراحات أو يفرض القرار. |
| **Phase 2B — Trade Ladder (`F2`)** | `Implemented` | `Not verified` | [`bfv/advisor.py`](../bfv/advisor.py) (`suggest_trade_ladder` `L1060+`, `build_upgrade_planner_advice`)، [`main.py`](../main.py) (`_toggle_upgrade_planner` على `F2`) | يعرض خطة ترقية متعددة الخطوات خارج التبادل عند ضغط `F2`. |
| **Phase 3A — قراءة `Ready` / `Value`** | `Partial` | `Not verified` | [`bfv/detector.py`](../bfv/detector.py) (`_check_ready_strip`, `_read_live_beli_strip`)، [`bfv/logic_auditor.py`](../bfv/logic_auditor.py) (`BELI_SLOT_CHECKSUM_MISMATCH`) | يقرأ `Ready!` وشريط `Value: $X` الأيسر، لكن لا يقرأ شريط `Value: $X` الأيمن للخصم كتحقق رديف عند تعتيم `Ready!`، ولا يعرض درجة عدم يقين على الواجهة (`P0-1`). |
| **Phase 3B — مزامنة `Treasure` الكاملة** | `Implemented` | `Not verified` | [`bfv/detector.py`](../bfv/detector.py) (`_detect_treasure_scroll_pos`)، [`main.py`](../main.py) (`L848-L891`)، [`bfv/advisor.py`](../bfv/advisor.py) (`reconcile_full_sweep`) | لا تحذف العناصر الغائبة إلا بعد رصد أعلى التمرير وأسفله مع `>= 8` أنواع فواكه في زيارة واحدة لمنع مسح المخزون بالخطأ. |
| **`No-Chat Pro`** | `Needs clarification` | `Not verified` | [`bfv/advisor.py`](../bfv/advisor.py) (`chat_enabled=False`, `_suggest_opening_offers`) | العنوان قديم بدون مواصفات منفصلة؛ إن كان المقصود العمل الكامل بدون شات (عروض افتتاحية + بحث `Ctrl+V` + تخطي السعة) فهو مغطى جزئيًا تحت إعداد `chat_enabled=false`، ويحتاج تأكيد المستخدم إن كان يقصد سلوكًا إضافيًا. |
| **`Vision/Speed`** | `Needs clarification` | `Not verified` | [`bfv/capture.py`](../bfv/capture.py) (`DXCam`/`MSS`)، [`main.py`](../main.py) (`quick_diff`, adaptive FPS) | عنوان عام بدون معيار قبول رقمي محدد؛ توجد تحسينات تخطي إطارات وكاش OCR ومصنّفات خطية، وأي هدف أداء محدد يحتاج تعريفًا من المستخدم. |

---

## 6. مواقع مقترحة لتعليقات كود عالية القيمة لاحقًا

*(لم تُعدَّل ملفات Python في هذه المهمة التوثيقية لتفادي إعادة تشغيل `live_runner.py`؛ يُنصح بإضافة التعليقات المركّزة التالية أثناء تنفيذ الإصلاحات القادمة):*

1. **[`bfv/detector.py`](../bfv/detector.py) — `DetectionStabilizer.update` (`L2566`):** تعليق عقدي يوضح وجوب تمرير **كل** حقول `FrameAnalysis` من `raw` (أو استخدام `dataclasses.replace(raw, ...)`) حتى لا تُسقط الحقول المضافة حديثًا بصمت.
2. **[`main.py`](../main.py) — تجميع `your_offer` و`their_offer` داخل `effective_trade` (`L955-L982`):** تعليق يشرح الفارق بين `analysis.detections` (المستخدمة لرسم الشارات فوق الخانات في `overlay.py`) وبين قوائم التقييم (`your_offer` / `their_offer`)، ومتى يُسمح بالاحتفاظ بقراءة سابقة أثناء قفل `Ready!`.
3. **[`bfv/advisor.py`](../bfv/advisor.py) — `_beli_limit_for_items` و`compute_beli_diff_pct` (`L40-L75`):** تعليق يوثّق مصدر قاعدة تقريب `math.ceil` وحدود العناصر الخاصة (`40%` مقابل `100%` أو `90%`) حتى لا يخلط مطوّر قادم بين سعر `Beli` داخل اللعبة وقيمة `BFV` السوقية.
4. **[`bfv/search_helper.py`](../bfv/search_helper.py) — `compute_search_plan` (`L125`):** تعليق يشرح أن ترتيب نتائج `+ Search` داخل Roblox يتم حسب قيمة/ندرة اللعبة لا حسب أقرب تطابق نصي، ولماذا لا تكفي مقاطع 3 أحرف وحدها عندما يكون اسم الفاكهة بادئة كاملة لاسم عنصر أغلى.

---

## 7. ما تم التحقق منه فعليًا وما بقي غير مؤكد

### تم التحقق منه فعليًا (من الشيفرة الساكنة والوثائق فقط)
- هيكل المشروع الكامل، نقاط الدخول (`run.bat`, `live_runner.py`, `main.py`, `menu.bat`, `doctor.py`, `train_ml.py`)، وعقود البيانات في `bfv/models.py` و`bfv/overlay.py`.
- عدم وجود مستودع Git محلي (`.git` غير موجود).
- سلوك `live_runner.py` في مراقبة `main.py` و`bfv/*.py` فقط وإعادة تشغيل العملية عبر `taskkill /T /F`.
- سلوك `bfv-ai.ps1` وعدم استبعاده لـ `cache/` و`logs/` و`config.json` عند الإرسال إلى Ollama المحلي، مقابل حماية `.clineignore` و`AGENTS.md`.
- وجود العطل البرمجي المؤكد في `DetectionStabilizer.update` (`bfv/detector.py:2566-2582`) والفجوات المنطقية المحددة في `P0-1` و`P0-2` و`P0-3`.

### لم يتم التحقق منه في هذه المهمة (قيود متعمّدة)
- **لم يُشغَّل `doctor.py` ولا أي اختبارات أو أوامر تشغيل للتطبيق** التزامًا بتعليمات المشروع وطلب المستخدم.
- **لم تُفحص أي ملفات بيانات تشغيل خاصة** (`cache/`, `logs/`, `debug_frames/`, `screenshots/`, `config.json`)، وبالتالي فإن حالة المخزون الفعلي وأرقام دقة النماذج وزمن الإطارات الحي على جهاز المستخدم حالياً غير متحقق منها ضمن هذه المراجعة.
- **قاعدة اللعبة الدقيقة لسقف فرق `Beli` مع سكن واحد مقابل أكثر من سكن:** الكود الحالي يطبّق `100%` لأي عنصر خاص؛ التأكد مما إذا كانت هناك عناصر `Limiteds` غير مستردة تلقائيًا تخضع لسقف `90%` يحتاج تأكيدًا حيًا من واجهة التبادل داخل اللعبة.

---

## 8. أسئلة أو معلومات قد تُطلب من المستخدم لاحقًا

1. **قاعدة العناصر الخاصة في نافذة التبادل:** هل جميع الـ Skins القابلة للتداول حاليًا في حساباتك تظهر معها عبارة `Max. 100% - Special items are auto-redeemed`، أم لا تزال توجد عناصر محددة يظهر معها `Max. 90%`؟
2. **تفضيل سلوك البحث عند الالتباس الحتمي (مثل `Light` مع `Lightning`، أو `Gas` مع `Hellfire (Gas)`):** عندما لا يمكن لأي نص بحث إخفاء السكن الأعلى قيمة في واجهة Roblox، هل تفضّل عرض رقم الخانة المستهدفة بوضوح في بطاقة `Ctrl+V` (مثل `اضغط البطاقة #2: Light`)، أم إعطاء أولوية في المستشار لفواكه بديلة خالية من الالتباس متى تساوى الربح؟

---

## 9. الخطوة التالية الدقيقة للمساعد القادم

**المهمة المقترحة للبدء الفوري:** تنفيذ حزمة إصلاح مركّزة للقضيتين **`P0-2` (إصلاح إسقاط الحقول في `DetectionStabilizer.update`)** و**`P0-1` (حماية وثبات قراءة وظهور قيم الطرفين عند `Ready!` والعد التنازلي مع وسم عدم اليقين)**، تليها **`P0-3` (تحسين مطابقة وترتيب اختصارات البحث وكشف الالتباس)**.

### خطوات التنفيذ المحددة للمساعد القادم
1. **قبل لمس أي ملف `.py`:** المستخدم أذن صراحةً بمتابعة التعديلات حتى أثناء تشغيل البرنامج. احفظ أن `main.py` أو `bfv/*.py` قد يعيد تشغيل الـOverlay عبر `live_runner.py`، ونبّه المستخدم لذلك؛ إن كان داخل صفقة حية، يمكن تأجيل الحفظ كإجراء عملي لتجنب المقاطعة، ولا تطلب تأكيدًا جديدًا لمجرد أن التطبيق مفتوح.
2. في [`bfv/detector.py`](../bfv/detector.py) (`DetectionStabilizer.update` `L2566-L2582`): استخدم `dataclasses.replace(raw, detections=stable_dets, active_tab=eff_tab, trade_split_x=eff_split_x, trade_box=eff_trade_box)` بحيث تنتقل `picker_empty_results` و`picker_query_text` وأي حقول مستقبلية تلقائيًا دون سقوط.
3. في [`bfv/detector.py`](../bfv/detector.py) و[`main.py`](../main.py) و[`bfv/overlay.py`](../bfv/overlay.py) (`P0-1`):
   - اسمح لـ `_prepare_trade_slot` بفحص البطاقات المعتمة ذات الشريط العلوي المشبّع حتى لو تأخر شريط `Ready!` لإطار واحد، واقرأ شريط `Value: $X` الأيمن للخصم كتحقق رديف (`their_live_beli`) على غرار الأيسر.
   - عند `their_ready=True` (أو أثناء العد التنازلي)، احتفظ بالبطاقات على مستوى **كل خانة** من آخر عرض مؤكد إذا حجبها رقم العد التنازلي، وأعد إظهار شاراتها في الرسم مع علامة واضحة `[LOCKED / قراءة محتفظ بها]` بدل إخفاء القيمة أو عرضها بصمت، وامنع إظهار إشارة أمان زائفة إذا تعذّر التحقق من تطابق `Beli`.
4. في [`bfv/search_helper.py`](../bfv/search_helper.py) و[`bfv/detector.py`](../bfv/detector.py) (`P0-3`): طبّق ترتيب الأولوية النصية (تطابق كامل ← بادئة/اختصار/اسم بديل ← تشابه تقريبي مع كشف الالتباس)، ولا تعرض `"Click tile #1"` عند وجود أي عنصر أعلى قيمة في الكتالوج يطابق نص البحث إلا إذا ثبت خلو الحقيبة منه بعد مسح كامل.
5. اطلب إذن المستخدم لتشغيل `python doctor.py` للتحقق بعد الانتهاء، ثم حدّث هذا الملف (`docs/AGENT_HANDOFF.md`).

---

## 10. السجل التاريخي الموجز

- **`2026-12-07` (تحديث التوثيق والتسليم الحالي):** مراجعة شاملة للكود والوثائق باستخدام Context Mode دون تعديل منطق التطبيق أو تشغيل الاختبارات؛ إنشاء `docs/project-guide.md` و`docs/AGENT_HANDOFF.md` و`docs/WORK_ITEM_TEMPLATE.md`؛ تحديث `AGENTS.md` و`README.md` و`docs/modules.md`؛ توثيق العطل المؤكد في `DetectionStabilizer.update` وخطة معالجة `P0-1` و`P0-2` و`P0-3` ومخاطر سكريبت `bfv-ai.ps1`.

## Current implementation handoff — 2026-12-07, Africa/Cairo

- **Task/status:** Implement focused fixes for the reviewed P0 trade-value/search defects; implementation complete, static review and Python AST syntax parsing passed. Live Roblox behavior is **not verified**.
- **Decision:** BFV remains the market-value/profit basis. Beli remains a separate Roblox acceptance/eligibility constraint; no global Beli-to-BFV replacement was made.
- **Changed files:**
  - `main.py`: while the opponent is Ready, use the last pre-lock offer as the locked snapshot, mark retained detections `ready-locked`, and synchronize that same snapshot into `analysis.detections` so the value calculation and overlay do not diverge. Clear an active fill queue if a changed opponent offer has no safe recommendation.
  - `bfv/detector.py`: use `dataclasses.replace` in `DetectionStabilizer.update`, preserving all `FrameAnalysis` fields (including empty-picker/query metadata) while replacing only stabilized detections and effective trade-layout fields.
  - `bfv/search_helper.py`: bound live Beli-delta verification to the expected post-add value (15% tolerance, minimum 25,000), warn by names when a higher-ranked catalog match can collide, and stop instructing users to click tile #1; no-collision guidance names the exact item label instead.
  - `docs/AI_WORKFLOW_PROMPT.md`: recreated as valid UTF-8 English Markdown after the prior file was found to contain literal `????`; retained the project workflow and BFV/Beli/search safety rules.
  - `docs/AGENT_HANDOFF.md`: recorded this implementation, actual checks, unchecked live behavior, and the user's authorization to edit while the app is running (including the `live_runner.py` restart note).
- **Checks actually run:** focused source/document inspection and Python AST syntax parsing for `main.py`, `bfv/detector.py`, and `bfv/search_helper.py`; all parsed successfully. No tests, `doctor.py`, app launch, or live trade check was run, per repository instructions. No secrets or runtime-private folders were inspected.
- **Unchecked / risks:** The Ready-locked snapshot is based on the last pre-lock frame and assumes Roblox's Ready state freezes both parties' offers. Confirm visually that the retained label is clear enough in the live overlay. Validate Beli OCR tolerance against actual low-value and high-value additions. Search result order and name label behavior require a live UI check.
- **Next step:** When safe and not during an active trade, manually verify (1) each opponent card/value remains visible through Ready/countdown, (2) picker fields reach the empty-bag sync path, and (3) ambiguous searches tell the user to select by exact item label. Run `doctor.py` or tests only if the user requests it.
- **`2026-12-05` إلى `2026-12-07` (أعمال تطوير سابقة مثبتة في بنية الكود الحالية):** بناء وتوسيع طبقة الرؤية والمصنّفات الثلاثة، مستشار التداول وقنص الأهداف الجزئية، طابور `Ctrl+V`/`F1` ومراقب السعة، مشرف `live_runner.py`، عزل الحسابات والمتصفح الداخلي المعزول، `TradeBehaviorAI`، `TradeFlightRecorder`، `SmartAudioCue`، و`LogicAuditor`، مع تعديلات أولية على تفتيح خانات `Ready!` وجدول `CANONICAL_FRUIT_BELI` واختصارات البحث تحتاج استكمال البنود `P0-1..P0-3` أعلاه والتحقق الحي.

- **`2026-12-07` (?????? ????? ?????? ????? ????):** ????? ????? ????? ??????? ?? `AGENTS.md`? ?? ??????? ??? ??? ??????? ??????? ?????? ??????? ?????? ????????? ?????????? ?????? AI. ?? ????? ????? ?????? ?? ???? ??????? ?? ??? ????????? ??? ?????? ????????? ???? ???? ????? ?????? ????? ??????? ????? ?????? ??? ???????? ??????? ???? ???? ?????? ???? ???. ?????? ????? ??? ???? ???? ?????? ??? ?? ???? Git diff/commit ???? ???? ?????? Git? ????? ???? `P0-1..P0-3` ??????? ?? ?????? ???????? ?? ????? 8 ??? ??? ???? ??????? ?????? ?????? ???????.


- **`2026-12-07` (????? ?????? ???? ????? AI):** ?????? `docs/AI_WORKFLOW_PROMPT.md` ??????? ???? ????? ?????? ??? ?????? ?? ??????? ??? ??????? ???????? ???????????? ????? ?? ??????? ????????? ??? ?????? ???? ???? ???????. ????? `AGENTS.md` ???? ????? ??? ?????? ????????? ?????? `README.md` ???? ????? ??????? ???? ????????. ?? ?????? ????? ??????? ??? ?????? ???????? ?? ????????. ?? ???? `P0-1..P0-3` ??????? ??? `Beli` ????? ??? ?????.


## Test follow-up ? 2026-12-07, 15:41 Africa/Cairo

- **Task/status:** User requested tests to verify the recent fixes; focused smoke coverage added and run.
- **Changed files:** `doctor.py` now checks that `DetectionStabilizer.update` preserves picker metadata, and that abbreviated `Light` search warns about the higher-ranked `Lightning` collision without relying on a tile number.
- **Checks actually run:** `.venv\Scripts\python.exe doctor.py` ? exit 0; core regression checks passed; overall `HEALTHY` with 1 warning and 0 failures. Python AST parsing passed for `doctor.py`, `main.py`, `bfv/detector.py`, and `bfv/search_helper.py`.
- **Not verified:** Live Roblox UI/trade behavior; this smoke harness cannot prove the overlay visually shows opponent value or that OCR is correct in a real session. The one doctor warning remains unclassified here; runtime-private diagnostic details were intentionally not copied into this handoff.
- **Next step:** Manually check the overlay and search flow in a safe, non-active trade; review the doctor warning locally if needed.


## Trade quantity and search-collision follow-up ? 2026-12-07 15:50 Africa/Cairo

- **Task/status:** Investigated and fixed the reported duplicate-offer/search ambiguity cases; focused verification completed. Live Roblox behavior remains unverified.
- **Findings/decisions:** The trade-fill queue already subtracts the offer snapshot at activation and matches verified offer quantities against each queued copy. Added explicit regression coverage so a pre-existing copy does not satisfy a requested new copy, and two requested copies are only complete after two new verified copies appear. Fruit search already minimizes collisions in owned stock, but its warning only listed higher-ranked catalog collisions; it now also names any owned fruit that matches the selected query, regardless of catalog rank. Inventory quantity remains based on verified Treasure detections and offer reconciliation; an account cannot be assumed fully scanned until its Treasure inventory has been observed.
- **Changed files:** `bfv/search_helper.py` includes owned-name collisions in the ambiguity hint. `doctor.py` covers owned collision warnings and repeated-copy queue accounting, in addition to prior regressions. `docs/AGENT_HANDOFF.md` records this task.
- **Checks actually run:** `.venv\Scripts\python.exe doctor.py` exited 0; core regressions passed; overall result `HEALTHY` with 1 warning and 0 failures. Python AST parsing passed for `doctor.py` and `bfv/search_helper.py`. No `--fix`, app launch, or live trade check was performed. The warning's runtime-private diagnostic details were not inspected or copied.
- **Unchecked / next step:** In a safe, non-active trade, confirm OCR sees each offered slot and quantity, especially when an item was already present before selecting a suggestion; try an owned-name collision in `+ Search` and select by the exact displayed label. Diagnose the doctor warning locally if required, while keeping runtime-private data private.


## Live trade offer-change bug ? 2026-12-07 15:55 Africa/Cairo

- **Task/status:** In progress. Investigating stale offer/value behavior when either side rapidly changes fruits, especially while Ready/countdown is visible.
- **Initial finding:** `main.py` unconditionally replaced the opponent's currently observed offer with `_last_their_offer` whenever `their_ready` was true. This could preserve stale fruits and stale totals even if the detector had observed a changed offer.
- **Planned fix/check:** Prefer current detector output whenever it contains observed offer slots; use the last valid snapshot only when Ready obscures all slots. Add focused regression assertions for changed, temporarily-obscured, and genuinely-empty offers. No live/private runtime data inspected.


### Live trade offer-change bug ? completed 2026-12-07 15:58 Africa/Cairo

- **Status:** Implemented and focused smoke-verified. Live Roblox visual behavior remains unverified.
- **Root cause:** `main.py` unconditionally restored `_last_their_offer` whenever `their_ready` was true, discarding newly observed opponent offer detections and leaving the overlay/verdict stale.
- **Changes:** `bfv/models.py` adds the pure `select_live_trade_offer` decision helper. `main.py` now uses observed opponent slots when present, falls back to the last snapshot only for a temporarily empty Ready frame, marks only that fallback snapshot as `ready-locked`, and clears the saved offer on a non-Ready empty frame. `doctor.py` adds assertions for live offer replacement, Ready obscuration fallback, and offer removal. `docs/AGENT_HANDOFF.md` records task start and completion.
- **Checks actually run:** `.venv\Scripts\python.exe doctor.py` exited 0; core regressions passed; overall `HEALTHY` with 1 warning and 0 failures. Python AST parsing passed for `main.py`, `doctor.py`, and `bfv/models.py`. No `--fix`, app launch, or live trade check was performed; warning diagnostics were not inspected.
- **Test evidence:** `select_live_trade_offer` assertions in the `[6/7] Core Regression Smoke Tests` section cover the three Ready/offer state transitions above.
- **Next step:** In a safe, non-active trade, have the other player add/remove a fruit and verify the opponent card list, value total, and verdict update; also check a countdown frame where all slots are momentarily obscured. Saving `main.py` can cause `live_runner.py` to restart the overlay.

## Trade add/remove event diagnostics ? 2026-12-07, Africa/Cairo

- **Task/status:** Record per-side fruit additions/removals/quantity edits during live trades for later diagnosis; completed. Live Roblox behavior is not verified.
- **Decision:** Keep event logging in the local `TradeFlightRecorder`; do not claim this is model training. `TradeBehaviorAI` learns behavioral acceptance signals from Ready/completed/declined/no-space outcomes, while `AutoMLTrainer` trains visual classifiers from labeled screenshot crops and does not ingest episode logs.
- **Changed files:**
  - `bfv/trade_flight_recorder.py`: offer-change events now contain before/after snapshots, per-fruit ADD/REMOVE quantity deltas, BFV total, detector confidence and method; retain up to 200 events per episode.
  - `doctor.py`: added regression assertions for add/remove/quantity delta generation and detector evidence fields.
  - `docs/configuration-and-data.md`: documented event schema, local-only behavior, and distinction between behavioral learning and vision-model training; warns keyframes may contain game-screen content.
  - `docs/AGENT_HANDOFF.md`: this entry.
- **Checks actually run:** Python AST parsing passed for `bfv/trade_flight_recorder.py` and `doctor.py`; `.venv\Scripts\python.exe doctor.py` completed with `HEALTHY` (1 warning, 0 failures), including the new add/remove delta regression assertion. The doctor output included unrelated runtime diagnostics; details are intentionally not copied here. No live trade was performed.
- **Unchecked / risks:** Logging only captures changes among recognized/verified offers; an OCR/vision miss may still appear as a removal. The episode log records the selected offer snapshots but does not yet include raw detector frames on every event. Raw local data is not automatically visible to remote AI services. The generated `latest_diagnostics.md` handoff is intended for compatible project agents to read locally when diagnosing trade issues; it is not transmitted externally.
- **Next step:** During a safe, non-active trade session, confirm local `episodes.jsonl` receives add/remove events and inspect a sanitized episode before sharing it with an AI. Keep in mind OCR misses can resemble removals.


## Automatic local AI trade-diagnostics handoff ? 2026-12-07, Africa/Cairo

- **Task/status:** Make the latest finalized trade diagnostically available to project AIs without requiring the user to copy/paste the event log; implementation complete. No external service integration or transmission was added.
- **Changed files:**
  - `bfv/trade_flight_recorder.py`: after an episode is saved, atomically generate `cache/trade_dataset/latest_diagnostics.md` from the latest record. The summary includes offer deltas, time, values, detector method/confidence, Ready/no-space events, and omits account identifiers and keyframe names/paths.
  - `doctor.py`: smoke assertions verify useful event detail is included and private account/frame markers are excluded.
  - `AGENTS.md` and `docs/AI_WORKFLOW_PROMPT.md`: require compatible agents to read only the sanitized handoff automatically when investigating a trade/detection issue; raw logs/frames remain private by default, and external transmission is forbidden without explicit authorization.
  - `docs/configuration-and-data.md`, `docs/project-guide.md`: explain the generated local handoff and its privacy/ML boundaries.
  - `docs/AGENT_HANDOFF.md`: this entry and correction to the earlier sharing instruction.
- **Checks actually run:** AST parse passed for `bfv/trade_flight_recorder.py` and `doctor.py`. `.venv\Scripts\python.exe doctor.py` exited successfully with `HEALTHY` (1 warning, 0 failures); output was filtered to non-sensitive test/status lines. Exact smoke assertions reported: `Trade event delta: add/remove/quantity plus detector evidence` and `Trade AI handoff: event details included; account/frame identifiers excluded`.
- **Limitations/unchecked:** The report is created only after a trade episode is finalized and actually saved; a crash during a trade may lose its in-memory events. Compatible agents must follow the project instructions to read it; this does not force Claude/Antigravity to load the workspace or send anything over a network. The user must have the project open/attached, and `record_trade_dataset` enabled. No live Roblox trade was performed.
- **Next step:** Complete a safe test trade, let it end normally, then verify the generated local handoff appears and accurately reflects recognized add/remove events. An AI agent opened on this repository should then read it automatically for the next trade-related investigation.


## Ready-phase offer uncertainty guard - 2026-12-07 16:26 Africa/Cairo

- **Task/status:** Implemented a conservative safety guard for the user's report that opponent fruit/value can become unreadable after they press Ready. This is a code-level mitigation; live Roblox behavior is not verified.
- **Decision:** A Ready-phase frame with fewer recognized opponent cards than the last known offer is treated as uncertain, not as proof that the opponent removed those cards. Keep the last-known total visible with an explicit label, but do not derive fresh recommendations or actions from it. A non-empty reduced offer is accepted only after the same offer signature is recognized for six consecutive frames. An empty offer remains uncertain while Ready so no opening add is generated from it.
- **Changed files:**
  - `main.py`: detect a partial/missing opponent offer while Ready; retain the last-known offer only for display during uncertainty; clear any active stale fill queue and clipboard; suppress recommendations, auto-arm, cross-account tip, behavior-learning update, logic audit, AntiSwap alert, Ready audio cue, and completion tracking while uncertain. The completion tracker is reset so stale values cannot be recorded as the completed trade. A stable non-empty reduced offer becomes current after six matching frames and then is evaluated normally.
  - `bfv/overlay.py`: label the opponent total `THEM (LAST KNOWN)` with `LAST KNOWN / WAIT` while uncertain.
  - `docs/project-guide.md`: document the Ready-phase uncertainty semantics and limitations.
  - `docs/AGENT_HANDOFF.md`: this entry.
- **Checks actually run:** Python AST syntax parsing for `main.py` and `bfv/overlay.py` passed. Source review only. No tests, `doctor.py`, app launch, or live trade check was run, per repository instructions.
- **Unchecked / limitations:** The guard uses recognized-card count and a six-frame stability check. A same-count misclassification (one fruit mistaken for another) is not reliably detectable by this guard. Verify safely in a non-active trade that the label appears when cards are obscured, the current reduced offer is used after it remains stable, and advice does not recommend an add against a stale total. Saving `main.py` may restart the overlay through `live_runner.py`; do not save during an active Roblox trade.
- **Next step:** In a safe, non-active trade, observe a Ready/countdown transition. If same-count OCR substitutions occur, implement slot-level identity/confidence checks as a separate follow-up; do not infer live correctness from this static check.


## Ready-state monitoring instrumentation - 2026-12-07 16:33 Africa/Cairo

- **Task/status:** Implemented privacy-safe Ready-guard transition recording after reviewing the latest sanitized trade report. This instrumentation supports future monitoring; it does not retroactively show whether the guard ran in the already-saved session.
- **Latest sanitized session reviewed:** report time `2026-12-07 16:29:26`, duration `87.11 sec`, outcome `their_ready_only`, peak offers `110M` yours / `330M` theirs. The opponent pressed Ready at `49.81s`, un-readied at `53.23s` (about `3.42s` later), then the detected offer changed at `65.33s` (three removals), and Venom was added/removed at `71.61s` / `72.98s`. No completion confirmation is shown. Several quick offer add/remove transitions and repeated No Space events are worth watching, but this summary cannot distinguish real user changes from brief detection misses. It contains no guard-transition marker, so it cannot validate the previous fix.
- **Changed files:**
  - `main.py`: pass the current uncertainty state, recognized card count, prior last-known count, and stable-frame count to the recorder.
  - `bfv/trade_flight_recorder.py`: write a privacy-reduced event only when the Ready uncertainty state changes (`READY_OFFER_UNCERTAIN` / `READY_OFFER_CLEAR`) and render those counts in the sanitized latest report. No frame/image or account data is added.
  - `docs/AGENT_HANDOFF.md`: record this review and instrumentation.
- **Checks actually run:** Python AST syntax parsing for `main.py`, `bfv/overlay.py`, and `bfv/trade_flight_recorder.py` passed. No tests, `doctor.py`, app launch, or live trade check was run. No raw episode log or keyframe was read.
- **Limitations:** The current report was generated before this instrumentation, so guard behavior remains unverified. The recorder writes its sanitized report when a session finalizes. `their_ready_only` means Ready was observed but no completion confirmation was logged; it does not prove that the trade completed. The event will describe only uncertainty state transitions, not every frame.
- **Next step:** Continue checking only `cache/trade_dataset/latest_diagnostics.md` after the next completed/finalized session. Compare Ready/unready and offer changes with `READY_OFFER_UNCERTAIN` / `READY_OFFER_CLEAR`; if a clear event never arrives for a visibly stable reduced offer, revisit the six-frame rule.


## Fast Ctrl+V recovery after receiver-capacity rejection - 2026-12-07 16:38 Africa/Cairo

- **Task/status:** Implemented a focused fast path for the reported delay when an offered fruit is rejected because the other player has no storage. Live behavior remains unverified.
- **Finding:** Existing code already has a fast visual gate: after a recent picker click, a red toast visible for two frames (or explicit toast OCR) correlates the rejection with that clicked fruit. The remaining delay was that normal-mode queue re-arming was blocked while `+ Search` stayed open.
- **Change:** `main.py` now permits immediate queue re-arming while the picker is open only when `newly_blocked` has been confirmed by the existing toast/click correlation or explicit toast OCR. It still avoids skipping a fruit based only on elapsed time in normal mode. Queue recommendations continue to honor session-only capacity limits and can clear Ctrl+V if no safe replacement exists.
- **Changed files:** `main.py`, `docs/project-guide.md`, `docs/AGENT_HANDOFF.md`.
- **Checks actually run:** Python AST syntax parsing for `main.py` passed. No tests, `doctor.py`, app launch, or live trade check was run, per repository instructions.
- **Unchecked / limitations:** The visual signal requires a recent recorded tile click plus two red-toast frames; if either signal is missed, explicit background toast OCR remains the fallback and may be slower. Confirm in a safe, non-active trade that the next valid fruit code is copied while `+ Search` is still open and that no-space warnings do not skip a fruit after an unrelated red screen element.
- **Next step:** Verify one known no-space case in a safe session; if the quick visual gate is missed, inspect only the sanitized diagnostic report and timing logs before changing thresholds.


## Subsequence & fuzzy search collision fix (`mam` → `Magma`) — 2026-12-09 15:18 Africa/Cairo (+02:00)

- **Task/status:** Implemented fix for live search collision where pasting 3-letter `'mam'` for `Mammoth` matched `'Magma'` (`m-a-[g]-m-a` ordered subsequence / fuzzy match) and showed `Magma` ahead of `Mammoth` in Roblox's `+ Search` grid. Code complete; live Roblox UI verification pending.
- **Diagnostic review (`cache/trade_dataset/latest_diagnostics.md`):** Reviewed automatically per `AGENTS.md` trade-bug exception (`2026-12-09 15:05:34`, `37.91s`, `mammoth + creation + love` vs `control`). Confirmed `mammoth` was actively queued in that session.
- **Root cause & decisions:**
  1. `compute_search_plan` in `bfv/search_helper.py` previously truncated candidate substrings (`min(7, len(w)+1)`), penalized lengths above 3 (`abs(len(sub) - 3)`), and only checked contiguous substrings (`sub in o_low`), missing Roblox's ordered-subsequence / 1-edit fuzzy matching (`'mam'` matching `'magma'`, `'con'` matching `'creation'`, `'tig'` matching `'starlight'`, `'agn'` matching `'dragon'`) and lower-Beli / alphabetical ordering (`Magma` appearing before `Mammoth`).
  2. Updated `compute_search_plan` to check `_is_subsequence` and 1-edit short-window fuzzy collisions (`_picker_fuzzy_collides`), allow full word lengths (`3..len(w)`), prefer the full single-word fruit name (`'mammoth'`, `'magma'`, `'quake'`, `'control'`, `'shadow'`, `'spider'`) when collision-free while keeping concise 4–5 char tokens (`'hellf'`, `'west'`) for multi-word skins/variants, and include all remaining catalog/bag collisions (higher or lower Beli) in the label-based warning hint.
- **Changed files:**
  - `bfv/search_helper.py`: added `_is_subsequence`, `_edit_distance_le1`, `_picker_fuzzy_collides`, and updated `compute_search_plan` candidate lengths, ranking keys, and collision hints. (Note: saving `bfv/search_helper.py` triggers `live_runner.py` hot-reload if `run.bat` is active.)
  - `doctor.py`: added smoke assertion verifying `mammoth` search query with `magma` owned is `>= 5` chars and not an ordered subsequence of `'magma'`.
  - `docs/project-guide.md`: updated Section 10.3 to reflect subsequence/fuzzy-aware search planning.
  - `docs/AGENT_HANDOFF.md`: recorded this entry.
- **Checks actually run:** Static source trace across single-word fruits, multi-word skins, and all `doctor.py` search assertions + automatic read of sanitized `cache/trade_dataset/latest_diagnostics.md`. Per `AGENTS.md`, `doctor.py` and runtime tests were **not** executed without user request, and `.venv/` / raw `cache/` data were not run or inspected.
- **Unchecked / next step:** In a safe trade inside Roblox, verify that `Ctrl+V` for `Mammoth` now pastes `'mammoth'` (isolating `Mammoth` without showing `Magma` ahead of it). Run `.venv\Scripts\python.exe doctor.py` locally if you want smoke-test confirmation.


## Bag-aware adaptive full-name search upgrade — 2026-12-09 15:23 Africa/Cairo (+02:00)

- **Task/status:** Refined `compute_search_plan` per user direction so search queries and warnings depend directly on **whether the colliding fruit is actually in the active account's bag (`owned_stock`)** and automatically switch from a short abbreviation to the **exact full name** whenever an owned similarity exists. Code complete; live Roblox verification pending.
- **Behavior implemented (`bfv/search_helper.py`):**
  1. When `owned_stock` is non-empty, only items actually owned in that account's bag are treated as competitors (preventing unowned skins/fruits from triggering unnecessary warnings or clutter). When `owned_stock` is empty/unscanned, falls back to `catalog_items`.
  2. **Stage 1 (Short prefix `3..5` chars):** Used when `0` substring/subsequence/1-edit collisions exist in the active competitor set (e.g., `'mam'` when `Magma` is NOT owned; `'por'` / `'pai'` when their skins are NOT owned).
  3. **Stage 2 (Automatic Full-Name Upgrade):** Whenever the short prefix collides with an owned item (e.g., `Magma` owned alongside `Mammoth`, `Light` owned alongside `Lightning`, `Creation` owned alongside `Control`), `_full_picker_query` switches immediately to the exact full search name (`'mammoth'`, `'lightning'`, `'control'`, `'dragon (west)'`, `'hellfire'`, `'1 fruit storage'`).
  4. **Zero-clutter hints:** Only displays a `⚠ Similar in your bag` hint if an owned item still matches even after upgrading to the full name (such as owning `Lightning` while searching `Light`, or owning `Hellfire Gas` while searching `Gas`).
- **Changed files:** `bfv/search_helper.py`, `doctor.py`, `docs/project-guide.md`, `docs/AGENT_HANDOFF.md`. (Saving `bfv/search_helper.py` triggers `live_runner.py` hot-reload if `run.bat` is running.)
- **Checks actually run:** Static code trace of all `doctor.py` assertions and bag-aware scenarios (`mammoth` with/without `magma`, `lightning` with `light`, `light` with `lightning`). Per `AGENTS.md`, `doctor.py` was not executed without explicit user request.
- **Next step:** Test `Ctrl+V` in `+ Search` on an account owning both `Mammoth` and `Magma` (verifying `'mammoth'` is pasted with no `Magma` match and no extra warning clutter); optionally run `.venv\Scripts\python.exe doctor.py`.


## Live Cash Valuation (EGP / USDT — Kitsune Anchor), Price Menu & Overlay/Trade Bar Integration — 2026-12-12 14:15 Africa/Cairo (+02:00)

- **Task/status:** Implemented Kitsune-anchored EGP & USDT cash valuation across the shared model contract, config/settings UI (`Alt+A`), an in-menu Price List & Bundle/Flipping Audit sub-dialog (`CashPriceMenuDialog`), and live Overlay HUD / Trade Bar / Card badges. Code complete; live GUI & Roblox visual verification pending.
- **Behavior implemented:**
  1. **`bfv/models.py`:** Added `ARABIC_FRUIT_ALIASES`, `CashBenchmark`, `CashValuation`, `CashDealAudit`, `compute_cash_valuation`, `audit_cash_deal`, `classify_trend_risk`, `format_egp`, `format_usdt`, and `format_cash_pair`. Live `Kitsune` physical value is always sourced dynamically from `PriceCatalog` (`kitsune_bfv`), never hardcoded.
  2. **`bfv/config.py` & `main.py`:** Added hot-reloadable `anchor_price_egp` (default `95.0`), `usdt_to_egp` (default `55.0`), and `show_cash_on_overlay` (default `True`), passed `catalog_getter` into `AccountControlMenu`, and populated live `kitsune_bfv` and benchmark fields onto `OverlayState`.
  3. **`bfv/account_menu.py`:** Added Cash Valuation settings (`Kitsune Price EGP`, `1 USDT = EGP`, `Show EGP/$ on Overlay`, and live `100M Rate` readout) inside `Alt+A` (`AccountControlMenu`) plus the nested `CashPriceMenuDialog` (`📊 All Prices & Deal Audit`) featuring:
     - **Tab 1 (`All Prices`):** Searchable in English or Arabic, filterable by `All Items` / `My Active Bag` / `Fruits` / `Limiteds` / `Gamepasses` and `Physical` / `Permanent`, showing `BFV`, `Kitsune Units`, `Fair EGP`, `Fair USDT ($)`, `Demand`, `Trend / Risk`, and total active bag cash value.
     - **Tab 2 (`Deal & Flipping Audit`):** Bundle evaluator (supports EGP or USDT offer input, Load My Bag, double-click from Tab 1, Kitsune isolation, effective rate per `100M`, risk-adjusted net profit, and `ROI %`).
  4. **`bfv/overlay.py`:** Included the 4 cash fields in `OverlayState` & `_build_render_signature`, and rendered EGP/USDT cash prices in `_draw_top_hud` (`TOTAL`), `_draw_trade_calculator_hud` (Row 1 net delta + `YOU` / `THEM` sub-lines), `_draw_trade_advisor_panel` (pattern profit/offer tags), and `_draw_fruit_badge` (compact bottom EGP/$ pill on Treasure & Trade cards).
  5. **`doctor.py` & docs:** Added regression assertions for `CashBenchmark`, `compute_cash_valuation`, and `audit_cash_deal`, and updated `docs/configuration-and-data.md` and `docs/project-guide.md`.
- **Changed files:** `bfv/models.py`, `bfv/config.py`, `bfv/account_menu.py`, `bfv/overlay.py`, `main.py`, `doctor.py`, `docs/configuration-and-data.md`, `docs/project-guide.md`, `docs/AGENT_HANDOFF.md`. (Note: saving `.py` files triggers `live_runner.py` hot-reload if `run.bat` is active.)
- **Checks actually run:** Static AST parse (`ast.parse`) across `bfv/models.py`, `bfv/config.py`, `bfv/account_menu.py`, `bfv/overlay.py`, `main.py`, and `doctor.py`. Per `AGENTS.md`, `doctor.py` and the GUI runtime were **not** executed without explicit user request.
- **Unchecked / next step:** Press `Alt+A` (or run `menu.bat`) to adjust `Kitsune Price (EGP)` and `1 USDT = EGP`, open `📊 All Prices & Deal Audit (EGP / $)`, and visually inspect EGP/USDT labels on both Treasure and `TREASURE TRADE` HUDs. Run `.venv\Scripts\python.exe doctor.py` if you want smoke-test verification.


## Initial shared font-size control review — superseded — 2026-12-12 15:01 Africa/Cairo (+02:00)

- **Task/status:** The initial review found one shared font control and documented it. The user clarified that menu and in-game overlay text must have separate controls; that shared behavior has been replaced by the implementation recorded in the next section.
- **Behavior at that point:** `AccountControlMenu` exposed one **Font Size** control for both the menu and overlay, saved as `font_scale`.
- **Changed files:** `docs/configuration-and-data.md` documents `font_scale`; `docs/project-guide.md` documents where to find it, live application, and scope; `docs/AGENT_HANDOFF.md` records this completion.
- **Checks actually run:** Read-only source trace of `bfv/config.py`, `bfv/account_menu.py`, `bfv/overlay.py`, and `main.py`; reviewed the existing settings wiring. No source code changed, so no Python parse was needed. No tests, `doctor.py`, app launch, or visual runtime verification was run.
- **Unchecked / limitations:** The initial shared behavior was not runtime-verified and is superseded below.
- **Next step:** See the separate-control entry below.


## Independent menu and in-game font controls — 2026-12-12 15:06 Africa/Cairo (+02:00)

- **Task/status:** Implemented the user's clarification: menu font size and in-game overlay font size must be controlled independently. Code and documentation updated; live GUI verification pending.
- **Behavior:** `Alt+A` now has **Menu text size** and **In-game overlay text** controls (75%–150%). Each writes a separate `config.json` key. The menu control updates only the menu and its price dialog; the overlay control updates only the game overlay via the existing config hot reload.
- **Compatibility:** `bfv/config.py` reads the old shared `font_scale` value as a fallback independently for either new setting, so existing users retain the old selected scale until changing each control. New defaults use `menu_font_scale` and `overlay_font_scale`.
- **Changed files:** `bfv/config.py`, `bfv/account_menu.py`, `bfv/overlay.py`, `main.py`, `docs/configuration-and-data.md`, `docs/project-guide.md`, and this handoff.
- **Checks actually run:** Searched all Python references to the old shared `font_scale` field and verified application state uses `overlay_font_scale`; Python AST syntax parsing for `bfv/config.py`, `bfv/account_menu.py`, `bfv/overlay.py`, and `main.py` passed. No automated tests or `doctor.py` were run.
- **Unchecked / next step:** Confirm in a safe non-trading moment that changing one control leaves the other unchanged, updates its intended UI immediately, and persists after reopening the menu.


## 2026-12-12 — Gemini Review Bundle (Complete)

- **Status:** Completed documentation encoding repair and prepared a review-only ZIP bundle; no source code was changed.
- **Finding:** `docs/EXTERNAL_AI_LOGIC_REVIEW.md` had valid UTF-8 bytes but its Arabic text had already been replaced with `?` characters (0 Arabic characters and thousands of question marks). Rewrote the brief as UTF-8 without BOM and verified Arabic text is present.
- **Changed files:** `docs/EXTERNAL_AI_LOGIC_REVIEW.md`, `docs/AGENT_HANDOFF.md`, and generated root artifact `bfv_review_bundle.zip`.
- **Bundle scope:** `README.md`, `AGENTS.md`, text/documentation files under `docs/` (images excluded), root `main.py`, `doctor.py`, `live_runner.py`, and direct `bfv/*.py` files only. No configuration, account data, runtime logs, caches, screenshots, images, or virtual environment included.
- **Checks actually run:** UTF-8 decode and Arabic-character inspection; ZIP member allowlist/inventory and excluded-path scan; strict UTF-8 check of the bundled review brief.
- **Not run:** application, `doctor.py`, or tests (no source-code behavior changed; user asked for a review bundle, not test execution).
- **Next step:** User reviews the ZIP manifest, then may upload the bundle and review brief to Gemini. Bring Gemini's Markdown findings back here; do not share runtime/private data unless explicitly authorized and necessary.

## Patch 2 - Treasure, search, catalog history, and trade ledger - Done - 2026-12-12 17:35 Africa/Cairo (+02:00)

- **Task/status:** Implemented confirmed Patch 2 items after checking the local code. Q-2/Q-3/Q-4-dependent economy/UI work remains deferred.
- **Changes:** Treasure reconciliation now accepts a stable, verified single-page scan and requires top+mid+bottom evidence for multi-page bags; HUD distinguishes visible viewport sum from saved bag value and shows Partial/Complete. Search planning excludes items already in the current offer. Catalog matching uses deterministic exact/unique-prefix/fuzzy ranking with ambiguity margin. Catalog items expose `valuation_status`; physical fruit does not silently inherit its physical price in perm mode, while Gamepasses/Limiteds keep single-price behavior. Added `/value-list/skins` (verified live) and append-only price history on price changes/daily snapshots. Ledger records include schema/version IDs, catalog timestamp and item-level price snapshots; quota profit is separated by mode; inventory mutation happens only after durable trade append succeeds.
- **Files:** `main.py`, `bfv/detector.py`, `bfv/overlay.py`, `bfv/search_helper.py`, `bfv/models.py`, `bfv/scraper.py`, `bfv/trade_ledger.py`, `doctor.py`, and `gemini_review_txt/patch_2_review.txt`.
- **Checks actually run:** `.venv\Scripts\python.exe doctor.py` ? exit 0, HEALTHY, 0 failures, 3 warnings. Focused smoke checks passed for single-page Treasure evidence, match ambiguity, offer-stock subtraction, perm valuation/status, reconciliation, price-history append, per-mode ledger snapshots, and no inventory mutation after failed trade persistence. One initial doctor run caught a missing `datetime` import in scraper price history; fixed, then reran successfully.
- **Warnings/unchecked:** Doctor reported 3 runtime diagnostic warnings; their raw private log details were not copied into this handoff. No live Roblox/game GUI session was observed. Price history is append-only and starts from this implementation; it does not reconstruct past prices. The multi-page and single-page Treasure behavior still merits visual verification in game. No user cache was cleared.
- **Next:** Send `gemini_review_txt/patch_2_review.txt` for independent review. Keep Q-2/Q-3/Q-4 questions separate before economy profile/UI changes. Saving `main.py` or `bfv/*.py` can restart the running overlay through `live_runner.py`.


## Patch 2.1 - Skins category consistency and handoff verification - Done - 2026-12-12 17:42 Africa/Cairo (+02:00)

- Task/status: Verified the local category/rarity parser, pid_unresolved throttling/reset behavior, and every main.py TradeLedger call site; applied only confirmed Skins-category fixes.
- Catalog finding: LIST_ENDPOINTS supplies default_category="Skins" for /value-list/skins. The RSC parser can replace that with a Category fact and copies rarity.text verbatim to FruitItem.rarity (it does not normalize rarity to Limited). The current public list labels the endpoint/category as Skins and displays Limited badges for listed entries. Category must therefore be recognized independently of rarity; the smoke case uses Skins/Mythical.
- Changes: Added Skins handling to perm single-price fallback, limited/special-item classification, Beli trade handling and picker ordering/query, base-fruit Beli inheritance, and CashPriceMenuDialog category filter. Added a doctor smoke case for a Skins/Mythical item, including perm value, special classification, zero trade Beli, and full picker query.
- Main/account verification: pid_unresolved path sleeps 0.25 seconds before early return (main.py:638-639). AccountManager clears pid_unresolved before a new PID/log resolution attempt (bfv/accounts.py:365), so known-window and later matched-log resolutions clear unresolved state. All 3 main.py record_trade calls pass catalog_updated_at=self.catalog.last_updated; both quota_status calls pass mode=self.price_mode. No main.py or accounts.py modification was needed.
- Files changed: bfv/models.py, bfv/advisor.py, bfv/search_helper.py, bfv/scraper.py, bfv/account_menu.py, doctor.py, this handoff, and gemini_review_txt/patch_2_1_review.txt.
- Checks actually run: .venv\Scripts\python.exe doctor.py - exit 0, HEALTHY, 0 failures, 3 warnings. The new Skins/Mythical smoke check passed. A static AST call-site check confirmed 3/3 record_trade and 2/2 quota_status calls have the required arguments.
- Warnings/unchecked: Doctor reported 3 runtime diagnostic warning categories; private log details were not copied. No live in-game UI or trade was run.
- Next: Send gemini_review_txt/patch_2_1_review.txt for review, then proceed to Patch 3 only after checking the deferred Q-2/Q-3/Q-4 boundaries. Saving bfv/*.py may restart the overlay through live_runner.py.


## Patches 3-5 - ML integrity, per-account economy, and Ready-phase closure - In progress - 2026-12-12 17:45 Africa/Cairo (+02:00)

- Scope: Execute user-approved batches A, B, and C in order; preserve cache compatibility; do not invent manual prices or include private runtime data in reports.
- Inspection: Read repository workflow/docs and the privacy-reduced latest trade diagnostics as required. No raw episodes, images, logs, or account-identifying runtime data were opened.
- Plan: Verify each batch against local implementation before editing; run `.venv\Scripts\python.exe doctor.py` after A, B, and C; add and run the requested isolated unittest suite after C.
- Next: Complete Patch 3 ML/config/advisor/documentation audit, run doctor, then record results before Patch 4.

## Update (2026-12-13 16:52:23 Egypt Standard Time)
- Task/Status: Fixed IndentationError around main.py lines 282-284 after if self.trade_split: (in progress / hot-reload verification).
- Changed files: main.py (backup created alongside file), docs/AGENT_HANDOFF.md.
- Checks run: py_compile on main.py passed.
- Next step: Verify LiveRunner hot-reload picks up main.py and clear any subsequent runtime issues.



## Phases 1–5 Complete: Economy Bugfixes, Strategy & Behavior, Market Radar & Price History, Dynamic Hotkeys & Verification — 2026-12-13 18:10 Africa/Cairo (+02:00)

- **Task/status:** Executed Phases 1–5 cleanly; code, isolated unit tests, `py_compile`, and `doctor.py` all pass. Live Roblox/GUI visual verification remains pending.
- **Changes implemented:**
  1. **Phase 1 (Bugfixes & Economy Wiring):**
     - `bfv/account_menu.py`: Added missing `QGroupBox` and `QMessageBox` imports, removed duplicated unindented `_remove_account`/`_launch_account` at file bottom, and fixed `AccountEconomyDialog` to resolve the target account's actual `inv_<uid>.json` via `InventoryTracker`, `trades_<uid>.jsonl` via `TradeLedger`, live `Kitsune` benchmark from `PriceCatalog` + `config.json`, and safe optional logging/apply callbacks.
     - `main.py`: Fixed `_apply_active_account_economy()` to instantiate `EconomyProfileStore(self.base_dir / "cache" / "accounts", uid)` and use `self.cfg`, and wired it at startup, on account switch, and on live config reload / economy save.
  2. **Phase 2 (Strategy & Behavior):**
     - `bfv/config.py` & `bfv/economy.py`: Added `trade_strategy` (`balanced`, `guaranteed_win`, `buy_accumulate`, `sell_liquidate`, `upgrade_ladder`), `min_demand_filter`, `reject_declining_in_win`, `liquidity_adjusted_win`, `smart_quota_guard`, and `strict_beli_safety` (also overridable per-account via `EconomyProfileStore`).
     - `bfv/advisor.py` & `main.py`: Implemented strategy-aware ranking/filtering, liquidity-adjusted `guaranteed_win` check, and `Smart Quota Guard` (doubles `min_profit_worth` when `<= 2` trades remain in 8h) while preserving the `Beli` 40%/100% gate.
     - `bfv/account_menu.py`: Converted `AccountControlMenu` to a 4-tab `QTabWidget` (`🏠 Accounts & Controls`, `🎯 Strategy & Behavior`, `📈 Market & Prices`, `⌨️ Hotkeys`) with `Apply to Active Account Only` and `Save as Global Default`.
  3. **Phase 3 (Market Radar & Price History):**
     - `bfv/market_intel.py` & `bfv/scraper.py`: Maintained bounded `cache/price_history.json` (last 60 snapshots) alongside `price_history.jsonl`, computed Last/7d deltas (`insufficient_history` when absent — never invented), heuristic `Estimate`-labeled radar signals, `PortfolioImpactSummary`, and `quick_what_if_trade`.
     - `bfv/account_menu.py`: Added Tab 3 (`📈 Market & Prices`) with Portfolio Impact card, Arabic/English searchable & filterable Market table, and `Quick What-If Trade Checker`.
  4. **Phase 4 (Dynamic Hotkeys):**
     - `bfv/config.py`: Added `DEFAULT_HOTKEYS`, `HOTKEY_ACTIONS`, `parse_hotkey_spec`, `format_hotkey_spec`, and `validate_hotkeys_map` (fixing uppercase letter lookup in `_KEY_VK_MAP` and unreachable dead code at the bottom of `load_config`).
     - `bfv/overlay.py` & `main.py`: Replaced broken `_poll_hotkeys`/`_load_hotkey_mapping` with exact-modifier matching `update_hotkeys()` + `set_hotkeys_paused()`, synced live via `_check_config_hot_reload()`.
     - `bfv/account_menu.py`: Replaced dead `_build_hotkeys_tab` with working Tab 4 (`⌨️ Hotkeys`) featuring key capture (with `pause_hotkeys`/`resume_hotkeys` and `Esc` cancel), conflict highlighting, `Disable`, `Reset Defaults`, and `Save & Apply`.
  5. **Phase 5 (Tests & Docs):**
     - Added `tests/test_strategy_market_hotkeys.py` and updated `docs/configuration-and-data.md`, `docs/modules.md`, and `docs/AGENT_HANDOFF.md`.
- **Changed files:** `bfv/config.py`, `bfv/economy.py`, `bfv/advisor.py`, `bfv/market_intel.py` (new), `bfv/scraper.py`, `bfv/overlay.py`, `bfv/account_menu.py`, `main.py`, `tests/test_strategy_market_hotkeys.py` (new), `docs/configuration-and-data.md`, `docs/modules.md`, `docs/AGENT_HANDOFF.md`. (Note: saving `main.py` / `bfv/*.py` triggers `live_runner.py` hot-reload if `run.bat` is active.)
- **Checks actually run (after final edit):**
  - `.venv\Scripts\python.exe -c "import glob, py_compile..."` -> `PY_COMPILE_OK: 24`.
  - `.venv\Scripts\python.exe doctor.py` -> exit `0`, `HEALTHY (3 warning(s), 0 failures)`.
  - `.venv\Scripts\python.exe -m unittest discover -s tests -v` -> `40` tests passed (`OK`).
- **Existing `.bak` files (NOT deleted — awaiting explicit user confirmation):**
  - `main.py.bak_1797172018`, `main.py.bak_1797172035`, `main.py.bak_1797172339`, `main.py.bak_1797172375`, `main.py.bak_1797172457`, `main.py.bak_1797173543`, `tests/test_ready_and_completion.py.bak`.
- **Unchecked / next step:** Visually verify the 4 tabs in `Alt+A` (`Strategy & Behavior`, `Market & Prices`, `Hotkeys`, and `💰 Economy`), verify live key capture & overlay hotkeys in Roblox, and confirm whether to delete the `.bak` backup files listed above.


## Menu C++ Crash Fix, Silent Background run.bat & Crash Report — 2026-12-13 18:15 Africa/Cairo (+02:00)

- **Task/status:** Diagnosed and fixed why `menu.bat` / `Alt+A` failed to open (`_NumericSortItem.__lt__` C++ access violation + leftover `_build_hotkeys_tab` call in `CashPriceMenuDialog`), suppressed `qt.qpa.fonts` DirectWrite spam, made `run.bat` + `live_runner.py` run silently in the background unless `debug_console` / `--debug` is enabled (with `open_menu_on_start` showing the GUI + System Tray), fixed `InventoryTracker.save()` PID/thread-scoped `.tmp` writes, and wrote `docs/CRASH_AND_ISSUES_REPORT.md`.
- **Changed files:** `bfv/account_menu.py`, `bfv/advisor.py`, `bfv/config.py`, `main.py`, `live_runner.py`, `run.bat`, `docs/CRASH_AND_ISSUES_REPORT.md`, `docs/AGENT_HANDOFF.md`.
- **Checks actually run:** `py_compile`, GUI instantiation probe (`AccountControlMenu`, `CashPriceMenuDialog`, `AccountEconomyDialog`), `doctor.py`, and `unittest` (`tests/`).
