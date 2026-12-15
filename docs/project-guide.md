# الدليل العملي لفهم مشروع BFV (`project-guide`)

هذا الدليل موجّه لأي مطوّر أو مساعد ذكاء اصطناعي يبدأ العمل على مشروع **Blox Fruits Live Value Overlay (BFV)**. يشرح كيف يعمل البرنامج فعليًا من الشيفرة الحالية، وكيف ترتبط الوحدات والخيوط وعقود البيانات ببعضها، دون الاعتماد على بيانات تشغيل خاصة أو افتراضات غير مثبتة في الكود.

للحالة الجارية والمهام المفتوحة والخطوة التالية مباشرة، اقرأ [سجل التسليم `AGENT_HANDOFF.md`](AGENT_HANDOFF.md).

---

## 1. ما البرنامج؟

**الغرض:** تطبيق سطح مكتب لنظام **Windows** مبني على Python 3.10+ وPySide6، يرسم طبقة شفافة (Overlay) فوق نافذة Roblox لعرض القيم التقديرية لعناصر لعبة *Blox Fruits* أثناء فتح المخزون (`Items -> TREASURE`) أو نافذة التبادل (`TREASURE TRADE`)، مع مستشار تداول واقتراحات عروض وتنبيهات مساعدة.

### ما الذي يفعله البرنامج فعليًا في الكود؟
- **التقاط الصورة محليًا:** يلتقط منطقة نافذة Roblox (أو الشاشة الأساسية) عبر `DXCam` مع مسار بديل عبر `MSS` في [`bfv/capture.py`](../bfv/capture.py).
- **التعرّف البصري والنصي:** يحدد التبويب النشط (`trade` أو `treasure` أو `wardrobe` إلخ)، ويقرأ البطاقات والكميات وحالة `Ready!` وشريط `Value: $...` ورسائل الخطأ/الاكتمال عبر مزيج من قوالب الأيقونات، و3 مصنّفات خطية خفيفة (`NumPy`)، ومحرك `RapidOCR` في [`bfv/detector.py`](../bfv/detector.py) و[`bfv/ml_model.py`](../bfv/ml_model.py).
- **تقييم التبادل وبناء الاقتراحات:** يقارن إجمالي القيم السوقية التقديرية (`BFV`) وفروق أسعار اللعبة (`Beli`)، ويقترح حزم فواكه من المخزون المحفوظ محليًا في [`bfv/advisor.py`](../bfv/advisor.py).
- **مساعدة البحث عبر الحافظة أو `F1`:** يجهّز نص بحث مختصر في حافظة Windows (`Ctrl+V`) أو يكتبه عند ضغط المستخدم `F1` داخل خانة البحث عبر `SendInput` في [`bfv/search_helper.py`](../bfv/search_helper.py).
- **عزل بيانات الحسابات محليًا:** يفصل ملفات المخزون وسجل الصفقات لكل حساب في ملفات مستقلة تحت `cache/accounts/` في [`bfv/accounts.py`](../bfv/accounts.py)، مع لوحة تحكم اختيارية في [`bfv/account_menu.py`](../bfv/account_menu.py).

### ما الذي لا يفعله البرنامج؟ (حدود صارمة)
- **لا يتصل بذاكرة Roblox ولا يحقن DLL:** كل الفهم يعتمد حصريًا على تحليل بكسلات الإطار الملتقط وسجلات/واجهات النظام المسموح بها.
- **لا ينفّذ نقرات ماوس داخل اللعبة ولا يقبل الصفقات نيابةً عن المستخدم:** `bfv/search_helper.py` يراقب ضغطة زر الماوس الأيسر (`GetAsyncKeyState(VK_LBUTTON)`) لقراءة موضع النقر فقط، ويكتب نصًا عبر الحافظة أو `F1`؛ قرار إضافة العنصر والضغط على `Accept` يظل يدويًا بالكامل.
- **القيم تقديرية خارجية:** قيم التداول (`physical_value` و`perm_value`) تُجلب من موقع مجتمعي (`bloxfruitsvalues.com`) عبر [`bfv/scraper.py`](../bfv/scraper.py) وليست مصدرًا رسميًا من مطوّري اللعبة.

---

## 2. التشغيل ودورة حياة التطبيق

### نقاط الدخول الرئيسية
| المدخل | ماذا يشغّل؟ | متى يُستخدم؟ |
|---|---|---|
| [`run.bat`](../run.bat) | يشغّل `.venv\Scripts\python.exe live_runner.py %*` | التشغيل المعتاد مع مراقب إعادة التحميل التلقائي. |
| [`live_runner.py`](../live_runner.py) | يطلق [`main.py`](../main.py) كعملية فرعية ويراقب ملفات الكود | مشرف Hot-Reload وإعادة التشغيل عند التعطل غير المتوقع. |
| [`main.py`](../main.py) | ينشئ `LiveOverlayApp` وحلقة `QApplication` | نقطة الدخول الفعلية للتطبيق والـOverlay. |
| [`menu.bat`](../menu.bat) | يشغّل `pythonw.exe -m bfv.account_menu` | فتح نافذة الحسابات والتحكم كعملية منفصلة حتى لو كان الـOverlay مغلقًا. |
| [`doctor.bat`](../doctor.bat) / [`doctor.py`](../doctor.py) | يفحص الإعدادات والكاش والنماذج واختبارات دخان منطقية | فحص صحة يدوي (`doctor.bat` يمرر `--fix`). |
| [`train_ml.bat`](../train_ml.bat) / [`train_ml.py`](../train_ml.py) | يجمع عينات من الصور ويدرّب المصنّفات الثلاثة | تدريب/تحديث أوزان `.npz` يدويًا. |

### كيف يعمل `live_runner.py` ومتى يعيد تشغيل الـOverlay؟
1. يراقب الدالة `_watched_py_files` في [`live_runner.py`](../live_runner.py) (`L10-L18`) **فقط**:
   - [`main.py`](../main.py)
   - جميع ملفات `bfv/*.py`
2. عند تغيّر وقت التعديل (`st_mtime`) لأي ملف مراقَب واستقراره لمدة **ثانية واحدة** (`L91-L106`)، يشغّل `py_compile.compile` على كل الملفات المراقبة:
   - إذا فشل تصريف أي ملف (مثل خطأ syntax أثناء الحفظ)، **يتخطى إعادة التشغيل** ويطبع تحذيرًا حتى يكتمل التعديل بنجاح.
   - إذا نجح التصريف، ينهي شجرة العملية القديمة عبر `taskkill /PID <pid> /T /F` (`L40-L57`) ثم يطلق عملية `main.py` جديدة.
