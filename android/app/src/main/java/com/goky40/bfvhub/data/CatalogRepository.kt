package com.goky40.bfvhub.data

import com.goky40.bfvhub.model.CatalogItem
import com.goky40.bfvhub.model.GameId
import com.goky40.bfvhub.model.normalizeItemText
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.util.Locale
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicInteger

/** Strictly isolated per-game live value catalog backed by public Gameful pages. */
class CatalogRepository(private val filesDir: File) {
    private val cacheVersion = 1
    private val caches = ConcurrentHashMap<GameId, MutableMap<String, CatalogItem>>()
    private val lastUpdated = ConcurrentHashMap<GameId, Long>()
    private val missingCooldown = ConcurrentHashMap<String, Long>()

    private val titleRe = Regex("<title[^>]*>(.*?)</title>", setOf(RegexOption.IGNORE_CASE, RegexOption.DOT_MATCHES_ALL))
    private val metaDescRe = Regex("""<meta[^>]+name="description"[^>]+content="([^"]+)"""", RegexOption.IGNORE_CASE)
    private val ldJsonRe = Regex("""<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>""", setOf(RegexOption.IGNORE_CASE, RegexOption.DOT_MATCHES_ALL))
    private val variantCellRe = Regex("""data-testid="variant-cell"\s+data-variant="([A-Z]+)"[^>]*>(.*?)</label>""", RegexOption.DOT_MATCHES_ALL)
    private val demandChartRe = Regex("""Demand\s+(\d+\s*/\s*10)""", RegexOption.IGNORE_CASE)
    private val rarityLabelRe = Regex("""data-label="rarity"[^>]*>(.*?)</(?:span|div|dd)>""", setOf(RegexOption.IGNORE_CASE, RegexOption.DOT_MATCHES_ALL))
    private val rscChunkRe = Regex("""self\.__next_f\.push\(\[1,"((?:\\.|[^"\\])*)"\]\)""")
    private val numRe = Regex("""([0-9][0-9,]*(?:\.[0-9]+)?)([KMBT]?)""", RegexOption.IGNORE_CASE)
    private val tagRe = Regex("<[^>]+>")

    private val variantAliases = mapOf("NNP" to "N", "MNP" to "M", "RNP" to "NP")
    private val slugRe = mapOf(
        GameId.BFV to Regex("""/value-list/([a-z0-9\-]+)""", RegexOption.IGNORE_CASE),
        GameId.MM2 to Regex("""/murder-mystery-2/items/([a-z0-9\-]+)""", RegexOption.IGNORE_CASE),
        GameId.ADOPTME to Regex("""/adoptme/items/([a-z0-9\-]+)""", RegexOption.IGNORE_CASE),
    )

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

    suspend fun syncGame(
        gameId: GameId,
        maxItems: Int = 120,
        onProgress: ((done: Int, total: Int) -> Unit)? = null,
    ): Int = withContext(Dispatchers.IO) {
        val listHtml = httpGet(gameId.valueListUrl) ?: return@withContext 0
        val slugs = extractSeedSlugs(gameId, listHtml).take(maxItems.coerceIn(10, 300))
        if (slugs.isEmpty()) return@withContext 0

        val sem = Semaphore(5)
        val done = AtomicInteger(0)
        val fetched = slugs.map { slug ->
            async {
                val res = sem.withPermit {
                    val body = httpGet("${gameId.itemUrlPrefix}$slug")
                    if (body != null) parseItemPage(gameId, slug, body) else null
                }
                val cur = done.incrementAndGet()
                if (cur == slugs.size || cur % 10 == 0) onProgress?.invoke(cur, slugs.size)
                res
            }
        }.awaitAll().filterNotNull()

        if (fetched.isNotEmpty()) {
            val map = caches.getOrPut(gameId) { ConcurrentHashMap() }
            fetched.forEach { map[it.slug] = it }
            lastUpdated[gameId] = System.currentTimeMillis()
            saveCacheFile(gameId, map)
        }
        fetched.size
    }

    suspend fun fetchOnDemand(gameId: GameId, nameOrSlug: String): CatalogItem? = withContext(Dispatchers.IO) {
        val base = normalizeItemText(nameOrSlug).replace(' ', '-')
        if (base.length < 2) return@withContext null
        get(gameId, base)?.let { return@withContext it }

        val key = "${gameId.id}:$base"
        val now = System.currentTimeMillis()
        val prev = missingCooldown[key] ?: 0L
        if (now - prev < 300_000L) return@withContext null
        missingCooldown[key] = now

        val cands = if (gameId == GameId.MM2 && !base.endsWith("-knife") && !base.endsWith("-gun")) {
            listOf(base, "$base-knife", "$base-gun")
        } else {
            listOf(base)
        }
        var firstFound: CatalogItem? = null
        val map = caches.getOrPut(gameId) { ConcurrentHashMap() }
        for (slug in cands) {
            val body = httpGet("${gameId.itemUrlPrefix}$slug") ?: continue
            val parsed = parseItemPage(gameId, slug, body) ?: continue
            map[parsed.slug] = parsed
            if (firstFound == null) firstFound = parsed
            if (slug == base) break
        }
        if (firstFound != null) {
            lastUpdated[gameId] = System.currentTimeMillis()
            saveCacheFile(gameId, map)
        }
        firstFound
    }

    private fun extractSeedSlugs(gameId: GameId, html: String): List<String> {
        val seen = LinkedHashSet<String>()
        val rx = slugRe[gameId] ?: return emptyList()
        for (m in ldJsonRe.findAll(html)) {
            val block = m.groupValues[1]
            if (!block.contains("ItemList")) continue
            runCatching {
                val arr = JSONObject(block).optJSONArray("itemListElement") ?: return@runCatching
                for (i in 0 until arr.length()) {
                    val url = arr.optJSONObject(i)?.optString("url").orEmpty()
                    rx.find(url)?.groupValues?.get(1)?.lowercase(Locale.US)?.let { seen.add(it) }
                }
            }
        }
        for (m in rx.findAll(html)) {
            val slug = m.groupValues[1].lowercase(Locale.US)
            if (slug !in setOf("fruits", "gamepasses", "limiteds", "skins", "items")) seen.add(slug)
        }
        return seen.toList()
    }

    internal fun parseItemPage(gameId: GameId, slug: String, body: String): CatalogItem? {
        val title = unescapeHtml(titleRe.find(body)?.groupValues?.get(1).orEmpty()).trim()
        val desc = unescapeHtml(metaDescRe.find(body)?.groupValues?.get(1).orEmpty()).trim()
        val name = title.substringBefore(" Value in ").trim().ifEmpty {
            slug.replace('-', ' ').replaceFirstChar { it.titlecase(Locale.US) }
        }
        val worthStr = Regex("""\bis\s+worth\s+([0-9][0-9.,]*[KMBT]?)\b""", RegexOption.IGNORE_CASE)
            .find(desc)?.groupValues?.get(1)
            ?: title.substringAfter(":", "").trim()
        val baseVal = parseNumericValue(worthStr)
        val rarity = unescapeHtml(rarityLabelRe.find(body)?.groupValues?.get(1).orEmpty()).replace(tagRe, " ").trim()
        val demand = demandChartRe.find(body)?.groupValues?.get(1)?.replace(" ", "").orEmpty()

        val variants = mutableMapOf<String, Double>()
        var permVal = 0.0
        var beli = 0L
        var low = 0.0
        var high = 0.0
        if (gameId == GameId.ADOPTME) {
            for (m in variantCellRe.findAll(body)) {
                val rawLbl = m.groupValues[1].uppercase(Locale.US)
                val lbl = variantAliases[rawLbl] ?: rawLbl
                val v = parseNumericValue(m.groupValues[2].replace(tagRe, " "))
                if (v > 0.0) variants[lbl] = v
            }
            if (baseVal > 0.0 && !variants.containsKey("FR")) variants["FR"] = baseVal
        } else {
            val rsc = decodeRsc(body)
            if (gameId == GameId.BFV) {
                Regex(""""Permanent":\{"value":"([0-9][0-9.,]*[KMBT]?)"""").find(rsc)?.let {
                    permVal = parseNumericValue(it.groupValues[1])
                }
                Regex(""""label":"Beli Price","figure":"([^"]+)"""").find(rsc)?.let {
                    beli = parseNumericValue(it.groupValues[1]).toLong()
                }
            } else if (gameId == GameId.MM2) {
                val pat = Regex(""""name":"${Regex.escape(name)}"[^{}]{0,180}?"mid":"([0-9.,]+)","low":"([0-9.,]+)","high":"([0-9.,]+)"""", RegexOption.IGNORE_CASE)
                pat.find(rsc)?.let {
                    val mid = parseNumericValue(it.groupValues[1])
                    if (baseVal <= 0.0 || kotlin.math.abs(mid - baseVal) <= kotlin.math.max(1.0, baseVal * 0.25)) {
                        low = parseNumericValue(it.groupValues[2])
                        high = parseNumericValue(it.groupValues[3])
                    }
                }
            }
        }
        if (baseVal <= 0.0 && variants.isEmpty() && rarity.isEmpty()) return null
        return CatalogItem(
            slug = slug.lowercase(Locale.US),
            name = name,
            gameId = gameId,
            rarity = rarity,
            value = baseVal,
            permValue = permVal,
            beliPrice = beli,
            valueLow = low,
            valueHigh = high,
            demand = demand,
            variants = variants,
        )
    }

    private fun decodeRsc(body: String): String = buildString {
        for (m in rscChunkRe.findAll(body)) {
            runCatching { append(JSONObject("{\"s\":\"${m.groupValues[1]}\"}").getString("s")) }
        }
    }

    internal fun parseNumericValue(raw: String): Double {
        val m = numRe.find(raw.trim().replace(",", "")) ?: return 0.0
        val base = m.groupValues[1].toDoubleOrNull() ?: return 0.0
        val mult = when (m.groupValues[2].uppercase(Locale.US)) {
            "K" -> 1_000.0
            "M" -> 1_000_000.0
            "B" -> 1_000_000_000.0
            "T" -> 1_000_000_000_000.0
            else -> 1.0
        }
        return base * mult
    }

    private fun unescapeHtml(s: String): String =
        s.replace("&amp;", "&").replace("&#x27;", "'").replace("&#39;", "'").replace("&quot;", "\"")

    private fun httpGet(url: String): String? = runCatching {
        val conn = (URL(url).openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 10_000
            readTimeout = 15_000
            setRequestProperty("User-Agent", "Mozilla/5.0 (Linux; Android 14) Chrome/131.0.0.0 Mobile Safari/537.36")
        }
        try {
            if (conn.responseCode in 200..299) conn.inputStream.bufferedReader().use { it.readText() } else null
        } finally {
            conn.disconnect()
        }
    }.getOrNull()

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
                dest[slug] = CatalogItem(
                    slug = slug,
                    name = o.optString("name", slug),
                    gameId = gameId,
                    rarity = o.optString("rarity"),
                    value = o.optDouble("value", 0.0),
                    permValue = o.optDouble("permValue", 0.0),
                    beliPrice = o.optLong("beliPrice", 0L),
                    valueLow = o.optDouble("valueLow", 0.0),
                    valueHigh = o.optDouble("valueHigh", 0.0),
                    demand = o.optString("demand"),
                    trend = o.optString("trend", "Stable"),
                    variants = vars,
                )
            }
            lastUpdated[gameId] = root.optLong("updated_at", 0L)
        }
    }

    private fun saveCacheFile(gameId: GameId, source: Map<String, CatalogItem>) {
        val arr = JSONArray()
        source.values.forEach { it ->
            val vars = JSONObject()
            it.variants.forEach { (k, v) -> vars.put(k, v) }
            arr.put(
                JSONObject()
                    .put("slug", it.slug)
                    .put("name", it.name)
                    .put("rarity", it.rarity)
                    .put("value", it.value)
                    .put("permValue", it.permValue)
                    .put("beliPrice", it.beliPrice)
                    .put("valueLow", it.valueLow)
                    .put("valueHigh", it.valueHigh)
                    .put("demand", it.demand)
                    .put("trend", it.trend)
                    .put("variants", vars),
            )
        }
        val payload = JSONObject()
            .put("version", cacheVersion)
            .put("game_id", gameId.id)
            .put("updated_at", lastUpdated[gameId] ?: System.currentTimeMillis())
            .put("items", arr)
        val target = cacheFile(gameId)
        val tmp = File(filesDir, "catalog_${gameId.id}.tmp")
        tmp.writeText(payload.toString())
        tmp.renameTo(target)
    }
}
