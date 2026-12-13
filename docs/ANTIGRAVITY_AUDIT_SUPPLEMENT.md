# ملحق المراجعة التقنية قبل تنفيذ إصلاحات `P0-1..P0-3` (`ANTIGRAVITY_AUDIT_SUPPLEMENT`)

- **تاريخ المراجعة:** `2026-12-07`
- **النطاق والقيود:** مراجعة تقنية ساكنة فقط لمساعدة المنفّذ التالي قبل كتابة أي كود. **لم يُعدَّل أي ملف Python أو ملف توثيق آخر، ولم يُشغَّل البرنامج أو الاختبارات أو `doctor.py`، ولم تُفتح أو تُفهرس أي مجلدات/ملفات تشغيل خاصة** (`cache/`، `logs/`، `debug_frames/`، `screenshots/`، `.venv/`، `config.json`).
- **طريقة التحقق المستخدمة:** فحص موجّه عبر أداة **Context Mode** (`ctx_search`) على ملفات المصدر (`main.py`، `bfv/detector.py`، `bfv/advisor.py`، `bfv/search_helper.py`، `bfv/overlay.py`، `bfv/logic_auditor.py`، `bfv/trade_ledger.py`، `bfv/scraper.py`) متبوعًا بقراءة مقاطع الأسطر المحيطة مباشرةً للتحقق من النص الحرفي وأرقام الأسطر الحالية على القرص.

---

## 1. التحقق مقابل الكود الحالي لكل سبب جذري وخطوة معالجة (`P0-1..P0-3`)

### أولًا: القضية `P0-1` — اختفاء أو عدم ظهور قيمة الطرف الآخر عند ضغطه موافق (`Ready!`)

#### 1) السبب الجذري 1A: اشتراط `side_ready=True` لفك التعتيم واحتمال تأخر `_check_ready_strip`
- **الحكم مقابل الكود الحالي:** **صحيح ومؤكد في الكود الحالي** (مع تفصيل إضافي في `DetectionStabilizer`).
- **المواضع الدقيقة:**
  - `bfv/detector.py` — `FruitDetector._prepare_trade_slot` (`L1376-L1408`) و`FruitDetector._analyze_trade_window` (`L1908-L1911`):
    ```python
    # bfv/detector.py:1382-1385
    if cls._is_occupied_trade_slot(slot_bgr):
        return slot_bgr
    if not side_ready or slot_bgr is None or slot_bgr.size == 0:
        return None
    ```
    ```python
    # bfv/detector.py:1908-L1911
    side_is_ready = (your_ready or their_ready) if (your_ready and their_ready) else (your_ready if col_i < 2 else their_ready)
    slot = self._prepare_trade_slot(raw_slot, side_ready=side_is_ready)
    if slot is None:
        continue
    ```
  - `bfv/detector.py` — `FruitDetector._check_ready_strip` (`L1549-L1602`):
    ```python
    # bfv/detector.py:1574, 1580-1582
    is_ready = g_frac >= 0.022
    ...
    if self.enable_ocr and (sync or self._ocr is not None):
        ocr = self._get_ocr() if sync else self._ocr
        if ocr is not None and self._ocr_lock.acquire(blocking=sync):
    ```
- **لماذا يسقط الكشف؟** في التشغيل الحي يستدعي `main.py` (`L707-L709`) الدالة `analyze_frame(..., sync_ocr=False)`. إذا كان `_ocr_lock` مشغولًا بخيط خلفي لحظة ضغط الخصم `Accept` وكانت نسبة البكسلات الخضراء `0.010 <= g_frac < 0.022`، تعود `their_ready=False` في ذلك الإطار، فيرفض `_prepare_trade_slot` البطاقة المعتمة مباشرةً. كما أن `DetectionStabilizer.update` (`bfv/detector.py:2536-2548`) لا يحميها عبر `grace_frames` لأن `_same_card_pixels` يفشل بسبب التعتيم المفاجئ وشرط `diff < 12.0` يطبق لإطار واحد فقط (`tr.missed_frames == 0`).

#### 2) السبب الجذري 1B: حماية `main.py` تشترط فراغ `their_offer` بالكامل وتطمس العرض الجزئي
- **الحكم مقابل الكود الحالي:** **صحيح ومؤكد، بل أخطر مما وُصف في سجل التسليم** بسبب الكتابة فوق `_last_their_offer`.
- **الموضع الدقيق:** `main.py` — `LiveOverlayApp._run_one_scan_step` (`L967-L971`، ونظيره لجانب المستخدم في `L960-L965`):
  ```python
  # main.py:967-971
  if their_ready and not their_offer and self._last_their_offer:
      # Opponent's slots are locked while Ready! is green — never blank their value!
      their_offer = list(self._last_their_offer)
  else:
      self._last_their_offer = their_offer
  ```
