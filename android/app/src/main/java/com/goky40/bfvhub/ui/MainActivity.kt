package com.goky40.bfvhub.ui

import android.Manifest
import android.app.Activity
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.media.projection.MediaProjectionManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.text.Editable
import android.text.TextWatcher
import android.view.Gravity
import android.view.View
import android.widget.AdapterView
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.Switch
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.RecyclerView
import com.goky40.bfvhub.AppRuntime
import com.goky40.bfvhub.calc.TradeCalculator
import com.goky40.bfvhub.model.ADOPT_VARIANTS
import com.goky40.bfvhub.model.CalcLine
import com.goky40.bfvhub.model.CatalogItem
import com.goky40.bfvhub.model.GameId
import com.goky40.bfvhub.model.formatGameValue
import com.goky40.bfvhub.overlay.OverlayService
import com.goky40.bfvhub.scan.ScreenCaptureService
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

/** Full Material 3 dark companion UI for Blox Fruits, MM2, and Adopt Me! */
class MainActivity : AppCompatActivity() {
    private val uiScope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private lateinit var runtime: AppRuntime

    private var activeTab = 0 // 0=Values, 1=Calculator, 2=Bag
    private var permMode = false
    private var selectedVariant = "FR"
    private val giveLines = mutableListOf<CalcLine>()
    private val getLines = mutableListOf<CalcLine>()

    private lateinit var rootColumn: LinearLayout
    private lateinit var headerTitle: TextView
    private lateinit var langToggleBtn: Button
    private lateinit var statusLine: TextView
    private lateinit var btnOverlayMain: Button
    private lateinit var btnSync: Button
    private lateinit var btnScan: Button
    private lateinit var swAutoView: Switch
    private lateinit var swAutoBagView: Switch
    private lateinit var swAlwaysBubbleView: Switch
    private lateinit var contentContainer: LinearLayout
    private lateinit var valuesHeader: LinearLayout
    private lateinit var valuesCountText: TextView
    private lateinit var permToggleBtn: Button
    private lateinit var valuesRecycler: RecyclerView
    private lateinit var catalogAdapter: CatalogAdapter
    private lateinit var otherScroll: ScrollView
    private lateinit var searchBox: EditText
    private lateinit var variantSpinner: Spinner
    private lateinit var tabButtons: List<Button>
    private lateinit var gameButtons: Map<GameId, Button>

    private var returnToGameAfterScan = false

