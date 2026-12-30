package com.goky40.bfvhub.scan

import com.goky40.bfvhub.model.CatalogItem
import com.goky40.bfvhub.model.DetectedItem
import com.goky40.bfvhub.model.GameId
import com.goky40.bfvhub.model.ScanSummary
import com.goky40.bfvhub.model.formatGameValue
import com.goky40.bfvhub.model.normalizeItemText
import kotlin.math.abs
import kotlin.math.hypot
import kotlin.math.max

data class OcrToken(
    val text: String,
    val centerX: Float,
    val centerY: Float,
    val left: Float = centerX,
    val top: Float = centerY,
    val right: Float = centerX,
    val bottom: Float = centerY,
)

/**
 * Pure Kotlin OCR matcher: detects game UI (Trade / Inventory), keeps normalized card coordinates,
 * pairs nearby stack quantity badges (`x4`), enforces 40% Beli rule, and guards short names.
 */
object ScreenMatcher {
    private val ignoreWords = setOf(
        "search", "accept", "cancel", "ready", "not ready", "value", "value difference",
        "decline", "confirm", "view", "crafting station", "season 1", "classic", "holiday",
        "weapons", "effects", "powers", "emotes", "radios", "pets", "disabled", "enabled",
        "default knife", "default gun", "death effect", "blox fruit", "blox fruits", "inventory",
        "treasure", "trade", "treasure trade", "enter search", "is this trade fair", "safe zone",
        "backpack", "wardrobe", "stash", "stats", "close", "all", "awakening", "water body",
        "secret levels available", "max",
    )

    private val qtyRe = Regex("""^[x×]?(\d{1,2})[.,|:;]?$""", RegexOption.IGNORE_CASE)
    private val mm2QtyRe = Regex("""^[x×](\d{1,2})[.,|:;]?$""", RegexOption.IGNORE_CASE)
    private val inlineQtyRe = Regex("""^[x×]?(\d{1,2})(?:\s+|(?=[A-Za-z]))([A-Za-z][A-Za-z0-9\s'-]{2,})$""")
    private val mm2InlineQtyRe = Regex("""^[x×](\d{1,2})(?:\s+|(?=[A-Za-z]))([A-Za-z][A-Za-z0-9\s'-]{2,})$""", RegexOption.IGNORE_CASE)
    private val invAllDropdownRe = Regex("""\ball\s*\(\d+\)""")

    private fun isNonBagOverlay(joined: String): Boolean =
        joined.contains("limited time offer") ||
            joined.contains("gacha") ||
            joined.contains("select to preview") ||
            joined.contains("ultimate bundle") ||
            joined.contains("permanent fruit") ||
            joined.contains("gamepass") ||
            joined.contains("robux") ||
            joined.contains("x1 roll") ||
            joined.contains("x3 rolls") ||
            joined.contains("x10 rolls") ||
            joined.contains("x50 rolls") ||
            joined.contains("starter bundle")

    private fun hasBfvInventoryHeader(joined: String): Boolean =
        joined.contains("inventory") ||
            invAllDropdownRe.containsMatchIn(joined) ||
            (joined.contains("blox fruit") && (joined.contains("treasure") || joined.contains("backpack")))

    private fun hasSpecialAutoRedeem(joined: String): Boolean =
        joined.contains("max. 100%") ||
            joined.contains("max 100%") ||
            joined.contains("auto-redeemed") ||
            joined.contains("auto redeemed")

    private fun isLeftTradePickerOpen(tokens: List<OcrToken>, fw: Float, fh: Float, midX: Float): Boolean {
        val hasBackArrow = tokens.any { tok ->
            val t = tok.text.trim()
            val nx = tok.centerX / fw
            val ny = tok.centerY / fh
            (t == "<" || t == "«" || t == "‹") && nx in 0.25f..0.46f && ny in 0.36f..0.68f
        }
        if (hasBackArrow) return true
        val leftValueZero = tokens.any { tok ->
            val low = tok.text.lowercase().replace(" ", "")
            low.contains("value:$0") && tok.centerX < midX && (tok.centerY / fh) > 0.65f
        }
        val leftPlus = tokens.any { tok ->
            tok.text.trim() == "+" && tok.centerX < midX && (tok.centerY / fh) in 0.35f..0.78f
        }
        return leftValueZero && leftPlus
    }

