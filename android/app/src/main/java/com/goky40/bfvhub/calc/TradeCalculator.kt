package com.goky40.bfvhub.calc

import com.goky40.bfvhub.model.CalcLine
import com.goky40.bfvhub.model.GameId
import com.goky40.bfvhub.model.TradeVerdict
import com.goky40.bfvhub.model.formatGameValue
import kotlin.math.abs
import kotlin.math.max

/** Pure Kotlin W/F/L calculator (BFV 40% Beli rule, MM2 Value, Adopt Me Ride Pots). */
object TradeCalculator {
    fun evaluate(
        gameId: GameId,
        giveLines: List<CalcLine>,
        getLines: List<CalcLine>,
        permMode: Boolean = false,
        isAr: Boolean = false,
    ): TradeVerdict {
        val giveTotal = giveLines.sumOf { it.item.valueFor(it.variant, permMode) * max(1, it.qty) }
        val getTotal = getLines.sumOf { it.item.valueFor(it.variant, permMode) * max(1, it.qty) }
        val diff = getTotal - giveTotal

        var beliWarn = ""
        if (gameId == GameId.BFV && !permMode) {
            val giveBeli = giveLines.sumOf { it.item.beliPrice * max(1, it.qty) }
            val getBeli = getLines.sumOf { it.item.beliPrice * max(1, it.qty) }
            if (giveBeli > 0L && getBeli > 0L) {
                val maxBeli = max(giveBeli, getBeli).toDouble()
                val gapPct = abs(giveBeli - getBeli).toDouble() / maxBeli * 100.0
                if (gapPct > 40.0) {
                    beliWarn = if (isAr) {
                        "⚠️ فرق Beli ${String.format("%.0f", gapPct)}% (الحد الأقصى 40% في Roblox!)"
                    } else {
                        "⚠️ Beli gap ${String.format("%.0f", gapPct)}% (Max 40% in Roblox!)"
                    }
                }
            }
        }

        if (giveTotal <= 0.0 && getTotal <= 0.0) {
            val emptyLbl = if (isAr) "⚖️ عادل — أضف عناصر" else "⚖️ FAIR — Add items"
            return TradeVerdict(0.0, 0.0, 0.0, 0.0, emptyLbl, beliWarn)
        }
        val pct = if (giveTotal > 0.0) (diff / giveTotal) * 100.0 else 100.0
        val label = when {
            diff > 0.0 && pct >= 5.0 -> {
                val tag = if (isAr) "مكسب" else "WIN"
                "✅ $tag (+${String.format("%.1f", pct)}% | +${formatGameValue(diff, gameId)})"
            }
            diff < 0.0 && pct <= -5.0 -> {
                val tag = if (isAr) "خسارة" else "LOSS"
                "❌ $tag (${String.format("%.1f", pct)}% | -${formatGameValue(abs(diff), gameId)})"
            }
            else -> {
                val tag = if (isAr) "عادل" else "FAIR"
                "⚖️ $tag (${String.format("%+.1f", pct)}%)"
            }
        }
        return TradeVerdict(giveTotal, getTotal, diff, pct, label, beliWarn)
    }
}
