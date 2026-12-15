# معمارية الأمان ودروس التصليح (`security-architecture`)

يوثّق هذا الدليل بنية الحماية في **BFV Hub** (قاعدة البيانات Supabase + دالة `hub-api` + واجهة `web/`)، ويشرح الأسباب الجذرية للمشاكل الأمنية التي تم اكتشافها وإصلاحها في التحديث `bfv_hub_v12_security_hardening` حتى لا تتكرر في أي تطوير مستقبلي.

---

## 1. نموذج الدفاع متعدد الطبقات (Defense-in-Depth)

1. **طبقة قاعدة البيانات (PostgreSQL + RLS + Triggers):**
   - **قاعدة ذهبية:** لا تثق أبداً في أي مدخلات أو حقول محسوبة من المتصفح حتى لو كان المستخدم مسجّل الدخول (`authenticated`).
   - الجداول الحسّاسة (`private_security.*`) معزولة في schema خاص ومحمية بـ RLS بدون أي صلاحيات وصول مباشرة لـ `anon` أو `authenticated`.
   - التعديلات الإدارية وعمليات التحقق الحسّاسة تتم عبر دوال `bfv_srv_*` مع قصر `EXECUTE` على `service_role` فقط، بينما الدوال المتاحة للمستخدم (`authenticated`) تستخدم `SECURITY DEFINER` منضبطاً مع التحقق الصارم من الملكية وآلة الحالة (State Machine).
2. **طبقة الحافة (`supabase/functions/hub-api/index.ts`):**
   - نقطة الدخول الموحّدة للتحقق من الجلسات (`JWT`), توكن مزامنة سطح المكتب (`x-bfv-sync-token`), بصمة جهاز الأدمن (`bfv_srv_is_admin_device`), والتحقق الخارجي من حسابات Roblox.
   - تطبق CORS مقيّداً بنطاق الموقع الرسمي (`https://goky40.github.io` + `localhost`/`127.0.0.1` للتطوير فقط) مع Rate Limiting لحماية النداءات الحسّاسة.
3. **طبقة الواجهة (`web/`):**
   - سياسة **Content Security Policy (CSP)** صارمة بدون `'unsafe-eval'` تُحقن في نسخة الإنتاج (`web/vite.config.ts`) مع `target: "browser-no-eval"` في `web/scripts/obfuscate.mjs` و`<meta name="referrer" content="strict-origin-when-cross-origin" />` في `web/index.html`.
   - فحص روابط التصيّد (`web/src/lib/antiScam.ts`) في الواجهة كحماية فورية للمستخدم، مكرّراً داخل قاعدة البيانات (`public.bfv_has_unsafe_link`) كحاجز نهائي لا يمكن تجاوزه.

---

## 2. الأسباب الجذرية والدروس المستفادة (لماذا حدثت المشاكل وكيف مُنعت)

### الدرس 1: فخ `current_user` داخل دوال `SECURITY DEFINER`
- **ما حدث:** كانت دوال الحماية `private_security.guard_profile_sensitive_columns()` و`private_security.guard_bag_source()` تتحقق من `current_user IN ('postgres', 'supabase_admin')`. لكن في PostgreSQL، استدعاء أي دالة/Trigger معرّفة بـ `SECURITY DEFINER` يغيّر `current_user` فوراً إلى مالك الدالة (`postgres`)! وبذلك كان الشرط يعيد `true` دائماً ويتجاوز حماية أعمدة `profiles` (`wallet_egp`, `site_role`, `is_banned`, ...) و`bag_snapshots.desktop_verified` من تعديل REST المباشر.
- **الإصلاح والقاعدة:** استُبدل الفحص بدالة `private_security.is_trusted_server_call()` التي تفحص `auth.jwt() ->> 'role' = 'service_role'` و`request.jwt.claims` وحالة الجلسة بدون JWT (`auth.uid() IS NULL AND current_setting('role', true) IN (...)`)، أو متغيّر الجلسة المحلي `bfv.trusted_rpc = '1'` الذي تضبطه الدوال الموثوقة ثم تصفره فوراً داخل نفس المعاملة.
- **ممنوع مستقبلاً:** عدم الاعتماد أبداً على `current_user` أو `pg_trigger_depth()` وحدهما للتمييز بين السيرفر والمستخدم داخل `SECURITY DEFINER`.

