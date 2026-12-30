package com.goky40.bfvhub.model

import java.text.DecimalFormat
import java.util.Locale
import kotlin.math.abs
import kotlin.math.roundToLong

enum class GameId(
    val id: String,
    val shortTag: String,
    val displayName: String,
    val unitLabel: String,
    val accentHex: String,
    val valueListUrl: String,
    val itemUrlPrefix: String,
    val hasBeliRule: Boolean = false,
    val supportsVariants: Boolean = false,
) {
    BFV(
        id = "bfv",
        shortTag = "BFV",
        displayName = "Blox Fruits",
        unitLabel = "BFV",
        accentHex = "#FFD666",
        valueListUrl = "https://bloxfruitsvalues.com/value-list",
        itemUrlPrefix = "https://bloxfruitsvalues.com/items/",
        hasBeliRule = true,
        supportsVariants = false,
    ),
    MM2(
        id = "mm2",
        shortTag = "MM2",
        displayName = "Murder Mystery 2",
        unitLabel = "Value",
        accentHex = "#FB7185",
        valueListUrl = "https://gameful.com/murder-mystery-2/value-list",
        itemUrlPrefix = "https://gameful.com/murder-mystery-2/items/",
        hasBeliRule = false,
        supportsVariants = false,
    ),
    ADOPTME(
        id = "adoptme",
        shortTag = "ADOPT",
        displayName = "Adopt Me!",
        unitLabel = "RP",
        accentHex = "#38BDF8",
        valueListUrl = "https://adoptmevalues.gg/value-list",
        itemUrlPrefix = "https://adoptmevalues.gg/items/",
        hasBeliRule = false,
        supportsVariants = true,
    );

    companion object {
        fun fromId(raw: String?): GameId =
            entries.firstOrNull { it.id.equals(raw?.trim(), ignoreCase = true) } ?: BFV
    }
}

val ADOPT_VARIANTS: List<String> = listOf("FR", "NFR", "MFR", "N", "M", "NR", "NF", "MR", "MF", "NP")

data class CatalogItem(
    val slug: String,
    val name: String,
    val gameId: GameId,
    val category: String = "",
    val rarity: String = "",
    val value: Double = 0.0,
    val permValue: Double = 0.0,
    val beliPrice: Long = 0L,
    val valueLow: Double = 0.0,
    val valueHigh: Double = 0.0,
    val demand: String = "",
    val trend: String = "Stable",
    val imageUrl: String = "",
    val variants: Map<String, Double> = emptyMap(),
) {
    fun valueFor(variant: String = "default", permMode: Boolean = false): Double {
        if (gameId == GameId.BFV && permMode && permValue > 0.0) return permValue
        val key = variant.trim().uppercase(Locale.US)
        if (key.isEmpty() || key == "DEFAULT" || key == "BASE") return value
        return variants[key] ?: value
    }

    fun displayValue(variant: String = "default", permMode: Boolean = false): String =
        formatGameValue(valueFor(variant, permMode), gameId)
}

data class BagEntry(
    val slug: String,
    val name: String,
    val variant: String = "default",
    val qty: Int = 1,
    val unitValue: Double = 0.0,
) {
    val compositeKey: String get() = "${slug.lowercase(Locale.US)}::${normalizedVariant(variant)}"
}

data class CalcLine(
    val item: CatalogItem,
    val variant: String = "default",
    val qty: Int = 1,
)

data class TradeVerdict(
    val giveTotal: Double,
    val getTotal: Double,
    val diff: Double,
    val pctDiff: Double,
    val label: String,
    val beliWarning: String = "",
)

data class DetectedItem(
    val item: CatalogItem,
    val side: String, // "YOU" | "THEM" | "BAG"
    val rawText: String,
    val value: Double,
    val qty: Int = 1,
    // Normalized 0..1 coordinates from OCR bounding box.
    val left: Float = 0f,
    val top: Float = 0f,
    val right: Float = 0f,
    val bottom: Float = 0f,
) {
    val totalValue: Double get() = value * qty.coerceAtLeast(1)
}

data class ScanSummary(
    val gameId: GameId,
    val detectedGameHint: GameId? = null,
    val screenKind: String = "idle", // "trade" | "inventory" | "idle" | "adoptme_icon_only"
    val items: List<DetectedItem> = emptyList(),
    val youTotal: Double = 0.0,
    val themTotal: Double = 0.0,
    val youBeli: Long = 0L,
    val themBeli: Long = 0L,
    val verdictText: String = "",
    val beliWarning: String = "",
    val unitCount: Int = 0,
    val frameWidth: Int = 0,
    val frameHeight: Int = 0,
    val statusText: String = "Ready",
    val unmatchedLabels: List<String> = emptyList(),
    val timestampMs: Long = System.currentTimeMillis(),
)

fun normalizedVariant(variant: String?): String {
    val v = variant?.trim().orEmpty()
    return if (v.isEmpty() || v.equals("default", ignoreCase = true)) "default" else v.uppercase(Locale.US)
}

fun normalizeItemText(raw: String): String =
    raw.lowercase(Locale.US)
        .replace(Regex("[()\\-_]"), " ")
        .replace(Regex("[^a-z0-9\\s]"), " ")
        .replace(Regex("\\s+"), " ")
        .trim()

fun formatGameValue(value: Double, gameId: GameId): String {
    if (value <= 0.0) return "0"
    return when (gameId) {
        GameId.BFV -> when {
            value >= 1_000_000_000 -> stripTrailingZeros(value / 1_000_000_000.0, 2) + "B"
            value >= 1_000_000 -> stripTrailingZeros(value / 1_000_000.0, 2) + "M"
            value >= 1_000 -> stripTrailingZeros(value / 1_000.0, 1) + "K"
            else -> value.roundToLong().toString()
        }
        GameId.ADOPTME -> {
            val formatted = when {
                value >= 100 -> DecimalFormat("#,##0.##").format(value)
                value >= 1 -> stripTrailingZeros(value, 2)
                else -> stripTrailingZeros(value, 4)
            }
            "$formatted RP"
        }
        GameId.MM2 -> when {
            value >= 1000 -> if (abs(value - value.roundToLong()) < 1e-6) {
                DecimalFormat("#,##0").format(value.roundToLong())
            } else {
                DecimalFormat("#,##0.##").format(value)
            }
            value < 0.01 -> stripTrailingZeros(value, 4)
            abs(value - value.roundToLong()) < 1e-6 -> value.roundToLong().toString()
            else -> stripTrailingZeros(value, 2)
        }
    }
}

private fun stripTrailingZeros(num: Double, decimals: Int): String =
    String.format(Locale.US, "%.${decimals}f", num)
        .trimEnd('0')
        .trimEnd('.')
