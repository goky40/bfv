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
    private var lastGoodSummary: ScanSummary? = null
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
            val bufBmp = Bitmap.createBitmap(frameW + rowPadding / pixelStride, frameH, Bitmap.Config.ARGB_8888)
            bufBmp.copyPixelsFromBuffer(plane.buffer)
            val bmp = Bitmap.createBitmap(bufBmp, 0, 0, frameW, frameH)
            if (bmp !== bufBmp) bufBmp.recycle()

            val exclusion = runtime.panelExclusionRect
            val input = InputImage.fromBitmap(bmp, 0)
            recognizer.process(input)
                .addOnSuccessListener { visionText ->
                    val tokens = ArrayList<OcrToken>(48)
                    for (block in visionText.textBlocks) {
                        for (line in block.lines) {
                            val box = line.boundingBox ?: continue
                            val nx = box.exactCenterX() / frameW
                            val ny = box.exactCenterY() / frameH
                            // Skip the top HUD pill band and any expanded overlay panel so OCR ignores itself.
                            if (ny < 0.065f) continue
                            if (exclusion != null && exclusion.contains(nx, ny)) continue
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
                                    if (exclusion != null && exclusion.contains(enx, eny)) continue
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
                    // 1-frame anti-flicker hold so badges don't blink on transient OCR misses.
                    if (summary.items.isNotEmpty() || summary.screenKind == "adoptme_icon_only") {
                        lastGoodSummary = summary
                        emptyFrameStreak = 0
                        runtime.publishScan(summary)
                    } else {
                        emptyFrameStreak++
                        if (emptyFrameStreak >= 2 || lastGoodSummary == null) {
                            lastGoodSummary = null
                            runtime.publishScan(summary)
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
                    bmp.recycle()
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