### الدرس 2: ثقة الخادم في الحقول المرسلة من العميل (Client-Controlled Flags)
- **ما حدث:** كانت واجهة REST تسمح بإرسال `bag_verified = true` أو `offers_count` مباشرة في `market_listings`, وكذلك تمرير `p_verified_trades` من عميل سطح المكتب إلى `bfv_srv_sync_bag`, وتعديل `offered_json` أو `status` مباشرة على `trade_offers`.
- **الإصلاح والقاعدة:**
  - `public.bfv_compute_bag_verified` + تريجر `trg_guard_market_listings` يحسبان `bag_verified` تلقائياً على السيرفر من `public.bag_snapshots` (حيث `desktop_verified = true`) ويمنعان تلاعب العميل بـ `offers_count` أو `status`.
  - تريجر `trg_guard_trade_offers` يقفل تعديل بنود العرض (`offered_json`, `offered_bfv`, `seller_confirmed`, `bidder_confirmed`, `completed_at`) ولا يسمح من REST إلا بـ `declined` (للبائع) أو `withdrawn` (لمقدّم العرض)، بينما القبول والإتمام يمرّان حصراً عبر `bfv_accept_trade_offer` و`bfv_confirm_trade_deal`.
  - تجاهل `p_verified_trades` داخل `bfv_srv_sync_bag` وإرسال `0` من `hub-api` مع بقاء توقيع الدالة متوافقاً مع تطبيق سطح المكتب الحالي.

### الدرس 3: كشف أعمدة خاصة في جدول عام (`profiles`)
- **ما حدث:** رغم أن `profiles` جدول ملفات عامة، كان استعلام `SELECT *` يكشف `wallet_egp` و`wallet_usdt` و`ban_reason` للجميع بما فيهم `anon`.
- **الإصلاح والقاعدة:** تفعيل صلاحيات `SELECT` على مستوى الأعمدة في PostgreSQL (`REVOKE SELECT ON public.profiles FROM anon, authenticated; GRANT SELECT (<public_cols>) ...`) مع استعلام `PUBLIC_PROFILE_COLS` في `web/src/App.tsx`. الأرصدة وسبب الحظر يصلان للمالك عبر `hub-api` (`check_session` / `admin_adjust_wallet`).
- **ممنوع مستقبلاً:** عدم وضع `select("*")` على أي جدول يحتوي بيانات خاصة أو مالية عند فتح القراءة العامة له.

### الدرس 4: التحقق الثنائي للأدمن (Admin Role + Device Verification) لا يوضع في `public` بدون التحقق من بصمة الجهاز
- **ما حدث:** ثلاث دوال إدارية (`bfv_admin_broadcast`, `bfv_admin_set_display_name`, `bfv_admin_update_chat_settings`) كانت مكشوفة مباشرة في `public` وتتحقق من `site_role = 'admin'` فقط دون بصمة الجهاز الموثوق (`bfv_srv_is_admin_device`).
- **الإصلاح والقاعدة:** إسقاط دوال `bfv_admin_*` من `public` واستبدالها بدوال `bfv_srv_admin_*` محصورة على `service_role` فقط، وتنفيذها عبر `hub-api` بعد نجاح `verifyAdminAndDevice()`. بالإضافة إلى ذلك، تفرض الدوال الاحتياطية `bfv_admin_v2_*` (عند عدم تحديث `hub-api` بعد) نفس التحقق الثنائي داخل PostgreSQL (`auth.jwt() -> 'app_metadata' ->> 'role' = 'admin'` + `profiles.site_role = 'admin'` + `public.bfv_srv_is_admin_device(auth.uid(), p_web_fp)`), مع قصر `EXECUTE` على `service_role` لكل دوال `bfv_srv_*`.

