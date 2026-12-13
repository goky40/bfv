# الإعدادات والبيانات المحلية

## الإعدادات

يقرأ `main.py` ملف `config.json` عبر `bfv/config.py`. يتم فحص وقت تعديل الملف دوريًا وتطبيق معظم القيم دون إعادة التشغيل. عند غياب الملف يُنشأ من `DEFAULT_CONFIG`. القيم غير المعروفة تُهمل، وبعض القيم تُحصر في نطاق آمن.

| المفتاح | المعنى |
|---|---|
| `price_refresh_schedule` | تكرار تحديث الأسعار: `realtime` (كل 5 دقائق)، `hourly`، `daily`، `weekly`، `monthly`، `manual`، أو مدة مثل `15m` و`6h` و`3d`. |
| `fps` | سقف التقاط/تحليل المشهد النشط، ضمن 5–60. |
| `default_price_mode` | `physical` أو `perm`؛ النمط الدائم يرجع للقيمة الفيزيائية إذا لم تتوفر قيمة دائمة. |
| `roblox_only` | التقاط نافذة Roblox بدل الشاشة الأساسية. |
| `trade_split_default` | تشغيل تقسيم/وضع التداول افتراضيًا. |
| `enable_trace` | حفظ سجل التتبع النصي `trace.log`. |
| `max_trade_slots` | عدد خانات العناصر المستخدمة في تخطيط التداول (1–6). |
| `min_win_pct`, `max_win_pct` | نطاق نسبة الربح التي يستهدفها مستشار التداول. |
| `max_patterns` | أقصى عدد اقتراحات/أنماط تعرضها المنظومة (1–6). |
| `chat_enabled` | السماح بمنطق اقتراحات «اطلب منه»؛ عند التعطيل يركّز على عرض الطرف الآخر. |
| `max_trades_8h` | حد سجل التداول المستخدم لحساب تحذير الحصة. القيمة المبدئية المعلّقة بالملف تشير إلى قاعدة اللعبة؛ هذا إعداد للمنظومة لا قفل داخل اللعبة. |
| `min_profit_worth` | حد ربح تقريبي لإظهار تحذير أن العائد قد لا يستحق خانة تداول. |
| `account_menu_enabled` | تفعيل Alt+A لفتح قائمة الحسابات. |
| `record_trade_dataset` | حفظ بيانات جلسات/إطارات التداول في `cache/trade_dataset/`. |
| `smart_audio_enabled` | تفعيل الإشارات الصوتية القصيرة للحالات المحددة. |
| `ai_autopilot` | السماح باختيار/تحديث اقتراحات الملء تلقائيًا. اختيار حساب Roblox يظل يدويًا. |
| `anchor_price_egp` | سعر عملة/فاكهة المرجع `Kitsune` بالجنيه المصري (`EGP`) لحساب تسعير الكاش النسبي (افتراضيًا `95.0`). |
| `usdt_to_egp` | سعر صرف `1 USDT` مقابل الجنيه المصري (`EGP`)، قابل للتعديل المباشر من قائمة `Alt+A` (افتراضيًا `55.0`). |
| `show_cash_on_overlay` | إظهار القيمة التقريبية بالـ `EGP` و`USDT` فوق البطاقات وشريط `TOTAL` وشريط التداول (`YOU` vs `THEM`). |
| `show_goal_step_hud` | إظهار ملخص خطوة الهدف النشط (مثل `Goal: Kitsune • Step 1/3`) داخل شريط الـ Top HUD عندما يكون للحساب هدف محدد. |
| `cash_rates_locked` | قفل/فتح خانات تعديل سعر Kitsune وسعر `1 USDT = EGP` في قائمة التحكم وحوار الأسعار. |
| `cache/ai_hunter_weights.json` | مخزن الأوزان التكيّفية لصائد الصفقات (محصور ضمن `[0.75 .. 1.25]` مع حفظ ذري معزول بالـ PID/Thread وزر إعادة ضبط إلى `1.0`). |
| `menu_font_scale`, `overlay_font_scale` | مضاعف حجم الخط (`0.75–1.50`) للقائمة والأوفرلاي داخل اللعبة بشكل مستقل (مع قراءة `font_scale` القديم كاحتياط). |
| `trade_strategy`, `min_demand_filter`, `reject_declining_in_win`, `liquidity_adjusted_win`, `smart_quota_guard`, `strict_beli_safety` | استراتيجية التداول (`balanced` / `guaranteed_win` / `buy_accumulate` / `sell_liquidate` / `upgrade_ladder`) وفلاتر الطلب والسيولة ومضاعفة حد الربح عند بقاء صفقتين أو أقل من الحصة؛ قابلة للتجاوز لكل حساب عبر `cache/accounts/economy_<uid>.json`. |
| `hotkeys` | خريطة الاختصارات العامة القابلة للتخصيص أو التعطيل (`""`) لجميع الإجراءات الـ 20 من تبويب `⌨️ Hotkeys` في قائمة `Alt+A`. |
| `menu_font_scale` | حجم النص في قائمة التحكم `Alt+A` فقط (75%–150%، الافتراضي 100%). يتغير من متحكم **Menu text size**. |
| `overlay_font_scale` | حجم النص في Overlay اللعبة فقط (75%–150%، الافتراضي 100%). يتغير من متحكم **In-game overlay text**، ويُطبّق أثناء التشغيل عبر إعادة تحميل الإعدادات. |

