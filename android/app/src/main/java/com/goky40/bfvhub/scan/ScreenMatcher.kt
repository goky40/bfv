package com.goky40.bfvhub.scan

import com.goky40.bfvhub.model.CatalogItem
import com.goky40.bfvhub.model.DetectedItem
import com.goky40.bfvhub.model.GameId
import com.goky40.bfvhub.model.ScanSummary
import com.goky40.bfvhub.model.formatGameValue
import com.goky40.bfvhub.model.normalizeItemText
import kotlin.math.abs

data class OcrToken(
    val text: String,
    val centerX: Float,
    val centerY: Float,
)

/** Pure Kotlin OCR matcher: detects game UI, splits YOU/THEM sides, and prevents false short matches. */
object ScreenMatcher {
    private val ignoreWords = setOf(
        "search", "accept", "cancel", "ready", "not ready", "value", "value difference",
        "decline", "confirm", "view", "crafting station", "season 1", "classic", "holiday",
        "weapons", "effects", "powers", "emotes", "radios", "pets", "disabled", "enabled",
        "default knife", "default gun", "death effect", "blox fruit", "inventory", "treasure",
        "trade", "treasure trade", "enter search", "is this trade fair", "safe zone",
        "backpack", "wardrobe", "stash",
    )

    fun detectGameHint(tokens: List<OcrToken>): GameId? {
        val joined = tokens.joinToString(" ") { it.text.lowercase() }
        return when {
            joined.contains("treasure trade") || joined.contains("value difference") || joined.contains("blox fruit") -> GameId.BFV
            joined.contains("crafting station") || joined.contains("season 1") || joined.contains("death effect") || joined.contains("murder mystery") -> GameId.MM2
            joined.contains("is this trade fair") || joined.contains("enter search") || joined.contains("adopt me") -> GameId.ADOPTME
            else -> null
        }
    }

    fun analyze(
        tokens: List<OcrToken>,
        frameWidth: Int,
        activeGame: GameId,
        autoSwitchGame: Boolean,
        catalogProvider: (GameId) -> List<CatalogItem>,
    ): ScanSummary {
        val hint = detectGameHint(tokens)
        val effGame = if (autoSwitchGame && hint != null) hint else activeGame
        val joined = tokens.joinToString(" ") { it.text.lowercase() }
        val inTrade = joined.contains("treasure trade") ||
            joined.contains("value difference") ||
            joined.contains("is this trade fair") ||
            (joined.contains("accept") && joined.contains("cancel"))

        if (effGame == GameId.ADOPTME && (inTrade || joined.contains("enter search"))) {
            return ScanSummary(
                gameId = effGame,
                detectedGameHint = hint,
                screenKind = "adoptme_icon_only",
                statusText = "[ADOPT] Screen detected — icons only (use Adopt Me Calc/Search in overlay)",
            )
        }

        val catalog = catalogProvider(effGame)
        val midX = if (frameWidth > 0) frameWidth / 2f else 540f
        val detected = mutableListOf<DetectedItem>()
        val unmatched = mutableListOf<String>()
        val seenKeys = HashSet<String>()

        for (tok in tokens) {
            val clean = normalizeItemText(tok.text)
            if (clean.length < 3 || clean in ignoreWords) continue
            if (clean.all { it.isDigit() }) continue
            if (clean.startsWith("egp") || clean.startsWith("usdt")) continue

            val matched = matchItem(clean, catalog)
            if (matched == null) {
                if (clean.length in 3..22 && !clean.contains(" ") && tok.text.first().isUpperCase()) {
                    unmatched.add(tok.text.trim())
                }
                continue
            }
            val side = if (inTrade) {
                if (tok.centerX < midX) "YOU" else "THEM"
            } else {
                "BAG"
            }
            val dedupKey = "${matched.slug}:$side:${(tok.centerY / 48f).toInt()}:${(tok.centerX / 96f).toInt()}"
            if (!seenKeys.add(dedupKey)) continue
            detected.add(DetectedItem(matched, side, tok.text.trim(), matched.value))
        }

        val youSum = detected.filter { it.side == "YOU" }.sumOf { it.value }
        val themSum = detected.filter { it.side == "THEM" }.sumOf { it.value }
        val bagSum = detected.sumOf { it.value }

        val status = when {
            detected.isEmpty() -> "[${effGame.shortTag}] Scanning — open Trade or Inventory"
            inTrade -> {
                val diff = themSum - youSum
                val verdict = when {
                    youSum <= 0.0 && themSum <= 0.0 -> "SCANNING"
                    youSum > 0.0 && abs(diff) / youSum < 0.05 -> "FAIR"
                    diff > 0.0 -> "WIN +${formatGameValue(diff, effGame)}"
                    else -> "LOSS -${formatGameValue(abs(diff), effGame)}"
                }
                "[${effGame.shortTag}] YOU ${formatGameValue(youSum, effGame)} vs THEM ${formatGameValue(themSum, effGame)} | $verdict"
            }
            else -> "[${effGame.shortTag}] Found ${detected.size} items • ${formatGameValue(bagSum, effGame)}"
        }

        return ScanSummary(
            gameId = effGame,
            detectedGameHint = hint,
            screenKind = if (inTrade) "trade" else if (detected.isNotEmpty()) "inventory" else "idle",
            items = detected,
            youTotal = youSum,
            themTotal = themSum,
            statusText = status,
            unmatchedLabels = unmatched.distinct().take(6),
        )
    }

    internal fun matchItem(normText: String, catalog: List<CatalogItem>): CatalogItem? {
        val slugGuess = normText.replace(' ', '-')
        catalog.firstOrNull { it.slug == slugGuess }?.let { return it }
        catalog.firstOrNull { normalizeItemText(it.name) == normText }?.let { return it }

        // Support MM2 dual slugs (`palms-knife` / `palms-gun`) cleanly.
        val dualKnife = catalog.firstOrNull { it.slug == "$slugGuess-knife" }
        val dualGun = catalog.firstOrNull { it.slug == "$slugGuess-gun" }
        if (dualKnife != null) return dualKnife
        if (dualGun != null) return dualGun

        // Guard short names like "Elite" from falsely matching "Elitey"!
        if (normText.length <= 6) return null

        var best: CatalogItem? = null
        var bestScore = 0.0
        for (item in catalog) {
            val cand = normalizeItemText(item.name)
            val score = similarity(normText, cand)
            if (score >= 0.90 && score > bestScore) {
                bestScore = score
                best = item
            }
        }
        return best
    }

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
