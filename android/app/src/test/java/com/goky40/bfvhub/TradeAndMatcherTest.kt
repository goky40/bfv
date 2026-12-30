package com.goky40.bfvhub

import com.goky40.bfvhub.calc.TradeCalculator
import com.goky40.bfvhub.data.CatalogRepository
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
import java.io.File
import java.nio.file.Files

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

    @Test
    fun sitePricesJsonPayloadParsesAllThreeGamesStrictlyIsolated() {
        val tmp: File = Files.createTempDirectory("bfv_repo_test").toFile()
        val repo = CatalogRepository(tmp)
        try {
            val payload = """
                {
                  "schema": 1,
                  "updated_at": "2026-12-30T20:00:00Z",
                  "game": "all",
                  "games": {
                    "bfv": [{"s":"kitsune","n":"Kitsune","r":"Mythical","v":540000000,"pv":4770000000,"b":8000000,"d":"10/10","t":"Overpaid"}],
                    "mm2": [{"s":"harvester","n":"Harvester","r":"Ancient","v":343,"lo":270,"hi":343,"d":"3/10","t":"Stable"}],
                    "adoptme": [{"s":"bat-dragon","n":"Bat Dragon","r":"Legendary","v":902,"d":"7/10","t":"Stable","vs":{"FR":902,"NFR":1993.75,"MFR":5665}}]
                  }
                }
            """.trimIndent()
            val parsed = repo.parsePricesPayload(payload)
            assertEquals(3, parsed.size)
            val kit = parsed.getValue(GameId.BFV).single()
            assertEquals(540_000_000.0, kit.value, 1.0)
            assertEquals(4_770_000_000.0, kit.permValue, 1.0)
            assertEquals(8_000_000L, kit.beliPrice)
            assertEquals("10/10", kit.demand)

            val harv = parsed.getValue(GameId.MM2).single()
            assertEquals(270.0, harv.valueLow, 0.1)
            assertEquals(343.0, harv.valueHigh, 0.1)

            val bat = parsed.getValue(GameId.ADOPTME).single()
            assertEquals(1993.75, bat.variants["NFR"]!!, 0.01)
            assertEquals(5665.0, bat.variants["MFR"]!!, 0.01)
        } finally {
            tmp.deleteRecursively()
        }
    }
}
