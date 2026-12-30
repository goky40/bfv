package com.goky40.bfvhub.scan

import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.util.DisplayMetrics
import android.view.WindowManager
import androidx.core.app.NotificationCompat
import com.goky40.bfvhub.AppRuntime
import com.goky40.bfvhub.R
import com.goky40.bfvhub.model.GameId
import com.goky40.bfvhub.model.ScanSummary
import com.goky40.bfvhub.ui.MainActivity
import com.google.mlkit.vision.common.InputImage
import com.google.mlkit.vision.text.TextRecognition
import com.google.mlkit.vision.text.latin.TextRecognizerOptions
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

/** Android 14+ compliant MediaProjection + full-res 720p ML Kit OCR service (~900ms throttle). */
class ScreenCaptureService : Service() {
    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val recognizer by lazy { TextRecognition.getClient(TextRecognizerOptions.DEFAULT_OPTIONS) }

    private var projection: MediaProjection? = null
    private var virtualDisplay: VirtualDisplay? = null
    private var imageReader: ImageReader? = null
    private var captureThread: HandlerThread? = null
    private var captureHandler: Handler? = null

    @Volatile private var lastOcrAtMs: Long = 0L
    @Volatile private var ocrBusy: Boolean = false
    private var reusableBufBmp: Bitmap? = null
    private var reusableCropBmp: Bitmap? = null
    private var lastGoodSummary: ScanSummary? = null
    private val stickyItems = LinkedHashMap<String, Pair<Long, com.goky40.bfvhub.model.DetectedItem>>()
    private var emptyFrameStreak: Int = 0
    private lateinit var runtime: AppRuntime

    private val projectionCallback = object : MediaProjection.Callback() {
        override fun onStop() {
            stopSelf()
        }
    }

    override fun onCreate() {
        super.onCreate()
        runtime = AppRuntime.get(this)
        ensureChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopSelf()
            return START_NOT_STICKY
        }

