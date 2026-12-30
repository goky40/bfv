package com.goky40.bfvhub.ui

import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import androidx.recyclerview.widget.RecyclerView
import com.goky40.bfvhub.data.IconLoader
import com.goky40.bfvhub.model.CatalogItem
import com.goky40.bfvhub.model.GameId
import com.goky40.bfvhub.model.formatGameValue

/** Fast recycled list adapter for Values with lazy disk-cached BFV fruit icons. */
class CatalogAdapter(
    private val density: Float,
    private val iconLoader: IconLoader,
    private val onAddBag: (CatalogItem, String, Boolean) -> Unit,
) : RecyclerView.Adapter<CatalogAdapter.RowHolder>() {
    private var items: List<CatalogItem> = emptyList()
    private var effVariant: String = "default"
    private var permMode: Boolean = false
    private var isAr: Boolean = false

    private fun dp(v: Int): Int = (v * density).toInt()

    fun submit(newItems: List<CatalogItem>, variant: String, isPerm: Boolean, arabic: Boolean = false) {
        items = newItems
        effVariant = variant
        permMode = isPerm
        isAr = arabic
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
            setPadding(dp(8), dp(6), dp(8), dp(6))
            layoutParams = RecyclerView.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT,
            ).apply { bottomMargin = dp(5) }
        }
        val icon = ImageView(ctx).apply {
            scaleType = ImageView.ScaleType.FIT_CENTER
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(8).toFloat()
                setColor(Color.parseColor("#0E131D"))
            }
            setPadding(dp(2), dp(2), dp(2), dp(2))
            layoutParams = LinearLayout.LayoutParams(dp(38), dp(38)).apply { marginEnd = dp(8) }
        }
        row.addView(icon)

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
        return RowHolder(row, icon, title, meta, value, addBtn)
    }

    override fun onBindViewHolder(holder: RowHolder, position: Int) {
        val item = items[position]
        val v = effVariant
        val p = permMode
        holder.icon.visibility = View.VISIBLE
        iconLoader.loadInto(holder.icon, item.gameId, item.slug, item.imageUrl)
        holder.title.text = item.name
        val extra = buildString {
            if (item.rarity.isNotEmpty()) append(item.rarity)
            if (item.demand.isNotEmpty()) append(" • ${UiText.demandTag(item.demand, isAr)}")
            if (item.gameId == GameId.MM2 && (item.valueLow > 0 || item.valueHigh > 0)) {
                append(" • ${formatGameValue(item.valueLow, GameId.MM2)}–${formatGameValue(item.valueHigh, GameId.MM2)}")
            }
            if (item.gameId == GameId.ADOPTME) {
                append(if (item.variants.containsKey(v)) " • $v" else " • ${UiText.baseVariantTag(isAr)}")
            }
        }
        holder.meta.text = extra.trimStart(' ', '•')
        holder.value.text = item.displayValue(v, p)
        holder.value.setTextColor(Color.parseColor(item.gameId.accentHex))
        holder.addBtn.text = UiText.addBagShort(isAr)
        holder.addBtn.setOnClickListener { onAddBag(item, v, p) }
    }

    class RowHolder(
        root: LinearLayout,
        val icon: ImageView,
        val title: TextView,
        val meta: TextView,
        val value: TextView,
        val addBtn: Button,
    ) : RecyclerView.ViewHolder(root)
}
