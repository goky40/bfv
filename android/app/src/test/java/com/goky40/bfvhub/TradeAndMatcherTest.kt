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

    @Test
    fun shopGachaScreenNeverMarksInventoryForAutoBag() {
        val cat = listOf(
            com.goky40.bfvhub.model.CatalogItem("frostbound-north-dragon", "Frostbound North Dragon", GameId.BFV, value = 5_000_000_000.0),
            com.goky40.bfvhub.model.CatalogItem("ravenous-venom-hydra", "Ravenous Venom (Hydra)", GameId.BFV, value = 3_000_000_000.0),
        )
        val tokens = listOf(
            OcrToken("Shop", 640f, 120f, 580f, 100f, 700f, 140f),
            OcrToken("LIMITED TIME OFFERS", 400f, 180f, 260f, 165f, 540f, 195f),
            OcrToken("Chromatic Gacha Box", 640f, 230f, 440f, 210f, 840f, 250f),
            OcrToken("x10 Rolls", 690f, 520f, 640f, 505f, 740f, 535f),
            OcrToken("Frostbound North Dragon", 820f, 420f, 740f, 400f, 900f, 440f),
        )
        val res = ScreenMatcher.analyze(tokens, 1280, 720, GameId.BFV, true) { cat }
        assertEquals("shop", res.screenKind)
        assertTrue(res.statusText.contains("skipped"))
    }

    @Test
    fun inlineMergedStackQtyPairsShadowWithoutDoubleAssigning() {
        val cat = listOf(
            com.goky40.bfvhub.model.CatalogItem("shadow", "Shadow", GameId.BFV, value = 6_500_000.0),
            com.goky40.bfvhub.model.CatalogItem("dough", "Dough", GameId.BFV, value = 30_000_000.0),
        )
        val tokens = listOf(
            OcrToken("Inventory", 640f, 80f, 560f, 60f, 720f, 100f),
            OcrToken("All (33)", 350f, 180f, 300f, 160f, 400f, 200f),
            // Merged single-token OCR case ("4Shadow") + duplicate element ("4") + adjacent card ("Dough").
            OcrToken("4Shadow", 650f, 340f, 600f, 320f, 710f, 360f),
            OcrToken("4", 615f, 340f, 605f, 320f, 625f, 360f),
            OcrToken("Dough", 860f, 340f, 810f, 320f, 910f, 360f),
        )
        val res = ScreenMatcher.analyze(tokens, 1280, 720, GameId.BFV, true) { cat }
        assertEquals("inventory", res.screenKind)
        assertEquals(4, res.items.first { it.item.slug == "shadow" }.qty)
        assertEquals(1, res.items.first { it.item.slug == "dough" }.qty)
        assertEquals(5, res.unitCount)
    }

    @Test
    fun tradeSuppressesBeliWarnOnSpecial100PercentAndSkipsLeftPicker() {
        val cat = listOf(
            com.goky40.bfvhub.model.CatalogItem("rocket", "Rocket", GameId.BFV, value = 5_000.0, beliPrice = 5_000L),
            com.goky40.bfvhub.model.CatalogItem("daydream-portal", "Daydream Portal", GameId.BFV, value = 630_000_000.0, beliPrice = 1_900_000L),
        )
        val tokens = listOf(
            OcrToken("TREASURE TRADE", 640f, 210f, 490f, 190f, 790f, 230f),
            OcrToken("Value difference: 100% (Max. 100%) - Special items are auto-redeemed.", 640f, 595f, 400f, 580f, 880f, 610f),
            // Left picker open (`<` back arrow + unadded Rocket cards).
            OcrToken("<", 480f, 370f, 460f, 340f, 500f, 400f),
            OcrToken("Rocket", 585f, 315f, 540f, 300f, 630f, 330f),
            OcrToken("Rocket", 480f, 470f, 440f, 455f, 520f, 485f),
            OcrToken("Daydream Portal", 720f, 315f, 655f, 300f, 785f, 330f),
        )
        val res = ScreenMatcher.analyze(tokens, 1280, 720, GameId.BFV, true) { cat }
        assertEquals("trade", res.screenKind)
        assertEquals("", res.beliWarning)
        assertEquals(0.0, res.youTotal, 0.1)
        assertEquals(630_000_000.0, res.themTotal, 0.1)
        assertEquals(1, res.items.size)
        assertEquals("daydream-portal", res.items.single().item.slug)
    }

    @Test
    fun tradeStillFlagsBeliWarnWhenNoSpecialAutoRedeem() {
        val cat = listOf(
            com.goky40.bfvhub.model.CatalogItem("kitsune", "Kitsune", GameId.BFV, value = 540_000_000.0, beliPrice = 8_000_000L),
            com.goky40.bfvhub.model.CatalogItem("buddha", "Buddha", GameId.BFV, value = 10_000_000.0, beliPrice = 1_200_000L),
        )
        val tokens = listOf(
            OcrToken("TREASURE TRADE", 640f, 140f, 480f, 120f, 800f, 160f),
            OcrToken("Value difference: 85% (Max. 40%)", 640f, 650f, 480f, 635f, 800f, 665f),
            OcrToken("Kitsune", 340f, 320f, 270f, 300f, 410f, 340f),
            OcrToken("Buddha", 900f, 320f, 830f, 300f, 970f, 340f),
        )
        val res = ScreenMatcher.analyze(tokens, 1280, 720, GameId.BFV, true) { cat }
        assertTrue(res.beliWarning.contains("40%"))
    }

    @Test
    fun siteFeedParsesCategoryHttpsImgPersistsCacheAndGuardsTruncation() {
        val tmp = Files.createTempDirectory("bfv_site_feed").toFile()
        try {
            val repo = CatalogRepository(tmp)
            val payload = """
                {
                  "schema": 1,
                  "updated_at": "2026-12-31T00:00:00Z",
                  "game": "all",
                  "games": {
                    "mm2": [
                      {"s":"harvester","n":"Harvester","c":"Weapon","r":"Ancient","v":343,"lo":270,"hi":343,"d":"3/10","t":"Stable","img":"https://gameful.com/media/1a/harvester.webp"},
                      {"s":"bad-img","n":"BadImg","c":"Weapon","r":"Godly","v":10,"lo":9,"hi":11,"d":"1/10","t":"Stable","img":"http://evil.example/x.png"}
                    ],
                    "adoptme": [
                      {"s":"shadow-dragon","n":"Shadow Dragon","c":"Pet","r":"Legendary","v":632.5,"d":"7/10","t":"Stable","vs":{"FR":632.5,"NFR":1196.25},"img":"https://adoptmevalues.gg/media/ed/shadow.webp"}
                    ]
                  }
                }
            """.trimIndent()
            val parsed = repo.parsePricesPayload(payload)
            val applied = repo.applyParsedPayload(parsed, 1_798_670_000_000L, "site")
            assertEquals(3, applied)
            assertEquals("site", repo.lastSyncSource)

            val reloaded = CatalogRepository(tmp)
            val harv = reloaded.get(GameId.MM2, "harvester")!!
            assertEquals("Weapon", harv.category)
            assertEquals("https://gameful.com/media/1a/harvester.webp", harv.imageUrl)
            assertEquals("", reloaded.get(GameId.MM2, "bad-img")!!.imageUrl)
            assertEquals("https://adoptmevalues.gg/media/ed/shadow.webp", reloaded.get(GameId.ADOPTME, "shadow-dragon")!!.imageUrl)

            val iconLoader = com.goky40.bfvhub.data.IconLoader(tmp)
            assertEquals(
                "https://gameful.com/media/1a/harvester.webp",
                iconLoader.resolveAllowedUrl(GameId.MM2, "harvester", harv.imageUrl),
            )
            assertEquals("", iconLoader.resolveAllowedUrl(GameId.MM2, "x", "https://evil.example/a.png"))
            assertEquals(
                "https://goky40.github.io/bfv/icons/kitsune.png",
                iconLoader.resolveAllowedUrl(GameId.BFV, "kitsune", ""),
            )

            // Truncated response (<10 items) must not wipe a healthy (>=20 items) cache.
            val healthyMm2 = (1..25).map {
                com.goky40.bfvhub.model.CatalogItem("item-$it", "Item $it", GameId.MM2, value = it.toDouble())
            }
            repo.applyParsedPayload(mapOf(GameId.MM2 to healthyMm2), 1_798_670_010_000L, "site")
            val tiny = listOf(com.goky40.bfvhub.model.CatalogItem("only-one", "Only One", GameId.MM2, value = 1.0))
            assertEquals(0, repo.applyParsedPayload(mapOf(GameId.MM2 to tiny), 1_798_670_020_000L, "supabase"))
            assertEquals(25, repo.items(GameId.MM2).size)
        } finally {
            tmp.deleteRecursively()
        }
    }

    @Test
    fun mm2IgnoresBarePriceNumbersAndDedupsEquippedSlot() {
        val cat = listOf(
            com.goky40.bfvhub.model.CatalogItem("batwing-hallows-2018", "Batwing", GameId.MM2, "Ancient", 40.0),
            com.goky40.bfvhub.model.CatalogItem("xenoknife", "Xenoknife", GameId.MM2, "Godly", 400.0),
        )
        val tokens = listOf(
            OcrToken("Season 1", 200f, 80f, 140f, 60f, 260f, 100f),
            // Bare "40" pill sitting right next to Batwing + "2018" year badge must NOT become qty 40x!
            OcrToken("40", 180f, 440f, 160f, 420f, 200f, 460f),
            OcrToken("Batwing", 230f, 460f, 170f, 440f, 290f, 480f),
            // Right-side equipped duplicate of Batwing (x > 0.74).
            OcrToken("2018", 1020f, 340f, 990f, 325f, 1050f, 355f),
            OcrToken("Batwing", 1120f, 340f, 1060f, 320f, 1180f, 360f),
            // Explicit MM2 stack badge "x3" DOES count.
            OcrToken("x3", 430f, 460f, 410f, 445f, 450f, 475f),
            OcrToken("Xenoknife", 520f, 460f, 460f, 440f, 580f, 480f),
        )
        val res = ScreenMatcher.analyze(tokens, 1280, 720, GameId.MM2, true) { cat }
        assertEquals(2, res.items.size)
        val bat = res.items.first { it.item.slug == "batwing-hallows-2018" }
        val xeno = res.items.first { it.item.slug == "xenoknife" }
        assertEquals(1, bat.qty)
        assertEquals(3, xeno.qty)
        assertEquals(4, res.unitCount)
        assertTrue(res.statusText.contains("items"))
    }

    @Test
    fun arabicUiStringsAndCalculatorVerdictsWork() {
        val adopt = SeedCatalog.forGame(GameId.ADOPTME).associateBy { it.slug }
        val frost = adopt.getValue("frost-dragon")
        val win = TradeCalculator.evaluate(
            GameId.ADOPTME,
            giveLines = listOf(CalcLine(frost, variant = "FR", qty = 1)),
            getLines = listOf(CalcLine(frost, variant = "NFR", qty = 1)),
            isAr = true,
        )
        assertTrue(win.label.contains("مكسب"))
        val bfv = SeedCatalog.forGame(GameId.BFV).associateBy { it.slug }
        val loss = TradeCalculator.evaluate(
            GameId.BFV,
            giveLines = listOf(CalcLine(bfv.getValue("kitsune"))),
            getLines = listOf(CalcLine(bfv.getValue("buddha"))),
            isAr = true,
        )
        assertTrue(loss.label.contains("خسارة"))
        assertTrue(loss.beliWarning.contains("فرق Beli"))
        assertEquals("EN", com.goky40.bfvhub.ui.UiText.langToggleLabel(true))
        assertEquals("عربي", com.goky40.bfvhub.ui.UiText.langToggleLabel(false))
        assertEquals("الأسعار", com.goky40.bfvhub.ui.UiText.tabValues(true))
    }
}
