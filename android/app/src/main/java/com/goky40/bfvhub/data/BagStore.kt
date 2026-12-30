package com.goky40.bfvhub.data

import com.goky40.bfvhub.model.BagEntry
import com.goky40.bfvhub.model.GameId
import com.goky40.bfvhub.model.normalizedVariant
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.Locale

/** Strictly isolated per-game bag storage with stamped ``game_id`` double-lock. */
class BagStore(private val filesDir: File, val gameId: GameId) {
    private val schemaVersion = 1
    private val bagsDir = File(filesDir, "bags").apply { mkdirs() }
    private val file = File(bagsDir, "${gameId.id}_bag.json")
    private val entriesMap = LinkedHashMap<String, BagEntry>()

    init {
        load()
    }

    @Synchronized
    fun entries(): List<BagEntry> =
        entriesMap.values.sortedWith(compareBy({ it.name.lowercase(Locale.US) }, { it.variant }))

    @Synchronized
    fun typeCount(): Int = entriesMap.size

    @Synchronized
    fun totalUnits(): Int = entriesMap.values.sumOf { it.qty }

    @Synchronized
    fun totalValue(repo: CatalogRepository? = null): Double =
        entriesMap.values.sumOf { e ->
            val unit = repo?.get(gameId, e.slug)?.valueFor(e.variant) ?: e.unitValue
            unit * e.qty
        }

    @Synchronized
    fun add(slug: String, name: String, delta: Int = 1, variant: String = "default", unitValue: Double = 0.0) {
        val normVar = normalizedVariant(variant)
        val normSlug = slug.trim().lowercase(Locale.US)
        val key = "$normSlug::$normVar"
        val nextQty = (entriesMap[key]?.qty ?: 0) + delta
        if (nextQty <= 0) {
            entriesMap.remove(key)
        } else {
            entriesMap[key] = BagEntry(normSlug, name, normVar, nextQty, unitValue)
        }
        save()
    }

    /**
     * Smart non-duplicating merge used by Auto-Bag while scrolling Inventory.
     * Keeps max(existingQty, seenQty) so scrolling twice never double-counts the same fruit.
     * Returns true when a new fruit or higher quantity was recorded.
     */
    @Synchronized
    fun mergeSeen(
        slug: String,
        name: String,
        seenQty: Int,
        variant: String = "default",
        unitValue: Double = 0.0,
        persist: Boolean = true,
    ): Boolean {
        val q = seenQty.coerceAtLeast(1)
        val normVar = normalizedVariant(variant)
        val normSlug = slug.trim().lowercase(Locale.US)
        if (normSlug.isEmpty()) return false
        val key = "$normSlug::$normVar"
        val prev = entriesMap[key]
        val nextQty = if (prev == null) q else maxOf(prev.qty, q)
        val nextVal = if (unitValue > 0.0) unitValue else (prev?.unitValue ?: 0.0)
        val changed = prev == null || nextQty != prev.qty || (prev.unitValue <= 0.0 && nextVal > 0.0)
        if (!changed) return false
        entriesMap[key] = BagEntry(normSlug, name, normVar, nextQty, nextVal)
        if (persist) save()
        return true
    }

    @Synchronized
    fun flush() {
        save()
    }

    @Synchronized
    fun remove(slug: String, variant: String = "default") {
        entriesMap.remove("${slug.trim().lowercase(Locale.US)}::${normalizedVariant(variant)}")
        save()
    }

    @Synchronized
    fun clear() {
        entriesMap.clear()
        save()
    }

    @Synchronized
    fun load(): Int {
        entriesMap.clear()
        if (!file.exists()) return 0
        return runCatching {
            val root = JSONObject(file.readText())
            // Double-lock: refuse to load a bag belonging to a different game!
            if (root.optString("game_id") != gameId.id) return 0
            val arr = root.optJSONArray("items") ?: return 0
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                val slug = o.optString("slug").trim().lowercase(Locale.US)
                val qty = o.optInt("qty", 0)
                if (slug.isEmpty() || qty <= 0) continue
                val entry = BagEntry(
                    slug = slug,
                    name = o.optString("name", slug),
                    variant = normalizedVariant(o.optString("variant")),
                    qty = qty,
                    unitValue = o.optDouble("unit_value", 0.0),
                )
                entriesMap[entry.compositeKey] = entry
            }
            entriesMap.size
        }.getOrDefault(0)
    }

    private fun save() {
        val arr = JSONArray()
        entries().forEach { e ->
            arr.put(
                JSONObject()
                    .put("slug", e.slug)
                    .put("name", e.name)
                    .put("variant", e.variant)
                    .put("qty", e.qty)
                    .put("unit_value", e.unitValue),
            )
        }
        val payload = JSONObject()
            .put("version", schemaVersion)
            .put("game_id", gameId.id)
            .put("updated_at", System.currentTimeMillis())
            .put("items", arr)
        val text = payload.toString()
        val tmp = File(bagsDir, "${gameId.id}_bag.tmp")
        tmp.writeText(text)
        if (!tmp.renameTo(file)) {
            file.delete()
            if (!tmp.renameTo(file)) {
                file.writeText(text)
                tmp.delete()
            }
        }
    }
}
