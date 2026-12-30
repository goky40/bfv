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
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.launch

/** Draggable floating bubble & compact multi-game overlay drawn above Roblox. */
class OverlayService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private lateinit var runtime: AppRuntime
    private lateinit var wm: WindowManager

    private var rootView: LinearLayout? = null
    private var panelView: LinearLayout? = null
    private var bubbleView: TextView? = null
    private var statusView: TextView? = null
    private var resultListView: TextView? = null
    private var searchEdit: EditText? = null
    private var btnAddBag: Button? = null
    private var params: WindowManager.LayoutParams? = null
    private var expanded = false

    override fun onCreate() {
        super.onCreate()
        runtime = AppRuntime.get(this)
        wm = getSystemService(Context.WINDOW_SERVICE) as WindowManager
        ensureChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopSelf()
            return START_NOT_STICKY
        }
        val notif = buildNotification()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            startForeground(NOTIF_ID, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
        } else {
            startForeground(NOTIF_ID, notif)
        }
        if (rootView == null) {
            createOverlayView()
            observeRuntime()
        }
        return START_STICKY
    }

    @SuppressLint("ClickableViewAccessibility")
    private fun createOverlayView() {
        val density = resources.displayMetrics.density
        fun dp(v: Int): Int = (v * density).toInt()

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
        }

        val bubble = TextView(this).apply {
            text = "BFV"
            textSize = 12f
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#0E131D"))
            gravity = Gravity.CENTER
            background = circleBg("#FFD666")
            setPadding(dp(10), dp(10), dp(10), dp(10))
            width = dp(54)
            height = dp(54)
        }

        val panel = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE
            setPadding(dp(10), dp(10), dp(10), dp(10))
            background = roundedBg("#E60E131D", "#FFD666", dp(12))
            layoutParams = LinearLayout.LayoutParams(dp(275), LinearLayout.LayoutParams.WRAP_CONTENT)
        }

        // Game Switcher Row
        val switchRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        GameId.entries.forEach { gid ->
            val btn = Button(this).apply {
                text = gid.shortTag
                textSize = 11f
                setTextColor(Color.parseColor(gid.accentHex))
                setBackgroundColor(Color.parseColor("#1F2B40"))
                setPadding(dp(6), dp(2), dp(6), dp(2))
                layoutParams = LinearLayout.LayoutParams(0, dp(34), 1f).apply { marginEnd = dp(4) }
                setOnClickListener {
                    runtime.setAutoSwitch(false)
                    runtime.setActiveGame(gid)
                }
            }
            switchRow.addView(btn)
        }
        val btnMin = Button(this).apply {
            text = "—"
            textSize = 12f
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#283650"))
            layoutParams = LinearLayout.LayoutParams(dp(38), dp(34))
            setOnClickListener { toggleExpanded(false) }
        }
        switchRow.addView(btnMin)
        panel.addView(switchRow)

        val status = TextView(this).apply {
            text = "Ready — open a Trade or search below"
            textSize = 12f
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#FFD666"))
            setPadding(0, dp(6), 0, dp(4))
        }
        panel.addView(status)

        val results = TextView(this).apply {
            textSize = 11.5f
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
            text = "+ Save Scan to Bag"
            textSize = 10.5f
            setTextColor(Color.parseColor("#0E131D"))
            setBackgroundColor(Color.parseColor("#65F2A8"))
            layoutParams = LinearLayout.LayoutParams(0, dp(34), 1f).apply { marginEnd = dp(4) }
            setOnClickListener { saveLatestScanToBag() }
        }
        actions.addView(addBtn)

        val openBtn = Button(this).apply {
            text = "App"
            textSize = 10.5f
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#2563EB"))
            layoutParams = LinearLayout.LayoutParams(dp(52), dp(34)).apply { marginEnd = dp(4) }
            setOnClickListener {
                startActivity(Intent(this@OverlayService, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            }
        }
        actions.addView(openBtn)

        val closeBtn = Button(this).apply {
            text = "✕"
            textSize = 11f
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#9F1239"))
            layoutParams = LinearLayout.LayoutParams(dp(38), dp(34))
            setOnClickListener { stopSelf() }
        }
        actions.addView(closeBtn)
        panel.addView(actions)

        root.addView(bubble)
        root.addView(panel)

        val lp = WindowManager.LayoutParams(
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY
            } else {
                @Suppress("DEPRECATION")
                WindowManager.LayoutParams.TYPE_PHONE
            },
            WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
            PixelFormat.TRANSLUCENT,
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = (resources.displayMetrics.widthPixels - dp(70)).coerceAtLeast(dp(12))
            y = (resources.displayMetrics.heightPixels / 3).coerceIn(dp(72), dp(220))
        }

        // Draggable bubble (tap toggles expanded panel).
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
                    if (kotlin.math.abs(dx) > 8 || kotlin.math.abs(dy) > 8) moved = true
                    lp.x = startX + dx; lp.y = startY + dy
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
        params = lp
        wm.addView(root, lp)
    }

    private fun toggleExpanded(show: Boolean) {
        expanded = show
        bubbleView?.visibility = if (show) View.GONE else View.VISIBLE
        panelView?.visibility = if (show) View.VISIBLE else View.GONE
        val lp = params ?: return
        lp.flags = if (show) {
            WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL
        } else {
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
        }
        runCatching { wm.updateViewLayout(rootView, lp) }
    }

    private fun observeRuntime() {
        scope.launch {
            combine(runtime.activeGame, runtime.lastScan, runtime.scanningActive) { game, scan, scanning ->
                Triple(game, scan, scanning)
            }.collect { (game, scan, scanning) ->
                applyThemeAndState(game, scan, scanning)
            }
        }
    }

    private fun applyThemeAndState(game: GameId, scan: ScanSummary?, scanning: Boolean) {
        val density = resources.displayMetrics.density
        bubbleView?.text = game.shortTag
        bubbleView?.background = circleBg(game.accentHex)
        panelView?.background = roundedBg("#E60E131D", game.accentHex, (12 * density).toInt())
        statusView?.setTextColor(Color.parseColor(game.accentHex))

        val q = searchEdit?.text?.toString().orEmpty()
        if (q.isNotBlank()) {
            renderQuickSearch(q)
            return
        }
        if (scan != null && scan.gameId == game) {
            statusView?.text = scan.statusText
            val lines = scan.items.take(6).joinToString("\n") {
                val side = if (it.side == "BAG") "" else "[${it.side}] "
                "$side${it.item.name}: ${formatGameValue(it.value, game)}"
            }
            resultListView?.text = lines.ifEmpty { "No items detected yet." }
            btnAddBag?.isEnabled = scan.items.isNotEmpty()
        } else {
            val bag = runtime.bagFor(game)
            val tot = formatGameValue(bag.totalValue(runtime.catalog), game)
            statusView?.text = if (scanning) "[${game.shortTag}] Scanning screen..." else "[${game.shortTag}] Bag: $tot (${bag.totalUnits()})"
            resultListView?.text = "Tap search to check any ${game.shortTag} price instantly."
            btnAddBag?.isEnabled = false
        }
    }

    private fun renderQuickSearch(query: String) {
        val game = runtime.activeGame.value
        val hits = runtime.catalog.search(game, query, limit = 6)
        statusView?.text = "[${game.shortTag}] Quick Lookup (${hits.size})"
        resultListView?.text = if (hits.isEmpty()) {
            "No matches for \"$query\"."
        } else {
            hits.joinToString("\n") { it ->
                val extra = if (game == GameId.ADOPTME && it.variants.isNotEmpty()) {
                    val nfr = it.variants["NFR"]?.let { v -> " | NFR ${formatGameValue(v, game)}" }.orEmpty()
                    val mfr = it.variants["MFR"]?.let { v -> " | MFR ${formatGameValue(v, game)}" }.orEmpty()
                    "$nfr$mfr"
                } else ""
                "${it.name}: ${it.displayValue()}$extra"
            }
        }
    }

    private fun saveLatestScanToBag() {
        val scan = runtime.lastScan.value ?: return
        if (scan.items.isEmpty()) return
        val bag = runtime.bagFor(scan.gameId)
        scan.items.forEach { d ->
            bag.add(d.item.slug, d.item.name, delta = 1, unitValue = d.value)
        }
        statusView?.text = "✓ Saved ${scan.items.size} item(s) to ${scan.gameId.shortTag} bag!"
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

    override fun onDestroy() {
        scope.cancel()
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
            .setContentText("Tap bubble over Roblox for live values & scanner.")
            .setContentIntent(openIntent)
            .addAction(0, "Close", stopIntent)
            .setOngoing(true)
            .build()
    }

    companion object {
        const val ACTION_STOP = "com.goky40.bfvhub.STOP_OVERLAY"
        private const val CHANNEL_ID = "bfv_overlay_channel"
        private const val NOTIF_ID = 2001
    }
}