    private fun parseInlineQtyAndName(trimmed: String, gameId: GameId): Pair<Int, String> {
        val re = if (gameId == GameId.MM2) mm2InlineQtyRe else inlineQtyRe
        val m = re.matchEntire(trimmed) ?: return 1 to trimmed
        val qty = m.groupValues[1].toIntOrNull()
        val tail = m.groupValues[2].trim()
        return if (qty != null && qty in 2..99 && tail.length >= 3) qty to tail else 1 to trimmed
    }

    fun detectGameHint(tokens: List<OcrToken>): GameId? {
        val joined = tokens.joinToString(" ") { it.text.lowercase() }
        // Never mistake our own companion UI ("Mobile Overlay" / "Sync Prices") for Roblox!
        if (joined.contains("mobile overlay") || joined.contains("sync prices") || joined.contains("always bubble")) {
            return null
        }
        return when {
            joined.contains("treasure trade") ||
                joined.contains("value difference") ||
                joined.contains("blox fruit") ||
                (joined.contains("wardrobe") && joined.contains("treasure")) -> GameId.BFV
            joined.contains("crafting station") ||
                joined.contains("season 1") ||
                joined.contains("death effect") ||
                joined.contains("murder mystery") -> GameId.MM2
            joined.contains("is this trade fair") ||
                joined.contains("enter search") ||
                joined.contains("adopt me") -> GameId.ADOPTME
            else -> null
        }
    }