        val notif = buildNotification()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(NOTIF_ID, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION)
        } else {
            startForeground(NOTIF_ID, notif)
        }

        val resultCode = intent?.getIntExtra(EXTRA_RESULT_CODE, Activity.RESULT_CANCELED) ?: Activity.RESULT_CANCELED
        val data: Intent? = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            intent?.getParcelableExtra(EXTRA_DATA, Intent::class.java)
        } else {
            @Suppress("DEPRECATION")
            intent?.getParcelableExtra(EXTRA_DATA)
        }
        if (resultCode != Activity.RESULT_OK || data == null) {
            stopSelf()
            return START_NOT_STICKY
        }

        startProjection(resultCode, data)
        return START_NOT_STICKY
    }

    private fun startProjection(resultCode: Int, data: Intent) {
        cleanupProjection()
        val mgr = getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        val mp = mgr.getMediaProjection(resultCode, data) ?: run {
            stopSelf()
            return
        }
        projection = mp

        val metrics = DisplayMetrics()
        @Suppress("DEPRECATION")
        (getSystemService(Context.WINDOW_SERVICE) as WindowManager).defaultDisplay.getRealMetrics(metrics)
        // Keep full resolution up to 1280px wide so white-outlined Roblox text (Spirit, Dough, Shadow) reads sharply!
        val scale = if (metrics.widthPixels > 1280) 1280f / metrics.widthPixels else 1f
        val width = (metrics.widthPixels * scale).toInt().coerceAtLeast(480)
        val height = (metrics.heightPixels * scale).toInt().coerceAtLeast(320)
        val density = metrics.densityDpi

        val thread = HandlerThread("bfv-screen-capture").apply { start() }
        val handler = Handler(thread.looper)
        captureThread = thread
        captureHandler = handler
        mp.registerCallback(projectionCallback, handler)

        val reader = ImageReader.newInstance(width, height, PixelFormat.RGBA_8888, 2)
        imageReader = reader
        reader.setOnImageAvailableListener({ ir -> processLatestImage(ir, width, height) }, handler)

        virtualDisplay = mp.createVirtualDisplay(
            "BFVTradeScanner",
            width,
            height,
            density,
            DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
            reader.surface,
            null,
            handler,
        )
        runtime.setScanningActive(true)
    }

    private fun processLatestImage(ir: ImageReader, frameW: Int, frameH: Int) {
        val image = runCatching { ir.acquireLatestImage() }.getOrNull() ?: return
        try {
            val now = System.currentTimeMillis()
            if (runtime.selfAppVisible) return
            if (ocrBusy || (now - lastOcrAtMs) < 900L) return
            lastOcrAtMs = now
            ocrBusy = true

            val plane = image.planes[0]
            val pixelStride = plane.pixelStride
            val rowStride = plane.rowStride
            val rowPadding = rowStride - pixelStride * frameW
            val bufW = frameW + rowPadding / pixelStride
            val bufBmp = reusableBufBmp?.takeIf { !it.isRecycled && it.width == bufW && it.height == frameH }
                ?: Bitmap.createBitmap(bufW, frameH, Bitmap.Config.ARGB_8888).also {
                    reusableBufBmp?.recycle()
                    reusableBufBmp = it
                }
            plane.buffer.rewind()
            bufBmp.copyPixelsFromBuffer(plane.buffer)
            val bmp = if (bufW == frameW) {
                bufBmp
            } else {
                val crop = reusableCropBmp?.takeIf { !it.isRecycled && it.width == frameW && it.height == frameH }
                    ?: Bitmap.createBitmap(frameW, frameH, Bitmap.Config.ARGB_8888).also {
                        reusableCropBmp?.recycle()
                        reusableCropBmp = it
                    }
                android.graphics.Canvas(crop).drawBitmap(bufBmp, 0f, 0f, null)
                crop
            }

            val exclusion = runtime.panelExclusionRect
            val badgeRects = runtime.hudBadgeRects
            val input = InputImage.fromBitmap(bmp, 0)
            recognizer.process(input)
                .addOnSuccessListener { visionText ->
                    // Guard both before AND after async ML Kit so exiting MainActivity never leaks its Values list into Auto-Bag.
                    if (runtime.selfAppVisible) {
                        stickyItems.clear()
                        return@addOnSuccessListener
                    }
                    fun isExcluded(nx: Float, ny: Float): Boolean {
                        if (ny < 0.065f) return true
                        if (exclusion != null && exclusion.contains(nx, ny)) return true
                        for (i in badgeRects.indices) {
                            if (badgeRects[i].contains(nx, ny)) return true
                        }
                        return false
                    }
                    val tokens = ArrayList<OcrToken>(48)
                    for (block in visionText.textBlocks) {
                        for (line in block.lines) {
                            val box = line.boundingBox ?: continue
                            val nx = box.exactCenterX() / frameW
                            val ny = box.exactCenterY() / frameH
                            // Skip the top HUD pill, expanded overlay panel, and drawn price pills so OCR never reads itself.
                            if (isExcluded(nx, ny)) continue
                            tokens.add(
                                OcrToken(
                                    text = line.text,
                                    centerX = box.exactCenterX(),
                                    centerY = box.exactCenterY(),
                                    left = box.left.toFloat(),
                                    top = box.top.toFloat(),
                                    right = box.right.toFloat(),
                                    bottom = box.bottom.toFloat(),
                                ),
                            )
                            // Also expose standalone short numeric/word elements inside multi-token lines (e.g. "4 Shadow").
                            if (line.elements.size > 1) {
                                for (el in line.elements) {
                                    val eb = el.boundingBox ?: continue
                                    val enx = eb.exactCenterX() / frameW
                                    val eny = eb.exactCenterY() / frameH
                                    if (isExcluded(enx, eny)) continue
                                    tokens.add(
                                        OcrToken(
                                            text = el.text,
                                            centerX = eb.exactCenterX(),
                                            centerY = eb.exactCenterY(),
                                            left = eb.left.toFloat(),
                                            top = eb.top.toFloat(),
                                            right = eb.right.toFloat(),
                                            bottom = eb.bottom.toFloat(),
                                        ),
                                    )
                                }
                            }
                        }
                    }

                    val summary = ScreenMatcher.analyze(
                        tokens = tokens,
                        frameWidth = frameW,
                        frameHeight = frameH,
                        activeGame = runtime.activeGame.value,
                        autoSwitchGame = runtime.autoSwitch.value,
                        catalogProvider = { gid -> runtime.catalog.items(gid) },
                    )
                    // Per-card anti-flicker smoothing (~2.6s TTL while screen header stays visible) so badges stop blinking.
                    val tNow = System.currentTimeMillis()
                    val stillInGameUi = summary.detectedGameHint != null ||
                        summary.items.isNotEmpty() ||
                        summary.screenKind == "adoptme_icon_only"
                    val published = if (stillInGameUi && summary.screenKind != "adoptme_icon_only") {
                        emptyFrameStreak = 0
                        // Clear stale cards when switching between Trade <-> Inventory or Game.
                        val prev = lastGoodSummary
                        if (prev != null && (prev.gameId != summary.gameId || prev.screenKind != summary.screenKind)) {
                            stickyItems.clear()
                        }
                        summary.items.forEach { d ->
                            stickyItems["${d.item.slug}:${d.side}"] = tNow to d
                        }
                        stickyItems.entries.removeAll { (tNow - it.value.first) > 2600L }
                        val merged = stickyItems.values.map { it.second }
                        val unitSum = merged.sumOf { it.qty }
                        val youItems = merged.filter { it.side == "YOU" }
                        val themItems = merged.filter { it.side == "THEM" }
                        val out = if (merged.size > summary.items.size && summary.screenKind == "inventory") {
                            val tot = merged.sumOf { it.totalValue }
                            val unitWord = when (summary.gameId) {
                                GameId.BFV -> "fruits"
                                GameId.ADOPTME -> "pets"
                                GameId.MM2 -> "items"
                            }
                            summary.copy(
                                items = merged,
                                unitCount = unitSum,
                                statusText = "[${summary.gameId.shortTag}] ${merged.size} cards / $unitSum $unitWord • ${com.goky40.bfvhub.model.formatGameValue(tot, summary.gameId)}",
                            )
                        } else if (merged.size > summary.items.size && summary.screenKind == "trade") {
                            val yTot = youItems.sumOf { it.totalValue }
                            val tTot = themItems.sumOf { it.totalValue }
                            summary.copy(items = merged, youTotal = yTot, themTotal = tTot, unitCount = unitSum)
                        } else {
                            summary
                        }
                        lastGoodSummary = out
                        out
                    } else if (summary.screenKind == "adoptme_icon_only") {
                        emptyFrameStreak = 0
                        stickyItems.clear()
                        lastGoodSummary = summary
                        summary
                    } else {
                        emptyFrameStreak++
                        if (emptyFrameStreak >= 3 || lastGoodSummary == null) {
                            stickyItems.clear()
                            lastGoodSummary = null
                            summary
                        } else {
                            lastGoodSummary!!
                        }
                    }
                    runtime.publishScan(published)
                    // Auto-record every seen Inventory fruit cleanly (max qty merge — never double-counts across scrolls!).
                    // Require an actual in-game header hint so stray screens never pollute the bag.
                    if (runtime.autoBag.value &&
                        published.screenKind == "inventory" &&
                        published.detectedGameHint == published.gameId &&
                        published.items.isNotEmpty()
                    ) {
                        val bag = runtime.bagFor(published.gameId)
                        var changed = false
                        published.items.forEach { d ->
                            if (bag.mergeSeen(d.item.slug, d.item.name, d.qty, unitValue = d.value, persist = false)) {
                                changed = true
                            }
                        }
                        if (changed) {
                            bag.flush()
                            runtime.notifyBagChanged()
                        }
                    }
                    if (summary.gameId == GameId.MM2 && summary.unmatchedLabels.isNotEmpty()) {
                        serviceScope.launch {
                            summary.unmatchedLabels.take(2).forEach { lbl ->
                                runtime.catalog.fetchOnDemand(GameId.MM2, lbl)
                            }
                        }
                    }
                }
                .addOnCompleteListener {
                    ocrBusy = false
                }
        } catch (_: Throwable) {
            ocrBusy = false
        } finally {
            image.close()
        }
    }

    private fun cleanupProjection() {
        virtualDisplay?.release()
        virtualDisplay = null
        imageReader?.close()
        imageReader = null
        projection?.unregisterCallback(projectionCallback)
        projection?.stop()
        projection = null
        captureThread?.quitSafely()
        captureThread = null
        captureHandler = null
        reusableBufBmp?.recycle()
        reusableBufBmp = null
        reusableCropBmp?.recycle()
        reusableCropBmp = null
        stickyItems.clear()
        lastGoodSummary = null
        emptyFrameStreak = 0
        runtime.setScanningActive(false)
    }

    override fun onDestroy() {
        cleanupProjection()
        recognizer.close()
        serviceScope.cancel()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun ensureChannel() {
        val mgr = getSystemService(NotificationManager::class.java)
        mgr.createNotificationChannel(
            NotificationChannel(CHANNEL_ID, "Live Screen Scanner", NotificationManager.IMPORTANCE_LOW)
        )
    }

    private fun buildNotification(): Notification {
        val openIntent = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE
        )
        val stopIntent = PendingIntent.getService(
            this, 1, Intent(this, ScreenCaptureService::class.java).setAction(ACTION_STOP), PendingIntent.FLAG_IMMUTABLE
        )
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_app_logo)
            .setContentTitle("BFV Trade Scanner Active")
            .setContentText("Drawing live prices above every fruit & trade.")
            .setContentIntent(openIntent)
            .addAction(0, "Stop", stopIntent)
            .setOngoing(true)
            .build()
    }

    companion object {
        const val ACTION_STOP = "com.goky40.bfvhub.STOP_SCAN"
        const val EXTRA_RESULT_CODE = "result_code"
        const val EXTRA_DATA = "projection_data"
        private const val CHANNEL_ID = "bfv_scanner_channel"
        private const val NOTIF_ID = 2002
    }
}