- **الخلل الإضافي المؤكد:** إذا كان الخصم يعرض فاكهتين أو أكثر وحجب رقم العد التنازلي الكبير (`10..1`) في منتصف النافذة إحدى الخانات (`col_i == 2`) بحيث فشلت `dim_sat < 0.45` (`bfv/detector.py:1402`)، فإن `their_offer` تحتوي على الفواكه المتبقية (`not their_offer` يكون `False`)، فيدخل الكود فرع `else` في السطر `971` **ويستبدل `self._last_their_offer` بالقائمة الناقصة بشكل دائم** طوال العد التنازلي!

#### 3) السبب الجذري 1C: انفصال `their_offer` عن `analysis.detections` في الرسم وغياب قراءة `Value` اليمنى وعلامة عدم اليقين
- **الحكم مقابل الكود الحالي:** **صحيح ومؤكد في الكود الحالي.**
- **المواضع الدقيقة:**
  - `bfv/overlay.py` — `LiveOverlayWindow.paintEvent` (`L481`, `L510-L518`) يرسم شارات الأسعار فوق البطاقات من `analysis.detections` مباشرةً، بينما `_draw_trade_calculator_hud` (`L528-L531`, `L869-L875`) يرسم `THEM:` من `verdict.their_total`:
    ```python
    # bfv/overlay.py:481, 510-518
    detections: list[DetectedFruit] = analysis.detections if analysis else []
    ...
    for det in detections:
        ...
        self._draw_fruit_badge(painter, det, sx, sy, mode, side_tag=side_tag, is_target=is_target_card)
    ```
  - `bfv/detector.py` (`L1891-L1895`) يقرأ شريط `Value: $X` الأيسر فقط (`your_live_beli`) ولا توجد قراءة مقابلة لشريط الخصم الأيمن (`their_live_beli`).
- **صلاحية خطوات المعالجة المقترحة في سجل التسليم لـ `P0-1`:** صالحة تقنيًا بالكامل، بشرط جعل الاحتفاظ أثناء قفل `Ready!` على مستوى **موضع كل خانة (`slot index / bbox`)** لا على مستوى فراغ القائمة، ومزامنة البطاقات المقفلة مع قائمة العرض المرسومة مع تمييزها بصريًا كقراءة محتفظ بها/غير مؤكدة.

---

### ثانيًا: القضية `P0-2` — بقاء عنصر منتهٍ في الاقتراحات أو توصية غير مناسبة للموافقة

#### 1) السبب الجذري 2A: إسقاط `picker_empty_results` و`picker_query_text` داخل `DetectionStabilizer.update`
- **الحكم مقابل الكود الحالي:** **صحيح ومؤكد 100% في الكود الحالي.**
- **المواضع الدقيقة:**
  - `bfv/models.py` (`L165-L167`): يعرّف الحقلين `picker_empty_results: bool = False` و`picker_query_text: str = ""`.
  - `bfv/detector.py` — `FruitDetector._analyze_trade_window` (`L1997-L2014`): يملأ الحقلين ويعيدهما في `FrameAnalysis`.
  - `bfv/detector.py` — `DetectionStabilizer.update` (`L2552-L2568`): يعيد إنشاء `FrameAnalysis` بدون الحقلين:
    ```python
    # bfv/detector.py:2552-2568
    return FrameAnalysis(
        detections=stable_dets,
        elapsed_ms=raw.elapsed_ms,
        frame_size=raw.frame_size,
        active_tab=eff_tab,
        trade_split_x=eff_split_x,
        trade_box=eff_trade_box,
        left_picker_open=raw.left_picker_open,
        blocked_trade_fruit=raw.blocked_trade_fruit,
        receiver_capacity=raw.receiver_capacity,
        red_toast_visible=raw.red_toast_visible,
        receiver_full_toast=raw.receiver_full_toast,
        your_ready=raw.your_ready,
        their_ready=raw.their_ready,
        your_live_beli=raw.your_live_beli,
        treasure_scroll_pos=raw.treasure_scroll_pos,
    )
    ```
  - النتيجة في `main.py` (`L710` و`L734` ثم `L977`): الكود `if analysis.picker_empty_results:` ميت فعليًا في التشغيل الحي ولا يُنفّذ أبدًا.

#### 2) خلل إضافي مرتبط بـ 2A كشفه الفحص العميق: قراءة `picker_query_text` في الوضع غير المتزامن
- **الحكم مقابل الكود الحالي:** **مؤكد في الكود الحالي** ولم يُذكر في سجل التسليم.
- **الموضع الدقيق:** `bfv/detector.py` (`L1868-L1886`):
  ```python
  # bfv/detector.py:1873-1874
  ocr = self._get_ocr() if sync_ocr else self._ocr
  if q_crop.size > 0 and ocr is not None and self._ocr_lock.acquire(blocking=sync_ocr):
  ```
- **المشكلة:** في الوضع الحي (`sync_ocr=False`)، إذا لم يكن `self._ocr` قد بُدئ بعدُ كسولًا (`None`) فلن يُستدعى `_get_ocr()`، وإذا كان `_ocr_lock` مشغولًا لحظيًا يفشل `acquire(blocking=False)` فتعود `picker_query_text = ""` بلا كاش، مما يفشل شرط المطابقة `len(q_al) >= 2` في `main.py:988`.