    fun analyze(
        tokens: List<OcrToken>,
        frameWidth: Int,
        frameHeight: Int = 720,
        activeGame: GameId,
        autoSwitchGame: Boolean,
        catalogProvider: (GameId) -> List<CatalogItem>,
    ): ScanSummary {
        val fw = max(frameWidth, 1).toFloat()
        val fh = max(frameHeight, 1).toFloat()
        val hint = detectGameHint(tokens)
        val effGame = if (autoSwitchGame && hint != null) hint else activeGame
        val joined = tokens.joinToString(" ") { it.text.lowercase() }
        if (joined.contains("mobile overlay") || joined.contains("sync prices") || joined.contains("showing: physical")) {
            return ScanSummary(
                gameId = effGame,
                screenKind = "idle",
                frameWidth = frameWidth,
                frameHeight = frameHeight,
                statusText = "[${effGame.shortTag}] Scanning — open Trade or Inventory",
            )
        }
        val inTrade = joined.contains("treasure trade") ||
            joined.contains("value difference") ||
            joined.contains("is this trade fair") ||
            (joined.contains("accept") && joined.contains("cancel"))
        val isShop = !inTrade && isNonBagOverlay(joined)
        val hasInvHeader = if (effGame == GameId.BFV) hasBfvInventoryHeader(joined) else true

        if (effGame == GameId.ADOPTME && (inTrade || joined.contains("enter search"))) {
            return ScanSummary(
                gameId = effGame,
                detectedGameHint = hint,
                screenKind = "adoptme_icon_only",
                frameWidth = frameWidth,
                frameHeight = frameHeight,
                verdictText = "ICON-ONLY (Use Search/Calc)",
                statusText = "[ADOPT] Screen detected — icons only (use Adopt Me Calc/Search)",
            )
        }

        val catalog = catalogProvider(effGame)
        val midX = fw / 2f
        val leftPickerOpen = inTrade && effGame == GameId.BFV && isLeftTradePickerOpen(tokens, fw, fh, midX)
        val rawHits = mutableListOf<DetectedItem>()
        val qtyCandidates = mutableListOf<Pair<Int, OcrToken>>()
        val unmatched = mutableListOf<String>()
        val seenIndex = HashMap<String, Int>()

        for (tok in tokens) {
            val trimmed = tok.text.trim()
            if (trimmed.isEmpty()) continue

            // Collect pure stack-quantity badges. MM2 requires explicit `x`/`×` so bare price pills/levels never turn into quantities!
            val activeQtyRe = if (effGame == GameId.MM2) mm2QtyRe else qtyRe
            val qm = activeQtyRe.matchEntire(trimmed)
            if (qm != null) {
                val qty = qm.groupValues[1].toIntOrNull()
                val ny = tok.centerY / fh
                val nx = tok.centerX / fw
                if (qty != null && qty in 2..99 && ny in 0.16f..0.88f && nx in 0.10f..0.92f) {
                    qtyCandidates.add(qty to tok)
                }
                continue
            }

            // Skip left-side Trade picker menu items (`<` / `+` overlay) before they are added to YOU slots.
            if (leftPickerOpen && tok.centerX < midX) continue

            val (inlineQty, namePart) = if (!inTrade && !isShop) parseInlineQtyAndName(trimmed, effGame) else 1 to trimmed
            val clean = normalizeItemText(namePart)
            if (clean.length < 3 || clean in ignoreWords) continue
            if (clean.all { it.isDigit() }) continue
            if (clean.startsWith("egp") || clean.startsWith("usdt") || clean.startsWith("lv ") || clean.startsWith("sea")) continue

            val matched = matchItem(clean, catalog, effGame)
            if (matched == null) {
                if (clean.length in 3..22 && !clean.contains(" ") && namePart.first().isUpperCase()) {
                    unmatched.add(namePart)
                }
                continue
            }

            // Skip top Roblox bar / bottom level bar noise.
            val ny = tok.centerY / fh
            if (ny < 0.08f || ny > 0.94f) continue

            val side = if (inTrade) {
                if (tok.centerX < midX) "YOU" else "THEM"
            } else {
                "BAG"
            }
            val nLeft = (tok.left / fw).coerceIn(0f, 1f)
            val nTop = (tok.top / fh).coerceIn(0f, 1f)
            val nRight = (tok.right / fw).coerceIn(0f, 1f)
            val nBottom = (tok.bottom / fh).coerceIn(0f, 1f)
            val dedupKey = "${matched.slug}:$side:${(nTop * 14f).toInt()}:${(nLeft * 10f).toInt()}"
            val candidate = DetectedItem(
                item = matched,
                side = side,
                rawText = trimmed,
                value = matched.value,
                qty = inlineQty,
                left = nLeft,
                top = nTop,
                right = nRight,
                bottom = nBottom,
            )
            val prevIdx = seenIndex[dedupKey]
            if (prevIdx != null) {
                if (inlineQty > rawHits[prevIdx].qty) {
                    rawHits[prevIdx] = candidate
                }
                continue
            }
            seenIndex[dedupKey] = rawHits.size
            rawHits.add(candidate)
        }

        val dedupedRaw = dropOverlappingSubMatches(rawHits)
        // In MM2 Inventory, the right column displays the already-owned equipped knife/gun — don't double-count it against the grid!
        val deduped = if (effGame == GameId.MM2 && !inTrade) {
            val gridSlugs = dedupedRaw.filter { it.left <= 0.74f }.map { it.item.slug }.toSet()
            dedupedRaw.filter { it.left <= 0.74f || it.item.slug !in gridSlugs }
        } else {
            dedupedRaw
        }
        val detected = attachStackQuantities(deduped, qtyCandidates, fw, fh, inTrade)

        val youItems = detected.filter { it.side == "YOU" }
        val themItems = detected.filter { it.side == "THEM" }
        val youSum = youItems.sumOf { it.totalValue }
        val themSum = themItems.sumOf { it.totalValue }
        val youBeli = youItems.sumOf { it.item.beliPrice * it.qty }
        val themBeli = themItems.sumOf { it.item.beliPrice * it.qty }
        val bagSum = detected.sumOf { it.totalValue }
        val unitCount = detected.sumOf { it.qty }

        var verdictText = ""
        var beliWarn = ""
        if (inTrade) {
            val diff = themSum - youSum
            verdictText = when {
                youSum <= 0.0 && themSum <= 0.0 -> "SCANNING"
                youSum > 0.0 && abs(diff) / youSum < 0.05 -> "FAIR"
                diff > 0.0 -> "WIN +${formatGameValue(diff, effGame)}"
                else -> "LOSS -${formatGameValue(abs(diff), effGame)}"
            }
            if (effGame == GameId.BFV && !hasSpecialAutoRedeem(joined) && youBeli > 0L && themBeli > 0L) {
                val maxBeli = max(youBeli, themBeli).toDouble()
                val gapPct = (abs(youBeli - themBeli) / maxBeli) * 100.0
                if (gapPct > 40.0) {
                    beliWarn = "Beli gap ${gapPct.toInt()}% (>40% limit!)"
                }
            }
        }

        val screenKind = when {
            inTrade -> "trade"
            isShop -> "shop"
            detected.isNotEmpty() && hasInvHeader -> "inventory"
            detected.isNotEmpty() -> "preview"
            else -> "idle"
        }

        val unitWord = when (effGame) {
            GameId.BFV -> "fruits"
            GameId.ADOPTME -> "pets"
            GameId.MM2 -> "items"
        }
        val status = when {
            isShop -> "[${effGame.shortTag}] Shop / Gacha preview — skipped from Auto-Bag"
            detected.isEmpty() -> "[${effGame.shortTag}] Scanning — open Trade or Inventory"
            inTrade -> "[${effGame.shortTag}] YOU ${formatGameValue(youSum, effGame)} vs THEM ${formatGameValue(themSum, effGame)} | $verdictText"
            else -> "[${effGame.shortTag}] ${detected.size} cards / $unitCount $unitWord • ${formatGameValue(bagSum, effGame)}"
        }

        return ScanSummary(
            gameId = effGame,
            detectedGameHint = hint,
            screenKind = screenKind,
            items = detected,
            youTotal = youSum,
            themTotal = themSum,
            youBeli = youBeli,
            themBeli = themBeli,
            verdictText = verdictText,
            beliWarning = beliWarn,
            unitCount = unitCount,
            frameWidth = frameWidth,
            frameHeight = frameHeight,
            statusText = status,
            unmatchedLabels = unmatched.distinct().take(6),
        )
    }