### الدرس 5: ثغرات الغرف والروابط والتقييمات الجماعية
- **ما حدث:**
  - سياسة قراءة `chat_messages` سمحت بقراءة `room_key LIKE 'deal:%'` للجميع، وتريجر الدردشة لم يفحص `offer_card_json` ولا طول الحمولات.
  - كان أي مستخدم يستطيع تقييم بائع بدون صفقة مكتملة أو تكرار التقييم عند `listing_id IS NULL`.
  - كان بلاغان (`report_count >= 2`) يحولان `seller_tier` تلقائياً إلى `'flagged'` قبل مراجعة المشرف، كما عُرض التحذير في الواجهة بناءً على عدد البلاغات الخام.
- **الإصلاح والقاعدة:**
  - حصر `chat_messages` في `'global'` و`'dm:<uid1>:<uid2>'` للمشاركين فقط، وفحص كل من `body` و`offer_card_json` عبر `bfv_has_unsafe_link`, وتطبيق نفس فلتر الروابط على `market_listings.notes` و`trade_offers.note`.
  - اشتراط وجود عرض `trade_offers.status = 'completed'` بين الطرفين لإدراج مراجعة في `seller_reviews`, مع فهرس فريد `(reviewer_id, seller_id) WHERE listing_id IS NULL`.
  - إبقاء البلاغات بحالة `under_review` للمراجعة البشرية دون وسم البائع تلقائياً كـ `flagged`.

### الدرس 6: التعمية (`javascript-obfuscator`) وتوافقها مع CSP صارم
- **ما حدث:** الإعداد الافتراضي لـ `javascript-obfuscator` يولّد استدعاءات `Function(...)` (مكافئ `eval`) مما كان سيمنع تفعيل CSP بدون `'unsafe-eval'`.
- **الإصلاح والقاعدة:** ضبط `target: "browser-no-eval"` في `web/scripts/obfuscate.mjs` وحقن `<meta http-equiv="Content-Security-Policy" ...>` في نسخة البناء فقط عبر `buildOnlyCspPlugin()` في `web/vite.config.ts` مع الإبقاء على `connect-src` مفتوحاً فقط لـ Supabase و`https://api.country.is` و`http://127.0.0.1:*` (جسر سطح المكتب المحلي).

---

## 3. قائمة الفحص الأمني قبل أي نشر (Pre-Release Security Checklist)

1. تشغيل فحص Git للتأكد من عدم وجود أي مفاتيح خاصة (`service_role`, tokens, `.env`, `config.json`) أو ملفات تشغيل (`cache/`, `logs/`).
2. مراجعة أي جدول/دالة/سياسة RLS جديدة في Supabase والتأكد من:
   - عدم استخدام `current_user` كبديل عن `private_security.is_trusted_server_call()`.
   - وجود `TO authenticated` على سياسات المستخدمين، و`REVOKE ALL ... FROM PUBLIC, anon, authenticated` على دوال `bfv_srv_*`.
   - فحص `supabase_mcp` Security Advisors (`anon_security_definer_function_executable = 0`).
3. بعد `npm run build` في `web/`:
   - التأكد من وجود `<meta http-equiv="Content-Security-Policy"` في `web/dist/index.html` وعدم وجود `'unsafe-eval'`.
   - التأكد من خلو حزمة `web/dist/assets/*.js` من `Function(` أو أي مفاتيح سرية.
4. مراجعة إعدادات لوحة تحكم **Supabase Auth → Providers**: إبقاء Google OAuth فقط إذا كان هو المزوّد المعتمد وتعطيل أي مزوّدات غير مستخدمة (مثل Email/Password إذا لم تكن مطلوبة).