#### 3) السبب الجذري 2B: حدود تحديث المخزون وبقاء طابور `Ctrl+V` القديم عند تحوّل الاقتراحات إلى قائمة فارغة
- **الحكم مقابل الكود الحالي:** **صحيح ومؤكد، مع كشف ثغرتين إضافيتين في مزامنة الحافظة (`Ctrl+V`).**
- **المواضع الدقيقة للثغرتين الإضافيتين:**
  1. **بقاء طابور قديم عند اختفاء الأنماط الصالحة (`main.py:1218-1228` و`L1290-L1295`):**
     ```python
     # main.py:1219-1228
     is_overpay_or_fair = (
         trade_verdict is not None
         and trade_verdict.their_total > 0
         and trade_verdict.your_total >= trade_verdict.their_total
     )
     ...
     if (is_overpay_or_fair or top_is_remove) and self.fill_queue.is_active():
         self.fill_queue.clear()
     ```
     ```python
     # main.py:1290-1295
     if (
         should_auto_arm
         and trade_advice.patterns
         and chosen_auto_idx < len(trade_advice.patterns)
         and trade_advice.patterns[chosen_auto_idx].direction in {"add_yours", "swap_yours"}
     ):
     ```
     إذا غيّر الخصم عرضه إلى عنصر لا يوجد له أي اقتراح يمرّ من شرط `Accept` (`trade_advice.patterns == []`) وكان `your_total < their_total` (`is_overpay_or_fair == False`)، فإن `fill_queue.clear()` **لا يُستدعى**، فتبقى خطوات الاقتراح السابق ونص الحافظة القديم فعّالين!
  2. **التحقق المفتوح من السقف الأعلى لـ `Beli` أثناء فتح `+ Search` (`bfv/search_helper.py:728-731`):**
     ```python
     # bfv/search_helper.py:728-731
     if nxt_beli > 0 and live_your_beli is not None:
         if live_your_beli >= expected_beli_now + int(nxt_beli * 0.85):
             nxt.placed = True
             advanced_name = nxt.item.name
     ```
     الشرط يتحقق من الحد الأدنى (`>=`) فقط دون حد أعلى؛ فإذا نقر المستخدم بطاقة أعلى سعرًا بالخطأ داخل البحث (مثل `Lightning` بدل `Light`)، يعتبر الطابور أن `Light` أُضيفت بنجاح وينتقل للعنصر التالي على حساب `Beli` خاطئ.

#### 4) السبب الجذري 2C: افتراض `100%` سقف `Beli` لأي عنصر خاص
- **الحكم مقابل الكود الحالي:** الكود الحالي يطبّق `100.0%` لأي عنصر خاص (`bfv/advisor.py:41-49`) ويصفي `beli_ok` بصرامة في `_select_diverse_patterns` (`bfv/advisor.py:729-732`) و`LogicAuditor.audit_trade_tick` (`bfv/logic_auditor.py:212-222`)؛ أما مطابقة نسبة `100%` لكل أنواع الـ Skins في اللعبة فهي **غير متحققة** من الكود وحده وتحتاج قرار/تأكيد المستخدم (انظر القسم 5).

---

### ثالثًا: القضية `P0-3` — بحث `Auto Swap` بالاختصار/جزء الاسم وترتيب المطابقة والالتباس

#### 1) السبب الجذري 3A: انحياز `compute_search_plan` لمقاطع 3 أحرف واعتماد `collision_hint` على `owned_stock` فقط
- **الحكم مقابل الكود الحالي:** **صحيح ومؤكد في الكود الحالي.**
- **المواضع الدقيقة:**
  - `bfv/search_helper.py` — `compute_search_plan` (`L125-L225`):
    ```python
    # bfv/search_helper.py:204-213, 219-224
    len_pen = abs(len(sub) - 3) if len(sub) >= 3 else 5
    rank = (
        len(bag_above),
        bag_tot,
        cat_above,
        cat_tot,
        is_mw,
        len_pen,
        start_off,
    )
    ...
    hint = ""
    if best_bag_above:
        top_blocker = best_bag_above[0].name
        n_above = len(best_bag_above)
        tile_pos = n_above + 1
        hint = f"⚠ Click #{tile_pos} '{item.name}' (skip {top_blocker}!)"
    ```
  - `bfv/search_helper.py` — `TradeFillQueue.snapshot` (`L914-L916`):
    ```python
    # bfv/search_helper.py:914-916
    a_state = "READY"
    s_title = f"📋 Ctrl+V [{placed_n + 1}/{len(steps_copy)}]: '{nxt.search_text}' → {nxt.item.name}"
    s_sub = nxt.collision_hint or "Paste (Ctrl+V / F1) in Search & Click tile #1"
    ```