    private val projectionLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) { res ->
        if (res.resultCode == Activity.RESULT_OK && res.data != null) {
            if (Settings.canDrawOverlays(this)) {
                ContextCompat.startForegroundService(
                    this,
                    Intent(this, OverlayService::class.java).setAction(OverlayService.ACTION_COLLAPSE),
                )
            }
            val svc = Intent(this, ScreenCaptureService::class.java)
                .putExtra(ScreenCaptureService.EXTRA_RESULT_CODE, res.resultCode)
                .putExtra(ScreenCaptureService.EXTRA_DATA, res.data)
            ContextCompat.startForegroundService(this, svc)
            Toast.makeText(this, UiText.scanStarted(isAr()), Toast.LENGTH_SHORT).show()
            if (returnToGameAfterScan) {
                returnToGameAfterScan = false
                moveTaskToBack(true)
            }
        } else {
            returnToGameAfterScan = false
            Toast.makeText(this, UiText.scanCancelled(isAr()), Toast.LENGTH_SHORT).show()
        }
    }

    private val notifPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { /* Notification consent best-effort */ }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        runtime = AppRuntime.get(this)
        requestNotifPermissionIfNeeded()
        setContentView(buildRootView())
        observeState()
        refreshAll()
        autoSyncIfStale()
        ensureAlwaysBubble(collapse = false)
        handleAutoStartScanIntent(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleAutoStartScanIntent(intent)
    }

    private fun handleAutoStartScanIntent(intent: Intent?) {
        if (intent?.getBooleanExtra(EXTRA_AUTO_START_SCAN, false) != true) return
        intent.removeExtra(EXTRA_AUTO_START_SCAN)
        if (!runtime.scanningActive.value) {
            returnToGameAfterScan = true
            toggleScreenScanner()
        } else {
            moveTaskToBack(true)
        }
    }

    private fun ensureAlwaysBubble(collapse: Boolean) {
        if (!runtime.alwaysBubble.value || runtime.bubbleDismissedManually) return
        if (!Settings.canDrawOverlays(this)) return
        val intent = Intent(this, OverlayService::class.java)
        if (collapse) intent.action = OverlayService.ACTION_COLLAPSE
        runCatching { ContextCompat.startForegroundService(this, intent) }
    }

    private fun isAr(): Boolean = UiText.isAr(runtime.appLang.value)

    private fun autoSyncIfStale() {
        val anyStale = GameId.entries.any { runtime.catalog.isStale(it) }
        if (!anyStale) return
        uiScope.launch {
            val count = runtime.catalog.syncGame(gameId = null)
            if (count > 0) {
                statusLine.text = UiText.syncedSummary(count, runtime.catalog.lastSyncSource, isAr())
                renderTabContent()
            }
        }
    }

    private fun requestNotifPermissionIfNeeded() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            notifPermissionLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
    }

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()

    private fun cardBg(strokeHex: String = "#283650"): GradientDrawable = GradientDrawable().apply {
        shape = GradientDrawable.RECTANGLE
        cornerRadius = dp(10).toFloat()
        setColor(Color.parseColor("#161E2E"))
        setStroke(2, Color.parseColor(strokeHex))
    }

    private fun buildRootView(): View {
        val outer = FrameLayout(this).apply {
            setBackgroundColor(Color.parseColor("#0E131D"))
        }
        val maxW = dp(720)
        val screenW = resources.displayMetrics.widthPixels
        val colW = if (screenW > maxW) maxW else LinearLayout.LayoutParams.MATCH_PARENT
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#0E131D"))
            setPadding(dp(12), dp(8), dp(12), dp(6))
            layoutParams = FrameLayout.LayoutParams(colW, FrameLayout.LayoutParams.MATCH_PARENT).apply {
                gravity = Gravity.CENTER_HORIZONTAL
            }
        }
        rootColumn = root
        outer.addView(root)

        val headerRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        headerTitle = TextView(this).apply {
            text = UiText.appHeader(GameId.BFV, isAr())
            textSize = 17f
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#FFD666"))
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        langToggleBtn = Button(this).apply {
            text = UiText.langToggleLabel(isAr())
            textSize = 11.5f
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#FFD666"))
            background = cardBg("#FFD666")
            setPadding(dp(10), 0, dp(10), 0)
            layoutParams = LinearLayout.LayoutParams(dp(64), dp(34))
            setOnClickListener { runtime.toggleLang() }
        }
        headerRow.addView(headerTitle)
        headerRow.addView(langToggleBtn)
        root.addView(headerRow)

        // Game Switcher Row
        val gameRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, dp(8), 0, dp(6))
        }
        val gMap = mutableMapOf<GameId, Button>()
        GameId.entries.forEach { gid ->
            val btn = Button(this).apply {
                text = gid.shortTag
                setTypeface(null, Typeface.BOLD)
                setTextColor(Color.parseColor(gid.accentHex))
                setBackgroundColor(Color.parseColor("#1F2B40"))
                layoutParams = LinearLayout.LayoutParams(0, dp(40), 1f).apply { marginEnd = dp(4) }
                setOnClickListener {
                    giveLines.clear()
                    getLines.clear()
                    permMode = false
                    runtime.setActiveGame(gid)
                }
            }
            gMap[gid] = btn
            gameRow.addView(btn)
        }
        gameButtons = gMap
        root.addView(gameRow)

        // Controls Card (Overlay + Live OCR + Sync + Auto-Switch)
        val ctrlCard = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = cardBg()
            setPadding(dp(8), dp(8), dp(8), dp(8))
        }
        val ctrlRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }

        val btnOverlay = Button(this).apply {
            text = UiText.bubbleBtn(isAr())
            textSize = 11.5f
            setTextColor(Color.parseColor("#0E131D"))
            setBackgroundColor(Color.parseColor("#FFD666"))
            layoutParams = LinearLayout.LayoutParams(0, dp(38), 1f).apply { marginEnd = dp(4) }
            setOnClickListener { startOverlayBubble() }
        }
        btnOverlayMain = btnOverlay
        btnScan = Button(this).apply {
            text = UiText.liveScan(isAr())
            textSize = 11.5f
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#2563EB"))
            layoutParams = LinearLayout.LayoutParams(0, dp(38), 1f).apply { marginEnd = dp(4) }
            setOnClickListener { toggleScreenScanner() }
        }
        btnSync = Button(this).apply {
            text = UiText.syncPrices(isAr())
            textSize = 11.5f
            setTextColor(Color.parseColor("#0E131D"))
            setBackgroundColor(Color.parseColor("#65F2A8"))
            layoutParams = LinearLayout.LayoutParams(0, dp(38), 1f)
            setOnClickListener { syncActiveGame() }
        }
        ctrlRow.addView(btnOverlay)
        ctrlRow.addView(btnScan)
        ctrlRow.addView(btnSync)
        ctrlCard.addView(ctrlRow)

        val autoRow = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(2), dp(6), dp(2), 0)
        }
        statusLine = TextView(this).apply {
            text = UiText.readyOffline(isAr())
            textSize = 11.5f
            setTextColor(Color.parseColor("#9BB0CC"))
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT)
        }
        val togglesRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, dp(4), 0, 0)
        }
        val swAuto = Switch(this).apply {
            text = UiText.autoGame(isAr())
            textSize = 10.5f
            setTextColor(Color.parseColor("#E6EDF7"))
            isChecked = runtime.autoSwitch.value
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            setOnCheckedChangeListener { _, checked -> runtime.setAutoSwitch(checked) }
        }
        swAutoView = swAuto
        val swAutoBag = Switch(this).apply {
            text = UiText.autoBag(isAr())
            textSize = 10.5f
            setTextColor(Color.parseColor("#65F2A8"))
            isChecked = runtime.autoBag.value
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            setOnCheckedChangeListener { _, checked -> runtime.setAutoBag(checked) }
        }
        swAutoBagView = swAutoBag
        val swAlwaysBubble = Switch(this).apply {
            text = UiText.alwaysBubble(isAr())
            textSize = 10.5f
            setTextColor(Color.parseColor("#FFD666"))
            isChecked = runtime.alwaysBubble.value
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            setOnCheckedChangeListener { _, checked ->
                runtime.setAlwaysBubble(checked)
                if (checked) {
                    if (!Settings.canDrawOverlays(this@MainActivity)) {
                        Toast.makeText(this@MainActivity, UiText.allowOverlayMsg(isAr()), Toast.LENGTH_LONG).show()
                        startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName")))
                    } else {
                        ensureAlwaysBubble(collapse = false)
                    }
                }
            }
        }
        swAlwaysBubbleView = swAlwaysBubble
        togglesRow.addView(swAuto)
        togglesRow.addView(swAutoBag)
        togglesRow.addView(swAlwaysBubble)
        autoRow.addView(statusLine)
        autoRow.addView(togglesRow)
        ctrlCard.addView(autoRow)
        root.addView(ctrlCard)

        // Tabs Row
        val tabRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, dp(8), 0, dp(6))
        }
        val labels = listOf("Values", "Calculator", "My Bag")
        tabButtons = labels.mapIndexed { idx, lbl ->
            Button(this).apply {
                text = lbl
                textSize = 12f
                layoutParams = LinearLayout.LayoutParams(0, dp(38), 1f).apply { marginEnd = if (idx < 2) dp(4) else 0 }
                setOnClickListener {
                    activeTab = idx
                    refreshAll()
                }
            }.also { tabRow.addView(it) }
        }
        root.addView(tabRow)

        // Shared search + Adopt Me variant bar
        val filterRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, 0, 0, dp(6))
        }
        searchBox = EditText(this).apply {
            hint = "Search items / pets..."
            setHintTextColor(Color.parseColor("#8CA3C0"))
            setTextColor(Color.WHITE)
            setSingleLine(true)
            background = cardBg()
            setPadding(dp(10), dp(7), dp(10), dp(7))
            layoutParams = LinearLayout.LayoutParams(0, dp(40), 1f).apply { marginEnd = dp(6) }
        }
        searchBox.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {
                if (activeTab != 2) renderTabContent()
            }
            override fun afterTextChanged(s: Editable?) {}
        })
        variantSpinner = Spinner(this).apply {
            adapter = ArrayAdapter(this@MainActivity, android.R.layout.simple_spinner_dropdown_item, ADOPT_VARIANTS)
            layoutParams = LinearLayout.LayoutParams(dp(92), dp(40))
            onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
                override fun onItemSelected(parent: AdapterView<*>?, view: View?, pos: Int, id: Long) {
                    selectedVariant = ADOPT_VARIANTS[pos]
                    renderTabContent()
                }
                override fun onNothingSelected(parent: AdapterView<*>?) {}
            }
        }
        filterRow.addView(searchBox)
        filterRow.addView(variantSpinner)
        root.addView(filterRow)

        valuesHeader = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
        }
        valuesCountText = TextView(this).apply {
            textSize = 11.5f
            setTextColor(Color.parseColor("#8CA3C0"))
            setPadding(dp(2), 0, 0, dp(4))
        }
        permToggleBtn = Button(this).apply {
            textSize = 11.5f
            setTextColor(Color.parseColor("#FFD666"))
            setBackgroundColor(Color.parseColor("#1F2B40"))
            setOnClickListener {
                permMode = !permMode
                renderTabContent()
            }
        }
        valuesHeader.addView(valuesCountText)
        valuesHeader.addView(permToggleBtn)
        root.addView(valuesHeader)

        catalogAdapter = CatalogAdapter(resources.displayMetrics.density, runtime.iconLoader) { item, effVar, isPerm ->
            runtime.bagFor(item.gameId).add(
                slug = item.slug,
                name = item.name,
                delta = 1,
                variant = effVar,
                unitValue = item.valueFor(effVar, isPerm),
            )
            runtime.notifyBagChanged()
            Toast.makeText(this@MainActivity, "+1 ${item.name} → ${item.gameId.shortTag} bag", Toast.LENGTH_SHORT).show()
        }
        valuesRecycler = RecyclerView(this).apply {
            layoutManager = LinearLayoutManager(this@MainActivity)
            adapter = catalogAdapter
            setHasFixedSize(false)
            itemAnimator = null
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f)
        }
        root.addView(valuesRecycler)

        otherScroll = ScrollView(this).apply {
            visibility = View.GONE
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f)
        }
        contentContainer = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        otherScroll.addView(contentContainer)
        root.addView(otherScroll)
        return outer
    }

    private fun observeState() {
        uiScope.launch {
            runtime.activeGame.collect { refreshAll() }
        }
        uiScope.launch {
            runtime.appLang.collect { refreshAll() }
        }
        uiScope.launch {
            runtime.scanningActive.collect { active ->
                val ar = isAr()
                btnScan.text = if (active) UiText.stopScan(ar) else UiText.liveScan(ar)
                btnScan.setBackgroundColor(Color.parseColor(if (active) "#E11D48" else "#2563EB"))
            }
        }
        uiScope.launch {
            runtime.lastScan.collect { scan ->
                if (scan != null && runtime.scanningActive.value) {
                    statusLine.text = scan.statusText
                }
            }
        }
        uiScope.launch {
            runtime.bagRevision.collect {
                if (activeTab == 2) renderTabContent()
            }
        }
    }

    private fun refreshAll() {
        val game = runtime.activeGame.value
        val ar = isAr()
        val accent = Color.parseColor(game.accentHex)
        rootColumn.layoutDirection = if (ar) View.LAYOUT_DIRECTION_RTL else View.LAYOUT_DIRECTION_LTR
        headerTitle.text = UiText.appHeader(game, ar)
        headerTitle.setTextColor(accent)
        langToggleBtn.text = UiText.langToggleLabel(ar)
        btnOverlayMain.text = UiText.bubbleBtn(ar)
        btnScan.text = if (runtime.scanningActive.value) UiText.stopScan(ar) else UiText.liveScan(ar)
        btnSync.text = UiText.syncPrices(ar)
        swAutoView.text = UiText.autoGame(ar)
        swAutoBagView.text = UiText.autoBag(ar)
        swAlwaysBubbleView.text = UiText.alwaysBubble(ar)
        searchBox.hint = UiText.searchHint(ar)
        if (!runtime.scanningActive.value && runtime.catalog.updatedAt(game) == 0L) {
            statusLine.text = UiText.readyOffline(ar)
        }
        gameButtons.forEach { (gid, btn) ->
            val sel = gid == game
            btn.setBackgroundColor(Color.parseColor(if (sel) "#2E3F5E" else "#161E2E"))
            btn.setTextColor(Color.parseColor(if (sel) gid.accentHex else "#8CA3C0"))
        }
        val tabLabels = listOf(UiText.tabValues(ar), UiText.tabCalc(ar), UiText.tabBag(ar))
        tabButtons.forEachIndexed { idx, btn ->
            val sel = idx == activeTab
            btn.text = tabLabels[idx]
            btn.setBackgroundColor(Color.parseColor(if (sel) "#25344E" else "#161E2E"))
            btn.setTextColor(if (sel) accent else Color.parseColor("#9BB0CC"))
        }
        variantSpinner.visibility = if (game.supportsVariants && activeTab != 2) View.VISIBLE else View.GONE
        searchBox.visibility = if (activeTab != 2) View.VISIBLE else View.GONE
        renderTabContent()
    }

    private fun renderTabContent() {
        val isValues = activeTab == 0
        valuesHeader.visibility = if (isValues) View.VISIBLE else View.GONE
        valuesRecycler.visibility = if (isValues) View.VISIBLE else View.GONE
        otherScroll.visibility = if (isValues) View.GONE else View.VISIBLE
        if (isValues) {
            renderValuesTab(runtime.activeGame.value)
            return
        }
        contentContainer.removeAllViews()
        when (activeTab) {
            1 -> renderCalculatorTab(runtime.activeGame.value)
            else -> renderBagTab(runtime.activeGame.value)
        }
    }

    private fun formatCacheAge(tsMs: Long): String =
        UiText.cacheAge(tsMs, runtime.catalog.lastSyncSource, isAr())

    private fun renderValuesTab(game: GameId) {
        val ar = isAr()
        val items = runtime.catalog.search(game, searchBox.text.toString(), limit = 150)
        val effVar = if (game.supportsVariants) selectedVariant else "default"
        val ageTag = formatCacheAge(runtime.catalog.updatedAt(game))
        valuesCountText.text = UiText.valuesCountLine(items.size, runtime.catalog.items(game).size, game.unitLabel, ageTag, ar)
        permToggleBtn.visibility = if (game == GameId.BFV) View.VISIBLE else View.GONE
        if (game == GameId.BFV) {
            permToggleBtn.text = UiText.permToggle(permMode, ar)
        }
        catalogAdapter.submit(items, effVar, permMode, ar)
    }

    private fun renderCalculatorTab(game: GameId) {
        val ar = isAr()
        val verdict = TradeCalculator.evaluate(game, giveLines, getLines, permMode, ar)
        val banner = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = cardBg(game.accentHex)
            setPadding(dp(12), dp(10), dp(12), dp(10))
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
                bottomMargin = dp(8)
            }
        }
        banner.addView(TextView(this).apply {
            text = verdict.label
            textSize = 15f
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.WHITE)
        })
        banner.addView(TextView(this).apply {
            text = UiText.giveGetTotals(formatGameValue(verdict.giveTotal, game), formatGameValue(verdict.getTotal, game), ar)
            textSize = 12f
            setTextColor(Color.parseColor("#9BB0CC"))
        })
        if (verdict.beliWarning.isNotEmpty()) {
            banner.addView(TextView(this).apply {
                text = verdict.beliWarning
                textSize = 12f
                setTypeface(null, Typeface.BOLD)
                setTextColor(Color.parseColor("#FB7185"))
            })
        }
        banner.addView(Button(this).apply {
            text = UiText.clearBoth(ar)
            textSize = 11f
            setOnClickListener {
                giveLines.clear()
                getLines.clear()
                renderTabContent()
            }
        })
        contentContainer.addView(banner)

        val effVar = if (game.supportsVariants) selectedVariant else "default"
        contentContainer.addView(makeCalcSideCard(UiText.youGive(ar), giveLines, game, "#FB7185"))
        contentContainer.addView(makeCalcSideCard(UiText.youGet(ar), getLines, game, "#65F2A8"))

        val pickerTitle = TextView(this).apply {
            text = UiText.pickerHint(ar)
            textSize = 12f
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor(game.accentHex))
            setPadding(dp(2), dp(8), 0, dp(4))
        }
        contentContainer.addView(pickerTitle)

        runtime.catalog.search(game, searchBox.text.toString(), limit = 25).forEach { item ->
            val r = LinearLayout(this).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                background = cardBg()
                setPadding(dp(8), dp(6), dp(8), dp(6))
                layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
                    bottomMargin = dp(4)
                }
            }
            val ic = ImageView(this).apply {
                scaleType = ImageView.ScaleType.FIT_CENTER
                layoutParams = LinearLayout.LayoutParams(dp(30), dp(30)).apply { marginEnd = dp(8) }
            }
            runtime.iconLoader.loadInto(ic, game, item.slug, item.imageUrl)
            r.addView(ic)
            r.addView(TextView(this).apply {
                text = "${item.name} (${item.displayValue(effVar, permMode)})"
                textSize = 12f
                setTextColor(Color.WHITE)
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            })
            r.addView(Button(this).apply {
                text = UiText.giveShort(ar)
                textSize = 10.5f
                layoutParams = LinearLayout.LayoutParams(dp(64), dp(34)).apply { marginEnd = dp(4) }
                setOnClickListener {
                    giveLines.add(CalcLine(item, effVar, 1))
                    renderTabContent()
                }
            })
            r.addView(Button(this).apply {
                text = UiText.getShort(ar)
                textSize = 10.5f
                layoutParams = LinearLayout.LayoutParams(dp(64), dp(34))
                setOnClickListener {
                    getLines.add(CalcLine(item, effVar, 1))
                    renderTabContent()
                }
            })
            contentContainer.addView(r)
        }
    }

    private fun makeCalcSideCard(title: String, lines: MutableList<CalcLine>, game: GameId, colorHex: String): View {
        val ar = isAr()
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = cardBg()
            setPadding(dp(10), dp(8), dp(10), dp(8))
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
                bottomMargin = dp(6)
            }
        }
        box.addView(TextView(this).apply {
            text = title
            textSize = 12f
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor(colorHex))
        })
        if (lines.isEmpty()) {
            box.addView(TextView(this).apply {
                text = UiText.empty(ar)
                textSize = 11.5f
                setTextColor(Color.parseColor("#8CA3C0"))
            })
        } else {
            lines.forEachIndexed { idx, line ->
                val lr = LinearLayout(this).apply {
                    orientation = LinearLayout.HORIZONTAL
                    gravity = Gravity.CENTER_VERTICAL
                }
                val varTag = if (line.variant == "default") "" else " [${line.variant}]"
                lr.addView(TextView(this).apply {
                    text = "${line.item.name}$varTag — ${line.item.displayValue(line.variant, permMode)}"
                    textSize = 12f
                    setTextColor(Color.WHITE)
                    layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
                })
                lr.addView(Button(this).apply {
                    text = "✕"
                    textSize = 11f
                    layoutParams = LinearLayout.LayoutParams(dp(40), dp(32))
                    setOnClickListener {
                        lines.removeAt(idx)
                        renderTabContent()
                    }
                })
                box.addView(lr)
            }
        }
        return box
    }

    private fun renderBagTab(game: GameId) {
        val ar = isAr()
        val bag = runtime.bagFor(game)
        val entries = bag.entries()
        val totalTxt = formatGameValue(bag.totalValue(runtime.catalog), game)
        val head = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = cardBg(game.accentHex)
            setPadding(dp(12), dp(10), dp(12), dp(10))
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
                bottomMargin = dp(8)
            }
        }
        head.addView(TextView(this).apply {
            text = UiText.bagHeader(game, ar)
            textSize = 14.5f
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor(game.accentHex))
        })
        head.addView(TextView(this).apply {
            text = UiText.bagStats(totalTxt, entries.size, bag.totalUnits(), game.id, ar)
            textSize = 12f
            setTextColor(Color.parseColor("#65F2A8"))
        })
        head.addView(Button(this).apply {
            text = UiText.clearBagBtn(game.shortTag, ar)
            setOnClickListener {
                AlertDialog.Builder(this@MainActivity)
                    .setTitle(UiText.clearBagTitle(game.shortTag, ar))
                    .setMessage(UiText.clearBagMsg(game.displayName, ar))
                    .setPositiveButton(UiText.clearConfirm(ar)) { _, _ ->
                        bag.clear()
                        runtime.notifyBagChanged()
                        renderTabContent()
                    }
                    .setNegativeButton(UiText.cancelBtn(ar), null)
                    .show()
            }
        })
        contentContainer.addView(head)

        if (entries.isEmpty()) {
            contentContainer.addView(TextView(this).apply {
                text = UiText.bagEmpty(game.shortTag, ar)
                textSize = 12.5f
                setTextColor(Color.parseColor("#9BB0CC"))
                setPadding(dp(4), dp(8), 0, 0)
            })
            return
        }
        entries.forEach { e ->
            val catItem = runtime.catalog.get(game, e.slug)
            val unit = catItem?.valueFor(e.variant) ?: e.unitValue
            val varTag = if (e.variant == "default") "" else " [${e.variant}]"
            val row = LinearLayout(this).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                background = cardBg()
                setPadding(dp(10), dp(8), dp(8), dp(8))
                layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
                    bottomMargin = dp(5)
                }
            }
            val ic = ImageView(this).apply {
                scaleType = ImageView.ScaleType.FIT_CENTER
                layoutParams = LinearLayout.LayoutParams(dp(36), dp(36)).apply { marginEnd = dp(8) }
            }
            runtime.iconLoader.loadInto(ic, game, e.slug, catItem?.imageUrl.orEmpty())
            row.addView(ic)
            row.addView(TextView(this).apply {
                text = "${e.name}$varTag ×${e.qty}\n${formatGameValue(unit * e.qty, game)}"
                textSize = 12.5f
                setTextColor(Color.WHITE)
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            })
            row.addView(Button(this).apply {
                text = "−"
                layoutParams = LinearLayout.LayoutParams(dp(44), dp(34))
                setOnClickListener {
                    bag.add(e.slug, e.name, delta = -1, variant = e.variant, unitValue = unit)
                    runtime.notifyBagChanged()
                    renderTabContent()
                }
            })
            contentContainer.addView(row)
        }
    }

    private fun startOverlayBubble() {
        if (!Settings.canDrawOverlays(this)) {
            Toast.makeText(this, UiText.allowOverlayMsg(isAr()), Toast.LENGTH_LONG).show()
            startActivity(
                Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName"))
            )
            return
        }
        runtime.bubbleDismissedManually = false
        ContextCompat.startForegroundService(this, Intent(this, OverlayService::class.java))
        Toast.makeText(this, UiText.bubbleLaunched(isAr()), Toast.LENGTH_SHORT).show()
    }

    private fun toggleScreenScanner() {
        if (runtime.scanningActive.value) {
            stopService(Intent(this, ScreenCaptureService::class.java))
            return
        }
        val mgr = getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        projectionLauncher.launch(mgr.createScreenCaptureIntent())
    }

    private fun syncActiveGame() {
        val game = runtime.activeGame.value
        val ar = isAr()
        btnSync.isEnabled = false
        statusLine.text = UiText.syncingGame(game, ar)
        uiScope.launch {
            val count = runtime.catalog.syncGame(gameId = null)
            btnSync.isEnabled = true
            statusLine.text = if (count > 0) {
                val gameCount = runtime.catalog.items(game).size
                UiText.syncedGameSummary(gameCount, game, count, runtime.catalog.lastSyncSource, isAr())
            } else {
                val err = runtime.catalog.lastSyncError.ifBlank { if (isAr()) "تأكد من الإنترنت" else "check internet" }
                UiText.syncFailed(err, isAr())
            }
            renderTabContent()
        }
    }

    override fun onResume() {
        super.onResume()
        runtime.selfAppVisible = true
    }

    override fun onPause() {
        runtime.selfAppVisible = false
        // Auto-show collapsed bubble when switching away to Roblox if Always Bubble is enabled.
        ensureAlwaysBubble(collapse = true)
        super.onPause()
    }

    override fun onDestroy() {
        uiScope.cancel()
        super.onDestroy()
    }

    companion object {
        const val EXTRA_AUTO_START_SCAN = "auto_start_scan"
    }
}
