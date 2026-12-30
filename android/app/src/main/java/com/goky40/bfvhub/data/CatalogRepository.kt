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
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min

/** Strictly isolated per-game live value catalog backed by public Gameful pages. */
class CatalogRepository(private val filesDir: File) {
    private val cacheVersion = 1
    private val caches = ConcurrentHashMap<GameId, MutableMap<String, CatalogItem>>()
    private val lastUpdated = ConcurrentHashMap<GameId, Long>()
    private val missingCooldown = ConcurrentHashMap<String, Long>()
    @Volatile var lastSyncError: String = ""

    private val numRe = Regex("""([0-9][0-9,]*(?:\.[0-9]+)?)([KMBT]?)""", RegexOption.IGNORE_CASE)
    private val worthRe = Regex("""\bis\s+worth\s+([0-9][0-9.,]*[KMBT]?)\b""", RegexOption.IGNORE_CASE)
    private val demandRe = Regex("""Demand\s+(\d+\s*/\s*10)""", RegexOption.IGNORE_CASE)
    private val tagRe = Regex("<[^>]{1,200}>")
    private val digitsRe = Regex("""([0-9][0-9.,]*[KMBT]?)""", RegexOption.IGNORE_CASE)

    private val variantAliases = mapOf("NNP" to "N", "MNP" to "M", "RNP" to "NP")
    private val slugMarkers = mapOf(
        GameId.BFV to listOf("/bloxfruits/items/", "/items/"),
        GameId.MM2 to listOf("/murder-mystery-2/items/"),
        GameId.ADOPTME to listOf("/adoptme/items/"),
    )
    private val ignoredSlugs = setOf("fruits", "gamepasses", "limiteds", "skins", "items", "history", "card")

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
        maxItems: Int = 80,
        onProgress: ((done: Int, total: Int) -> Unit)? = null,
    ): Int = withContext(Dispatchers.IO) {
        lastSyncError = ""
        val listHtml = httpGet(gameId.valueListUrl)
        if (listHtml == null) {
            if (lastSyncError.isEmpty()) lastSyncError = "No HTTP response"
            return@withContext 0
        }
        val slugs = extractSeedSlugs(gameId, listHtml).take(maxItems.coerceIn(10, 200))
        if (slugs.isEmpty()) {
            lastSyncError = "No item slugs found"
            return@withContext 0
        }

        val sem = Semaphore(2)
        val done = AtomicInteger(0)
        val fetched = slugs.map { slug ->
            async {
                val res = sem.withPermit {
                    val body = httpGet("${gameId.itemUrlPrefix}$slug")
                    if (body != null) parseItemPage(gameId, slug, body) else null
                }
                val cur = done.incrementAndGet()
                if (cur == slugs.size || cur % 5 == 0) onProgress?.invoke(cur, slugs.size)
                res
            }
        }.awaitAll().filterNotNull()

        if (fetched.isNotEmpty()) {
            val map = caches.getOrPut(gameId) { ConcurrentHashMap() }
            fetched.forEach { map[it.slug] = it }
            lastUpdated[gameId] = System.currentTimeMillis()
            saveCacheFile(gameId, map)
        } else if (lastSyncError.isEmpty()) {
            lastSyncError = "Items failed to parse"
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

    /** O(n) zero-regex slug extractor — avoids Android ICU Native Heap backtracking explosions. */
    internal fun extractSeedSlugs(gameId: GameId, html: String): List<String> {
        val seen = LinkedHashSet<String>()
        val markers = slugMarkers[gameId] ?: return emptyList()

        // Prefer JSON-LD ItemList ordering first (top popular items).
        var ldPos = 0
        val ldStart = "type=\"application/ld+json\""
        while (ldPos >= 0 && ldPos < html.length) {
            val found = html.indexOf(ldStart, ldPos, ignoreCase = true)
            if (found < 0) break
            val gt = html.indexOf('>', found)
            val end = if (gt >= 0) html.indexOf("</script>", gt, ignoreCase = true) else -1
            if (gt < 0 || end < 0) break
            val block = html.substring(gt + 1, end)
            if (block.contains("ItemList")) {
                runCatching {
                    val arr = JSONObject(block).optJSONArray("itemListElement") ?: return@runCatching
                    for (i in 0 until arr.length()) {
                        val url = arr.optJSONObject(i)?.optString("url").orEmpty()
                        extractSingleSlug(url, markers)?.let { seen.add(it) }
                    }
                }
            }
            ldPos = end + 9
        }

        for (marker in markers) {
            var pos = 0
            while (pos >= 0 && pos < html.length) {
                val idx = html.indexOf(marker, pos)
                if (idx < 0) break
                val start = idx + marker.length
                var end = start
                while (end < html.length && isSlugChar(html[end])) end++
                if (end > start && (end - start) <= 64) {
                    val slug = html.substring(start, end).lowercase(Locale.US)
                    val trailing = if (end < html.length) html[end] else ' '
                    if (slug !in ignoredSlugs && trailing != '.' && slug != "card") {
                        seen.add(slug)
                    }
                }
                pos = max(start, end)
            }
        }
        return seen.toList()
    }

    private fun extractSingleSlug(url: String, markers: List<String>): String? {
        for (marker in markers) {
            val idx = url.indexOf(marker)
            if (idx < 0) continue
            val start = idx + marker.length
            var end = start
            while (end < url.length && isSlugChar(url[end])) end++
            if (end > start) {
                val slug = url.substring(start, end).lowercase(Locale.US)
                if (slug !in ignoredSlugs) return slug
            }
        }
        return null
    }

    private fun isSlugChar(c: Char): Boolean =
        (c in 'a'..'z') || (c in 'A'..'Z') || (c in '0'..'9') || c == '-'

    internal fun parseItemPage(gameId: GameId, slug: String, body: String): CatalogItem? {
        val head = if (body.length > 48_000) body.substring(0, 48_000) else body
        val title = unescapeHtml(extractBetween(head, "<title", "</title>", afterGt = true).orEmpty()).trim()
        val desc = unescapeHtml(extractMetaDescription(head).orEmpty()).trim()
        val name = title.substringBefore(" Value in ").trim().ifEmpty {
            slug.replace('-', ' ').replaceFirstChar { it.titlecase(Locale.US) }
        }
        val worthStr = worthRe.find(desc)?.groupValues?.get(1)
            ?: title.substringAfter(":", "").trim()
        val baseVal = parseNumericValue(worthStr)
        val rarity = extractRarity(body)
        val demand = demandRe.find(head)?.groupValues?.get(1)?.replace(" ", "").orEmpty()
            .ifEmpty {
                val dIdx = body.indexOf("Demand ", ignoreCase = true)
                if (dIdx >= 0) demandRe.find(body.substring(dIdx, min(body.length, dIdx + 32)))?.groupValues?.get(1)?.replace(" ", "").orEmpty() else ""
            }

        val variants = mutableMapOf<String, Double>()
        var permVal = 0.0
        var beli = 0L
        var low = 0.0
        var high = 0.0
        if (gameId == GameId.ADOPTME) {
            extractAdoptVariants(body, variants)
            if (baseVal > 0.0 && !variants.containsKey("FR")) variants["FR"] = baseVal
        } else {
            val rsc = decodeRsc(body)
            if (gameId == GameId.BFV) {
                permVal = extractBfvPermValue(rsc)
                beli = extractBfvBeliPrice(body)
            } else if (gameId == GameId.MM2) {
                val pair = extractMm2Range(rsc, name, baseVal)
                if (pair != null) {
                    low = pair.first
                    high = pair.second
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

    private fun extractMetaDescription(head: String): String? {
        val marker = "name=\"description\""
        val idx = head.indexOf(marker, ignoreCase = true)
        if (idx < 0) return null
        val contentIdx = head.indexOf("content=\"", idx, ignoreCase = true)
        if (contentIdx < 0 || contentIdx - idx > 120) return null
        val valStart = contentIdx + 9
        val valEnd = head.indexOf('"', valStart)
        if (valEnd < 0) return null
        return head.substring(valStart, valEnd)
    }

    private fun extractRarity(body: String): String {
        val marker = "data-label=\"rarity\""
        val idx = body.indexOf(marker)
        if (idx < 0) return ""
        val gt = body.indexOf('>', idx)
        if (gt < 0 || gt - idx > 200) return ""
        val slice = body.substring(gt + 1, min(body.length, gt + 420))
        val cleaned = unescapeHtml(
            slice.substringBefore("</dd>")
                .substringBefore("</div>")
                .substringBefore("</span>")
                .replace(tagRe, " "),
        )
        return cleaned.replace(Regex("\\s+"), " ").trim().take(32)
    }

    private fun extractAdoptVariants(body: String, dest: MutableMap<String, Double>) {
        val marker = "data-testid=\"variant-cell\""
        var pos = 0
        while (pos >= 0 && pos < body.length) {
            val idx = body.indexOf(marker, pos)
            if (idx < 0) break
            val end = body.indexOf("</label>", idx)
            if (end < 0 || end - idx > 1000) {
                pos = idx + marker.length
                continue
            }
            val chunk = body.substring(idx, end)
            val vIdx = chunk.indexOf("data-variant=\"")
            if (vIdx >= 0) {
                val vs = vIdx + 14
                val ve = chunk.indexOf('"', vs)
                if (ve > vs) {
                    val rawLbl = chunk.substring(vs, ve).uppercase(Locale.US)
                    val lbl = variantAliases[rawLbl] ?: rawLbl
                    val txt = chunk.substringAfter('>', "").replace(tagRe, " ")
                    val v = parseNumericValue(txt)
                    if (v > 0.0) dest[lbl] = v
                }
            }
            pos = end + 8
        }
    }

    private fun extractBfvBeliPrice(body: String): Long {
        val idx = body.indexOf("Beli Price</dt>")
        if (idx < 0) return 0L
        val slice = body.substring(idx, min(body.length, idx + 320))
        val tIdx = slice.indexOf("title=\"")
        if (tIdx >= 0) {
            val vs = tIdx + 7
            val ve = slice.indexOf('"', vs)
            if (ve > vs) return parseNumericValue(slice.substring(vs, ve)).toLong()
        }
        return parseNumericValue(slice.replace(tagRe, " ")).toLong()
    }

    private fun extractBfvPermValue(rsc: String): Double {
        val marker = "\"label\":\"Perm Value\",\"points\":["
        val idx = rsc.indexOf(marker)
        if (idx >= 0) {
            val slice = rsc.substring(idx, min(rsc.length, idx + 220))
            val saidIdx = slice.indexOf("\"said\":\"")
            if (saidIdx >= 0) {
                val s = saidIdx + 8
                val e = slice.indexOf('"', s)
                if (e > s) return parseNumericValue(slice.substring(s, e))
            }
            val valIdx = slice.indexOf("\"value\":")
            if (valIdx >= 0) {
                val m = digitsRe.find(slice.substring(valIdx + 8))
                if (m != null) return parseNumericValue(m.groupValues[1])
            }
        }
        return 0.0
    }

    private fun extractMm2Range(rsc: String, name: String, baseVal: Double): Pair<Double, Double>? {
        val key = "\"name\":\"$name\""
        var pos = 0
        while (pos >= 0 && pos < rsc.length) {
            val idx = rsc.indexOf(key, pos, ignoreCase = true)
            if (idx < 0) break
            val window = rsc.substring(idx, min(rsc.length, idx + 280))
            val low = readJsonStringField(window, "low")
            val mid = readJsonStringField(window, "mid")
            val high = readJsonStringField(window, "high")
            if (low != null && mid != null && high != null) {
                val midNum = parseNumericValue(mid)
                if (baseVal <= 0.0 || abs(midNum - baseVal) <= max(1.0, baseVal * 0.25)) {
                    return Pair(parseNumericValue(low), parseNumericValue(high))
                }
            }
            pos = idx + key.length
        }
        return null
    }

    private fun readJsonStringField(window: String, field: String): String? {
        val key = "\"$field\":\""
        val idx = window.indexOf(key)
        if (idx < 0) return null
        val s = idx + key.length
        val e = window.indexOf('"', s)
        return if (e > s) window.substring(s, e) else null
    }

    private fun extractBetween(text: String, start: String, end: String, afterGt: Boolean = false): String? {
        val idx = text.indexOf(start, ignoreCase = true)
        if (idx < 0) return null
        val from = if (afterGt) {
            val gt = text.indexOf('>', idx)
            if (gt < 0) return null else gt + 1
        } else {
            idx + start.length
        }
        val to = text.indexOf(end, from, ignoreCase = true)
        return if (to > from) text.substring(from, to) else null
    }

    /** O(n) Next.js RSC chunk unescaper — replaces backtracking ICU regex that exploded Native Heap. */
    internal fun decodeRsc(body: String): String {
        val marker = "self.__next_f.push([1,\""
        val out = StringBuilder(min(body.length / 2, 128_000))
        var pos = 0
        while (pos < body.length) {
            val idx = body.indexOf(marker, pos)
            if (idx < 0) break
            var i = idx + marker.length
            while (i < body.length) {
                val c = body[i]
                if (c == '"') break
                if (c == '\\' && i + 1 < body.length) {
                    val nxt = body[i + 1]
                    when (nxt) {
                        'n' -> out.append('\n')
                        'r' -> out.append('\r')
                        't' -> out.append('\t')
                        '\\', '"', '/' -> out.append(nxt)
                        'u' -> {
                            if (i + 5 < body.length) {
                                val code = body.substring(i + 2, i + 6).toIntOrNull(16)
                                if (code != null) {
                                    out.append(code.toChar())
                                    i += 4
                                } else {
                                    out.append("\\u")
                                }
                            } else {
                                out.append("\\u")
                            }
                        }
                        else -> out.append(nxt)
                    }
                    i += 2
                } else {
                    out.append(c)
                    i++
                }
            }
            pos = i + 1
        }
        return out.toString()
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

    private fun httpGet(url: String): String? {
        return try {
            val conn = (URL(url).openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                instanceFollowRedirects = true
                connectTimeout = 10_000
                readTimeout = 15_000
                setRequestProperty("User-Agent", "Mozilla/5.0 (Linux; Android 14) Chrome/131.0.0.0 Mobile Safari/537.36")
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