- **التأكيد:** عندما يكون `owned_stock` غير مكتمل أو غير ممرر، تكون `best_bag_above` فارغة حتى لو كان `cat_above > 0` (أي توجد عناصر أعلى قيمة في اللعبة تحتوي على نفس المقطع)، فيختفي التحذير ويعرض السطر `916` توجيه `"Click tile #1"` بصورة مضللة. كما أن `abs(len(sub) - 3)` يفضّل 3 أحرف حتى لو كان الاسم الكامل أو البادئة الأطول أوضح وأقل التباسًا.

#### 2) السبب الجذري 3B: غياب أولوية (تطابق كامل ← بادئة/اختصار ← تقريبي) وكشف الالتباس في مطابقة النصوص
- **الحكم مقابل الكود الحالي:** **صحيح ومؤكد في الكود الحالي.**
- **الموضع الدقيق:** `bfv/detector.py` — `FruitDetector._match_text_to_item` (`L822-L850`):
  ```python
  # bfv/detector.py:836-850
  if cleaned in amap:
      return amap[cleaned], 1.0
  ...
  hit = process.extractOne(cleaned, choices, scorer=strict_scorer)
  if hit and hit[1] >= 74.0:
      return amap[hit[0]], hit[1] / 100.0
  return None, 0.0
  ```
- **التأكيد:** لا توجد طبقة مطابقة بادئة/اختصار بين `cleaned in amap` وبين `process.extractOne`، ولا يوجد فحص لثاني أعلى نتيجة (`extract(limit=2)`) لاكتشاف الالتباس عند تقارب عنصرين.

---

## 2. تدفق البيانات الحالي وأين تختفي القيمة أو تصبح قديمة

### أ) تدفق بيانات `P0-1` (قيمة عرض الطرف الآخر عند `Ready!`)
1. **المصدر:** يلتقط `LiveScreenCapturer.grab_with_info` (`bfv/capture.py:180`) الإطار ويمرره إلى `FruitDetector.analyze_frame` (`main.py:707`) ومنها إلى `_analyze_trade_window` (`bfv/detector.py:1796`).
2. **نقطة الفقدان الأولى (الرؤية):** يحسب `_check_ready_strip` (`bfv/detector.py:1820`) قيمة `their_ready`. في حلقة الخانات (`L1900-L1911`)، تُمرر كل خانة إلى `_prepare_trade_slot(raw_slot, side_ready=side_is_ready)`. هنا **تختفي البطاقة** إذا تأخرت `their_ready` لإطار واحد أو غطّى رقم العد التنازلي (`10..1`) جزءًا من الشريط الأخضر/المركز ففشلت عتبة `dim_sat >= 0.45` أو `cv_mean >= 38.0`.
3. **التثبيت الزمني:** يمر `raw` عبر `DetectionStabilizer.update` (`bfv/detector.py:2535-2568`)؛ يفشل تثبيت البطاقة المعتمة لأن سماتها اللونية تغيّرت فجأة عن الإطار المضيء السابق.
4. **نقطة الفقدان/التقادم الثانية (المنطق في `main.py:920, 967-971`):** تُفصل `their_offer` من `analysis.detections`:
   - إذا سقطت **كل** بطاقات الخصم مع `their_ready=True`، يستعيد السطر `969` القائمة `_last_their_offer` لحساب `evaluate_trade` (`L1061`) دون وسمها بأنها محتفظ بها، ولا يعيدها إلى `analysis.detections`.
   - إذا سقطت **بطاقة واحدة وبقيت أخرى**، يطمس السطر `971` (`self._last_their_offer = their_offer`) البطاقة الساقطة نهائيًا من الذاكرة وينخفض إجمالي الخصم بصمت.
5. **نقطة الاختفاء الثالثة (الرسم في `bfv/overlay.py:510-518, 869-875`):** تُرسم شارات البطاقات الفردية من `analysis.detections` (فتختفي الشارة عن البطاقة المعتمة حتى لو احتفظ `main.py` بالإجمالي في الشريط العلوي).

### ب) تدفق بيانات `P0-2` (المخزون، البحث الفارغ، وصلاحية الاقتراح/الحافظة)
1. **المصدر:** يقرأ `InventoryTracker` المخزون من ملف الحساب المحلي، ويغذي `TradeAdvisor._remaining_pool` ثم `TradeAdvisor.advise` (`main.py:1091-1100`).
2. **نقطة الانقطاع المؤكدة للبحث الفارغ:** يرصد `_analyze_trade_window` البحث الفارغ ويضع `picker_empty_results=True` و`picker_query_text` في `raw` (`bfv/detector.py:1866-1886, 2005-2006`)، ثم **يُسقطهما `DetectionStabilizer.update` في `bfv/detector.py:2552-2568`**، فيصلان إلى `main.py:977` بقيمة `False` و`""` دائمًا؛ لذا لا يُستدعى `inventory.sync_item_max_stock` (`main.py:1001`) مطلقًا.
3. **نقطة بقاء التوصية القديمة في الحافظة:** عند تغيّر عرض الخصم (`verified_their`) في `main.py:1180-1198`، يعيد `advisor.advise` و`logic_auditor.audit_trade_tick` (`L1102`) قائمة `trade_advice.patterns`. إذا أصبحت `patterns` فارغة (`[]`) بينما `your_total < their_total`، يفشل شرط `if should_auto_arm and trade_advice.patterns:` (`main.py:1290-1295`) دون استدعاء `self.fill_queue.clear()`، فتظل الحافظة ومراقب `Ctrl+V` يعرضان اقتراحًا قديمًا لعرض سابق!