3. داخل [`main.py`](../main.py) (`_ensure_single_overlay_instance` في `L1486-L1511`)، يُحفظ معرّف العملية في `cache/overlay.pid` وتُنهى أي عملية سابقة متبقية قبل تسجيل اختصارات Win32 أو تهيئة `DXCam`.
4. إذا خرج `main.py` برمز `0` (مثل ضغط `F12` الذي يستدعي `LiveOverlayApp.quit()`)، يتوقف `live_runner.py` بهدوء (`L75-L77`). أما إذا تعطل برمز غير صفري، فيعيد تشغيله تلقائيًا حتى 5 أعطال خلال 60 ثانية ثم يتوقف (`L78-L89`).

> **تحذير مهم أثناء التطوير:** أي تعديل وحفظ في `main.py` أو `bfv/*.py` أثناء عمل `run.bat` **سيقتل عملية الـOverlay الحالية ويعيد تشغيلها** (مما يصفر الحالة المؤقتة في الذاكرة مثل `_last_your_offer` وقائمة `TradeFillQueue`). في المقابل، تعديل ملفات `docs/*.md` أو `README.md` أو `AGENTS.md` أو `config.json` أو `doctor.py` **لا يفعّل** إعادة تشغيل عبر `live_runner.py`.

### إعادة قراءة الإعدادات والنماذج دون إعادة تشغيل
- **`config.json`:** تفحص `LiveOverlayApp._check_config_hot_reload` في [`main.py`](../main.py) (`L484-L518`) وقت تعديل `config.json` كل `2.5` ثانية وتحدّث خصائص التشغيل الحية فورًا.
- **نماذج ML (`.npz`):** يراقب `AutoMLTrainer._loop` في [`bfv/auto_trainer.py`](../bfv/auto_trainer.py) (`L412-L414`) تغيّر ملفات النماذج على القرص عبر `detector.check_hot_reload()` ويعيد تحميلها في الذاكرة دون إعادة تشغيل.

---

## 3. المعمارية وتدفّق البيانات

يعمل التطبيق بنموذج **خيط رؤية خلفي واحد (`LiveVisionLoop`) + خيط واجهة Qt رئيسي**، مع خيوط مساعدة منخفضة الأولوية لـ OCR والمزامنة والتسجيل والتدريب:

```mermaid
flowchart TD
    CFG["config.json (bfv/config.py)"] --> APP["LiveOverlayApp (main.py)"]
    WIN["نافذة Roblox (Win32)"] --> CAP["LiveScreenCapturer (bfv/capture.py)"]
    CAP -->|"frame BGR"| DET["FruitDetector.analyze_frame (bfv/detector.py)"]
    CAT["PriceCatalog (bfv/scraper.py)"] --> DET
    ML["FruitML / TradeSlotML / QuantityML (bfv/ml_model.py)"] --> DET
    DET -->|"raw FrameAnalysis"| STAB["DetectionStabilizer.update (bfv/detector.py)"]
    STAB -->|"stable FrameAnalysis"| APP
    ACC["RobloxAccountManager (bfv/accounts.py)"] -->|"switch_file"| INV["InventoryTracker (bfv/advisor.py)"]
    ACC -->|"switch_file"| LED["TradeLedger (bfv/trade_ledger.py)"]
    APP --> ADV["evaluate_trade + TradeAdvisor.advise (bfv/advisor.py)"]
    INV --> ADV
    BAI["TradeBehaviorAI (bfv/behavior_ai.py)"] <--> ADV
    APP --> AUD["LogicAuditor.audit_trade_tick (bfv/logic_auditor.py)"]
    APP --> FQ["TradeFillQueue (bfv/search_helper.py)"]
    APP --> SHD["AntiSwapGuard + TradeCompletionTracker (bfv/trade_ledger.py)"]
    APP -->|"OverlayState عبر Qt Signal"| OVL["LiveOverlayWindow (bfv/overlay.py)"]
```

### دورة الإطار الواحد داخل `LiveOverlayApp._capture_tick` ([`main.py`](../main.py))
1. **تحديث الإعدادات والحساب النشط:** يستدعي `_check_config_hot_reload()`، ثم يتحقق عبر `RobloxAccountManager.resolve_for_pid` من عملية Roblox صاحبة نافذة الالتقاط لتبديل مسارات المخزون والسجل عند تغيّر الحساب (`L579-L638`).
2. **مراقبة نقر خانة البحث (إن كنا في التبادل):** يستدعي `fill_queue.poll_picker_tile_click(...)` لرصد ضغطة الماوس فوق شبكة `+ Search` (`L640-L651`).
3. **التقاط الإطار والفحص السريع للفروق:** يجلب الإطار عبر `capturer.grab_with_info(...)`، ويحسب فرق مصغّر رمادي (`quick_diff`) لتخطي إعادة التحليل البصري الثقيل إذا لم تتغير الشاشة ولم تتغير نسخة كاش OCR (`detector.cache_version`) (`L658-L755`).
4. **التحليل البصري والتثبيت الزمني:** يستدعي `detector.analyze_frame(...)` ثم `stabilizer.update(frame, raw)` لإنتاج كائن `FrameAnalysis` مستقر (`L701-L705`).
5. **التفرع حسب حالة التبادل (`effective_trade`):**
   - **خارج التبادل (`not effective_trade`، `L787-L905`):**
     - إذا كنا للتو داخل تبادل، يفتح نافذة مراقبة رسالة النتيجة عبر `completion.on_trade_closed()`، ويصفر حالة الجلسة المؤقتة.
     - إذا كانت `completion.is_watching_outcome()` نشطة، يفحص أعلى الشاشة عبر `detector.detect_trade_outcome_toast`؛ ولا يسجّل الصفقة في `TradeLedger` ولا يعدّل `InventoryTracker` إلا إذا عادت النتيجة `"completed"`.
     - إذا كان التبويب `"treasure"`، يحدّث المخزون من البطاقات المؤكدة بـ `ocr`/`hybrid`، وعند إغلاق التبويب بعد تمرير كامل من الأعلى للأسفل (`>= 8` أنواع) يستدعي `inventory.reconcile_full_sweep`.
   - **داخل التبادل (`effective_trade`، `L906-L1398`):**
     - يفصل البطاقات إلى `raw_your_offer` (يسار `split_x`) و`their_offer` (يمين `split_x`).
     - أثناء فتح `+ Search` (`analysis.left_picker_open`)، يبني `your_offer` تركيبيًا من آخر عرض معروف مضافًا إليه العناصر المؤكدة بتغيّر شريط `Value: $...` (`picker-verified`).
     - يرصد رسائل امتلاء سعة الطرف المستلم (`blocked_trade_fruit` / `receiver_capacity`) ويقيّد العنصر في حدود هذه الجلسة فقط (`_trade_blocked_slugs` و`_trade_max_slug_qty`).
     - يحسب `evaluate_trade`، ويحدّث `behavior_ai` و`flight_recorder`، ثم يطلب الاقتراحات من `advisor.advise(...)`.
     - يمرر المخرجات على `logic_auditor.audit_trade_tick(...)` لتنقية أي اقتراح يخالف شروط الربح أو السعة أو فرق `Beli`.
     - يحدّث `anti_swap.update(...)`، و`smart_audio`، و`completion.observe_in_trade(...)`، ويزامن قائمة `TradeFillQueue` وحافظة `Ctrl+V`.
