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
        assertNull(ScreenMatcher.matchItem("elite", decoyMm2, GameId.MM2))
        assertNotNull(ScreenMatcher.matchItem("elite", SeedCatalog.forGame(GameId.MM2), GameId.MM2))

        val bfv = listOf(
            com.goky40.bfvhub.model.CatalogItem("sound", "Sound", GameId.BFV, value = 2_500_000.0),
            com.goky40.bfvhub.model.CatalogItem("spider", "Spider", GameId.BFV, value = 1_500_000.0),
            com.goky40.bfvhub.model.CatalogItem("creation", "Creation", GameId.BFV, value = 1_000_000.0),
        )
        assertNotNull(ScreenMatcher.matchItem("s0und", bfv, GameId.BFV))
        assertNotNull(ScreenMatcher.matchItem("spidcr", bfv, GameId.BFV))
        assertNotNull(ScreenMatcher.matchItem("creat1on", bfv, GameId.BFV))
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

    @Test
    fun bfvInventoryPairsStackQuantityAndNormalizedCoords() {
        val tokens = listOf(
            OcrToken("Inventory", 640f, 80f, 560f, 60f, 720f, 100f),
            OcrToken("Blox Fruit", 340f, 220f, 260f, 200f, 420f, 240f),
            OcrToken("Venom", 400f, 460f, 340f, 440f, 460f, 480f),
            OcrToken("Spirit", 660f, 460f, 600f, 440f, 720f, 480f),
            OcrToken("4", 770f, 465f, 750f, 445f, 790f, 485f),
            OcrToken("Shadow", 920f, 460f, 860f, 440f, 980f, 480f),
            OcrToken("Lv. 2990", 60f, 540f, 10f, 520f, 110f, 560f),
            OcrToken("42", 110f, 70f, 95f, 55f, 125f, 85f),
        )
        val res = ScreenMatcher.analyze(
            tokens = tokens,
            frameWidth = 1280,
            frameHeight = 720,
            activeGame = GameId.BFV,
            autoSwitchGame = true,
            catalogProvider = { SeedCatalog.forGame(it) },
        )
        assertEquals("inventory", res.screenKind)
        assertEquals(3, res.items.size)
        val shadow = res.items.first { it.item.slug == "shadow" }
        assertEquals(4, shadow.qty)
        assertTrue(shadow.left in 0.60f..0.75f)
        assertEquals(6, res.unitCount)
    }

    @Test
    fun bfvTradeSplitsSidesCalculatesVerdictAndFlagsBeliGap() {
        val tokens = listOf(
            OcrToken("TREASURE TRADE", 640f, 140f, 480f, 120f, 800f, 160f),
            OcrToken("Value difference: 85%", 640f, 650f, 480f, 635f, 800f, 665f),
            OcrToken("Kitsune", 340f, 320f, 270f, 300f, 410f, 340f),
            OcrToken("Buddha", 900f, 320f, 830f, 300f, 970f, 340f),
        )
        val res = ScreenMatcher.analyze(
            tokens = tokens,
            frameWidth = 1280,
            frameHeight = 720,
            activeGame = GameId.BFV,
            autoSwitchGame = true,
            catalogProvider = { SeedCatalog.forGame(it) },
        )
        assertEquals("trade", res.screenKind)
        assertTrue(res.verdictText.startsWith("LOSS"))
        assertTrue(res.beliWarning.contains("40%"))
        assertEquals("YOU", res.items.first { it.item.slug == "kitsune" }.side)
        assertEquals("THEM", res.items.first { it.item.slug == "buddha" }.side)
    }

    @Test
    fun overlappingSubMatchIsDroppedInFavorOfFullItemName() {
        val cat = listOf(
            com.goky40.bfvhub.model.CatalogItem("rabid-dog-blade", "Rabid Dog Blade", GameId.BFV, value = 25_560_000_000.0),
            com.goky40.bfvhub.model.CatalogItem("blade", "Blade", GameId.BFV, value = 50_000.0),
        )
        val tokens = listOf(
            OcrToken("Rabid Dog Blade", 220f, 575f, 130f, 560f, 310f, 590f),
            OcrToken("Blade", 280f, 575f, 250f, 560f, 310f, 590f),
        )
        val res = ScreenMatcher.analyze(tokens, 1280, 720, GameId.BFV, false) { cat }
        assertEquals(1, res.items.size)
        assertEquals("rabid-dog-blade", res.items.single().item.slug)
    }

    @Test
    fun bagStoreMergeSeenNeverDoubleCountsAcrossScrolls() {
        val tmp = Files.createTempDirectory("bfv_bag_merge").toFile()
        try {
            val bfvBag = com.goky40.bfvhub.data.BagStore(tmp, GameId.BFV)
            val mm2Bag = com.goky40.bfvhub.data.BagStore(tmp, GameId.MM2)
            assertTrue(bfvBag.mergeSeen("shadow", "Shadow", seenQty = 1, unitValue = 6_500_000.0))
            assertTrue(bfvBag.mergeSeen("shadow", "Shadow", seenQty = 4, unitValue = 6_500_000.0))
            // Re-scanning lower/equal qty must NOT double-count or shrink the higher verified stack!
            org.junit.Assert.assertFalse(bfvBag.mergeSeen("shadow", "Shadow", seenQty = 1, unitValue = 6_500_000.0))
            org.junit.Assert.assertFalse(bfvBag.mergeSeen("shadow", "Shadow", seenQty = 4, unitValue = 6_500_000.0))
            assertEquals(1, bfvBag.typeCount())
            assertEquals(4, bfvBag.totalUnits())
            assertEquals(26_000_000.0, bfvBag.totalValue(), 1.0)
            // MM2 bag stays strictly isolated.
            assertEquals(0, mm2Bag.totalUnits())
        } finally {
            tmp.deleteRecursively()
        }
    }
}
