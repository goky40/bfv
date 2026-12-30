package com.goky40.bfvhub.overlay

import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.RectF
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.IBinder
import android.text.Editable
import android.text.TextWatcher
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.WindowManager
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import androidx.core.app.NotificationCompat
import com.goky40.bfvhub.AppRuntime
import com.goky40.bfvhub.R
import com.goky40.bfvhub.model.GameId
import com.goky40.bfvhub.model.ScanSummary
import com.goky40.bfvhub.model.formatGameValue
import com.goky40.bfvhub.ui.MainActivity
import com.goky40.bfvhub.ui.UiText
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.launch
import kotlin.math.abs

/**
 * Dual-layer overlay over Roblox:
 *  1) Click-through full-screen [PriceHudView] (top slim HUD bar + price badges above every card).
 *  2) Compact draggable bubble (tucked on the right edge so it never covers fruit names) + expandable panel.
 */
class OverlayService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private lateinit var runtime: AppRuntime
    private lateinit var wm: WindowManager

    private var hudView: PriceHudView? = null
    private var rootView: LinearLayout? = null
    private var panelView: LinearLayout? = null
    private var bubbleView: TextView? = null
    private var statusView: TextView? = null
    private var resultListView: TextView? = null
    private var searchEdit: EditText? = null
    private var btnAddBag: Button? = null
    private var btnToggleBadges: Button? = null
    private var btnScanToggle: Button? = null
    private var btnOpenApp: Button? = null
    private var params: WindowManager.LayoutParams? = null
    private var expanded = false
    private var badgesEnabled = true

    override fun onCreate() {
        super.onCreate()
        runtime = AppRuntime.get(this)
        wm = getSystemService(Context.WINDOW_SERVICE) as WindowManager
        ensureChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            runtime.bubbleDismissedManually = true
            stopSelf()
            return START_NOT_STICKY
        }
        val notif = buildNotification()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            startForeground(NOTIF_ID, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
        } else {
            startForeground(NOTIF_ID, notif)
        }
        if (hudView == null) createHudLayer()
        if (rootView == null) {
            createBubbleLayer()
            observeRuntime()
        }
        if (intent?.action == ACTION_COLLAPSE && expanded) {
            toggleExpanded(false)
        }
        return START_STICKY
    }

    private fun overlayWindowType(): Int =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY
        } else {
            @Suppress("DEPRECATION")
            WindowManager.LayoutParams.TYPE_PHONE
        }

    private fun createHudLayer() {
        val view = PriceHudView(this) { rects -> runtime.hudBadgeRects = rects }
        val lp = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.MATCH_PARENT,
            overlayWindowType(),
            WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN or
                WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
            PixelFormat.TRANSLUCENT,
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = 0
            y = 0
        }
        hudView = view
        runCatching { wm.addView(view, lp) }
    }

    @SuppressLint("ClickableViewAccessibility")
    private fun createBubbleLayer() {
        val density = resources.displayMetrics.density
        fun dp(v: Int): Int = (v * density).toInt()
        val screenW = resources.displayMetrics.widthPixels
        val screenH = resources.displayMetrics.heightPixels

        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }

        val bubble = TextView(this).apply {
            text = "BFV"
            textSize = 10.5f
            maxLines = 1
            includeFontPadding = false
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#0E131D"))
            gravity = Gravity.CENTER
            background = circleBg("#FFD666")
            width = dp(60)
            height = dp(60)
        }

        val panelW = dp(268).coerceAtMost((screenW - dp(20)).coerceAtLeast(dp(200)))
        val panel = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE
            setPadding(dp(10), dp(10), dp(10), dp(10))
            background = roundedBg("#E60E131D", "#FFD666", dp(12))
            layoutParams = LinearLayout.LayoutParams(panelW, LinearLayout.LayoutParams.WRAP_CONTENT)
        }

        val switchRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        GameId.entries.forEach { gid ->
            switchRow.addView(Button(this).apply {
                text = gid.shortTag
                textSize = 10.5f
                setTextColor(Color.parseColor(gid.accentHex))
                setBackgroundColor(Color.parseColor("#1F2B40"))
                setPadding(dp(4), dp(2), dp(4), dp(2))
                layoutParams = LinearLayout.LayoutParams(0, dp(34), 1f).apply { marginEnd = dp(4) }
                setOnClickListener {
                    runtime.setAutoSwitch(false)
                    runtime.setActiveGame(gid)
                }
            })
        }
        switchRow.addView(Button(this).apply {
            text = "—"
            textSize = 12f
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#283650"))
            layoutParams = LinearLayout.LayoutParams(dp(36), dp(34))
            setOnClickListener { toggleExpanded(false) }
        })
        panel.addView(switchRow)

        val status = TextView(this).apply {
            text = "Ready — tap Live Scan or search below"
            textSize = 11.5f
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#FFD666"))
            setPadding(0, dp(6), 0, dp(4))
        }
        panel.addView(status)

        val results = TextView(this).apply {
            textSize = 11f
            setTextColor(Color.parseColor("#E6EDF7"))
            setPadding(0, 0, 0, dp(6))
        }
        panel.addView(results)

        val search = EditText(this).apply {
            hint = "Quick value search..."
            setHintTextColor(Color.parseColor("#8CA3C0"))
            setTextColor(Color.WHITE)
            textSize = 12f
            setSingleLine(true)
            background = roundedBg("#161E2E", "#283650", dp(6))
            setPadding(dp(8), dp(6), dp(8), dp(6))
        }
        search.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {
                renderQuickSearch(s?.toString().orEmpty())
            }
            override fun afterTextChanged(s: Editable?) {}
        })
        panel.addView(search)

        val actions = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, dp(6), 0, 0)
        }
        val addBtn = Button(this).apply {
            text = "+ Bag"
            textSize = 10f
            setTextColor(Color.parseColor("#0E131D"))
            setBackgroundColor(Color.parseColor("#65F2A8"))
            layoutParams = LinearLayout.LayoutParams(0, dp(34), 1f).apply { marginEnd = dp(4) }
            setOnClickListener { saveLatestScanToBag() }
        }
        val badgeBtn = Button(this).apply {
            text = "Badges"
            textSize = 9.5f
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#334155"))
            layoutParams = LinearLayout.LayoutParams(0, dp(34), 1f).apply { marginEnd = dp(3) }
            setOnClickListener {
                badgesEnabled = !badgesEnabled
                if (!badgesEnabled) runtime.hudBadgeRects = emptyList()
                text = if (badgesEnabled) "Badges" else "Hidden"
                setBackgroundColor(Color.parseColor(if (badgesEnabled) "#334155" else "#475569"))
                pushHudState(runtime.activeGame.value, runtime.lastScan.value, runtime.scanningActive.value)
            }
        }
        val scanBtn = Button(this).apply {
            text = "Scan"
            textSize = 9.5f
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#2563EB"))
            layoutParams = LinearLayout.LayoutParams(0, dp(34), 1f).apply { marginEnd = dp(3) }
            setOnClickListener {
                if (runtime.scanningActive.value) {
                    stopService(Intent(this@OverlayService, com.goky40.bfvhub.scan.ScreenCaptureService::class.java))
                } else {
                    toggleExpanded(false)
                    startActivity(
                        Intent(this@OverlayService, MainActivity::class.java)
                            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
                            .putExtra(MainActivity.EXTRA_AUTO_START_SCAN, true),
                    )
                }
            }
        }
        val openBtn = Button(this).apply {
            text = "App"
            textSize = 9.5f
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#1E293B"))
            layoutParams = LinearLayout.LayoutParams(dp(46), dp(34)).apply { marginEnd = dp(3) }
            setOnClickListener {
                startActivity(Intent(this@OverlayService, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            }
        }
        val closeBtn = Button(this).apply {
            text = "✕"
            textSize = 11f
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#9F1239"))
            layoutParams = LinearLayout.LayoutParams(dp(34), dp(34))
            setOnClickListener {
                runtime.bubbleDismissedManually = true
                stopSelf()
            }
        }
        actions.addView(addBtn)
        actions.addView(badgeBtn)
        actions.addView(scanBtn)
        actions.addView(openBtn)
        actions.addView(closeBtn)
        panel.addView(actions)

        root.addView(bubble)
        root.addView(panel)

        val lp = WindowManager.LayoutParams(
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            overlayWindowType(),
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE,
            PixelFormat.TRANSLUCENT,
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = (screenW - dp(68)).coerceAtLeast(dp(8))
            y = (screenH / 5).coerceIn(dp(60), dp(180))
        }

        var startX = 0
        var startY = 0
        var touchX = 0f
        var touchY = 0f
        var moved = false
        bubble.setOnTouchListener { _, ev ->
            when (ev.action) {
                MotionEvent.ACTION_DOWN -> {
                    startX = lp.x; startY = lp.y
                    touchX = ev.rawX; touchY = ev.rawY
                    moved = false
                    true
                }
                MotionEvent.ACTION_MOVE -> {
                    val dx = (ev.rawX - touchX).toInt()
                    val dy = (ev.rawY - touchY).toInt()
                    if (abs(dx) > 8 || abs(dy) > 8) moved = true
                    lp.x = (startX + dx).coerceIn(0, (resources.displayMetrics.widthPixels - dp(60)).coerceAtLeast(0))
                    lp.y = (startY + dy).coerceIn(0, (resources.displayMetrics.heightPixels - dp(60)).coerceAtLeast(0))
                    runCatching { wm.updateViewLayout(root, lp) }
                    true
                }
                MotionEvent.ACTION_UP -> {
                    if (!moved) toggleExpanded(!expanded)
                    true
                }
                else -> false
            }
        }

        rootView = root
        bubbleView = bubble
        panelView = panel
        statusView = status
        resultListView = results
        searchEdit = search
        btnAddBag = addBtn
        btnToggleBadges = badgeBtn
        btnScanToggle = scanBtn
        btnOpenApp = openBtn
        params = lp
        wm.addView(root, lp)
    }

    private fun toggleExpanded(show: Boolean) {
        expanded = show
        val density = resources.displayMetrics.density
        val pad = (10 * density).toInt()
        val sw = resources.displayMetrics.widthPixels
        val sh = resources.displayMetrics.heightPixels
        bubbleView?.visibility = if (show) View.GONE else View.VISIBLE
        panelView?.visibility = if (show) View.VISIBLE else View.GONE
        val lp = params ?: return
        lp.flags = if (show) {
            WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL
        } else {
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
        }
        if (show) {
            val estW = (268 * density).toInt().coerceAtMost((sw - 2 * pad).coerceAtLeast(180))
            lp.x = lp.x.coerceIn(pad, (sw - estW - pad).coerceAtLeast(pad))
            lp.y = lp.y.coerceIn(pad, (sh - (220 * density).toInt()).coerceAtLeast(pad))
            runtime.panelExclusionRect = RectF(
                (lp.x / sw.toFloat()).coerceIn(0f, 1f),
                (lp.y / sh.toFloat()).coerceIn(0f, 1f),
                ((lp.x + estW) / sw.toFloat()).coerceIn(0f, 1f),
                ((lp.y + 210 * density) / sh.toFloat()).coerceIn(0f, 1f),
            )
        } else {
            runtime.panelExclusionRect = null
        }
        runCatching { wm.updateViewLayout(rootView, lp) }
    }

    private fun observeRuntime() {
        scope.launch {
            combine(
                runtime.activeGame,
                runtime.lastScan,
                runtime.scanningActive,
                runtime.bagRevision,
                runtime.appLang,
            ) { game, scan, scanning, _, lang ->
                arrayOf<Any?>(game, scan, scanning, lang)
            }.collect { arr ->
                val game = arr[0] as GameId
                val scan = arr[1] as ScanSummary?
                val scanning = arr[2] as Boolean
                val ar = UiText.isAr(arr[3] as String)
                applyThemeAndState(game, scan, scanning, ar)
            }
        }
    }

    private fun pushHudState(game: GameId, scan: ScanSummary?, scanning: Boolean, ar: Boolean = UiText.isAr(runtime.appLang.value)) {
        val bag = runtime.bagFor(game)
        hudView?.updateState(
            game = game,
            scan = scan,
            isScanning = scanning,
            badgesEnabled = badgesEnabled,
            totalBagVal = bag.totalValue(runtime.catalog),
            totalBagTypes = bag.typeCount(),
            totalBagUnits = bag.totalUnits(),
            arabic = ar,
        )
    }

    private fun applyThemeAndState(game: GameId, scan: ScanSummary?, scanning: Boolean, ar: Boolean = UiText.isAr(runtime.appLang.value)) {
        val density = resources.displayMetrics.density
        panelView?.layoutDirection = if (ar) View.LAYOUT_DIRECTION_RTL else View.LAYOUT_DIRECTION_LTR
        bubbleView?.text = game.shortTag
        bubbleView?.background = circleBg(game.accentHex)
        panelView?.background = roundedBg("#E60E131D", game.accentHex, (12 * density).toInt())
        statusView?.setTextColor(Color.parseColor(game.accentHex))
        pushHudState(game, scan, scanning, ar)
        btnAddBag?.text = UiText.addBagPanel(ar)
        btnToggleBadges?.text = UiText.badgesBtn(badgesEnabled, ar)
        btnOpenApp?.text = UiText.appBtn(ar)
        searchEdit?.hint = UiText.quickSearchHint(ar)
        btnScanToggle?.apply {
            text = UiText.scanBtn(scanning, ar)
            setBackgroundColor(Color.parseColor(if (scanning) "#E11D48" else "#2563EB"))
        }

        val q = searchEdit?.text?.toString().orEmpty()
        if (q.isNotBlank()) {
            renderQuickSearch(q)
            return
        }
        if (scan != null && scan.gameId == game && scanning) {
            statusView?.text = scan.statusText
            val lines = scan.items.take(8).joinToString("\n") {
                val side = if (it.side == "BAG") "" else "[${it.side}] "
                val qTag = if (it.qty > 1) "${it.qty}× " else ""
                "$side$qTag${it.item.name}: ${formatGameValue(it.totalValue, game)}"
            }
            resultListView?.text = lines.ifEmpty { if (ar) "لا توجد عناصر مكتشفة بعد." else "No items detected yet." }
            btnAddBag?.isEnabled = scan.items.isNotEmpty() && scan.screenKind != "shop" && scan.screenKind != "preview"
        } else {
            val bag = runtime.bagFor(game)
            val tot = formatGameValue(bag.totalValue(runtime.catalog), game)
            statusView?.text = if (scanning) {
                UiText.scanningStatus(game.shortTag, ar)
            } else {
                UiText.scanOffStatus(game.shortTag, ar)
            }
            resultListView?.text = if (scanning) {
                UiText.openRobloxHint(ar)
            } else if (ar) {
                "الشنطة: $tot (${bag.totalUnits()}) • ابحث بالأسفل أو اضغط مسح."
            } else {
                "Bag: $tot (${bag.totalUnits()}) • Search below or tap Scan."
            }
            btnAddBag?.isEnabled = false
        }
    }

    private fun renderQuickSearch(query: String) {
        val ar = UiText.isAr(runtime.appLang.value)
        val game = runtime.activeGame.value
        val hits = runtime.catalog.search(game, query, limit = 6)
        statusView?.text = if (ar) "[${game.shortTag}] بحث سريع (${hits.size})" else "[${game.shortTag}] Quick Lookup (${hits.size})"
        resultListView?.text = if (hits.isEmpty()) {
            UiText.noMatches(query, ar)
        } else {
            hits.joinToString("\n") { item ->
                val extra = if (game == GameId.ADOPTME && item.variants.isNotEmpty()) {
                    val nfr = item.variants["NFR"]?.let { v -> " | NFR ${formatGameValue(v, game)}" }.orEmpty()
                    val mfr = item.variants["MFR"]?.let { v -> " | MFR ${formatGameValue(v, game)}" }.orEmpty()
                    "$nfr$mfr"
                } else ""
                "${item.name}: ${item.displayValue()}$extra"
            }
        }
    }

    private fun saveLatestScanToBag() {
        val scan = runtime.lastScan.value ?: return
        if (scan.items.isEmpty() || scan.screenKind == "shop" || scan.screenKind == "preview") {
            statusView?.text = "Open Inventory before saving to Bag."
            return
        }
        val bag = runtime.bagFor(scan.gameId)
        scan.items.forEach { d ->
            bag.mergeSeen(d.item.slug, d.item.name, d.qty, unitValue = d.value, persist = false)
        }
        bag.flush()
        runtime.notifyBagChanged()
        statusView?.text = "✓ Bag synced: ${bag.typeCount()} types / ${bag.totalUnits()} fruits!"
    }

    private fun circleBg(hex: String) = GradientDrawable().apply {
        shape = GradientDrawable.OVAL
        setColor(Color.parseColor(hex))
        setStroke(3, Color.parseColor("#0E131D"))
    }

    private fun roundedBg(fillHex: String, strokeHex: String, radiusPx: Int) = GradientDrawable().apply {
        shape = GradientDrawable.RECTANGLE
        cornerRadius = radiusPx.toFloat()
        setColor(Color.parseColor(fillHex))
        setStroke(3, Color.parseColor(strokeHex))
    }

    override fun onConfigurationChanged(newConfig: android.content.res.Configuration) {
        super.onConfigurationChanged(newConfig)
        val lp = params ?: return
        val d = resources.displayMetrics.density
        val sw = resources.displayMetrics.widthPixels
        val sh = resources.displayMetrics.heightPixels
        val pad = (8 * d).toInt()
        // Always dock bubble cleanly on the right edge after portrait <-> landscape rotation.
        lp.x = if (expanded) {
            val estW = (268 * d).toInt().coerceAtMost((sw - 2 * pad).coerceAtLeast(180))
            (sw - estW - pad).coerceAtLeast(pad)
        } else {
            (sw - (68 * d).toInt()).coerceAtLeast(pad)
        }
        lp.y = (sh / 5).coerceIn((60 * d).toInt(), (180 * d).toInt())
        runCatching { wm.updateViewLayout(rootView, lp) }
        pushHudState(runtime.activeGame.value, runtime.lastScan.value, runtime.scanningActive.value)
    }

    override fun onDestroy() {
        scope.cancel()
        runtime.panelExclusionRect = null
        runtime.hudBadgeRects = emptyList()
        hudView?.let { runCatching { wm.removeView(it) } }
        hudView = null
        rootView?.let { runCatching { wm.removeView(it) } }
        rootView = null
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun ensureChannel() {
        val mgr = getSystemService(NotificationManager::class.java)
        mgr.createNotificationChannel(
            NotificationChannel(CHANNEL_ID, "Floating Trade Overlay", NotificationManager.IMPORTANCE_LOW)
        )
    }

    private fun buildNotification(): Notification {
        val openIntent = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE
        )
        val stopIntent = PendingIntent.getService(
            this, 1, Intent(this, OverlayService::class.java).setAction(ACTION_STOP), PendingIntent.FLAG_IMMUTABLE
        )
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_app_logo)
            .setContentTitle("BFV Floating Overlay Running")
            .setContentText("Live price badges active over Roblox.")
            .setContentIntent(openIntent)
            .addAction(0, "Close", stopIntent)
            .setOngoing(true)
            .build()
    }

    companion object {
        const val ACTION_STOP = "com.goky40.bfvhub.STOP_OVERLAY"
        const val ACTION_COLLAPSE = "com.goky40.bfvhub.COLLAPSE_OVERLAY"
        private const val CHANNEL_ID = "bfv_overlay_channel"
        private const val NOTIF_ID = 2001
    }
}