    /** Drops shorter overlapping word hits when a longer multi-word item matched the same region (e.g. `Blade` inside `Rabid Dog Blade`). */
    private fun dropOverlappingSubMatches(items: List<DetectedItem>): List<DetectedItem> {
        if (items.size <= 1) return items
        // Prefer longer full item names and preserve inline qty hits (e.g. `"4 Shadow"` over bare `"Shadow"`).
        val sorted = items.sortedWith(compareByDescending<DetectedItem> { it.item.name.length }.thenByDescending { it.qty })
        val kept = mutableListOf<DetectedItem>()
        for (cand in sorted) {
            val overlaps = kept.any { k ->
                val xOverlap = minOf(cand.right, k.right) - maxOf(cand.left, k.left)
                val yOverlap = minOf(cand.bottom, k.bottom) - maxOf(cand.top, k.top)
                xOverlap > 0.005f && yOverlap > 0.005f
            }
            if (!overlaps) kept.add(cand)
        }
        return kept
    }

    /** Pairs dark bottom-left stack badges (e.g. `4` next to `Shadow`) onto their fruit card in Inventory mode. */
    private fun attachStackQuantities(
        items: List<DetectedItem>,
        qtyCandidates: List<Pair<Int, OcrToken>>,
        fw: Float,
        fh: Float,
        inTrade: Boolean,
    ): List<DetectedItem> {
        if (inTrade || items.isEmpty() || qtyCandidates.isEmpty()) return items
        val assignedQty = IntArray(items.size) { items[it].qty }
        val usedItem = BooleanArray(items.size)
        for ((qty, tok) in qtyCandidates) {
            val qx = tok.centerX / fw
            val qy = tok.centerY / fh
            // Skip standalone digit element that already came from inside an inline `"4 Shadow"` box.
            val insideInline = items.any { it.qty > 1 && qx in it.left..it.right && qy in it.top..it.bottom }
            if (insideInline) continue
            var bestIdx = -1
            var bestDist = Float.MAX_VALUE
            for (i in items.indices) {
                if (usedItem[i]) continue
                val it = items[i]
                // Blox Fruits puts the stack badge on the LEFT of the fruit name on the same bottom band.
                val dx = it.left - qx
                val dy = abs(((it.top + it.bottom) * 0.5f) - qy)
                if (dx in -0.04f..0.18f && dy <= 0.08f) {
                    val dist = hypot(dx.toDouble(), (dy * 1.4f).toDouble()).toFloat()
                    if (dist < bestDist) {
                        bestDist = dist
                        bestIdx = i
                    }
                }
            }
            if (bestIdx >= 0) {
                assignedQty[bestIdx] = maxOf(assignedQty[bestIdx], qty)
                usedItem[bestIdx] = true
            }
        }
        return items.mapIndexed { idx, it ->
            if (assignedQty[idx] != it.qty) it.copy(qty = assignedQty[idx]) else it
        }
    }

