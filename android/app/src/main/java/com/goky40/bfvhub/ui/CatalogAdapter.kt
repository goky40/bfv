package com.goky40.bfvhub.ui

import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.view.ViewGroup
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import androidx.recyclerview.widget.RecyclerView
import com.goky40.bfvhub.model.CatalogItem
import com.goky40.bfvhub.model.GameId
import com.goky40.bfvhub.model.formatGameValue

/** Fast recycled list adapter for the Values tab — eliminates 150–300ms ScrollView rebuild hitches. */
class CatalogAdapter(
    private val density: Float,
    private val onAddBag: (CatalogItem, String, Boolean) -> Unit,
) : RecyclerView.Adapter<CatalogAdapter.RowHolder>() {
    private var items: List<CatalogItem> = emptyList()
    private var effVariant: String = "default"
    private var permMode: Boolean = false

    private fun dp(v: Int): Int = (v * density).toInt()

    fun submit(newItems: List<CatalogItem>, variant: String, isPerm: Boolean) {
        items = newItems
        effVariant = variant
        permMode = isPerm
        notifyDataSetChanged()
    }

    override fun getItemCount(): Int = items.size

    override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): RowHolder {
        val ctx = parent.context
        val row = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(10).toFloat()
                setColor(Color.parseColor("#161E2E"))
                setStroke(2, Color.parseColor("#283650"))
            }
            setPadding(dp(10), dp(8), dp(8), dp(8))
            layoutParams = RecyclerView.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT,
            ).apply { bottomMargin = dp(6) }
        }
        val info = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        val title = TextView(ctx).apply {
            textSize = 13.5f
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.WHITE)
            maxLines = 1
        }
        val meta = TextView(ctx).apply {
            textSize = 11f
            setTextColor(Color.parseColor("#9BB0CC"))
            maxLines = 1
        }
        info.addView(title)
        info.addView(meta)
        row.addView(info)

        val value = TextView(ctx).apply {
            textSize = 13f
            setTypeface(null, Typeface.BOLD)
            setPadding(dp(6), 0, dp(8), 0)
        }
        row.addView(value)

        val addBtn = Button(ctx).apply {
            text = "+Bag"
            textSize = 11f
            setTextColor(Color.parseColor("#0E131D"))
            setBackgroundColor(Color.parseColor("#65F2A8"))
            layoutParams = LinearLayout.LayoutParams(dp(58), dp(34))
        }
        row.addView(addBtn)
        return RowHolder(row, title, meta, value, addBtn)
    }

    override fun onBindViewHolder(holder: RowHolder, position: Int) {
        val item = items[position]
        val v = effVariant
        val p = permMode
        holder.title.text = item.name
        val extra = buildString {
            if (item.rarity.isNotEmpty()) append(item.rarity)
            if (item.demand.isNotEmpty()) append(" • Demand ${item.demand}")
            if (item.gameId == GameId.MM2 && (item.valueLow > 0 || item.valueHigh > 0)) {
                append(" • ${formatGameValue(item.valueLow, GameId.MM2)}–${formatGameValue(item.valueHigh, GameId.MM2)}")
            }
            if (item.gameId == GameId.ADOPTME) append(" • $v")
        }
        holder.meta.text = extra.trimStart(' ', '•')
        holder.value.text = item.displayValue(v, p)
        holder.value.setTextColor(Color.parseColor(item.gameId.accentHex))
        holder.addBtn.setOnClickListener { onAddBag(item, v, p) }
    }

    class RowHolder(
        root: LinearLayout,
        val title: TextView,
        val meta: TextView,
        val value: TextView,
        val addBtn: Button,
    ) : RecyclerView.ViewHolder(root)
}