### ج) تدفق بيانات `P0-3` (استعلام بحث `Auto Swap` والمطابقة)
1. **المصدر:** عند تفعيل اقتراح عبر `TradeFillQueue.activate` (`bfv/search_helper.py:390-416`؛ يُستدعى من `main.py:268, 283, 1299`)، تُستدعى `compute_search_plan(it, catalog_items, owned_stock)` لكل عنصر في الاقتراح.
2. **التوليد والنسخ:** تختار `compute_search_plan` أقصر مقطع (يفضّل 3 أحرف) بأقل تصادم داخل `owned_stock` أولًا، وتنسخه `copy_to_clipboard` (`bfv/search_helper.py:446, 762`) إلى حافظة Windows أو يكتبه `trigger_f1_type` (`L814`).
3. **نقطة الالتباس/الخطأ:** يلصق المستخدم المقطع في خانة `+ Search` داخل Roblox، فتجري **اللعبة** مطابقة جزئية وترتّب النتائج حسب القيمة/الندرة داخلها. إذا كان في حقيبة اللاعب عنصر أعلى قيمة يشترك في المقطع ولم يكن مسجلًا في `owned_stock`، تكون `collision_hint` فارغة ويعرض `snapshot()` (`bfv/search_helper.py:916`) عبارة `"Click tile #1"`، وإذا نقر المستخدم ذلك العنصر الأعلى سعرًا في `Beli`، تقبله `sync_with_offer` (`bfv/search_helper.py:729`) بالخطأ لأنها تفحص `>=` فقط.

---

## 3. أصغر مجموعة ملفات ودوال يلزم تعديلها والترتيب الآمن للتنفيذ

> **تنبيه تشغيل قبل أي تعديل لاحق:** [`live_runner.py`](../live_runner.py) (`L10-L18, L98-L106`) يراقب `main.py` و`bfv/*.py` ويعيد تشغيل الـOverlay بعد ثانية واحدة من أي حفظ ناجح التصريف. يجب تجميع التعديلات المترابطة وحفظها خارج وقت التبادل الحي.

### أصغر نطاق تعديل لكل قضية

#### 1) لإصلاح `P0-2` (المخزون، البحث الفارغ، وإبطال الطابور القديم)
- [`bfv/detector.py`](../bfv/detector.py):
  - `DetectionStabilizer.update` (`L2552-L2568`): استبدال الإنشاء اليدوي المنقوص بـ `dataclasses.replace(raw, detections=stable_dets, active_tab=eff_tab, trade_split_x=eff_split_x, trade_box=eff_trade_box)`.
  - `FruitDetector._analyze_trade_window` (`L1868-L1886`): ضمان تهيئة `_get_ocr()` أو حفظ آخر `picker_query_text` صالح عند انشغال `_ocr_lock` لإطار عابر.
- [`main.py`](../main.py):
  - `LiveOverlayApp._run_one_scan_step` (`L1290-L1370`): مسح `self.fill_queue.clear()` وتحديث `_auto_armed_their_sig` إذا تغيّر عرض الخصم المستقر وأصبحت `trade_advice.patterns` فارغة (`[]`) حتى لا تبقى توصية قديمة في الحافظة.
- [`bfv/search_helper.py`](../bfv/search_helper.py):
  - `TradeFillQueue.sync_with_offer` (`L728-L732`): تقييد تحقق زيادة `live_your_beli` بنطاق متوافق مع `nxt_beli` (`expected_beli_now + nxt_beli ± tolerance`) بدل شرط `>=` المفتوح.
- [`bfv/advisor.py`](../bfv/advisor.py) *(فقط إذا قرر المستخدم تعديل قاعدة العناصر الخاصة بعد مراجعة القسم 5)*: `_beli_limit_for_items` (`L41-L49`).

#### 2) لإصلاح `P0-1` (ثبات وظهور قيم الطرفين عند `Ready!` والعد التنازلي)
- [`bfv/models.py`](../bfv/models.py):
  - `FrameAnalysis` (`L158-L176`): إضافة `their_live_beli: int | None = None` وحقل اختياري لحالة عدم اليقين/القفل (أو وسم `method="ready-locked"` على `DetectedFruit`).