6. **بث الحالة للواجهة وتنظيم السرعة:** يجمع كل شيء في `OverlayState` ويرسله بإشارة Qt `state_ready` إلى `LiveOverlayWindow.update_state`، ثم ينام للمدة المتبقية حسب كون المشهد نشطًا (`active_interval = 1/fps`) أو خاملًا (`idle_interval = 0.45s`) (`L1410-L1452`).

---

## 4. خريطة الوحدات ومسارات الاستدعاء

### ملفات الجذر
- [`main.py`](../main.py) — الصنف المحوري `LiveOverlayApp`، الجسر `_OverlayBridge`، تهيئة الأولوية المنخفضة `_set_low_process_priority`، وحارس النسخة الواحدة `_ensure_single_overlay_instance`.
- [`live_runner.py`](../live_runner.py) — مشرف التشغيل وإعادة التحميل التلقائي عند تعديل `main.py` أو `bfv/*.py`.
- [`doctor.py`](../doctor.py) — الدالة `run_doctor()` لفحص سلامة البيئة والكاش والنماذج والسجلات مع اختبارات دخان سريعة.
- [`train_ml.py`](../train_ml.py) — أداة CLI لتشغيل `harvest_screenshot_file` وتدريب المصنّفات الثلاثة خارج وقت اللعب أو أثنائه.
- [`test_screenshot.py`](../test_screenshot.py) — أداة يدوية لتجربة `FruitDetector` على صورة ثابتة وحفظ معاينة.

### وحدات الحزمة `bfv/`
| الوحدة | الأصناف / الدوال الأساسية | تتصل بـ / تعتمد على |
|---|---|---|
| [`bfv/models.py`](../bfv/models.py) | `FruitItem`, `DetectedFruit`, `FrameAnalysis`, `PriceChange`, `CashBenchmark`, `CashValuation`, `CashDealAudit`, `compute_cash_valuation`, `audit_cash_deal`, `parse_value`, `format_value`, `normalize_name` | العقد المشترك بين كل الوحدات (لا تستورد أي وحدة أخرى من `bfv`). |
| [`bfv/config.py`](../bfv/config.py) | `AppConfig`, `DEFAULT_CONFIG`, `load_config`, `update_config_values`, `parse_schedule_seconds` | تُستخدم في `main.py` و`account_menu.py` و`doctor.py`. |
| [`bfv/capture.py`](../bfv/capture.py) | `CaptureRegion`, `LiveScreenCapturer`, `grab_with_info`, `find_roblox_region` | Win32 `user32`, `dxcam`, `mss`. تعطي الإطار ومعرّف `hwnd` لـ `main.py`. |
| [`bfv/scraper.py`](../bfv/scraper.py) | `PriceCatalog`, `CANONICAL_FRUIT_BELI`, `fetch_live_async`, `load_cache` | تجلب القيم والأيقونات من `bloxfruitsvalues.com` وتغذي `detector` و`advisor` و`ml_model`. |
| [`bfv/detector.py`](../bfv/detector.py) | `FruitDetector` (`analyze_frame`, `_analyze_trade_window`, `_prepare_trade_slot`, `detect_items_tab`, `detect_trade_error_toast`, `detect_trade_outcome_toast`)، `DetectionStabilizer` | تستخدم `PriceCatalog`, `ml_model`, `RapidOCR`, `rapidfuzz`, `OpenCV`. |
| [`bfv/ml_model.py`](../bfv/ml_model.py) | `FruitMLClassifier`, `QuantityMLClassifier`, `TradeSlotMLClassifier` | استخراج سمات البطاقات وتدريب/توقّع المصنّفات الخطية بـ `NumPy`. |
| [`bfv/auto_trainer.py`](../bfv/auto_trainer.py) | `AutoMLTrainer`, `audit_ml_models`, `harvest_screenshot_file` | خيط خلفي يراقب العينات الجديدة و`screenshots/` ويعيد تدريب/تحميل النماذج. |
| [`bfv/advisor.py`](../bfv/advisor.py) | `InventoryTracker`, `TradeAdvisor` (`advise`, `suggest_upgrade_targets`, `suggest_trade_ladder`, `_snipe_affordable_targets`), `evaluate_trade`, `compute_beli_diff_pct`, `TradePattern`, `TradeVerdict`, `TradeAdvice` | قلب منطق التقييم والمخزون وبناء العروض؛ يتكامل مع `PriceCatalog` و`TradeBehaviorAI`. |
| [`bfv/search_helper.py`](../bfv/search_helper.py) | `TradeFillQueue`, `FillStep`, `FillQueueSnapshot`, `compute_search_plan`, `search_query_for_item`, `copy_to_clipboard` | تدير طابور التعبئة المتسلسل (`Ctrl+V` / `F1`) وتتبع الإضافة عبر البطاقات أو شريط `Beli`. |
| [`bfv/trade_ledger.py`](../bfv/trade_ledger.py) | `AntiSwapGuard`, `TradeLedger`, `TradeCompletionTracker`, `ShieldAlert`, `QuotaStatus` | حماية فرق القيمة عند `Ready!`، تأكيد اكتمال الصفقة برسالة اللعبة، وسجل الحصة/الربح. |
| [`bfv/behavior_ai.py`](../bfv/behavior_ai.py) | `TradeBehaviorAI` (`observe_trade_tick`, `finalize_session`, `live_opponent_profile`, `combo_conversion_ev`, `learned_pay_ratio`) | إحصاءات بايزية محلية لاستجابة الخصم ونسب القبول واحتمال امتلاء السعة. |
| [`bfv/trade_flight_recorder.py`](../bfv/trade_flight_recorder.py) | `TradeFlightRecorder` (`observe_in_trade`, `finalize_session`, `get_server_meta_radar`) | تسجيل اختياري ومحدود الحجم لمسار جلسات التداول ولقطات التحول وإحصاءات العروض. |
| [`bfv/logic_auditor.py`](../bfv/logic_auditor.py) | `LogicAuditor` (`audit_trade_tick`) | حارس فوري ينقّي `advice.patterns` من أي مخالفة ويسجّل الحالات الشاذة في `logs/logic_audit.jsonl`. |
| [`bfv/overlay.py`](../bfv/overlay.py) | `LiveOverlayWindow`, `OverlayState` (`update_state`, `paintEvent`, `_draw_trade_calculator_hud`, `_draw_trade_advisor_panel`, `_draw_ctrlv_space_monitor`, `_draw_shield_banner`) | نافذة PySide6 شفافة بـ `LWA_COLORKEY` و`WDA_EXCLUDEFROMCAPTURE` واختصارات Win32. |
| [`bfv/overlay_recorder.py`](../bfv/overlay_recorder.py) | `OverlayRecorder` (`inspect_paint_layout`, `request_manual_snapshot`) | يرصد تداخل الشارات مع الـHUD أو القفزات المفاجئة ويسجل `overlay_events.jsonl`. |
| [`bfv/diagnostics.py`](../bfv/diagnostics.py) | `HealthMonitor`, `TraceLogger`, `rotate_file_if_large` | تتبع زمن الإطارات والاستثناءات وتدوير ملفات السجلات. |
| [`bfv/accounts.py`](../bfv/accounts.py) | `RobloxAccountManager`, `AccountProfile` (`resolve_for_pid`, `analyze_empire`, `check_cross_account_rescue`) | ربط نافذة Roblox بمعرّف الحساب لعزل المخزون والسجل، ومقارنة المخزون بين الحسابات كمعلومة استرشادية. |
| [`bfv/account_menu.py`](../bfv/account_menu.py) | `AccountControlMenu`, `CashPriceMenuDialog`, `AccountLauncherStore` | نافذة التحكم بالحسابات وإعدادات تسعير `EGP`/`USDT` وقائمة أسعار كل العناصر وحاسبة الصفقات (`Alt+A` أو `menu.bat`). |
| [`bfv/sandbox_browser.py`](../bfv/sandbox_browser.py) | `SandboxBrowserWindow`, `_SandboxPage` | متصفح `QtWebEngine` معزول لكل ملف جلسة محلي لاعتراض رابط `roblox-player:` وإغلاق نفسه بعد التشغيل. |
| [`bfv/smart_audio.py`](../bfv/smart_audio.py) | `SmartAudioCue` | توليد وتشغيل 3 نغمات WAV قصيرة منخفضة الصوت في الذاكرة عبر `winsound`. |

