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
    fun linearCatalogParserExtractsBfvMm2AdoptWithoutRegexBlowup() {
        val tmp: File = Files.createTempDirectory("bfv_repo_test").toFile()
        val repo = CatalogRepository(tmp)
        try {
            val bfvList = """<a href="/bloxfruits/items/kitsune">K</a><a href="/items/dragon-west">D</a>"""
            val slugs = repo.extractSeedSlugs(GameId.BFV, bfvList)
            assertEquals(listOf("kitsune", "dragon-west"), slugs)

            val pad = "x".repeat(300_000)
            val bfvHtml = """
                <html><head>
                <title>Kitsune Value in Blox Fruits: 540M (December 2026)</title>
                <meta name="description" content="Kitsune is worth 540M in Blox Fruits.">
                </head><body>
                <dt>Beli Price</dt><dd><span title="8,000,000">8,000,000</span></dd>
                <span data-label="rarity"><span class="x">Mythical</span></span>
                <div>Demand 10 / 10</div>
                <script>self.__next_f.push([1,"{\"label\":\"Perm Value\",\"points\":[{\"at\":\"Dec 23\",\"value\":4770000000,\"said\":\"4.77B\"}]} $pad"])</script>
                </body></html>
            """.trimIndent()
            val kit = repo.parseItemPage(GameId.BFV, "kitsune", bfvHtml)
            assertNotNull(kit)
            assertEquals(540_000_000.0, kit!!.value, 1.0)
            assertEquals(4_770_000_000.0, kit.permValue, 1.0)
            assertEquals(8_000_000L, kit.beliPrice)
            assertEquals("Mythical", kit.rarity)
            assertEquals("10/10", kit.demand)

            val mm2Html = """
                <html><head><title>Harvester Value in Murder Mystery 2 (MM2): 343</title>
                <meta name="description" content="Harvester is worth 343 in MM2."></head>
                <body><script>self.__next_f.push([1,"{\"name\":\"Harvester\",\"mid\":\"343\",\"low\":\"270\",\"high\":\"343\"}"])</script></body></html>
            """.trimIndent()
            val harv = repo.parseItemPage(GameId.MM2, "harvester", mm2Html)
            assertNotNull(harv)
            assertEquals(270.0, harv!!.valueLow, 0.1)
            assertEquals(343.0, harv.valueHigh, 0.1)

            val adoptHtml = """
                <html><head><title>Bat Dragon Value in Adopt Me: 902 Ride Pots</title>
                <meta name="description" content="Bat Dragon is worth 902 Ride Pots in Adopt Me."></head>
                <body><label data-testid="variant-cell" data-variant="NFR"><input type="radio"/><span>1,993.75</span></label></body></html>
            """.trimIndent()
            val bat = repo.parseItemPage(GameId.ADOPTME, "bat-dragon", adoptHtml)
            assertNotNull(bat)
            assertEquals(902.0, bat!!.variants["FR"]!!, 0.01)
            assertEquals(1993.75, bat.variants["NFR"]!!, 0.01)
        } finally {
            tmp.deleteRecursively()
        }
    }
}