- [`bfv/detector.py`](../bfv/detector.py):
  - `FruitDetector._prepare_trade_slot` (`L1376-L1408`): السماح باسترجاع البطاقة المعتمة متى تحقق شرط الشريط العلوي المشبّع بوضوح (`dim_sat`) حتى لو تأخر `_check_ready_strip` لإطار واحد.
  - `FruitDetector._analyze_trade_window` (`L1891-L1896`): قراءة شريط `Value: $X` الأيمن للخصم (`their_live_beli`) بنفس آلية الكاش الخفيفة لشريط المستخدم.
- [`main.py`](../main.py):
  - `LiveOverlayApp._run_one_scan_step` (`L960-L972`): استبدال شرط الفراغ الكلي (`not their_offer`) بدمج على مستوى **كل خانة مشغولة مسبقًا** عند `their_ready=True` (و`your_ready=True`) طالما لم ينخفض `their_live_beli` إلى صفر، مع وسْم البطاقات المستعادة بـ `method="ready-locked"` وإدراجها في نسخة العرض المرسومة، والتحقق من مطابقة مجموع `Beli` لـ `their_live_beli` لكشف أي نقص قراءة.
- [`bfv/overlay.py`](../bfv/overlay.py):
  - `LiveOverlayWindow._draw_fruit_badge` (`L604-L647`) و`_draw_trade_calculator_hud` (`L866-L900`) و`_build_render_signature` (`L253-L341`): عرض شارة واضحة (مثل `[LOCKED]` أو `[⚠ غير مؤكدة]` بلون تحذيري عند عدم تطابق `their_live_beli`) فوق إجمالي `THEM:` والبطاقة المحتفظ بها، ومنع إظهار الصفقة كرابحة مؤكدة عند وجود خانة غير مقروءة.
- [`bfv/trade_ledger.py`](../bfv/trade_ledger.py):
  - `AntiSwapGuard.update` (`L116-L120`): قبول البطاقات الموثّقة قبل القفل (`"ready-locked"`) أو إطلاق تحذير عند وجود فرق `their_live_beli` غير مفسّر أثناء `their_ready=True`.

#### 3) لإصلاح `P0-3` (أولوية البحث بالاختصار/الاسم وكشف الالتباس)
- [`bfv/search_helper.py`](../bfv/search_helper.py):
  - `compute_search_plan` (`L125-L225`) و`TradeFillQueue.snapshot` (`L914-L917`): إعطاء أولوية للاسم/البادئة غير الملتبسة بدل إجبار الطول على 3 أحرف، وحساب الالتباس مقابل **الكتالوج كاملًا (`cat_above`) والمخزون معًا** بحيث لا يُعرض `"Click tile #1"` أبدًا عند وجود عنصر أعلى قيمة يشترك في النص، بل يظهر تنبيه التباس واضح باسم العنصر وسعر `Beli` الخاص به.
- [`bfv/detector.py`](../bfv/detector.py) (أو دالة مطابقة مشتركة في [`bfv/scraper.py`](../bfv/scraper.py)):
  - `FruitDetector._match_text_to_item` (`L822-L850`): تطبيق الترتيب الصارم: (1) تطابق كامل، (2) تطابق بادئة / اختصار / اسم بديل فريد، (3) تشابه تقريبي مع فحص الفارق بين أعلى نتيجتين (`top1 - top2`) لرفض التعيين التلقائي عند الالتباس.

### الترتيب الآمن المقترح للتنفيذ
1. **الخطوة 1 (عقد البيانات وتمرير الحقول — أقل خطورة):** تعديل `bfv/models.py` + `DetectionStabilizer.update` في `bfv/detector.py` (تصلح عطل `P0-2` الصامت وتجهّز حقول `P0-1`).
2. **الخطوة 2 (البحث وترتيب المطابقة والتحقق من `Beli` المضاف — `P0-3` + جزء `P0-2`):** تعديل `bfv/search_helper.py` و`_match_text_to_item` في `bfv/detector.py` (معزولة ومنطقية ويمكن فحصها سريعيًا).
3. **الخطوة 3 (قفل `Ready!` وشريط `their_live_beli` والواجهة — `P0-1` + مسح الطابور في `main.py`):** تعديل `_prepare_trade_slot`/`_analyze_trade_window` في `bfv/detector.py` ثم `main.py` و`bfv/overlay.py` و`bfv/trade_ledger.py`.
4. **الخطوة 4 (التحقق وتحديث التسليم):** تشغيل فحوصات الدخان (`doctor.py`) **فقط بعد طلب إذن المستخدم**، ثم تحديث `docs/AGENT_HANDOFF.md`.

---

## 4. مراجعة مطابقة `docs/project-guide.md` و`docs/modules.md` للكود عند هذه المسارات

تمت مقارنة الشرح وأرقام الأسطر في الوثيقتين مع الشيفرة الفعلية على القرص؛ فيما يلي **التناقضات والفروق الفعلية فقط**:

### أ) تناقضات في [`docs/project-guide.md`](project-guide.md)
1. **اسم دالة غير مطابق للكود (`L82` و`L130`):**
   - يذكر الدليل الدالة `RobloxAccountManager.poll_active_account`، بينما الاسم الفعلي في الكود والمستدعى داخل `main.py:595` هو `RobloxAccountManager.resolve_for_pid(region.pid, region.all_roblox_pids)`.
