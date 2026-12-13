# المعمارية وتدفّق البيانات

## الصورة العامة

`main.py` هو نقطة تجميع التطبيق: يقرأ الإعدادات، ينشئ الخدمات، يصل إشارات الواجهة بمنطق التداول، ويشغّل حلقة التقاط وتحليل في خيط خلفي. وحدات `bfv/` تفصل المسؤوليات إلى رؤية حاسوبية، أسعار، منطق تداول، تخزين، وواجهة.

```text
config.json ──> main.py / LiveOverlayApp
                     │
Roblox window ─> capture ─> detector + OCR/ML ─> DetectionStabilizer
                     │                              │
                     ├─> PriceCatalog ──────────────┤
                     ├─> InventoryTracker / TradeAdvisor / BehaviorAI
                     ├─> TradeLedger / AntiSwapGuard / completion tracker
                     └─> OverlayState ──Qt signal──> overlay.py (HUD + hotkeys)
                                      │
                                      ├─> trace / health / logic audit
                                      ├─> overlay snapshots / trade flight recorder
                                      └─> automatic ML training and model reload
```

المخطط توضيحي: بعض الخدمات تستقبل تحديثات من أكثر من مسار، والمنطق التفصيلي موجود في الشيفرة المشار إليها أدناه.

## مسار الإطار الواحد

1. `LiveOverlayApp.start()` يبدأ مزامنة الأسعار، عامل OCR، المدرب الخلفي، وخيط الالتقاط.
2. `LiveScreenCapturer` يحدد نافذة Roblox النشطة أو الشاشة الأساسية حسب وضع الالتقاط، ويحاول استخدام `dxcam` ثم مسار الالتقاط البديل.
3. `FruitDetector.analyze_frame()` يحدد الواجهة والبطاقات/الخانات، ويجمع المطابقة البصرية وOCR ونماذج ML وفق السياق.
4. `DetectionStabilizer` يقلل اهتزاز التعرّف بين الإطارات قبل استخدام النتائج في الإجماليات والتداول.
5. يحسب التطبيق القيم، حالة العرض، المخزون، الاقتراحات، شروط Beli وسعة التخزين، وسلوك التداول/التنبيهات.
6. يُرسل `OverlayState` عبر إشارة Qt إلى `LiveOverlayWindow` للرسم. أعمال الالتقاط وOCR والتخزين الخلفية لا تُرسم مباشرة من خيط العامل.

حلقة الالتقاط تقلل معدل الفحص عندما لا تظهر بطاقات، وتستعيد حالة التثبيت بعد أخطاء متكررة. الإعداد `fps` هو سقف مستهدف للمشهد النشط وليس ضمانًا لمعدل ثابت.

## الحدود والمسؤوليات

- **واجهة/تنسيق:** `main.py` و`bfv/overlay.py` و`bfv/account_menu.py`.
- **الرؤية:** `bfv/capture.py` و`bfv/detector.py` و`bfv/ml_model.py` و`bfv/models.py`.
- **السوق والتداول:** `bfv/scraper.py` و`bfv/advisor.py` و`bfv/search_helper.py` و`bfv/trade_ledger.py`.
- **التعلّم والتسجيل:** `bfv/behavior_ai.py` و`bfv/auto_trainer.py` و`bfv/trade_flight_recorder.py`.
- **التشخيص:** `bfv/diagnostics.py` و`bfv/logic_auditor.py` و`bfv/overlay_recorder.py` و`doctor.py`.
- **التشغيل:** `live_runner.py` يراقب تعديلات ملفات Python ويعيد تشغيل `main.py`؛ `run.bat` يطلقه.

## نقاط اقتران ينبغي مراعاتها عند التعديل

- `main.py` يربط عددًا كبيرًا من الخدمات والاختصارات وحالة التداول؛ تعديل تدفق التداول قد يحتاج مراجعة دورة الإطار والخروج معًا.
- `FrameAnalysis` و`DetectedFruit` و`FruitItem` في `bfv/models.py` هي عقود بيانات مشتركة بين الرؤية والمنطق والواجهة.
- `PriceCatalog` هو مصدر العناصر والأسعار للمطابقات والمستشار والمدرب.
- `overlay.py` يعتمد على `OverlayState`، وWin32 styles/hotkeys؛ اختبر تغييرات DPI أو التقاط النافذة على Windows.
- المسارات عادة تُبنى من مجلد `main.py`؛ ملفات `cache/` ليست مصدرًا موثوقًا ولا ينبغي تعديلها يدويًا إلا عند التشخيص المقصود.
