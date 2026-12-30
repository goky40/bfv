package com.goky40.bfvhub

import android.content.Context
import com.goky40.bfvhub.data.BagStore
import com.goky40.bfvhub.data.CatalogRepository
import com.goky40.bfvhub.data.IconLoader
import com.goky40.bfvhub.model.GameId
import com.goky40.bfvhub.model.ScanSummary
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow

/** Lightweight app-scoped holder shared by MainActivity, OverlayService, and ScreenCaptureService. */
class AppRuntime private constructor(context: Context) {
    private val appCtx = context.applicationContext
    val catalog = CatalogRepository(appCtx.filesDir)
    val iconLoader = IconLoader(appCtx.filesDir)
    val bags: Map<GameId, BagStore> = mapOf(
        GameId.BFV to BagStore(appCtx.filesDir, GameId.BFV),
        GameId.MM2 to BagStore(appCtx.filesDir, GameId.MM2),
        GameId.ADOPTME to BagStore(appCtx.filesDir, GameId.ADOPTME),
    )

    private val _activeGame = MutableStateFlow(GameId.BFV)
    val activeGame: StateFlow<GameId> = _activeGame

    private val prefs = appCtx.getSharedPreferences("bfv_overlay_prefs", Context.MODE_PRIVATE)

    private val _autoSwitch = MutableStateFlow(true)
    val autoSwitch: StateFlow<Boolean> = _autoSwitch

    private val _alwaysBubble = MutableStateFlow(prefs.getBoolean("always_bubble", true))
    val alwaysBubble: StateFlow<Boolean> = _alwaysBubble

    private val _autoBag = MutableStateFlow(prefs.getBoolean("auto_bag", true))
    val autoBag: StateFlow<Boolean> = _autoBag

    private val defaultLang: String =
        if (java.util.Locale.getDefault().language.equals("ar", ignoreCase = true)) "ar" else "en"
    private val _appLang = MutableStateFlow(prefs.getString("app_lang", defaultLang) ?: defaultLang)
    val appLang: StateFlow<String> = _appLang

    private val _bagRevision = MutableStateFlow(0)
    val bagRevision: StateFlow<Int> = _bagRevision

    @Volatile var bubbleDismissedManually: Boolean = false

    private val _lastScan = MutableStateFlow<ScanSummary?>(null)
    val lastScan: StateFlow<ScanSummary?> = _lastScan

    private val _scanningActive = MutableStateFlow(false)
    val scanningActive: StateFlow<Boolean> = _scanningActive

    // Normalized (0..1) rectangle of the expanded overlay panel so OCR ignores its own text.
    @Volatile var panelExclusionRect: android.graphics.RectF? = null

    // Normalized (0..1) rects of currently drawn PriceHudView pills so OCR never reads its own badges.
    @Volatile var hudBadgeRects: List<android.graphics.RectF> = emptyList()

    // Pause scanning/badges while our own MainActivity is visible so it never scans its own Values list.
    @Volatile var selfAppVisible: Boolean = false

    fun setActiveGame(gameId: GameId) {
        _activeGame.value = gameId
    }

    fun setAutoSwitch(enabled: Boolean) {
        _autoSwitch.value = enabled
    }

    fun setAlwaysBubble(enabled: Boolean) {
        _alwaysBubble.value = enabled
        prefs.edit().putBoolean("always_bubble", enabled).apply()
        if (enabled) bubbleDismissedManually = false
    }

    fun setAutoBag(enabled: Boolean) {
        _autoBag.value = enabled
        prefs.edit().putBoolean("auto_bag", enabled).apply()
    }

    fun toggleLang() {
        val next = if (_appLang.value == "ar") "en" else "ar"
        setLang(next)
    }

    fun setLang(lang: String) {
        val norm = if (lang.equals("ar", ignoreCase = true)) "ar" else "en"
        _appLang.value = norm
        prefs.edit().putString("app_lang", norm).apply()
    }

    fun notifyBagChanged() {
        _bagRevision.value = _bagRevision.value + 1
    }

    fun publishScan(summary: ScanSummary) {
        if (_autoSwitch.value && summary.detectedGameHint != null && summary.detectedGameHint != _activeGame.value) {
            _activeGame.value = summary.detectedGameHint
        }
        _lastScan.value = summary
    }

    fun setScanningActive(active: Boolean) {
        _scanningActive.value = active
    }

    fun bagFor(gameId: GameId): BagStore = bags.getValue(gameId)

    companion object {
        @Volatile
        private var instance: AppRuntime? = null

        fun get(context: Context): AppRuntime =
            instance ?: synchronized(this) {
                instance ?: AppRuntime(context).also { instance = it }
            }
    }
}