2. **انزلاق في أرقام الأسطر المرجعية (بنحو 6 إلى 35 سطرًا):**
   - `L28` (`_ensure_single_overlay_instance` في `main.py`): مذكور `L1486-L1511`، وموضعه الفعلي `L1479-L1505`.
   - `L38` و`L164` (`_check_config_hot_reload` في `main.py`): مذكور `L484-L518` / `L484-L505`، وموضعه الفعلي `L480-L517`.
   - `L85` (`analyze_frame` + `stabilizer.update` في `main.py`): مذكور `L701-L705`، وموضعه الفعلي `L707-L711` (و`L731-L735`).
   - `L87` و`L91` (`not effective_trade` و`effective_trade` في `main.py`): مذكور `L787-L905` و`L906-L1398`، والفعلي `L793-L911` و`L912-L1395`.
   - `L98` و`L136` (`OverlayState` في `main.py`): مذكور `L1410-L1436`، والفعلي `L1408-L1433`.
   - `L169` (`max_trade_slots` في `main.py`): مذكور `main.py:165`، والفعلي `main.py:150`.
   - `L188` (منع `ask_them` في `bfv/advisor.py`): مذكور `L1705-L1755, L2082`، والفعلي `L1720-L1796, L2100`.
   - `L190` (`detect_trade_error_toast` وربط `No Space`): مذكور `bfv/detector.py:1750-1830` و`main.py:1002-1038` و`main.py:839-841`، والفعلي `bfv/detector.py:1717-1794` و`main.py:1018-1050` و`main.py:834-836`.
   - `L242` (`picker_empty_results` و`DetectionStabilizer.update` في `bfv/detector.py`): مذكور `L1986-L1987` و`L2566-L2582` و`main.py:984`، والفعلي `bfv/detector.py:2005-2006` و`bfv/detector.py:2552-2568` و`main.py:977`.
   - `L243` (`_last_their_offer` في `main.py`): مذكور `L975-L979`، والفعلي `L967-L971`.
   *(ملاحظة: نفس انزلاقات الأسطر لـ `detector.py` و`main.py` و`search_helper.py:916` مقابل `L884` موجودة أيضًا في نصوص `docs/AGENT_HANDOFF.md`)*.

### ب) نواقص دقيقة في [`docs/modules.md`](modules.md) عند مسارات `P0-1..P0-3`
1. **صف `detector.py` (`L28`):** يذكر اكتشاف البطاقات وOCR ودمج النتائج، لكنه لا يذكر وجود `DetectionStabilizer` داخل نفس الملف رغم كونه البوابة الإلزامية التي تعيد بناء عقد `FrameAnalysis` قبل وصوله إلى `main.py` (وهو موضع عطل `P0-2`).
2. **صف `scraper.py` (`L36`):** يذكر جلب الكتالوج من `bloxfruitsvalues.com` فقط دون الإشارة إلى جدول `CANONICAL_FRUIT_BELI` الثابت داخل `bfv/scraper.py` (`L38-L86`) الذي يستبدل أسعار `Beli` لـ 43 فاكهة فيزيائية حتى عند القراءة من الكاش (`load_cache`).

---

## 5. ما لا يمكن حسمه من الكود ويحتاج قرارًا من المستخدم

1. **قاعدة سقف فرق `Beli` للعناصر الخاصة (`Special / Limiteds`) في تحديث اللعبة الحالي:**
   - الكود الحالي في `bfv/advisor.py` (`_beli_limit_for_items` `L41-L49`) يطبّق سقف **`100.0%`** بمجرد وجود عنصر واحد من فئة `Limiteds` أو `Gamepasses` في أي من طرفي التبادل، و**`40.0%`** للفواكه الفيزيائية العادية (مع بقاء أثر قديم لنسبة `90%` في تعليق `bfv/advisor.py:717` ونص رسالة `doctor.py:313`).
   - لا يمكن من الشيفرة الساكنة وحدها إثبات ما إذا كانت **جميع** عناصر `Limiteds` داخل اللعبة تعطي دائمًا `Max. 100%` أم أن بعض العناصر/السكنات تعطي `Max. 90%` عند وضع عنصر واحد فقط. يحتاج المنفّذ قرارك لتثبيت القاعدة (`100%` دائمًا، أو `90%` لسكن واحد مع فواكه، أو قائمة استثناءات محددة).