على شارات الفواكه، قيمة `BFV` المختصرة (مثل `25M`) وسعرها النقدي `EGP / USDT ($)` يستخدمان الآن الخط والحجم نفسيهما؛ ويخضعان معًا لمقياس `overlay_font_scale`.

للتوافق مع الإعدادات الأقدم، إذا لم يوجد أحد المفتاحين الجديدين فسيأخذ قيمته مؤقتًا من `font_scale` القديم (الذي كان يتحكم في الاثنين معًا). بعد ضبط كل متحكم على حدة، يستخدم التطبيق المفتاح المنفصل المقابل له.

القيم الفعلية الحالية محفوظة في `config.json`؛ لا تفترض أن القيم هناك تطابق كل القيم الافتراضية في `bfv/config.py`. خيارات سطر الأوامر في `main.py` هي `--fps` و`--screen` و`--schedule` و`--trace`، وتطبّق كـ override لهذه الجلسة.

## ملفات وبيانات ينشئها التشغيل

| المسار | الغرض / ملاحظات |
|---|---|
| `cache/prices.json`, `cache/icons/` | كاش كتالوج الأسعار وأيقوناته. |
| `cache/fruit_ml_model.npz`, `cache/qty_ml_model.npz`, `cache/trade_ml_model.npz` | أوزان مصنف الفاكهة والكمية وخانات التداول؛ تُقرأ وتُكتب بهذه الأسماء في الكود الحالي. |
| `cache/training_samples/`, `cache/qty_samples/`, `cache/trade_samples/` | عينات التدريب، بما فيها عينات مستخرجة من صور اللعب. |
| `cache/my_inventory.json` | مخزون محلي مرتبط بالحساب الجاري. |
| `cache/trade_history.jsonl` | سجل التداول المحلي وبيانات مرتبطة بالحساب. |
| `cache/trade_behavior_ai.json` | ملخص تفضيلات/إشارات سلوكية متعلمة. |
| `cache/trade_dataset/` | جلسات وأحداث وإطارات وتقرير مجمع من مسجل التداول. |

