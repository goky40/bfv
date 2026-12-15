# Blox Fruits Live Value Overlay (BFV)

تطبيق Windows مكتوب بـ Python يعرض أسعار عناصر Blox Fruits فوق اللعبة. يلتقط نافذة Roblox، يتعرف على العناصر وأعدادها، ويقارن عروض التداول ويعرض اقتراحات وتنبيهات. كما يتضمن أدوات لإدارة الحسابات والمخزون، وتحديث الأسعار، وتحسين نماذج التعرّف.

## لقطات من الواجهة (English & العربية)

### English UI
| Accounts & Controls | Strategy & Behavior | Market & Prices |
|---|---|---|
| ![Accounts EN](assets/menu_accounts_en.png) | ![Strategy EN](assets/menu_strategy_en.png) | ![Market EN](assets/menu_market_en.png) |

### الواجهة العربية
| الحسابات والتحكم | الاستراتيجية والسلوك | السوق والأسعار |
|---|---|---|
| ![Accounts AR](assets/menu_accounts_ar.png) | ![Strategy AR](assets/menu_strategy_ar.png) | ![Market AR](assets/menu_market_ar.png) |

## ابدأ من هنا

- [الدليل العملي لفهم المشروع والكود](docs/project-guide.md)
- [سجل التسليم والحالة الجارية (`AGENT_HANDOFF`)](docs/AGENT_HANDOFF.md)
- [نظرة معمارية وتدفّق البيانات](docs/architecture.md)
- [معمارية الأمان ودروس التصليح (`security-architecture`)](docs/security-architecture.md)
- [دليل الوحدات والملفات](docs/modules.md)
- [الإعدادات والبيانات المحلية](docs/configuration-and-data.md)
- [التطوير والتشغيل واستكشاف الأعطال](docs/development.md)
- [ربط FreeLLMAPI ومساعدات البرمجة](docs/ai-integration.md)
- [قالب مهام العمل (`WORK_ITEM_TEMPLATE`)](docs/WORK_ITEM_TEMPLATE.md)

## تشغيل سريع

المشروع مصمم لـ **Windows** ويعتمد على Win32 لالتقاط الشاشة والاختصارات. ثبّت Python 3.10 أو أحدث وأنشئ بيئة افتراضية ثم:

```powershell
py -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.\run.bat
```

أو شغّل `python main.py` مباشرة. يستخدم `run.bat` المشرف `live_runner.py` الذي يعيد تشغيل التطبيق عند تعديل ملفات Python. اضبط السلوك من [config.json](config.json)؛ تغييرات الإعدادات تُقرأ أثناء التشغيل كل بضع ثوانٍ.

## اختصارات مهمة

| الاختصار | الوظيفة |
|---|---|
| F1 | كتابة العنصر التالي في بحث التداول |
| Alt+1 إلى Alt+4 | اختيار اقتراح تداول |
| Alt+X / Alt+0 | تخطي عنصر ممتلئ / مسح قائمة الملء |
| Alt+S | تسجيل التداول يدويًا |
| Alt+A | فتح قائمة الحسابات والتحكم |
| F2–F5 | مخطط الترقية / لقطة تشخيص / تدريب ML / إعادة مسح المخزون |
| F6–F8 | وضع التداول / تبديل مصدر الالتقاط / إظهار أو إخفاء الواجهة |
| F9–F12 | تحديث الأسعار / تبديل نمط القيمة / سجل التتبع / خروج |

التفاصيل والقيود في [دليل التطوير والتشغيل](docs/development.md). هذه الأداة مساعدة لعرض المعلومات؛ راجع العرض داخل اللعبة قبل إتمام أي تداول.

## نقاط الدخول

- `run.bat` — التشغيل المعتاد مع إعادة التحميل التلقائي.
- `main.py` — التطبيق الرئيسي.
- `doctor.bat` أو `python doctor.py` — فحوصات الصحة واختبارات دخان منطقية؛ `doctor.bat` يضيف `--fix`.
- `menu.bat` — فتح قائمة الحسابات والتحكم منفصلة.
- `train_ml.bat` أو `python train_ml.py` — تدريب النماذج المحلية.

## تنبيه حول البيانات

ينشئ التطبيق بيانات تشغيل محلية تحت `cache/` و`logs/` و`debug_frames/` و`screenshots/`. بعضها قد يحتوي معرّفات أو أسماء ملفات حسابات Roblox وصورًا من الشاشة. لا ترفع هذه الملفات أو تشاركها قبل مراجعتها؛ لا يلزم وجودها لقراءة الكود أو توثيقه. راجع [الإعدادات والبيانات المحلية](docs/configuration-and-data.md).
