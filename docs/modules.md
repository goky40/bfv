# دليل الملفات والوحدات

## ملفات الجذر

| الملف | الدور |
|---|---|
| [main.py](../main.py) | نقطة الدخول ومجمّع الخدمات: حلقة الالتقاط، تحديث حالة الواجهة، تنسيق تحليل التداول، أحداث الاختصارات والإغلاق. |
| [live_runner.py](../live_runner.py) | مشرف التشغيل: يراقب `main.py` و`bfv/*.py`، يتحقق من الترجمة، ثم يعيد تشغيل التطبيق عند التعديل أو التعطل ضمن حد محاولات. |
| [doctor.py](../doctor.py) | فحوصات الإعدادات والكاش والنماذج والسجلات، مع اختبارات دخان لمنطق التداول والبحث. `--fix` يحذف ذاكرة بطاقات تالفة ويدوّر سجلًا كبيرًا. |
| [train_ml.py](../train_ml.py) | جمع عينات من الصور الاختيارية/المجلد الافتراضي وتدريب مصنف الفاكهة والكمية وخانات التداول. |
| [test_screenshot.py](../test_screenshot.py) | أداة تشخيص يدوية لالتقاط/فحص لقطة شاشة؛ ليست مجموعة اختبارات آلية عامة. |
| [config.json](../config.json) | إعدادات التشغيل الحالية. بعض القيم قد تختلف عن القيم الافتراضية داخل `bfv/config.py`. |
| [requirements.txt](../requirements.txt) | الاعتماديات الخارجية. |
| `run.bat`, `doctor.bat`, `menu.bat`, `train_ml.bat` | أغلفة تشغيل Windows للأدوات أعلاه. |
| `bfv-ai.ps1` | مساعد محادثة اختياري يرسل السياق المحلي إلى Ollama على `127.0.0.1:11434`؛ ليس مطلوبًا لتشغيل الـOverlay. |

## حزمة `bfv/`