### من أين تبدأ حسب نوع التعديل؟
- **تعديل رسم الواجهة أو مواضع اللوحات:** ابدأ من [`bfv/overlay.py`](../bfv/overlay.py) (`OverlayState` و`paintEvent`)، وتحقق من تمرير الحقول في [`main.py`](../main.py) (`L1410-L1436`).
- **تعديل قراءة البطاقات أو `Ready!` أو رسائل الشاشة:** ابدأ من [`bfv/detector.py`](../bfv/detector.py) (`_analyze_trade_window` و`DetectionStabilizer.update`)، وانتبه لأن أي حقل جديد في `FrameAnalysis` **يجب تمريره أيضًا داخل `DetectionStabilizer.update`**!
- **تعديل شروط الاقتراحات أو الربح أو `Beli`:** ابدأ من [`bfv/advisor.py`](../bfv/advisor.py) (`compute_beli_diff_pct`, `_find_best_win_candidates`, `_select_diverse_patterns`, `advise`)، ثم راجع الحارس المقابل في [`bfv/logic_auditor.py`](../bfv/logic_auditor.py).
- **تعديل سلوك `Ctrl+V` / `F1` أو نصوص البحث:** ابدأ من [`bfv/search_helper.py`](../bfv/search_helper.py) (`compute_search_plan`, `TradeFillQueue.activate`, `sync_with_offer`)، وراجع نقاط استدعائها في [`main.py`](../main.py).

---

## 5. العقود المشتركة (`Shared Contracts`)

الحفاظ على العقود التالية يمنع الأعطال الصامتة بين الرؤية والمنطق والواجهة:

1. **[`bfv/models.py`](../bfv/models.py):**
   - `FruitItem`: يمثل عنصرًا من الكتالوج؛ الحقل `physical_value` و`perm_value` هما قيم السوق التقديرية (`BFV`)، بينما `beli_price` هو سعر العنصر داخل اللعبة (`$ Beli`). دالة `value_for_mode(mode)` ترجع `perm_value` إن وُجد في وضع `"perm"` وإلا ترجع `physical_value`.
   - `DetectedFruit`: يربط `FruitItem` بمستطيل `bbox=(x, y, w, h)` بالإحداثيات الأصلية للإطار الملتقط، مع `quantity` و`confidence` و`method` (`"ocr"`, `"hybrid"`, `"visual-live"`, أو `"picker-verified"` للعناصر المركّبة أثناء فتح البحث).
   - `FrameAnalysis`: مخرج الرؤية لكل إطار. **قاعدة حرجة:** ينتجه `FruitDetector.analyze_frame` ثم يعيد `DetectionStabilizer.update` بناء نسخة جديدة منه؛ أي حقل يُضاف إلى `FrameAnalysis` في `models.py` يجب نسخه صراحةً في `DetectionStabilizer.update` وإلا سيفقد قيمته في التشغيل الحي.
2. **`OverlayState` في [`bfv/overlay.py`](../bfv/overlay.py) (`L75-L100`):**
   - هو العقد الوحيد المسموح بعبوره من خيط الرؤية (`LiveVisionLoop`) إلى خيط الواجهة (`Qt GUI thread`) عبر الإشارة `_OverlayBridge.state_ready`. لا تستدعِ دوال رسم أو تعديل نوافذ Qt مباشرة من خيط الرؤية.
   - أي حقل بصري جديد يُعرض على الشاشة يجب تضمينه أيضًا في `LiveOverlayWindow._build_render_signature` (`bfv/overlay.py:253-341`) حتى لا يتجاهل `update_state` إعادة الرسم عند تغيّره.
