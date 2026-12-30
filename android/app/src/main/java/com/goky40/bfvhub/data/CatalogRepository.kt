package com.goky40.bfvhub.data

import com.goky40.bfvhub.model.CatalogItem
import com.goky40.bfvhub.model.GameId
import com.goky40.bfvhub.model.normalizeItemText
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.util.Locale
import java.util.concurrent.ConcurrentHashMap

/**
 * Strictly isolated per-game catalog synced from our website's static feed
 * (`https://goky40.github.io/bfv/data/prices.json`), with automatic fallback to
 * the public Supabase `prices` Edge Function. Zero secrets in APK, zero HTML scraping.
 */
class CatalogRepository(private val filesDir: File) {
    internal val cacheVersion = 3
    private val caches = ConcurrentHashMap<GameId, MutableMap<String, CatalogItem>>()
    private val lastUpdated = ConcurrentHashMap<GameId, Long>()
    @Volatile var lastSyncError: String = ""
    @Volatile var lastSyncSource: String = "seed"
    @Volatile private var lastOnDemandSyncMs: Long = 0L

    init {
        GameId.entries.forEach { gid ->
            val map = ConcurrentHashMap<String, CatalogItem>()
            SeedCatalog.forGame(gid).forEach { map[it.slug] = it }
            loadCacheFile(gid, map)
            caches[gid] = map
        }
    }

    fun items(gameId: GameId): List<CatalogItem> =
        caches[gameId]?.values?.sortedWith(compareByDescending<CatalogItem> { it.value }.thenBy { it.name.lowercase(Locale.US) })
            ?: emptyList()

    fun get(gameId: GameId, slug: String): CatalogItem? =
        caches[gameId]?.get(slug.trim().lowercase(Locale.US))

    fun search(gameId: GameId, query: String, limit: Int = 150): List<CatalogItem> {
        val q = normalizeItemText(query)
        val all = items(gameId)
        if (q.isEmpty()) return all.take(limit)
        return all.filter {
            normalizeItemText(it.name).contains(q) || it.slug.replace('-', ' ').contains(q)
        }.take(limit)
    }

    fun updatedAt(gameId: GameId): Long = lastUpdated[gameId] ?: 0L

    fun isStale(gameId: GameId, maxAgeMs: Long = 10 * 60 * 1000L): Boolean =
        (System.currentTimeMillis() - updatedAt(gameId)) > maxAgeMs

    /** Sync all games from the website's `data/prices.json` first, falling back to Supabase. */
    suspend fun syncGame(
        gameId: GameId? = null,
        onProgress: ((done: Int, total: Int) -> Unit)? = null,
    ): Int = withContext(Dispatchers.IO) {
        lastSyncError = ""
        onProgress?.invoke(0, 1)

        val candidates = listOf(
            "site" to SITE_PRICES_URL,
            "supabase" to "$SUPABASE_FALLBACK_URL?game=${gameId?.id ?: "all"}",
        )
        val errors = mutableListOf<String>()
        for ((sourceTag, url) in candidates) {
            val body = httpGet(url)
            if (body == null) {
                errors.add("$sourceTag: ${lastSyncError.ifBlank { "no response" }}")
                continue
            }
            var parseErr = ""
            val parsed = runCatching { parsePricesPayload(body) }.onFailure {
                parseErr = it.message?.take(32).orEmpty()
            }.getOrNull()
            if (parsed == null) {
                errors.add("$sourceTag: invalid JSON ($parseErr)")
                continue
            }
            val applied = applyParsedPayload(parsed, System.currentTimeMillis(), sourceTag)
            if (applied > 0) {
                lastSyncError = ""
                onProgress?.invoke(1, 1)
                return@withContext applied
            }
            errors.add("$sourceTag: empty catalog")
        }
        lastSyncError = errors.joinToString(" | ").ifBlank { "No HTTP response" }
        onProgress?.invoke(1, 1)
        0
    }

    internal fun applyParsedPayload(
        parsed: Map<GameId, List<CatalogItem>>,
        nowMs: Long,
        sourceTag: String,
    ): Int {
        var totalCount = 0
        parsed.forEach { (gid, list) ->
            if (list.isEmpty()) return@forEach
            val existingSize = caches[gid]?.size ?: 0
            // Never overwrite a healthy cached catalog with a tiny/truncated response.
            if (existingSize >= 20 && list.size < 10) return@forEach
            val map = ConcurrentHashMap<String, CatalogItem>()
            list.forEach { map[it.slug] = it }
            caches[gid] = map
            lastUpdated[gid] = nowMs
            lastSyncSource = sourceTag
            saveCacheFile(gid, map, sourceTag)
            totalCount += list.size
        }
        return totalCount
    }

    suspend fun fetchOnDemand(gameId: GameId, nameOrSlug: String): CatalogItem? = withContext(Dispatchers.IO) {
        val base = normalizeItemText(nameOrSlug).replace(' ', '-')
        if (base.length < 2) return@withContext null
        get(gameId, base)?.let { return@withContext it }
        val now = System.currentTimeMillis()
        if (isStale(gameId, maxAgeMs = 60_000L) && (now - lastOnDemandSyncMs) > 60_000L) {
            lastOnDemandSyncMs = now
            syncGame(gameId)
        }
        get(gameId, base) ?: get(gameId, "$base-knife") ?: get(gameId, "$base-gun")
    }

