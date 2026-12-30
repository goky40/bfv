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
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors

/**
 * Lazy 2-tier (memory LRU + disk) fruit icon loader backed by our site's public PNGs.
 * Adds 0 bytes to the APK and caps memory cleanly at 64 downsampled icons.
 */
class IconLoader(filesDir: File) {
    private val iconsDir = File(filesDir, "icons_bfv").apply { mkdirs() }
    private val safeSlugRe = Regex("^[a-z0-9\\-]+$")
    private val memCache = LruCache<String, Bitmap>(64)
    private val missing = ConcurrentHashMap.newKeySet<String>()
    private val pool = Executors.newFixedThreadPool(3)
    private val mainHandler = Handler(Looper.getMainLooper())

    fun loadInto(view: ImageView, gameId: GameId, slug: String) {
        val clean = slug.trim().lowercase()
        val tagKey = "${gameId.id}:$clean"
        view.tag = tagKey
        view.setImageBitmap(null)
        if (gameId != GameId.BFV || !safeSlugRe.matches(clean) || missing.contains(clean)) {
            return
        }
        memCache.get(clean)?.let {
            view.setImageBitmap(it)
            return
        }
        pool.execute {
            val bmp = loadFromDisk(clean) ?: downloadAndCache(clean)
            if (bmp == null) {
                missing.add(clean)
                return@execute
            }
            memCache.put(clean, bmp)
            mainHandler.post {
                if (view.tag == tagKey) {
                    view.setImageBitmap(bmp)
                }
            }
        }
    }

    private fun loadFromDisk(slug: String): Bitmap? {
        val f = File(iconsDir, "$slug.png")
        if (!f.exists() || f.length() < 200L) return null
        return runCatching { decodeSampled(f) }.getOrNull()
    }

    private fun downloadAndCache(slug: String): Bitmap? {
        val url = "https://goky40.github.io/bfv/icons/$slug.png"
        return runCatching {
            val conn = (URL(url).openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = 6_000
                readTimeout = 8_000
            }
            try {
                if (conn.responseCode !in 200..299) return null
                val bytes = conn.inputStream.use { it.readBytes() }
                if (bytes.size < 200) return null
                val tmp = File(iconsDir, "$slug.tmp")
                tmp.writeBytes(bytes)
                tmp.renameTo(File(iconsDir, "$slug.png"))
                decodeSampled(File(iconsDir, "$slug.png"))
            } finally {
                conn.disconnect()
            }
        }.getOrNull()
    }

    private fun decodeSampled(file: File): Bitmap? {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(file.absolutePath, bounds)
        var sample = 1
        while (bounds.outWidth / sample > 128 || bounds.outHeight / sample > 128) sample *= 2
        val opts = BitmapFactory.Options().apply {
            inSampleSize = sample
            inPreferredConfig = Bitmap.Config.ARGB_8888
        }
        return BitmapFactory.decodeFile(file.absolutePath, opts)
    }
}