3. **شفافية Win32 واستبعاد الالتقاط في [`bfv/overlay.py`](../bfv/overlay.py) (`L142-L189`):**
   - يعتمد الـOverlay على مفتاح لوني `COLORKEY_RGB = (1, 2, 3)` مع `SetLayeredWindowAttributes(..., LWA_COLORKEY)` و`SetWindowDisplayAffinity(..., WDA_EXCLUDEFROMCAPTURE)`، ويتعمّد **عدم** تفعيل `WA_TranslucentBackground` لأن Windows DWM يرفض `WDA_EXCLUDEFROMCAPTURE` مع `UpdateLayeredWindow`، مما يجعل الكاشف يلتقط رسومات الـOverlay نفسها ويسبب وميضًا مستمرًا.

---

## 6. الإعدادات والبيانات المحلية

*(راجع جدول المفاتيح الكامل في [`docs/configuration-and-data.md`](configuration-and-data.md)؛ نلخص هنا سلوك التحديث الحي مقابل إعادة التشغيل فقط).*

### ما يتحدّث أثناء التشغيل (Hot-Reload من `config.json` كل ~2.5 ثانية)
في `LiveOverlayApp._check_config_hot_reload` ([`main.py`](../main.py) `L484-L505`):
- `fps`، `account_menu_enabled`، `ai_autopilot`، `record_trade_dataset`، `smart_audio_enabled`، `chat_enabled`، `min_profit_worth`، `min_win_pct`، `max_win_pct`، `max_patterns`، `max_trades_8h`، `enable_trace`، `anchor_price_egp`، `usdt_to_egp`، `show_cash_on_overlay`، `menu_font_scale`، `overlay_font_scale`.

إعدادا حجم الخط منفصلان داخل قسم **Overlay Options & Clickable Controls** في قائمة `Alt+A`: **Menu text size** يغيّر القائمة فقط، و**In-game overlay text** يغيّر Overlay اللعبة فقط. كلاهما من 75% إلى 150%، ويُحفظ فورًا في `config.json`؛ تحديث الـOverlay حيّ دون إعادة تشغيل. `menu.bat` بديل لفتح القائمة إذا كان اختصار `Alt+A` معطّلًا. هذان الإعدادان يغيّران حجم النص لا مقياس الشاشة أو دقة التقاط Roblox. للتوافق، يستخدم المفتاحان الجديدان قيمة `font_scale` القديمة إذا لم تكن لهما قيمة منفصلة بعد.

### ما يحتاج إجراءً إضافيًا أو إعادة تشغيل
- `default_price_mode`, `roblox_only`, `trade_split_default`: تُقرأ عند بدء `LiveOverlayApp.__init__` كقيم ابتدائية (ويمكن تبديلها حيًا أثناء الجلسة بالاختصارات `F10`, `F7`, `F6`).
- `max_trade_slots`: يُمرر إلى `TradeAdvisor` عند التهيئة فقط (`main.py:165`) ولا يُحدّث داخل `_check_config_hot_reload`.
- `price_refresh_schedule`: يُقرأ عند إنشاء `PriceCatalog` في بداية التشغيل (ويمكن فرض تحديث فوري عبر `F9`).
- خيارات سطر الأوامر (`--fps`, `--screen`, `--schedule`, `--trace`): تطبق عند الإقلاع؛ لاحظ أن حفظ تعديل لاحق على `config.json` قد يعيد تطبيق `fps` و`enable_trace` من الملف.

### بنية مسارات الكتابة المحلية (دون فحص محتوياتها الخاصة)
- `cache/`: كاش الأسعار والأيقونات (`prices.json`, `icons/`)، أوزان النماذج (`*_ml_model.npz`)، ذاكرة البطاقات (`card_memory.npz`)، المخزون وسجل الصفقات الافتراضي (`my_inventory.json`, `trade_history.jsonl`)، ملفات الحسابات المعزولة (`accounts/inv_<uid>.json`, `accounts/trades_<uid>.jsonl`, `accounts/profiles.json`, `accounts/launcher_accounts.json`)، جلسات المتصفح المعزول (`browser_sessions/<key>/`)، إحصاءات السلوك (`trade_behavior_ai.json`)، مسجل التداول (`trade_dataset/`)، وملخصات الصحة (`health_status.json`, `logic_audit_summary.json`, `ml_audit_report.json`).
- `logs/`: استثناءات التشغيل (`errors.jsonl`) وتدقيق المنطق (`logic_audit.jsonl`, `logic_anomalies/`).
- الجذر و`debug_frames/`: `trace.log`، `overlay_events.jsonl`، ولقطات تصحيح تخطيط الواجهة عند ضغط `F3` أو حدوث تداخل.

---

## 7. الأسعار، التداول، التعلّم، والتشخيص

### أ) الأسعار وفصل `BFV` عن `Beli`
- **قيمة السوق التقديرية (`BFV`):** تُجلب من صفحات `bloxfruitsvalues.com` وخريطة موقعه (`sitemap`) عبر [`bfv/scraper.py`](../bfv/scraper.py) (`fetch_live_async`). تُخزّن في `FruitItem.physical_value` و`FruitItem.perm_value` وتُستخدم لحساب الربح/الخسارة (`WIN / FAIR / LOSE`).
- **قيمة اللعبة (`Beli`):** تُخزّن في `FruitItem.beli_price`. لمنع أخطاء انزلاق القيم بين البطاقات المتجاورة في صفحات الموقع، يفرض `CANONICAL_FRUIT_BELI` في [`bfv/scraper.py`](../bfv/scraper.py) (`L38-L86`) جدول أسعار ثابتًا لـ 43 فاكهة فيزيائية عند الجلب وعند `load_cache()`.
- **معاملة العناصر الخاصة في `Beli`:** داخل [`bfv/advisor.py`](../bfv/advisor.py)، تعيد `_trade_beli_price` (`L33-L37`) القيمة `0` لأي عنصر من فئة `Limiteds` أو `Gamepasses`، وتضبط `_beli_limit_for_items` (`L40-L49`) سقف الفرق المسموح به إلى `100.0%` بوجود عنصر خاص أو وضع `perm`، وإلى `40.0%` للفواكه الفيزيائية العادية باستخدام تقريب للأعلى `math.ceil` في `compute_beli_diff_pct` (`L52-L75`).