| الوحدة | المسؤولية |
|---|---|
| `accounts.py` | ربط عملية Roblox بمعرّف حسابها من سجلات Roblox وإدارة ملفات تعريف الحساب. |
| `account_menu.py` | المنسّق الرئيسي لواجهة الحسابات والتحكم، يجمع تبويبات `bfv/ui/tabs/` ونوافذ `bfv/ui/` مع إبقاء إعادة التصدير المتوافقة مع الاختبارات. |
| `advisor/` | حزمة تقييم التداول (`beli_rules.py`, `inventory.py`, `roadmap.py`, `tactical_ai.py`, `core.py`) مع واجهة إعادة تصدير كاملة عبر `__init__.py`. |
| `auto_trainer.py` | مراقبة العينات الجديدة وتشغيل إعادة التدريب في الخلفية وإعادة تحميل النماذج. |
| `behavior_ai.py` | حفظ ملخصات تعلّم سلوك التداول، مثل استجابة الخصم وتفضيلات اختيار العروض. |
| `calc_engine.py` | محرك حاسبة التداول النقي (`W/F/L` و`40% Beli` ومقترحات الإضافات وتقييم الكاش وروابط المشاركة) بدون أي اعتمادية على PySide6. |
| `calculator_widget.py` | واجهة توافق رقيقة تعيد تصدير `bfv/calc_engine.py` و`bfv/ui/calculator_tab.py`. |
| `capture.py` | اكتشاف نافذة Roblox والتقاط الإطار عبر DXCam/MSS. |
| `config.py` | القيم الافتراضية، قراءة/تطبيع الإعدادات، وتحويل جدول تحديث الأسعار إلى مدة. |
| `detector/` | حزمة اكتشاف بطاقات الفاكهة وخانات التداول (`features.py`, `stabilizer.py`, `toasts.py`, `trade_window.py`, `core.py`) مع واجهة إعادة تصدير كاملة عبر `__init__.py`. |
| `diagnostics.py` | مراقبة الصحة والاستثناءات وإحصاءات الإطارات وحفظ حالة الصحة. |
| `economy.py` | مخزن الاقتصاد المعزول لكل حساب (`economy_<uid>.json`: تجاوزات الإعدادات، أهداف الشراء/البيع، أساس التكلفة، وملخص المقاييس الأربعة). |
| `i18n.py` | قاموس الترجمة الموحّد (`en` / `ar`) لواجهة التحكم بدون خلط لغات (`tr` / `normalize_lang`). |
| `logic_auditor.py` | حارس حي ينقّي اقتراحات التداول من مخالفات الربح/السعة/`Beli` ويسجّل الحالات الشاذة للتشخيص. |
| `market_feed_learner.py` | متتبّع سلوك صفقات `/trades` الحي (`Live /trades Crowd-Behavior Tracer`) وعقل السوق المفصول بين `Perm` و`Physical` (`slug:perm` / `slug:physical`). |
| `market_intel.py` | لقطات الأسعار المجمّعة (`price_history.json`)، حساب فروق الأسعار، تقديرات رادار السوق الاسترشادية (`Estimate`)، أثر المحفظة، وفاحص الصفقات الافتراضية (`What-If`). |
| `ml_model.py` | استخراج السمات، توليد/زيادة بيانات التدريب، ومصنفات الفاكهة والكمية والخانات. |
| `models.py` | نماذج البيانات المشتركة والتحويلات بين القيمة الرقمية والنصية. |
| `nl_commands.py` | محلل أوامر اللغة الطبيعية (عربي/إنجليزي) وملخّص الأخطاء البشرية من السجلات الآمنة (`summarize_error_logs` / `explain_error_message`). |
| `overlay.py` | نافذة HUD الشفافة، إدارة الاختصارات، توقيع الرسم، وربط `bfv/platform_win32.py` و`bfv/ui/overlay_panels.py`. |
| `overlay_recorder.py` | تسجيل أحداث الواجهة ولقطات تصحيح التخطيط. |
| `platform_win32.py` | استدعاءات Win32 المعزولة (`SetWindowDisplayAffinity`, `GetAsyncKeyState`, كشف أدوات التصوير، أنماط النافذة الشفافة). |
| `sandbox_browser.py` | متصفح `QtWebEngine` داخلي معزول لكل جلسة لاعتراض بروتوكول `roblox-player:` (يظهر بشكل طبيعي في لقطات الشاشة). |
| `scraper.py` | جلب كتالوج الأسعار والصور من `bloxfruitsvalues.com`، قراءة الكاش وتحديثه. |
| `search_helper.py` | اختيار نصوص بحث مناسبة داخل اللعبة وإدارة قائمة ملء عناصر العرض. |
| `smart_audio.py` | إشارات صوتية خفيفة للحالات المحددة في المنطق. |
| `trade_awareness.py` | محرك الوعي السياقي والإدراك اللحظي (`TradeAwarenessEngine` / `AwarenessSnapshot`) بأربع طبقات (< 1ms/frame محلياً): المرحلة، نية المستخدم، إشارات الخصم، والثقة الذاتية. |
| `trade_hunter.py` | صائد صفقات الفوز من الشنطة (`AITradeHunter`)، فاحص إعلانات `/trades` واللصق السريع، وحلقة التعلّم الذاتي (`AIHunterWeightsStore`) + مدرب Ollama المحلي المنقّح. |
| `trades_browser.py` | متصفح تداول ودردشة مدمج داخل التطبيق (`TradesBrowserWindow` عبر `QtWebEngine` بملف تعريف دائم لتسجيل الدخول، العروض، والدردشة على `/trades` و`BFV Hub`). |
| `trade_flight_recorder.py` | حفظ أحداث جلسة التداول وبعض الإطارات المفتاحية والتقرير المجمع للتعلّم والتحليل. |
| `trade_ledger.py` | سجل التداول، حد الاستخدام، حارس تبدّل العرض، وتتبع تأكيد إتمام التداول. |
| `ui/` | مكونات PySide6 المقسمة: `launcher_store.py`, `theme.py`, `cash_dialog.py`, `economy_dialog.py`, `calculator_tab.py`, `overlay_panels.py`, و`tabs/{strategy_tab, market_tab, hotkeys_tab, hunter_tab}.py`. |
| `web_sync.py` | جسر المزامنة الاختياري (`WebSyncClient` و`compute_machine_signature`) لرفع لقطة الشنطة المنقّحة وبصمة الجهاز المشفّرة (`SHA-256` -> HMAC) إلى موقع BFV Hub على Supabase. |

## الجودة والأتمتة (`pyproject.toml`, `scripts/`, `.github/`)

- `pyproject.toml`: إعدادات المشروع و`ruff` (`E9`, `F`, `B`, `UP`, `SIM`).
- `scripts/smoke_check.py`: فحص استيراد كل وحدات `bfv/` وتشغيل النوافذ الأساسية بوضع `offscreen`.
- `.github/workflows/ci.yml`: فحص آلي (`ruff`, `compileall`, `smoke_check`, `unittest`) عند كل push/PR.

## موقع الويب والمزامنة (`web/` + Supabase + GitHub Actions)

