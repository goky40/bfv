# تقرير الأعطال والمشاكل الحالية (`CRASH_AND_ISSUES_REPORT`)

- **تاريخ الفحص:** `2026-12-13` (`Africa/Cairo, +02:00`)
- **النطاق:** فحص أسباب عدم فتح `menu.bat` / `Alt+A`، وظهور نافذة CMD السوداء مع `run.bat`، وتحذيرات خطوط Qt، وكل الاستثناءات المسجّلة في `logs/errors.jsonl` و`logs/logic_audit.jsonl` دون كشف بيانات حسابات أو أسرار.

---

## 1. سبب عدم فتح القائمة (`menu.bat` و`Alt+A`) — **[تم الإصلاح]**

| السبب | الملف والموضع | التفسير الدقيق |
|---|---|---|
| **انهيار C++ (`Access Violation`) عند فرز الجدول** | [`bfv/account_menu.py`](../bfv/account_menu.py) (`_NumericSortItem.__lt__`) | استدعاء `super().__lt__(other)` داخل صنف فرعي من `QTableWidgetItem` أثناء `setSortingEnabled(True)` في `Qt 6 / PySide6` على Windows سبّب انهياراً فورياً في C++ (`Windows fatal exception: access violation`) قبل ظهور النافذة، ولم يُسجَّل في `logs/errors.jsonl` لأنه خطأ C++ أصلي وليس استثناء Python. تم استبداله بمقارنة Python خالصة دون `super().__lt__`. |
| **بقايا استدعاء غير موجود في حوار الأسعار** | [`bfv/account_menu.py`](../bfv/account_menu.py) (`CashPriceMenuDialog._build_ui`) | وجود سطرين قديمين `self._build_hotkeys_tab()` / `tab_hotkeys` داخل `CashPriceMenuDialog` كان يسبّب `AttributeError` عند فتح زر الأسعار. تم حذفهما. |

---

## 2. تحذيرات خطوط Windows DirectWrite (`qt.qpa.fonts`) — **[تم كتمها]**

- **الرسالة:** `qt.qpa.fonts: DirectWrite: CreateFontFaceFromHDC() failed ...` لخطوط قديمة (`Small Fonts`, `Script`, `Roman`, `MS Serif`, `MS Sans Serif`, `Modern`, `Fixedsys`, `8514oem`).
- **السبب:** تحذير داخلي من Qt DirectWrite على Windows عند فحص خطوط `.fon` النقطية القديمة في النظام؛ لا يسبّب تعطل البرنامج لكنه يملأ الطرفية برسائل مزعجة.
- **الحل:** ضبط `QT_LOGGING_RULES=qt.qpa.fonts=false` قبل إنشاء `QApplication` في [`main.py`](../main.py) و[`bfv/account_menu.py`](../bfv/account_menu.py).

---

## 3. تشغيل `run.bat` في الخلفية مع واجهة مرئية — **[تم التنفيذ]**

- **المشكلة السابقة:** كان [`run.bat`](../run.bat) يشغّل `python.exe` مباشرة فتظل نافذة CMD السوداء ظاهرة دائماً، بينما نافذة الأوفرلاي تخفي نفسها عند إغلاق اللعبة.
- **الحل:**
  - افتراضياً (`debug_console: false` في `config.json` وبدون `--debug`/`--console`)، يشغّل [`run.bat`](../run.bat) المشرف [`live_runner.py`](../live_runner.py) عبر `pythonw.exe` مع راية `CREATE_NO_WINDOW` (`0x08000000`) فلا تظهر أي نافذة CMD.
  - عند تفعيل **`Open Menu on Start`** (افتراضياً `True`) تُفتح واجهة التحكم (`AccountControlMenu`) تلقائياً عند التشغيل مع بقاء أيقونة System Tray ظاهرة دائماً.
  - عند الحاجة للتشخيص، مرّر `--debug` أو فعّل **`Debug Console (on restart)`** من القائمة لتظهر نافذة الطرفية.

---

## 4. ملخص الـ 225 خطأ التاريخية في `logs/errors.jsonl`