داخل `cache/trade_dataset/episodes.jsonl` يسجل `TradeFlightRecorder` حدثًا عند تغيّر عرض أي طرف، مع قائمة قبل/بعد وتغيّرات `ADD`/`REMOVE` والكمية والقيمة وطريقة/ثقة الكشف للعنصر المتأثر. هذا سجل تشخيص محلي محدود بآخر 200 حدث لكل جلسة، وليس سجلًا يُرسل تلقائيًا أو مجموعة تدريب مباشرة. بعد كل جلسة محفوظة يُنشئ `cache/trade_dataset/latest_diagnostics.md` تلقائيًا كملخص منقّح لآخر جلسة (لا يتضمن معرّف الحساب أو مسارات/صور اللقطات). عند التحقيق في مشكلة تداول، تعليمات `AGENTS.md` و`docs/AI_WORKFLOW_PROMPT.md` تطلب من الـAI قراءة هذا الملخص تلقائيًا؛ لا ترسل الملف لخدمة خارجية. `TradeBehaviorAI` يتعلم إحصائيًا من قبول/رفض العروض وReady وامتلاء المخزون؛ أما `AutoMLTrainer` فيدرّب نماذج الرؤية من قصاصات صور معلّمة، ولا يستهلك أحداث التبادل حاليًا. الصور المفتاحية تبقى محلية وقد تتضمن شاشة اللعبة.
| `cache/accounts/` | ملفات تعريف الحسابات، إعدادات المشغّل، ونسخ مخزون/سجل تداول لكل حساب. الأسعار النقدية وحدود الربح في `config.json` ما زالت مشتركة؛ لا يوجد بعد ملف اقتصاد قابل للتخصيص لكل حساب. تعامل معه كبيانات خاصة. |
| `cache/browser_sessions/` | ملفات جلسات متصفح/Chromium محلية؛ قد تتضمن حالة تسجيل دخول أو رموز جلسة. لا تنشرها. |
| `cache/health_status.json`, `cache/logic_audit_summary.json`, `cache/ml_audit_report.json` | حالة الصحة وملخصات التدقيق. |
| `trace.log`, `logs/` | سجل التشغيل والاستثناءات والتدقيق. راجع محتواها قبل مشاركتها. |
| `overlay_events.jsonl`, `debug_frames/` | أحداث ولقطات واجهة لتصحيح الرسم؛ قد تُظهر أجزاء من الشاشة. |
| `screenshots/`, `preview_result.png` | صور محلية للاختبار أو التدريب؛ قد تحتوي بيانات مرئية خاصة. |

الأسماء أعلاه تصف بنية الكود، وليست دعوة لحذف ملفات موجودة. لا تضع `cache/` أو ملفات صور حقيقية أو سجلات حسابات في Git أو في طلب دعم عام دون تنقية. أخذ نسخة احتياطية قبل تنظيف الكاش يحافظ على بيانات التدريب والمخزون.

## مصدر الأسعار وحدود التحديث

يستخدم `bfv/scraper.py` صفحات `bloxfruitsvalues.com` ويخزن النتيجة محليًا. وضع `manual` يمنع المزامنة الدورية، ويمكن طلب تحديث فوري من F9. قد تتغير بنية الموقع أو قواعد اللعبة، لذلك القيم المعروضة وسجل الحصة تقديرية وليست مصدرًا رسميًا داخل اللعبة.

## جرد Treasure وقيمته

يمثل المخزون المحفوظ لكل حساب `inv_<userId>.json` جردًا تراكميًا من عمليات الكشف الموثوقة، وليس عدد البطاقات الظاهرة في الإطار الحالي. عند مسح Treasure كاملًا من الأعلى للأسفل، تُحدّث الكميات المعروفة ويُحذف ما لم يظهر فقط بعد تحقق شروط المسح. ملخص شاشة الأسعار وبطاقة كل حساب يعرضان إجمالي BFV لكل وحدات المخزون المحفوظ حسب وضع التقييم؛ ويُظهران كذلك عدد الأنواع والوحدات غير المسعرة كي لا يبدو الإجمالي الجزئي كأنه شامل. تظل القيمة معتمدة على كتالوج السوق العام. فشل OCR أو عدم اكتمال التمرير قد يترك الجرد قديمًا، لذا لا يُعامل المسح الجزئي كجرد نهائي.


## Patch 1-2.1 compatibility notes

- `cache/price_history.jsonl` contains append-only catalog price snapshots; history may be incomplete for old installs.
- `TradeLedger` writes schema version 2 records with trade IDs, mode, catalog timestamp, and item-level snapshots; legacy records remain supported.
- Catalog valuation states are `priced`, `offer_only`, or `unpriced`; `Skins` are treated as special items and `perm` never silently substitutes physical valuation.
- Unmatched PIDs with multiple Roblox windows set `pid_unresolved`; do not attribute writes to the previous account. Treasure HUD uses `VISIBLE` for the current viewport and `BAG` for saved account inventory.