### ب) منطق المستشار، الشات مقابل البحث، وسعة الطرف الآخر
- **تمييز `chat_enabled` عن `+ Search`:** تعطيل `chat_enabled` في `config.json` يمنع اقتراحات مراسلة الطرف الآخر (`direction="ask_them"` مثل `ASK UPGR` و`ASK ADD`) في [`bfv/advisor.py`](../bfv/advisor.py) (`L1705-L1755`, `L2082`). عندما يكون عرض الخصم فارغًا والشات مغلقًا، يقترح المستشار عروضًا افتتاحية (`_suggest_opening_offers`) من مخزون المستخدم نفسه لتوضع عبر خانة `+ Search` داخل نافذة التبادل.
- **قنص الهدف الجزئي (`Target Sniping`):** عندما يكون مجموع عرض الخصم أكبر مما يغطيه مخزون المستخدم الواقعي (`< 62%` من إجمالي الخصم)، تبحث `_snipe_affordable_targets` (`bfv/advisor.py:1480-1630`) عن أفضل عنصر مفرد داخل عرض الخصم يمكن الفوز به بصفقة واقعية وتوسمه بـ `tag="TARGET"`.
- **سعة الطرف المستلم (`No Space`):** تقرأ `detect_trade_error_toast` (`bfv/detector.py:1750-1830`) الشريط الأحمر العلوي (`Receiver cannot receive ... capacity of N`) في خيط خلفي، أو يربطها `main.py` (`L1002-L1038`) بنقرة `+ Search` متبوعة بظهور الشريط الأحمر دون زيادة `Value: $...`. يُحفظ القيد في `_trade_blocked_slugs` و`_trade_max_slug_qty` **لجلسة التبادل الحالية فقط** (يُمسح فور الخروج من التبادل في `main.py:839-841`) ولا يخصم العنصر من مخزون المستخدم.

### ج) الفصل بين أنظمة التسجيل والتعلّم الثلاثة
1. **مصنّفات الرؤية (`FruitMLClassifier`, `TradeSlotMLClassifier`, `QuantityMLClassifier` في [`bfv/ml_model.py`](../bfv/ml_model.py)):** نماذج تصنيف صوري خطية (Ridge warm-start + AdamW Softmax) تتدرّب على بطاقات اصطناعية مولّدة من الأيقونات + قصاصات حقيقية محفوظة محليًا.
   - **حدود منهجية مهمة:** الدالة `audit_ml_models` في [`bfv/auto_trainer.py`](../bfv/auto_trainer.py) (`L36-L125`) تفحص النماذج على **نفس مجلدات العينات الحقيقية** (`training_samples/`, `trade_samples/`, `qty_samples/`) التي استُخدمت في التدريب، كما أن تسمية القصّاصات المجمّعة آليًا تعتمد على نتيجة OCR. لذلك لا تمثّل نسب `Self-Audit` مقياس تعميم مستقلًا (Holdout Accuracy).
2. **سجل الصفقات الحسابي (`TradeLedger` + `TradeCompletionTracker` في [`bfv/trade_ledger.py`](../bfv/trade_ledger.py)):** دفتر محاسبي محلي، لا يتعلم نماذج، بل يسجّل الصفقة ويخصم/يضيف عناصرها في `InventoryTracker` فقط عند رصد رسالة `"Trade completed!"` عبر `detect_trade_outcome_toast` (أو ضغط المستخدم `Alt+S` يدويًا)، ويمسح التسليح عند `"Trade cancelled!"` أو انتهاء المهلة لمنع الخصم الخاطئ.
3. **التعلّم السلوكي ومسجل الجلسات (`TradeBehaviorAI` في [`bfv/behavior_ai.py`](../bfv/behavior_ai.py) + `TradeFlightRecorder` في [`bfv/trade_flight_recorder.py`](../bfv/trade_flight_recorder.py)):**
   - `TradeBehaviorAI`: يحدّث عدّادات بايزية متناقصة (`DECAY = 0.985`) لنسب قبول العروض وجاذبية الفواكه وتكرار امتلاء السعة، ويصنّف سلوك المفاوض اللحظي (`Eager Buyer`, `Calculator Check`, `Flexer`, `Negotiator`) لضبط نسبة العرض المستهدفة ضمن نطاق الصفقات الرابحة فقط.
   - `TradeFlightRecorder`: مسجل أحداث وإطارات مفتاحية محلي ومقيّد بسقف حلقي (`max_frames=120`, `max_episodes=500`) وقابل للإيقاف عبر `record_trade_dataset=false`، ويستخرج منه `get_server_meta_radar()` تكرار العروض محليًا (لا يتصل بأي خادم خارجي). أحداث تغيّر العرض تحفظ قبل/بعد وتفاصيل `ADD`/`REMOVE` وتغيّر الكمية مع ثقة/طريقة الكشف. بعد كل جلسة محفوظة يُحدّث `cache/trade_dataset/latest_diagnostics.md` كملخص محلي منقّح؛ وتُلزم `AGENTS.md` و`docs/AI_WORKFLOW_PROMPT.md` وكلاء المشروع بقراءته تلقائيًا عند تشخيص مشكلة تداول.
   - **تمييز مهم:** `TradeBehaviorAI` يتعلم إحصائيًا من Ready/إتمام/رفض/امتلاء السعة لتحسين اقتراحات التداول، لكنه لا يقرأ `episodes.jsonl` لتشخيص أخطاء الكشف. `AutoMLTrainer` يتعلم تصنيف الصور من القصاصات المعلّمة، ولا يستهلك سجل الرحلات. لذلك لا يوجد حاليًا نموذج يقرأ سجل الأحداث ويصدر تشخيصًا تلقائيًا؛ شارك episode منقحًا مع المساعد عند الحاجة لتحليل يدوي.

### د) التشخيص والحماية
- **`AntiSwapGuard` ([`bfv/trade_ledger.py`](../bfv/trade_ledger.py) `L100-L145`):** يطلق تنبيه `SCAM_READY` فقط عندما يكون `their_ready=True` ويكون عرض المستخدم أكبر من عرض الخصم بفارق لا يقل عن `max(3_000_000, int(your_total * 0.25))`.
- **`LogicAuditor` ([`bfv/logic_auditor.py`](../bfv/logic_auditor.py)):** يعمل على كل دورة تبادل كحارس نشط يحذف من `advice.patterns` أي نمط خاسر (`profit <= 0`) أو غير متوافق مع `beli_ok` أو متجاوز لسعة الطرف الآخر، كما يقارن مجموع `Beli` للخانات اليسرى المكتشفة مع رقم `Value: $X` المقروء بـ OCR عند إغلاق البحث ويسجّل الحالات الشاذة محليًا في `logs/logic_audit.jsonl` (بسقف `max_anomaly_frames=30`). **ملاحظة:** السجلات محلية بالكامل ولا تُرسل تلقائيًا إلى أي مساعد أو خدمة خارجية.

