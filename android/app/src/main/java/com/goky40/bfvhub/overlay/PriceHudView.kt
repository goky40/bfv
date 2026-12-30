package com.goky40.bfvhub.overlay

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Typeface
import android.view.View
import com.goky40.bfvhub.model.GameId
import com.goky40.bfvhub.model.ScanSummary
import com.goky40.bfvhub.model.formatGameValue

/**
 * Click-through full-screen transparent layer that draws compact 2-line floating price pills
 * above every detected fruit/item card plus a slim top HUD summary bar with VISIBLE + TOTAL bag stats.
 * Zero object allocations inside onDraw().
 */
class PriceHudView(
    context: Context,
    private val onBadgeRectsChanged: ((List<RectF>) -> Unit)? = null,
) : View(context) {
    private val density = resources.displayMetrics.density
    private fun dp(v: Float): Float = v * density

    private val bgPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
        color = Color.parseColor("#E60E131D")
    }
    private val strokePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = dp(1.4f)
        color = Color.parseColor("#FFD666")
    }
    private val hudTextPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#FFD666")
        textSize = dp(12f)
        typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        textAlign = Paint.Align.CENTER
    }
    private val subTextPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#E6EDF7")
        textSize = dp(9.5f)
        textAlign = Paint.Align.CENTER
    }
    private val warnPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#FB7185")
        textSize = dp(10f)
        typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        textAlign = Paint.Align.CENTER
    }
    private val badgePricePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#FFD666")
        textSize = dp(11.5f)
        typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        textAlign = Paint.Align.CENTER
    }
    private val badgeSubPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#CBD5E1")
        textSize = dp(8.5f)
        textAlign = Paint.Align.CENTER
    }
    private val rect = RectF()
    private val publishedRects = ArrayList<RectF>(16)
    private var lastPublishedKey: Int = 0

    private var summary: ScanSummary? = null
    private var activeGame: GameId = GameId.BFV
    private var scanning: Boolean = false
    private var showBadges: Boolean = true
    private var bagTotalValue: Double = 0.0
    private var bagTypes: Int = 0
    private var bagUnits: Int = 0
    private var isAr: Boolean = false

    fun updateState(
        game: GameId,
        scan: ScanSummary?,
        isScanning: Boolean,
        badgesEnabled: Boolean,
        totalBagVal: Double = bagTotalValue,
        totalBagTypes: Int = bagTypes,
        totalBagUnits: Int = bagUnits,
        arabic: Boolean = isAr,
    ) {
        activeGame = game
        summary = scan
        scanning = isScanning
        showBadges = badgesEnabled
        bagTotalValue = totalBagVal
        bagTypes = totalBagTypes
        bagUnits = totalBagUnits
        isAr = arabic
        invalidate()
    }

    private fun emitBadgeRects(rects: List<RectF>, key: Int) {
        if (key == lastPublishedKey) return
        lastPublishedKey = key
        onBadgeRectsChanged?.invoke(if (rects.isEmpty()) emptyList() else rects.map { RectF(it) })
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        if (!scanning && summary == null) {
            emitBadgeRects(emptyList(), 0)
            return
        }
        val w = width.toFloat()
        val h = height.toFloat()
        if (w <= 0f || h <= 0f) return

        val s = summary
        val gid = s?.gameId ?: activeGame
        val accent = Color.parseColor(gid.accentHex)
        strokePaint.color = accent
        hudTextPaint.color = accent

        drawTopHud(canvas, w, gid, s)

        if (!showBadges || s == null || s.items.isEmpty()) {
            emitBadgeRects(emptyList(), 0)
            return
        }
        publishedRects.clear()
        var rectsHash = 17
        val inTrade = s.screenKind == "trade"
        for (i in s.items.indices) {
            val d = s.items[i]
            val topLine = formatGameValue(d.totalValue, gid)
            val botLine = if (d.qty > 1) "${d.qty}× ${formatGameValue(d.value, gid)}" else ""
            val hasTwoLines = botLine.isNotEmpty()
            val textW = if (hasTwoLines) {
                maxOf(badgePricePaint.measureText(topLine), badgeSubPaint.measureText(botLine))
            } else {
                badgePricePaint.measureText(topLine)
            }
            val boxW = textW + dp(14f)
            val boxH = if (hasTwoLines) dp(29f) else dp(21f)

            val cx = ((d.left + d.right) * 0.5f * w).coerceIn(boxW * 0.5f + dp(6f), w - boxW * 0.5f - dp(6f))
            // In Trade mode draw below the green name bar so player usernames stay uncovered.
            val top: Float
            val bottom: Float
            if (inTrade) {
                top = (d.bottom * h + dp(4f)).coerceAtMost(h - boxH - dp(8f))
                bottom = top + boxH
            } else {
                bottom = (d.top * h - dp(26f)).coerceAtLeast(boxH + dp(52f))
                top = bottom - boxH
            }

            rect.set(cx - boxW * 0.5f, top, cx + boxW * 0.5f, bottom)
            val nl = (rect.left / w - 0.008f).coerceIn(0f, 1f)
            val nt = (rect.top / h - 0.008f).coerceIn(0f, 1f)
            val nr = (rect.right / w + 0.008f).coerceIn(0f, 1f)
            val nb = (rect.bottom / h + 0.008f).coerceIn(0f, 1f)
            publishedRects.add(RectF(nl, nt, nr, nb))
            rectsHash = 31 * rectsHash + (nl * 100f).toInt()
            rectsHash = 31 * rectsHash + (nt * 100f).toInt()
            rectsHash = 31 * rectsHash + (nr * 100f).toInt()
            rectsHash = 31 * rectsHash + (nb * 100f).toInt()
            strokePaint.color = when (d.side) {
                "THEM" -> Color.parseColor("#65F2A8")
                "YOU" -> Color.parseColor("#FFD666")
                else -> accent
            }
            val rad = dp(7f)
            canvas.drawRoundRect(rect, rad, rad, bgPaint)
            canvas.drawRoundRect(rect, rad, rad, strokePaint)

            badgePricePaint.color = if (d.side == "THEM") Color.parseColor("#65F2A8") else Color.parseColor("#FFD666")
            if (hasTwoLines) {
                canvas.drawText(topLine, cx, top + dp(13.5f), badgePricePaint)
                canvas.drawText(botLine, cx, top + dp(24f), badgeSubPaint)
            } else {
                canvas.drawText(topLine, cx, top + dp(14.5f), badgePricePaint)
            }
        }
        emitBadgeRects(publishedRects, rectsHash)
    }

    private fun drawTopHud(canvas: Canvas, w: Float, gid: GameId, s: ScanSummary?) {
        val totalStr = formatGameValue(bagTotalValue, gid)
        val unitWord = com.goky40.bfvhub.ui.UiText.unitNoun(gid, isAr)
        val mainText = when {
            s == null || s.screenKind == "idle" -> {
                if (bagUnits > 0) {
                    if (isAr) "[${gid.shortTag}] الإجمالي: $totalStr ($bagTypes نوع / $bagUnits $unitWord) • جاري المسح…"
                    else "[${gid.shortTag}] TOTAL: $totalStr ($bagTypes types / $bagUnits $unitWord) • Scanning…"
                } else {
                    com.goky40.bfvhub.ui.UiText.scanningStatus(gid.shortTag, isAr)
                }
            }
            s.screenKind == "adoptme_icon_only" ->
                if (isAr) "[ADOPT] أيقونات فقط — استخدم البحث / الحاسبة"
                else "[ADOPT] Icons only — use bubble search / calc"
            s.screenKind == "trade" -> {
                val you = formatGameValue(s.youTotal, gid)
                val them = formatGameValue(s.themTotal, gid)
                if (isAr) "أنت: $you   مقابل   الخصم: $them   •   ${s.verdictText}"
                else "YOU: $you   vs   THEM: $them   •   ${s.verdictText}"
            }
            else -> {
                val visSum = s.items.sumOf { it.totalValue }
                if (isAr) "الظاهر: ${formatGameValue(visSum, gid)} (${s.items.size}/${s.unitCount})  |  الإجمالي: $totalStr ($bagTypes/$bagUnits)  [${gid.shortTag}]"
                else "VISIBLE: ${formatGameValue(visSum, gid)} (${s.items.size}/${s.unitCount})  |  TOTAL: $totalStr ($bagTypes/$bagUnits)  [${gid.shortTag}]"
            }
        }
        val subText = if (s != null && s.screenKind == "trade" && s.beliWarning.isNotEmpty()) {
            s.beliWarning
        } else {
            com.goky40.bfvhub.ui.UiText.hudSubText(s?.screenKind ?: "idle", gid, isAr)
        }
        val isWarn = s != null && s.beliWarning.isNotEmpty()
        val textW = maxOf(hudTextPaint.measureText(mainText), subTextPaint.measureText(subText))
        val pillW = (textW + dp(28f)).coerceAtMost(w - dp(20f))
        val pillH = dp(40f)
        val cx = w * 0.5f
        val top = dp(4f)
        rect.set(cx - pillW * 0.5f, top, cx + pillW * 0.5f, top + pillH)
        canvas.drawRoundRect(rect, dp(10f), dp(10f), bgPaint)
        canvas.drawRoundRect(rect, dp(10f), dp(10f), strokePaint)
        canvas.drawText(mainText, cx, top + dp(17.5f), hudTextPaint)
        canvas.drawText(subText, cx, top + dp(32f), if (isWarn) warnPaint else subTextPaint)
    }
}