    /** Parses the shared site/Edge JSON payload into isolated per-game lists. */
    internal fun parsePricesPayload(rawJson: String): Map<GameId, List<CatalogItem>> {
        val root = JSONObject(rawJson)
        val gamesObj = root.optJSONObject("games") ?: return emptyMap()
        val result = linkedMapOf<GameId, List<CatalogItem>>()
        GameId.entries.forEach { gid ->
            val arr = gamesObj.optJSONArray(gid.id) ?: return@forEach
            val out = ArrayList<CatalogItem>(arr.length())
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                val slug = o.optString("s").trim().lowercase(Locale.US)
                if (slug.isEmpty()) continue
                val name = o.optString("n", slug).ifBlank { slug }
                val vars = mutableMapOf<String, Double>()
                val vo = o.optJSONObject("vs")
                if (vo != null) {
                    val keys = vo.keys()
                    while (keys.hasNext()) {
                        val k = keys.next().uppercase(Locale.US)
                        val v = vo.optDouble(k, 0.0)
                        if (v > 0.0) vars[k] = v
                    }
                }
                val rawImg = o.optString("img").trim()
                val safeImg = if (rawImg.startsWith("https://")) rawImg else ""
                out.add(
                    CatalogItem(
                        slug = slug,
                        name = name,
                        gameId = gid,
                        category = o.optString("c"),
                        rarity = o.optString("r"),
                        value = o.optDouble("v", 0.0),
                        permValue = o.optDouble("pv", 0.0),
                        beliPrice = o.optLong("b", 0L),
                        valueLow = o.optDouble("lo", 0.0),
                        valueHigh = o.optDouble("hi", 0.0),
                        demand = o.optString("d"),
                        trend = o.optString("t", "Stable"),
                        imageUrl = safeImg,
                        variants = vars,
                    ),
                )
            }
            if (out.isNotEmpty()) result[gid] = out
        }
        return result
    }

    private fun httpGet(url: String): String? {
        return try {
            val conn = (URL(url).openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                instanceFollowRedirects = true
                connectTimeout = 8_000
                readTimeout = 12_000
                setRequestProperty("Accept", "application/json")
            }
            try {
                val code = conn.responseCode
                if (code in 200..299) {
                    conn.inputStream.bufferedReader().use { it.readText() }
                } else {
                    lastSyncError = "HTTP $code"
                    null
                }
            } finally {
                conn.disconnect()
            }
        } catch (e: Exception) {
            lastSyncError = "${e.javaClass.simpleName}: ${e.message?.take(60).orEmpty()}"
            null
        }
    }

    private fun cacheFile(gameId: GameId): File = File(filesDir, "catalog_${gameId.id}.json")

    private fun loadCacheFile(gameId: GameId, dest: MutableMap<String, CatalogItem>) {
        val file = cacheFile(gameId)
        if (!file.exists()) return
        runCatching {
            val root = JSONObject(file.readText())
            if (root.optInt("version") != cacheVersion || root.optString("game_id") != gameId.id) return
            val arr = root.optJSONArray("items") ?: return
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                val slug = o.optString("slug").lowercase(Locale.US)
                if (slug.isEmpty()) continue
                val varObj = o.optJSONObject("variants")
                val vars = mutableMapOf<String, Double>()
                if (varObj != null) varObj.keys().forEach { k -> vars[k] = varObj.optDouble(k, 0.0) }
                val rawImg = o.optString("imageUrl").trim()
                dest[slug] = CatalogItem(
                    slug = slug,
                    name = o.optString("name", slug),
                    gameId = gameId,
                    category = o.optString("category"),
                    rarity = o.optString("rarity"),
                    value = o.optDouble("value", 0.0),
                    permValue = o.optDouble("permValue", 0.0),
                    beliPrice = o.optLong("beliPrice", 0L),
                    valueLow = o.optDouble("valueLow", 0.0),
                    valueHigh = o.optDouble("valueHigh", 0.0),
                    demand = o.optString("demand"),
                    trend = o.optString("trend", "Stable"),
                    imageUrl = if (rawImg.startsWith("https://")) rawImg else "",
                    variants = vars,
                )
            }
            lastUpdated[gameId] = root.optLong("updated_at", 0L)
            val savedSrc = root.optString("source").trim()
            if (savedSrc.isNotEmpty()) lastSyncSource = savedSrc
        }
    }

    private fun saveCacheFile(gameId: GameId, source: Map<String, CatalogItem>, sourceTag: String) {
        val arr = JSONArray()
        source.values.forEach { item ->
            val vars = JSONObject()
            item.variants.forEach { (k, v) -> vars.put(k, v) }
            arr.put(
                JSONObject()
                    .put("slug", item.slug)
                    .put("name", item.name)
                    .put("category", item.category)
                    .put("rarity", item.rarity)
                    .put("value", item.value)
                    .put("permValue", item.permValue)
                    .put("beliPrice", item.beliPrice)
                    .put("valueLow", item.valueLow)
                    .put("valueHigh", item.valueHigh)
                    .put("demand", item.demand)
                    .put("trend", item.trend)
                    .put("imageUrl", item.imageUrl)
                    .put("variants", vars),
            )
        }
        val payload = JSONObject()
            .put("version", cacheVersion)
            .put("game_id", gameId.id)
            .put("source", sourceTag)
            .put("updated_at", lastUpdated[gameId] ?: System.currentTimeMillis())
            .put("items", arr)
        val text = payload.toString()
        val target = cacheFile(gameId)
        val tmp = File(filesDir, "catalog_${gameId.id}.tmp")
        tmp.writeText(text)
        if (!tmp.renameTo(target)) {
            target.delete()
            if (!tmp.renameTo(target)) {
                target.writeText(text)
                tmp.delete()
            }
        }
    }

    companion object {
        const val SITE_PRICES_URL = "https://goky40.github.io/bfv/data/prices.json"
        const val SUPABASE_FALLBACK_URL = "https://rmwvzgikfcelwdgbvsmg.supabase.co/functions/v1/prices"
    }
}