> **إلزامي قبل أي تعديل هنا:** اقرأ [docs/security-architecture.md](security-architecture.md) أولاً.

| المسار | الدور |
|---|---|
| [web/](../web) | تطبيق الويب (React 19 + TypeScript + Vite + `@supabase/supabase-js`) المنشور على `gh-pages`. البناء عبر `npm run build` (`tsc && vite build && node scripts/obfuscate.mjs`). |
| `web/src/pages/` | الصفحات الرئيسية (مع تحميل كسول عبر `React.lazy`): `ValueListPage.tsx`، `StockPage.tsx`، `CalculatorPage.tsx`، `TradesPage.tsx`، `BagsPage.tsx`، `SafetyPage.tsx`، `AdminPage.tsx`. |
| `web/src/hooks/` | خطافات الحالة والبيانات: `useHashRoute.ts`، `useStock.ts`، `useTradesHub.ts`. |
| `web/src/lib/` | المنطق والاتصال: `bfvMath.ts`، `antiScam.ts`، `tradeIntents.ts`، `ranks.ts` (رتب وألوان RSPS)، `supabase.ts`، `i18n.ts`، `geoLang.ts`، `types.ts`. |
| `web/src/components/` | المكوّنات المشتركة: `CommandSearch.tsx`، `FruitIcon.tsx` (`StyledUserName` + أيقونات RSPS)، `GlobalChatPanel.tsx`، `CreateTradeModal.tsx`، `AdminPriceAndRanksPanel.tsx`، `ItemPickerModal.tsx`، `MakeOfferModal.tsx`، `RateTraderModal.tsx`، `TradeListingCard.tsx`. |
| [supabase/functions/hub-api/index.ts](../supabase/functions/hub-api/index.ts) | دالة Supabase Edge Function المسؤولة عن عمليات الكتابة المحمية وواجهات Hub API. |
| [scripts/sync_market_to_supabase.py](../scripts/sync_market_to_supabase.py) | سكربت المزامنة (`--mode stock \| catalog \| both`) لرفع الستوك الحي وقيم الكتالوج وتاريخ 7 أيام إلى Supabase. |
| [.github/workflows/sync-bfv.yml](../.github/workflows/sync-bfv.yml) | جدولة GitHub Actions التلقائية لتشغيل `sync_market_to_supabase.py` (`4,19,34,49 * * * *` للستوك و`7 * * * *` للكتالوج، أو يدوياً عبر `workflow_dispatch`). |

## أين تبدأ حسب نوع التغيير؟

- تعديل شكل/محتوى الـHUD: `bfv/overlay.py` ثم `OverlayState` وتحديثه في `main.py`.
- تعديل التعرّف أو استقراره: `bfv/detector.py` و`bfv/ml_model.py`، ثم تنسيق النتائج في `main.py`.
- تعديل قواعد الربح والاقتراحات: `bfv/advisor.py`؛ راجع قيود Beli والسعة في تقييمات التداول.
- تعديل صائد الصفقات أو تعلّم السوق أو Ollama المحلي: `bfv/trade_hunter.py` و`bfv/market_feed_learner.py`.
- تعديل إدخال البحث أو خطة ملء الشنطة الذكية: `bfv/search_helper.py` مع أحداث `F1` و`Alt` في `bfv/overlay.py` و`main.py` (بدون أي نقرات تلقائية داخل Roblox).
- تعديل محلل الأوامر أو ملخص الأخطاء: `bfv/nl_commands.py`.
- تعديل حفظ سجل/جلسة: `bfv/trade_ledger.py` أو `bfv/trade_flight_recorder.py`، وانتبه لبيانات الحساب والصور.
- تعديل الإعدادات: `bfv/config.py` و`config.json`، ثم مسار إعادة التحميل في `main.py`.
- تعديل موقع الويب أو المزامنة أو Supabase: راجع [docs/security-architecture.md](security-architecture.md) أولاً، ثم `web/src/` أو `supabase/functions/hub-api/index.ts` أو `scripts/sync_market_to_supabase.py` و`.github/workflows/sync-bfv.yml`.


## Verified data contracts (Patch 1-2.1)

`FruitItem.valuation_status` distinguishes priced, offer-only (O/C or C/C), and unpriced catalog entries. `Skins` participate in special-item/perm semantics. `TradeLedger` schema v2 carries `trade_id`, mode, catalog timestamp, and item-level price snapshots while retaining legacy record support. `price_history.jsonl` is append-only market history. PID ambiguity is represented as `pid_unresolved`, and the Treasure HUD labels viewport totals `VISIBLE` separately from saved account totals `BAG`.