---

## 8. مساعدات البرمجة وإدارة السياق (`AI Context & Rules`)

يحتوي المستودع على نوعين مختلفين تمامًا من ملفات الذكاء الاصطناعي يجب عدم الخلط بينهما:

### 1. ملفات تعليمات وحماية لمحررات/وكلاء الكود
- **[`AGENTS.md`](../AGENTS.md):** التعليمات المرجعية العامة لأي وكيل برمجة (قيود Windows/PySide6، الحفاظ على عقود `bfv/models.py`، حظر وضع الأسرار، منع قراءة المجلدات الخاصة `cache/` و`logs/` و`debug_frames/` و`screenshots/`، ومنع تشغيل الاختبارات دون طلب).
- **[`CLAUDE.md`](../CLAUDE.md):** ملف توجيه خاص بأداة **Claude Code CLI** يحيل إلى `AGENTS.md` وينبّه إلى التفرقة بين Claude Code وتطبيق Claude Desktop.
- **[`.clinerules/01-project-context.md`](../.clinerules/01-project-context.md) و[`.clineignore`](../.clineignore):** قواعد إضافة **Cline** في VS Code مع ملف استبعاد يمنع Cline تقنيًا من فهرسة أو قراءة `cache/` و`logs/` و`debug_frames/` و`screenshots/` و`.venv/` و`*.log` و`*.jsonl` و`*.npz` و`.env*`.

### 2. السكريبت المستقل [`bfv-ai.ps1`](../bfv-ai.ps1) (مخاطر مؤكدة من الكود)
هذا السكريبت أداة محادثة محلية منفصلة عبر PowerShell ترسل طلبات HTTP مباشرة إلى خادم **Ollama** على `http://127.0.0.1:11434/api/chat`، و**لا يقرأ** `AGENTS.md` ولا `.clineignore`. الفحص المباشر لشيفرته (`L1-L26`) يُظهر النواقص والمخاطر التالية:
1. **عدم استبعاد مجلدات البيانات الخاصة:** المتغير `$excluded` (`L4`) يستبعد فقط `".git", ".venv", "node_modules", "__pycache__"`، و**لا يستبعد** `cache/` أو `logs/` أو `debug_frames/` أو `screenshots/`.
2. **تسريب بيانات التشغيل والحسابات إلى سياق Ollama المحلي:** لأن `$extensions` (`L5`) تشمل `".json"`، ولأن `Get-ChildItem $Root -Recurse -File | Select-Object -First 40` (`L7-L15`) يجمع أول 40 ملفًا في الشجرة، فإن السكريبت يلتقط تلقائيًا ملف `config.json` وملفات `.json` داخل `cache/` (بما فيها ملفات الحسابات والمخزون تحت `cache/accounts/`) ويحقن محتواها الخام داخل رسالة `system` المرسلة إلى النموذج (حتى سقف `120,000` حرف).
3. **ارتباط بجهاز واحد:** يثبّت مسارًا مطلقًا `$Root` واسم نموذج محدد `$Model = "qwen25-stable:latest"` (`L1-L2`) قد لا يوجد على جهاز آخر.

---

## 9. كيف تضيف ميزة أو تعدّل الكود بأمان؟

1. **افحص الحالة الحالية أولًا:** اقرأ [`docs/AGENT_HANDOFF.md`](AGENT_HANDOFF.md) لمعرفة المشاكل المفتوحة وما إذا كان `run.bat` يعمل حاليًا لدى المستخدم (تذكر أن حفظ أي ملف في `main.py` أو `bfv/*.py` سيعيد تشغيل الـOverlay خلال ~1 ثانية).
2. **حدّد طبقة المسؤولية:**
   - رؤية/OCR فقط ← [`bfv/detector.py`](../bfv/detector.py) (ولا تضع فيها منطق ربح أو حافظة).
   - حسابات ربح/مخزون/اقتراحات ← [`bfv/advisor.py`](../bfv/advisor.py) + حارس متطابق في [`bfv/logic_auditor.py`](../bfv/logic_auditor.py).
   - طابور البحث والحافظة ← [`bfv/search_helper.py`](../bfv/search_helper.py).
   - رسم شاشة شفافة ← [`bfv/overlay.py`](../bfv/overlay.py) عبر `OverlayState` فقط.
3. **راجع العقود المتأثرة:** إذا أضفت حقلًا إلى `FrameAnalysis` في [`bfv/models.py`](../bfv/models.py)، مرّره في **كلا** الموضعين: `FruitDetector` **و**`DetectionStabilizer.update`. وإذا أضفت عنصرًا مرئيًا إلى `OverlayState`، أضفه إلى `_build_render_signature`.
4. **احترم حساسية Win32 والخصوصية:** لا تستخدم `WA_TranslucentBackground` على نافذة الـOverlay، ولا تقرأ كوكيز أو جلسات متصفح، ولا تكتب مسارات مطلقة ثابتة، واجعل أي حفظ على القرص ذريًا عبر ملف مؤقت `.tmp` ثم `Path.replace()` كما تفعل الوحدات الحالية.
5. **حدّث التوثيق وسجل التسليم:** حدّث [`docs/AGENT_HANDOFF.md`](AGENT_HANDOFF.md) بما تغيّر وما تم التحقق منه فعليًا مقابل ما يحتاج تجربة داخل اللعبة.
6. **حافظ على عقود الأمان:** عند أي تعديل في Supabase أو Edge Function أو `web/`، راجع [`docs/security-architecture.md`](security-architecture.md) ونفّذ قائمة الفحص الأمني قبل النشر.

---

## 10. القيود والديون التقنية المؤكدة من الكود

نفصل هنا بين **مشاكل/قيود مؤكدة بأدلة مباشرة في الشيفرة** وبين **مقترحات تحسين مستقبلية**:

