package com.goky40.bfvhub.ui

import com.goky40.bfvhub.model.GameId

/** Lightweight bilingual EN/AR strings shared by MainActivity, OverlayService, PriceHudView & Adapters. */
object UiText {
    fun isAr(lang: String): Boolean = lang.equals("ar", ignoreCase = true)

    fun appHeader(game: GameId, ar: Boolean): String =
        if (ar) "${game.displayName} — أوفرلاي الموبايل" else "${game.displayName} — Mobile Overlay"

    fun langToggleLabel(ar: Boolean): String = if (ar) "EN" else "عربي"
    fun bubbleBtn(ar: Boolean): String = if (ar) "الفقاعة" else "Bubble"
    fun liveScan(ar: Boolean): String = if (ar) "مسح حي" else "Live Scan"
    fun stopScan(ar: Boolean): String = if (ar) "إيقاف المسح" else "Stop Scan"
    fun syncPrices(ar: Boolean): String = if (ar) "تحديث الأسعار" else "Sync Prices"
    fun autoGame(ar: Boolean): String = if (ar) "كشف تلقائي" else "Auto Game"
    fun autoBag(ar: Boolean): String = if (ar) "حفظ تلقائي" else "Auto-Bag"
    fun alwaysBubble(ar: Boolean): String = if (ar) "فقاعة دائمة" else "Bubble"

    fun tabValues(ar: Boolean): String = if (ar) "الأسعار" else "Values"
    fun tabCalc(ar: Boolean): String = if (ar) "الحاسبة" else "Calculator"
    fun tabBag(ar: Boolean): String = if (ar) "شنطتي" else "My Bag"

    fun searchHint(ar: Boolean): String =
        if (ar) "ابحث عن فاكهة / سلاح / حيوان..." else "Search items / pets..."

    fun quickSearchHint(ar: Boolean): String =
        if (ar) "بحث سريع..." else "Quick value search..."

    fun addBagShort(ar: Boolean): String = if (ar) "+شنطة" else "+Bag"
    fun addBagPanel(ar: Boolean): String = if (ar) "+ شنطة" else "+ Bag"
    fun badgesBtn(enabled: Boolean, ar: Boolean): String = when {
        ar && enabled -> "الأسعار"
        ar -> "مخفية"
        enabled -> "Badges"
        else -> "Hidden"
    }
    fun scanBtn(scanning: Boolean, ar: Boolean): String = when {
        ar && scanning -> "إيقاف"
        ar -> "مسح"
        scanning -> "Stop"
        else -> "Scan"
    }
    fun appBtn(ar: Boolean): String = if (ar) "التطبيق" else "App"

    fun readyOffline(ar: Boolean): String =
        if (ar) "جاهز • تم تحميل أسعار البداية" else "Ready • Offline starter values loaded"

    fun syncingGame(game: GameId, ar: Boolean): String =
        if (ar) "جاري تحديث أسعار ${game.displayName}..." else "Syncing ${game.displayName} live prices..."

    fun syncedSummary(count: Int, source: String, ar: Boolean): String =
        if (ar) "✓ تم تحديث $count عنصر ($source)" else "✓ Synced $count items ($source)"

    fun syncedGameSummary(gameCount: Int, game: GameId, total: Int, source: String, ar: Boolean): String =
        if (ar) "✓ تم تحديث $gameCount ${game.shortTag} ($total إجمالي) عبر $source"
        else "✓ Synced $gameCount ${game.shortTag} ($total total) via $source"

    fun syncFailed(err: String, ar: Boolean): String =
        if (ar) "فشل التحديث: $err" else "Sync failed: $err"

    fun cacheAge(tsMs: Long, source: String, ar: Boolean): String {
        if (tsMs <= 0L) return if (ar) "بيانات محلية" else "offline seed"
        val mins = ((System.currentTimeMillis() - tsMs) / 60_000L).coerceAtLeast(0L)
        return when {
            mins < 1L -> if (ar) "$source • الآن" else "$source • just now"
            mins < 60L -> if (ar) "$source • منذ $mins د" else "$source • ${mins}m ago"
            else -> if (ar) "$source • منذ ${mins / 60L} س" else "$source • ${mins / 60L}h ago"
        }
    }

    fun valuesCountLine(shown: Int, total: Int, unit: String, age: String, ar: Boolean): String =
        if (ar) "$shown/$total عنصر • $unit • $age" else "$shown/$total items • $unit • $age"

    fun permToggle(permMode: Boolean, ar: Boolean): String = when {
        ar && permMode -> "المعروض: قيم PERM (اضغط للفيزيكال)"
        ar -> "المعروض: قيم فيزيكال (اضغط لـ PERM)"
        permMode -> "Showing: PERM values (Tap for Physical)"
        else -> "Showing: PHYSICAL values (Tap for Perm)"
    }

    fun demandTag(demand: String, ar: Boolean): String =
        if (ar) "طلب $demand" else "Demand $demand"

