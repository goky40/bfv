package com.goky40.bfvhub

import com.goky40.bfvhub.calc.TradeCalculator
import com.goky40.bfvhub.data.SeedCatalog
import com.goky40.bfvhub.model.CalcLine
import com.goky40.bfvhub.model.GameId
import com.goky40.bfvhub.model.formatGameValue
import com.goky40.bfvhub.scan.OcrToken
import com.goky40.bfvhub.scan.ScreenMatcher
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class TradeAndMatcherTest {
    @Test
    fun bfvCalculatorFlagsBeliGapOver40Percent() {
        val bfv = SeedCatalog.forGame(GameId.BFV).associateBy { it.slug }
        val give = listOf(CalcLine(bfv.getValue("kitsune"))) // Beli 8M
        val get = listOf(CalcLine(bfv.getValue("buddha")))   // Beli 1.2M -> 85% gap
        val verdict = TradeCalculator.evaluate(GameId.BFV, give, get, permMode = false)
        assertTrue(verdict.beliWarning.contains("40%"))
        assertTrue(verdict.label.contains("LOSS"))
    }

    @Test
    fun adoptMeCalculatorUsesFloatRidePotsAndVariants() {
        val adopt = SeedCatalog.forGame(GameId.ADOPTME).associateBy { it.slug }
        val frost = adopt.getValue("frost-dragon")
        val verdict = TradeCalculator.evaluate(
            GameId.ADOPTME,
            giveLines = listOf(CalcLine(frost, variant = "FR", qty = 1)),
            getLines = listOf(CalcLine(frost, variant = "NFR", qty = 1)),
        )
        assertTrue(verdict.label.contains("WIN"))
        assertEquals("0.0036", formatGameValue(0.0036, GameId.MM2))
        assertEquals("310.75 RP", formatGameValue(310.75, GameId.ADOPTME))
    }

    @Test
    fun screenMatcherAutoDetectsGamesAndGuardsShortNames() {
        val mm2Tokens = listOf(
            OcrToken("Season 1", 200f, 100f),
            OcrToken("Crafting Station", 900f, 800f),
            OcrToken("Xenoknife", 900f, 300f),
            OcrToken("Palms", 500f, 400f),
            OcrToken("Bubbles", 300f, 400f),
        )
        val res = ScreenMatcher.analyze(
            tokens = mm2Tokens,
            frameWidth = 1080,
            activeGame = GameId.BFV,
            autoSwitchGame = true,
            catalogProvider = { SeedCatalog.forGame(it) },
        )
        assertEquals(GameId.MM2, res.gameId)
        assertEquals(GameId.MM2, res.detectedGameHint)
        assertTrue(res.items.any { it.item.slug == "xenoknife" })
        assertTrue(res.items.any { it.item.slug == "bubbles" })

        val decoyMm2 = listOf(com.goky40.bfvhub.model.CatalogItem("elitey", "Elitey", GameId.MM2, value = 0.01))
        assertNull(ScreenMatcher.matchItem("elite", decoyMm2))
        assertNotNull(ScreenMatcher.matchItem("elite", SeedCatalog.forGame(GameId.MM2)))
    }

    @Test
    fun adoptMeTradeHintSwitchesCleanlyAndReportsIconOnly() {
        val res = ScreenMatcher.analyze(
            tokens = listOf(OcrToken("IS THIS TRADE FAIR?", 540f, 100f)),
            frameWidth = 1080,
            activeGame = GameId.BFV,
            autoSwitchGame = true,
            catalogProvider = { SeedCatalog.forGame(it) },
        )
        assertEquals(GameId.ADOPTME, res.gameId)
        assertEquals("adoptme_icon_only", res.screenKind)
    }
}
