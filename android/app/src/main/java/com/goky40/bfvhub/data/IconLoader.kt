package com.goky40.bfvhub.data

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.os.Handler
import android.os.Looper
import android.util.LruCache
import android.widget.ImageView
import com.goky40.bfvhub.model.GameId
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.util.Locale
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors

/**
 * Lazy 2-tier (memory LRU + isolated per-game disk cache) icon loader for BFV, MM2, and Adopt Me.
 * Downloads only from allow-listed HTTPS hosts; adds 0 bytes to the APK.
 */
class IconLoader(private val filesDir: File) {
    private val safeSlugRe = Regex("^[a-z0-9\\-]+$")
    private val allowedHosts = setOf("goky40.github.io", "gameful.com", "adoptmevalues.gg")
    private val memCache = LruCache<String, Bitmap>(96)
    private val missing = ConcurrentHashMap.newKeySet<String>()
    private val pool = Executors.newFixedThreadPool(4)
    private val mainHandler = Handler(Looper.getMainLooper())

    fun loadInto(view: ImageView, gameId: GameId, slug: String, imageUrl: String = "") {
        val clean = slug.trim().lowercase(Locale.US)
        if (!safeSlugRe.matches(clean)) {
            view.tag = null
            view.setImageBitmap(null)
            return
        }
        val resolvedUrl = resolveAllowedUrl(gameId, clean, imageUrl)
        val cacheKey = "${gameId.id}:$clean"
        val missKey = "$cacheKey:$resolvedUrl"
        val tagKey = missKey
        view.tag = tagKey
        view.setImageBitmap(null)
        if (resolvedUrl.isEmpty() || missing.contains(missKey)) {
            return
        }
        memCache.get(cacheKey)?.let {
            view.setImageBitmap(it)
            return
        }
        pool.execute {
            val bmp = loadFromDisk(gameId, clean) ?: downloadAndCache(gameId, clean, resolvedUrl)
            if (bmp == null) {
                missing.add(missKey)
                return@execute
            }
            memCache.put(cacheKey, bmp)
            mainHandler.post {
                if (view.tag == tagKey) {
                    view.setImageBitmap(bmp)
                }
            }
        }
    }

    internal fun resolveAllowedUrl(gameId: GameId, slug: String, rawUrl: String): String {
        val trimmed = rawUrl.trim()
        if (trimmed.startsWith("https://")) {
            val host = runCatching { URL(trimmed).host.lowercase(Locale.US) }.getOrDefault("")
            if (host in allowedHosts) return trimmed
        }
        return if (gameId == GameId.BFV) {
            "https://goky40.github.io/bfv/icons/$slug.png"
        } else {
            ""
        }
    }

    private fun dirFor(gameId: GameId): File =
        File(filesDir, "icons_${gameId.id}").apply { mkdirs() }

    private fun loadFromDisk(gameId: GameId, slug: String): Bitmap? {
        val f = File(dirFor(gameId), "$slug.img")
        val legacyPng = File(dirFor(gameId), "$slug.png")
        val target = when {
            f.exists() && f.length() >= 200L -> f
            legacyPng.exists() && legacyPng.length() >= 200L -> legacyPng
            else -> return null
        }
        return runCatching { decodeSampled(target) }.getOrNull()
    }

    private fun downloadAndCache(gameId: GameId, slug: String, url: String): Bitmap? {
        val dir = dirFor(gameId)
        val dest = File(dir, "$slug.img")
        val tmp = File(dir, "$slug.tmp")
        return runCatching {
            val conn = (URL(url).openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                instanceFollowRedirects = true
                connectTimeout = 6_000
                readTimeout = 8_000
            }
            try {
                if (conn.responseCode !in 200..299) return null
                val bytes = conn.inputStream.use { it.readBytes() }
                if (bytes.size < 200) return null
                tmp.writeBytes(bytes)
                if (!tmp.renameTo(dest)) {
                    dest.delete()
                    if (!tmp.renameTo(dest)) {
                        dest.writeBytes(bytes)
                        tmp.delete()
                    }
                }
                decodeSampled(dest)
            } finally {
                conn.disconnect()
            }
        }.getOrNull()
    }

    private fun decodeSampled(file: File): Bitmap? {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(file.absolutePath, bounds)
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return null
        var sample = 1
        while (bounds.outWidth / sample > 128 || bounds.outHeight / sample > 128) sample *= 2
        val opts = BitmapFactory.Options().apply {
            inSampleSize = sample
            inPreferredConfig = Bitmap.Config.ARGB_8888
        }
        return BitmapFactory.decodeFile(file.absolutePath, opts)
    }
}