    fun baseVariantTag(ar: Boolean): String = if (ar) "أساسي" else "Base"
    fun youGive(ar: Boolean): String = if (ar) "أنت تعطي" else "YOU GIVE"
    fun youGet(ar: Boolean): String = if (ar) "أنت تستلم" else "YOU GET"
    fun giveShort(ar: Boolean): String = if (ar) "+إعطاء" else "+Give"
    fun getShort(ar: Boolean): String = if (ar) "+استلام" else "+Get"
    fun empty(ar: Boolean): String = if (ar) "فارغ" else "Empty"
    fun clearBoth(ar: Boolean): String = if (ar) "مسح الجانبين" else "Clear Both Sides"
    fun pickerHint(ar: Boolean): String =
        if (ar) "اضغط +إعطاء أو +استلام لإضافة العناصر:" else "Tap +Give or +Get to add items:"

    fun giveGetTotals(give: String, get: String, ar: Boolean): String =
        if (ar) "تعطي: $give  |  تستلم: $get" else "GIVE: $give  |  GET: $get"

    fun bagHeader(game: GameId, ar: Boolean): String =
        if (ar) "شنطة ${game.displayName} (معزولة)" else "${game.displayName} Isolated Bag"

    fun bagStats(total: String, types: Int, units: Int, gameId: String, ar: Boolean): String =
        if (ar) "الإجمالي: $total • $types نوع / $units قطعة\nالملف: bags/${gameId}_bag.json"
        else "Total: $total • $types types / $units units\nFile: bags/${gameId}_bag.json"

    fun clearBagBtn(tag: String, ar: Boolean): String =
        if (ar) "مسح شنطة $tag فقط" else "Clear ONLY $tag Bag"

    fun clearBagTitle(tag: String, ar: Boolean): String =
        if (ar) "مسح شنطة $tag؟" else "Clear $tag Bag?"

    fun clearBagMsg(name: String, ar: Boolean): String =
        if (ar) "سيتم مسح شنطة $name فقط بدون لمس باقي الألعاب."
        else "Only your $name bag will be cleared. Other games are untouched."

    fun clearConfirm(ar: Boolean): String = if (ar) "مسح" else "Clear"
    fun cancelBtn(ar: Boolean): String = if (ar) "إلغاء" else "Cancel"
    fun bagEmpty(tag: String, ar: Boolean): String =
        if (ar) "شنطة $tag فارغة. أضف عناصر من الأسعار أو المسح الحي."
        else "Your $tag bag is empty. Add items from Values or Live Scan."

    fun allowOverlayMsg(ar: Boolean): String =
        if (ar) "اسمح بصلاحية 'الظهور فوق التطبيقات الأخرى' أولاً!"
        else "Allow 'Display over other apps' first!"

    fun bubbleLaunched(ar: Boolean): String =
        if (ar) "تم تشغيل الفقاعة! افتح Roblox في أي وقت."
        else "Overlay bubble launched! Open Roblox anytime."

    fun scanStarted(ar: Boolean): String =
        if (ar) "بدأ عرض الأسعار الحي! افتح Roblox." else "Live Price Badges started! Open Roblox."

    fun scanCancelled(ar: Boolean): String =
        if (ar) "تم إلغاء تصوير الشاشة." else "Screen capture cancelled."

    fun unitNoun(game: GameId, ar: Boolean): String = when (game) {
        GameId.BFV -> if (ar) "فاكهة" else "fruits"
        GameId.ADOPTME -> if (ar) "حيوان" else "pets"
        GameId.MM2 -> if (ar) "عنصر" else "items"
    }

    fun scanOffStatus(tag: String, ar: Boolean): String =
        if (ar) "[$tag] المسح متوقف — اضغط مسح للأسعار الحية"
        else "[$tag] Scan OFF — tap Scan for live prices"

    fun scanningStatus(tag: String, ar: Boolean): String =
        if (ar) "[$tag] جاري مسح الشاشة…" else "[$tag] Scanning screen…"

    fun openRobloxHint(ar: Boolean): String =
        if (ar) "افتح التريد أو الشنطة داخل Roblox." else "Open Trade or Inventory in Roblox."

    fun noMatches(q: String, ar: Boolean): String =
        if (ar) "لا توجد نتائج لـ \"$q\"." else "No matches for \"$queryPlaceholder(q)\"."

    private fun queryPlaceholder(q: String): String = q

    fun hudSubText(screenKind: String, game: GameId, ar: Boolean): String = when (screenKind) {
        "shop" -> if (ar) "متجر / Gacha • لم تُضف للشنطة التلقائية" else "Shop / Gacha preview • Not added to Auto-Bag"
        "inventory" -> if (ar) "${game.displayName} • اسحب لأسفل لتسجيل كامل الشنطة" else "${game.displayName} • Scroll down to auto-record full bag"
        "preview" -> if (ar) "${game.displayName} • افتح الشنطة للحفظ التلقائي" else "${game.displayName} • Open Inventory to auto-record bag"
        else -> if (ar) "افتح التريد أو الشنطة داخل Roblox" else "Open Trade or Inventory inside Roblox"
    }
}