### أ) مشاكل وقيود مؤكدة في الكود الحالي
1. **إسقاط حقول البحث الفارغ في `DetectionStabilizer.update` ([`bfv/detector.py`](../bfv/detector.py) `L2566-L2582`):** يحسب `_analyze_trade_window` الحقلين `picker_empty_results` و`picker_query_text` (`L1986-L1987`)، لكن `DetectionStabilizer.update` يعيد إنشاء `FrameAnalysis` دون تمريرهما، فتصل قيمتهما دائمًا `False` و`""` إلى `main.py` (`L984`).
2. **فجوات بقاء/اختفاء قيمة الطرف الآخر عند `Ready!` والعد التنازلي ([`bfv/detector.py`](../bfv/detector.py) `L1376-L1408`، [`main.py`](../main.py) `L975-L979`، [`bfv/overlay.py`](../bfv/overlay.py) `L510-L519`):**
   - استرجاع الإضاءة في `_prepare_trade_slot` مشروط بكون `side_ready=True`؛ أي تأخر لإطار واحد في `_check_ready_strip` أو حجب جزئي بواسطة رقم العد التنازلي الكبير (`10..1`) قد يُسقط الخانة.
   - احتفاظ `main.py` بـ `_last_their_offer` يعمل فقط إذا أصبحت قائمة `their_offer` فارغة تمامًا (`not their_offer`)، فلا يحمي من سقوط فاكهة واحدة من أصل فاكهتين أو أكثر، كما لا يعيد حقن البطاقة في `analysis.detections` فتختفي شارة القيمة المرسومة فوق الخانة، دون إظهار حالة «قراءة غير مؤكدة».
3. **قيود مطابقة الاختصارات في البحث (`Auto Swap`) ([`bfv/search_helper.py`](../bfv/search_helper.py) و[`bfv/detector.py`](../bfv/detector.py) `L822-L850`):**
   - يعمل `compute_search_plan` بمرحلتين اعتمادًا على **شنطة الحساب الفعلية (`owned_stock`)** (ويرجع للكتالوج فقط إذا لم تُمسح الشنطة بعد): يستخدم الاختصار السريع (`3..5` حروف) متى خلا من أي تشابه (جزئي أو تسلسل حرفي `subsequence` أو حرف تحريري واحد) مع الفواكه الأخرى التي تملكها، وفور رصد أي تشابه مع فاكهة موجودة في شنطتك (مثل امتلاك `Magma` عند البحث عن `Mammoth`، أو `Light` عند البحث عن `Lightning`) يضع **الاسم الكامل الدقيق** (`mammoth`، `lightning`) تلقائيًا ولا يزعجك بتحذيرات لعناصر غير موجودة في شنطتك.
   - لا يزال `_match_text_to_item` في `detector.py` يقفز مباشرة من التطابق الحرفي في `_alias_map` إلى مطابقة تقريبية `rapidfuzz` (`>= 74%`) دون طبقة بادئة/اختصار صريحة ودون كشف الالتباس بين نتيجتين متقاربتين.
4. **اقتران عالٍ في [`main.py`](../main.py) (~1580 سطرًا) و[`bfv/detector.py`](../bfv/detector.py) (~2580 سطرًا):** تجمع `LiveOverlayApp._capture_tick` منطق الكشف وتثبيت العروض والحافظة والصوت والتسجيل في دالة واحدة طويلة، مما يستدعي حذرًا شديدًا عند تعديل انتقالات الحالة.
5. **تقييم `Self-Audit` غير معزول عن بيانات التدريب ([`bfv/auto_trainer.py`](../bfv/auto_trainer.py) `L36-L125`):** يفحص النماذج على نفس مجلدات العينات المستخدمة في التدريب، ولا توجد مجموعة اختبارات آلية شاملة (`pytest`/`unittest`) خارج فحوصات الدخان في [`doctor.py`](../doctor.py).
6. **نطاق استثناءات [`bfv-ai.ps1`](../bfv-ai.ps1) (`L4-L15`):** لا يستبعد `cache/` و`logs/` و`config.json` عند تجميع السياق لـ Ollama.

### ب) مقترحات تحسين (ليست أعطالًا فورية)
- فصل آلة حالة جلسة التبادل (`TradeSessionStateMachine`) من `main.py` إلى وحدة مستقلة قابلة للاختبار بمعزل عن نوافذ Win32/Qt.
- إضافة فصل Holdout حقيقي في `audit_ml_models` لقياس دقة التعميم الفعلية قبل اعتماد نموذج معاد تدريبه.
- توحيد قائمة المجلدات المستبعدة في `bfv-ai.ps1` لتطابق `.clineignore`.

### Ready-phase opponent-offer uncertainty

During the Ready/countdown phase, dimming and countdown overlays can make opponent cards unreadable. `main.py` treats a recognized-card count below the last known offer as **uncertain**, rather than interpreting the missing cards as confirmed removals. The overlay labels the retained total `THEM (LAST KNOWN)` and `LAST KNOWN / WAIT`; recommendations and queued additions are suppressed/cleared, and stale values are not used for AntiSwap warnings or trade-completion accounting. A non-empty reduced offer is accepted as current after the same signature is recognized for six consecutive frames, then advice compares that current value against yours. An empty offer remains uncertain while Ready to avoid generating opening additions from an unreadable/empty snapshot. This is deliberately conservative, but count-only comparison cannot catch every same-count fruit substitution; live verification is still required. The sanitized trade report records transitions into and out of this uncertain state as `READY_OFFER_UNCERTAIN` and `READY_OFFER_CLEAR`, including recognized/last-known card counts and the stable-frame count, without recording images or account identifiers.

### Fast no-space queue recovery

When a recent `+ Search` tile click is followed by the red receiver-capacity toast, `main.py` can identify the rejected queued fruit from the click and fast visual signal without waiting for the toast text OCR. Once that rejection is confirmed, the replacement queue may be armed while the picker remains open. Normal mode does not skip an item from elapsed time alone; if there is no safe replacement, the old clipboard entry is cleared. Live latency and false-positive behavior still require a safe in-game verification.


## Verified Patch 1-2.1 contracts (2026-12-12)

- Catalog items retain `valuation_status` (`priced`, `offer_only`, `unpriced`); O/C and C/C are not silently represented as zero-priced offers. `Skins` are a special single-value category for perm valuation and Beli handling. `perm` does not silently fall back to physical value when a perm value is absent.
- Catalog snapshots are appended to `cache/price_history.jsonl`; trade history schema v2 adds stable trade IDs, mode and per-item price snapshots while older records remain readable.
- Multiple Roblox windows with an unmatched PID enter `pid_unresolved`; account-bound writes must not silently fall through to the previously active account.
- Treasure HUD distinguishes visible viewport sum (`VISIBLE`) from saved account inventory (`BAG`) and reports scan completeness.