    internal fun matchItem(
        normText: String,
        catalog: List<CatalogItem>,
        gameId: GameId = GameId.BFV,
    ): CatalogItem? {
        val slugGuess = normText.replace(' ', '-')
        catalog.firstOrNull { it.slug == slugGuess }?.let { return it }
        catalog.firstOrNull { normalizeItemText(it.name) == normText }?.let { return it }

        // Fix common white-italic OCR homoglyphs (`S0und` -> `sound`, `Sp1der` -> `spider`, `Creat10n` -> `creation`).
        val fixed = fixOcrHomoglyphs(normText)
        if (fixed != normText) {
            val fixedSlug = fixed.replace(' ', '-')
            catalog.firstOrNull { it.slug == fixedSlug }?.let { return it }
            catalog.firstOrNull { normalizeItemText(it.name) == fixed }?.let { return it }
        }

        // Support MM2 dual slugs (`palms-knife` / `palms-gun`) cleanly.
        val dualKnife = catalog.firstOrNull { it.slug == "$slugGuess-knife" }
        val dualGun = catalog.firstOrNull { it.slug == "$slugGuess-gun" }
        if (dualKnife != null) return dualKnife
        if (dualGun != null) return dualGun

        // Guard short MM2 names like "Elite" from falsely matching "Elitey"!
        if (gameId != GameId.BFV && fixed.length <= 6) return null
        if (fixed.length < 4) return null

        val minScore = if (gameId == GameId.BFV && fixed.length >= 5) 0.78 else 0.88
        var best: CatalogItem? = null
        var bestScore = 0.0
        for (item in catalog) {
            val cand = normalizeItemText(item.name)
            // Never let a short word append extra trailing letters (e.g. "elite" -> "elitey").
            if (gameId != GameId.BFV && cand.startsWith(fixed) && cand.length > fixed.length) continue
            val score = similarity(fixed, cand)
            if (score >= minScore && score > bestScore) {
                bestScore = score
                best = item
            }
        }
        return best
    }

    private fun fixOcrHomoglyphs(raw: String): String =
        raw.replace('0', 'o')
            .replace('1', 'i')
            .replace('5', 's')
            .replace("rn", "m")

    private fun similarity(a: String, b: String): Double {
        if (a == b) return 1.0
        val maxLen = maxOf(a.length, b.length)
        if (maxLen == 0) return 0.0
        val dp = IntArray(b.length + 1) { it }
        for (i in 1..a.length) {
            var prev = dp[0]
            dp[0] = i
            for (j in 1..b.length) {
                val temp = dp[j]
                val cost = if (a[i - 1] == b[j - 1]) 0 else 1
                dp[j] = minOf(dp[j] + 1, dp[j - 1] + 1, prev + cost)
                prev = temp
            }
        }
        return 1.0 - dp[b.length].toDouble() / maxLen.toDouble()
    }
}