2. **سلوك البحث والمستشار عند التباس الأسماء الحتمي داخل واجهة Roblox (مثل `Light` مع `Lightning`، أو `Gas` مع `Hellfire (Gas)`):**
   - بما أن خانة `+ Search` داخل اللعبة تجري مطابقة جزئية وترتّب العناصر الأعلى قيمة أولًا، فلا يوجد نص بحث قصير أو طويل يمنع ظهور `Lightning` قبل `Light` أو `Hellfire (Gas)` قبل `Gas` إذا كان الحساب يملكهما معًا.
   - يحتاج المنفّذ قرارك بين خيارين (أو الجمع بينهما):
     - **الخيار أ:** الإبقاء على اقتراح الفاكهة مع عرض تنبيه بارز برقم/اسم وسعر البطاقة المقصودة في مراقب `Ctrl+V` وعدم عرض `"Click tile #1"` عند وجود أي احتمال التباس في الكتالوج.
     - **الخيار ب:** جعل `TradeAdvisor` يفضّل تلقائيًا فاكهة بديلة من مخزونك خالية من التباس الأسماء متى كان الفرق في الربح ضئيلًا.
3. **تفسير تعثّر النقر المتكرر في وضع `ai_autopilot` (`main.py:1024-1028`):**
   - حاليًا، إذا نقر المستخدم مرتين داخل `+ Search` ومضت ثانية واحدة دون زيادة `Value: $X`، يعتبر الكود أن الطرف الآخر **لا يملك سعة (`No Space`)** ويحظر الفاكهة في الجلسة ويسجّلها في إحصاءات `no_space`. هل ترغب في الإبقاء على هذا السلوك السريع، أم قصر حظر `No Space` على ظهور الشريط الأحمر العلوي فقط حتى لا يُفسَّر النقر الخاطئ أو نفاد الفاكهة كامتلاء سعة لدى الخصم؟

---

## 6. الخلاصة التنفيذية السريعة

### مؤكد من الكود
- `DetectionStabilizer.update` (`bfv/detector.py:2552-2568`) يسقط `picker_empty_results` و`picker_query_text`، مما يعطّل كليًا مزامنة نفاد الفاكهة عند ظهور بحث فارغ في `main.py:977`.
- قراءة `picker_query_text` في `bfv/detector.py:1873-1874` لا تهيّئ `_get_ocr()` كسولًا في الوضع غير المتزامن ولا تحتفظ بآخر نص عند انشغال `_ocr_lock`.
- حفظ عرض الخصم عند `their_ready` في `main.py:967-971` لا يتفعّل إلا إذا أصبحت `their_offer` فارغة تمامًا، ويطمس `_last_their_offer` إذا سقطت بطاقة واحدة فقط من عرض متعدد، كما لا يعيد رسم شارات البطاقات الفردية في `bfv/overlay.py:510-518` ولا يقرأ شريط `Value: $X` الأيمن للخصم.
- تغيّر عرض الخصم إلى حالة لا تملك أنماطًا مقترحة (`trade_advice.patterns == []`) مع بقاء `your_total < their_total` لا يمسح `TradeFillQueue` في `main.py:1290-1370`، فتبقى الحافظة على اقتراح قديم.
- تحقق الإضافة عبر `Beli` في `bfv/search_helper.py:728-731` يفحص الحد الأدنى (`>=`) فقط دون سقف أعلى، و`compute_search_plan` (`L204-L224`) يخفي تحذير التصادم ويعرض `"Click tile #1"` (`L916`) إذا لم يكن العنصر الأعلى قيمة مسجلًا في `owned_stock`.
- `_match_text_to_item` (`bfv/detector.py:822-850`) يفتقد طبقة البادئة/الاختصار وفحص هامش الالتباس بين أعلى نتيجتين.
- يوجد فرق في اسم الدالة `resolve_for_pid` مقابل `poll_active_account` وانزلاقات طفيفة في أرقام الأسطر داخل `docs/project-guide.md` و`docs/AGENT_HANDOFF.md`.

### غير متحقق (لا يمكن إثباته دون تشغيل حي أو فحص بيانات مستثناة)
- مطابقة سقف `100%` في `_beli_limit_for_items` لجميع عناصر `Limiteds` داخل تحديث اللعبة الفعلي على حسابات المستخدم.
- مدى كفاية عتبات الإضاءة والتشبع في `_prepare_trade_slot` (`cv_mean >= 38.0`، `dim_sat >= 0.45`) تحت كل دقات الشاشة وتأثيرات العد التنازلي الحية داخل اللعبة.
- الحالة الفعلية الحالية لملفات المخزون والكاش والنماذج المحلية في `cache/` ونتيجة تشغيل `doctor.py` (لم تُفحص ولم تُشغَّل التزامًا بقيود المهمة).

### قرار مطلوب من المستخدم
1. تثبيت قاعدة سقف فرق `Beli` للعناصر الخاصة (`100%` لأي عنصر خاص كما في الكود الحالي، أم `90%` لحالات محددة).
2. تحديد السلوك المفضّل عند التباس أسماء البحث الحتمي في واجهة Roblox (تنبيه برقم/سعر البطاقة المستهدفة فقط، أم تفضيل فواكه بديلة غير ملتبسة في المستشار أيضًا).
3. تأكيد ما إذا كان تعثّر النقر لمدة ثانية في `ai_autopilot` بدون شريط خطأ أحمر يجب أن يستمر في اعتبار الفاكهة `No Space` أم يكتفي بتنبيه `STUCK`.
