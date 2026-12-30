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

    private val qtyRe = Regex("""^[x×]?(\d{1,2})$""", RegexOption.IGNORE_CASE)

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
        val rawHits = mutableListOf<DetectedItem>()
        val qtyCandidates = mutableListOf<Pair<Int, OcrToken>>()
        val unmatched = mutableListOf<String>()
        val seenKeys = HashSet<String>()

        for (tok in tokens) {
            val trimmed = tok.text.trim()
            if (trimmed.isEmpty()) continue

            // Collect pure stack-quantity badges (`4`, `x2`, etc.) away from top header/chat/bottom level HUD.
            val qm = qtyRe.matchEntire(trimmed)
            if (qm != null) {
                val qty = qm.groupValues[1].toIntOrNull()
                val ny = tok.centerY / fh
                val nx = tok.centerX / fw
                if (qty != null && qty in 2..99 && ny in 0.16f..0.88f && nx in 0.10f..0.92f) {
                    qtyCandidates.add(qty to tok)
                }
                continue
            }

            val clean = normalizeItemText(trimmed)
            if (clean.length < 3 || clean in ignoreWords) continue
            if (clean.all { it.isDigit() }) continue
            if (clean.startsWith("egp") || clean.startsWith("usdt") || clean.startsWith("lv ") || clean.startsWith("sea")) continue

            val matched = matchItem(clean, catalog, effGame)
            if (matched == null) {
                if (clean.length in 3..22 && !clean.contains(" ") && trimmed.first().isUpperCase()) {
                    unmatched.add(trimmed)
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
            if (!seenKeys.add(dedupKey)) continue

            rawHits.add(
                DetectedItem(
                    item = matched,
                    side = side,
                    rawText = trimmed,
                    value = matched.value,
                    qty = 1,
                    left = nLeft,
                    top = nTop,
                    right = nRight,
                    bottom = nBottom,
                ),
            )
        }

        val deduped = dropOverlappingSubMatches(rawHits)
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
            if (effGame == GameId.BFV && youBeli > 0L && themBeli > 0L) {
                val maxBeli = max(youBeli, themBeli).toDouble()
                val gapPct = (abs(youBeli - themBeli) / maxBeli) * 100.0
                if (gapPct > 40.0) {
                    beliWarn = "Beli gap ${gapPct.toInt()}% (>40% limit!)"
                }
            }
        }

        val status = when {
            detected.isEmpty() -> "[${effGame.shortTag}] Scanning — open Trade or Inventory"
            inTrade -> "[${effGame.shortTag}] YOU ${formatGameValue(youSum, effGame)} vs THEM ${formatGameValue(themSum, effGame)} | $verdictText"
            else -> "[${effGame.shortTag}] ${detected.size} cards / $unitCount fruits • ${formatGameValue(bagSum, effGame)}"
        }

        return ScanSummary(
            gameId = effGame,
            detectedGameHint = hint,
            screenKind = if (inTrade) "trade" else if (detected.isNotEmpty()) "inventory" else "idle",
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
        val sorted = items.sortedByDescending { it.item.name.length }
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
        val assignedQty = IntArray(items.size) { 1 }
        val usedItem = BooleanArray(items.size)
        for ((qty, tok) in qtyCandidates) {
            val qx = tok.centerX / fw
            val qy = tok.centerY / fh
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
                assignedQty[bestIdx] = qty
                usedItem[bestIdx] = true
            }
        }
        return items.mapIndexed { idx, it ->
            if (assignedQty[idx] > 1) it.copy(qty = assignedQty[idx]) else it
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
