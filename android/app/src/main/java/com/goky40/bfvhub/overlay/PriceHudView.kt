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
 * Click-through full-screen transparent layer that draws PC-style floating price badges
 * directly above every detected fruit/item card plus a slim top HUD summary bar.
 * Zero object allocations inside onDraw().
 */
class PriceHudView(context: Context) : View(context) {
    private val density = resources.displayMetrics.density
    private fun dp(v: Float): Float = v * density

    private val bgPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
        color = Color.parseColor("#E60E131D")
    }
    private val strokePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = dp(1.5f)
        color = Color.parseColor("#FFD666")
    }
    private val hudTextPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#FFD666")
        textSize = dp(12.5f)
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
        color = Color.WHITE
        textSize = dp(12f)
        typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
        textAlign = Paint.Align.CENTER
    }
    private val badgeNamePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#CBD5E1")
        textSize = dp(9.5f)
        textAlign = Paint.Align.CENTER
    }
    private val rect = RectF()

    private var summary: ScanSummary? = null
    private var activeGame: GameId = GameId.BFV
    private var scanning: Boolean = false
    private var showBadges: Boolean = true

    fun updateState(game: GameId, scan: ScanSummary?, isScanning: Boolean, badgesEnabled: Boolean) {
        activeGame = game
        summary = scan
        scanning = isScanning
        showBadges = badgesEnabled
        invalidate()
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        if (!scanning && summary == null) return
        val w = width.toFloat()
        val h = height.toFloat()
        if (w <= 0f || h <= 0f) return

        val s = summary
        val gid = s?.gameId ?: activeGame
        val accent = Color.parseColor(gid.accentHex)
        strokePaint.color = accent
        hudTextPaint.color = accent

        drawTopHud(canvas, w, gid, s)

        if (!showBadges || s == null || s.items.isEmpty()) return
        for (i in s.items.indices) {
            val d = s.items[i]
            // Price-only pill (no fruit name echoed) keeps cards unobstructed and prevents OCR self-feedback loops.
            val priceStr = if (d.qty > 1) {
                "${d.qty}× ${formatGameValue(d.value, gid)} (${formatGameValue(d.totalValue, gid)})"
            } else {
                formatGameValue(d.value, gid)
            }
            val priceW = badgePricePaint.measureText(priceStr)
            val boxW = priceW + dp(16f)
            val boxH = dp(24f)

            // Position cleanly above the detected fruit label.
            val cx = ((d.left + d.right) * 0.5f * w).coerceIn(boxW * 0.5f + dp(6f), w - boxW * 0.5f - dp(6f))
            val anchorY = d.top * h
            val bottom = (anchorY - dp(6f)).coerceAtLeast(boxH + dp(52f))
            val top = bottom - boxH

            rect.set(cx - boxW * 0.5f, top, cx + boxW * 0.5f, bottom)
            strokePaint.color = when (d.side) {
                "THEM" -> Color.parseColor("#65F2A8")
                "YOU" -> Color.parseColor("#FFD666")
                else -> accent
            }
            val rad = dp(7f)
            canvas.drawRoundRect(rect, rad, rad, bgPaint)
            canvas.drawRoundRect(rect, rad, rad, strokePaint)

            badgePricePaint.color = if (d.side == "THEM") Color.parseColor("#65F2A8") else Color.parseColor("#FFD666")
            canvas.drawText(priceStr, cx, top + dp(16f), badgePricePaint)
        }
    }

    private fun drawTopHud(canvas: Canvas, w: Float, gid: GameId, s: ScanSummary?) {
        val mainText = when {
            s == null || s.screenKind == "idle" -> "[${gid.shortTag}] Scanning screen…"
            s.screenKind == "adoptme_icon_only" -> "[ADOPT] Icons only — use bubble search / calc"
            s.screenKind == "trade" -> {
                val you = formatGameValue(s.youTotal, gid)
                val them = formatGameValue(s.themTotal, gid)
                "YOU: $you   vs   THEM: $them   •   ${s.verdictText}"
            }
            else -> {
                val sum = s.items.sumOf { it.totalValue }
                "VISIBLE: ${formatGameValue(sum, gid)}   (${s.items.size} cards / ${s.unitCount} items)   [${gid.shortTag}]"
            }
        }
        val subText = if (s != null && s.screenKind == "trade" && s.beliWarning.isNotEmpty()) {
            s.beliWarning
        } else if (s != null && s.items.isNotEmpty()) {
            "${gid.displayName} • Local on-device OCR"
        } else {
            "Open Trade or Inventory inside Roblox"
        }
        val isWarn = s != null && s.beliWarning.isNotEmpty()
        val textW = maxOf(hudTextPaint.measureText(mainText), subTextPaint.measureText(subText))
        val pillW = (textW + dp(28f)).coerceAtMost(w - dp(24f))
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