| العدد | نوع الخطأ | السبب الجذري | الحالة الآن |
|---|---|---|---|
| **103× + 97× AutoRecovery** | `TypeError: OverlayState.__init__() got an unexpected keyword argument 'font_scale'` | وقع بتاريخ `2026-12-12 14:15` أثناء الانتقال بين `font_scale` الموحّد و`overlay_font_scale` أثناء عمل `live_runner.py`. | **مُصلح مسبقاً** (`overlay_font_scale`). |
| **16×** | `AttributeError: 'LiveOverlayApp' has no attribute '_active_economy_overrides'` | وقع بتاريخ `2026-12-13 13:00–13:06` أثناء تعديل `main.py` قبل تعريف الحقل في `__init__`. | **مُصلح مسبقاً**. |
| **5× + 3×** | `AttributeError: '_is_overlay_busy'` و`TypeError: __init__() should return None, not 'bool'` | وقع بتاريخ `2026-12-13 16:31–16:32` بسبب خطأ مسافة بادئة مؤقت في `main.py` أثناء التعديلات المتتالية. | **مُصلح** (`16:52` واختبارات التشغيل الحالية تمرّ). |
| **1×** | `PermissionError: [Errno 13] Permission denied` على ملف `.tmp` للمخزون | تصادم على اسم الملف المؤقت الثابت `.tmp` في `InventoryTracker.save()` بتاريخ `14:00:43`. | **تم الإصلاح** باستخدام اسم مؤقت معزول بـ `PID` و`thread_ident` في [`bfv/advisor.py`](../bfv/advisor.py). |

---

## 5. إصلاح التحذيرات الـ 3 وتنظيف `.bak` — **[تم التنفيذ في الكود `2026-12-13 18:25+02:00`]**

- **`ACTIVE_QUEUE_BLOCKED_REARM` ([main.py](../main.py)):**
  - تم تفريغ `self.fill_queue` فوراً بمجرد تفعيل `_force_rearm_queue` نتيجة حجب/امتلاء/نفاد عنصر **قبل** استدعاء `logic_auditor.audit_trade_tick()` حتى لا يُطلق `GUARD_FIXED` بشكل متكرر بدون داعٍ، مع إبقاء الحارس نفسه فعّالاً لأي حالة حقيقية غير معالجة؛ كما تم تأكيد استدعاء `fill_queue.clear()` في فرع `elif self._force_rearm_queue:` عند عدم توفر بديل.
- **`BELI_SLOT_CHECKSUM_MISMATCH` ([bfv/logic_auditor.py](../bfv/logic_auditor.py)):**
  - تم اشتراط `bool(your_offer)` (كي لا تُرجع `all(...)` قيمة `True` على قائمة فارغة) واستبعاد `is_retained=True`، ومعالجة العناصر الخاصة (`Limiteds`/`Skins`/`Gamepasses`) بقبول قيمتها الخاصة `$0` أو Beli الفاكهة الأساس الموروث دون تعطيل كشف أي فرق حقيقي في مجموع Beli (> `$150,000`).
- **تداخلات التخطيط وقفزات الأوفرلاي ([bfv/overlay.py](../bfv/overlay.py)):**
  - تمت إضافة دالة `resolve_badge_rect()` ورسم شريط HUD قبل شارات الفواكه في `paintEvent` لتجنّب تداخل البادجات أو شرائط الأسعار السفلية مع الـ HUD أو مع بعضها (`LAYOUT_OVERLAP`)، وإصلاح استبدال `hud_w = 1120` في `_draw_top_hud`، وتثبيت أبعاد `trade_rect` بتكميم 8px لتقليل `HUD_RESIZE_OR_JUMP` و`ADVISOR_RESIZE_OR_JUMP`.
- **تنظيف `.bak`:** تم حذف ملفات النسخ الاحتياطي الـ 7 الموافَق عليها (`main.py.bak_*` و`tests/test_ready_and_completion.py.bak`).
- **متبقي للتجربة الحية داخل Roblox:** التحقق البصري أثناء جلسة تريد حية داخل اللعبة من اختفاء `ACTIVE_QUEUE_BLOCKED_REARM` و`BELI_SLOT_CHECKSUM_MISMATCH` و`LAYOUT_OVERLAP` واختبار التبويبات الـ 4 وشريط أوامر الذكاء الاصطناعي و`🛠️ Debug & Backend`.
