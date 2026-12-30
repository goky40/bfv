package com.goky40.bfvhub.data

import com.goky40.bfvhub.model.CatalogItem
import com.goky40.bfvhub.model.GameId

/** Offline starter values so the app is usable immediately before first live sync. */
object SeedCatalog {
    fun forGame(gameId: GameId): List<CatalogItem> = when (gameId) {
        GameId.BFV -> listOf(
            CatalogItem("kitsune", "Kitsune", GameId.BFV, "Mythical", 510_000_000.0, 1_500_000_000.0, 8_000_000, demand = "10/10"),
            CatalogItem("venom", "Venom", GameId.BFV, "Mythical", 120_000_000.0, 0.0, 3_000_000, demand = "8/10"),
            CatalogItem("control", "Control", GameId.BFV, "Mythical", 90_000_000.0, 0.0, 3_200_000, demand = "8/10"),
            CatalogItem("hellfire-gas", "Hellfire (Gas)", GameId.BFV, "Mythical", 60_000_000.0, 0.0, 3_200_000, demand = "8/10"),
            CatalogItem("t-rex", "T-Rex", GameId.BFV, "Mythical", 20_000_000.0, 0.0, 2_700_000, demand = "8/10"),
            CatalogItem("lightning", "Lightning", GameId.BFV, "Legendary", 20_000_000.0, 0.0, 2_100_000, demand = "7/10"),
            CatalogItem("topaz-diamond", "Topaz Diamond", GameId.BFV, "Uncommon", 15_000_000.0, 0.0, 600_000, demand = "6/10"),
            CatalogItem("spirit", "Spirit", GameId.BFV, "Mythical", 10_000_000.0, 0.0, 3_400_000, demand = "7/10"),
            CatalogItem("mammoth", "Mammoth", GameId.BFV, "Mythical", 10_000_000.0, 0.0, 2_700_000, demand = "7/10"),
            CatalogItem("gravity", "Gravity", GameId.BFV, "Mythical", 10_000_000.0, 0.0, 2_500_000, demand = "5/10"),
            CatalogItem("pain", "Pain", GameId.BFV, "Legendary", 10_000_000.0, 0.0, 2_300_000, demand = "5/10"),
            CatalogItem("portal", "Portal", GameId.BFV, "Legendary", 10_000_000.0, 0.0, 1_900_000, demand = "9/10"),
            CatalogItem("buddha", "Buddha", GameId.BFV, "Legendary", 10_000_000.0, 0.0, 1_200_000, demand = "10/10"),
            CatalogItem("shadow", "Shadow", GameId.BFV, "Mythical", 6_500_000.0, 0.0, 2_900_000, demand = "6/10"),
            CatalogItem("blizzard", "Blizzard", GameId.BFV, "Legendary", 5_000_000.0, 0.0, 2_400_000, demand = "5/10"),
            CatalogItem("phoenix", "Phoenix", GameId.BFV, "Legendary", 2_750_000.0, 0.0, 1_800_000, demand = "4/10"),
            CatalogItem("sound", "Sound", GameId.BFV, "Legendary", 2_500_000.0, 0.0, 1_700_000, demand = "5/10"),
            CatalogItem("creation", "Creation", GameId.BFV, "Legendary", 2_000_000.0, 0.0, 1_400_000, demand = "5/10"),
            CatalogItem("spider", "Spider", GameId.BFV, "Legendary", 1_500_000.0, 0.0, 1_500_000, demand = "3/10"),
            CatalogItem("love", "Love", GameId.BFV, "Legendary", 1_500_000.0, 0.0, 1_300_000, demand = "3/10"),
            CatalogItem("magma", "Magma", GameId.BFV, "Rare", 1_150_000.0, 0.0, 960_000, demand = "7/10"),
            CatalogItem("quake", "Quake", GameId.BFV, "Legendary", 1_000_000.0, 0.0, 1_000_000, demand = "3/10"),
            CatalogItem("diamond", "Diamond", GameId.BFV, "Uncommon", 1_000_000.0, 0.0, 600_000, demand = "3/10"),
        )
        GameId.MM2 -> listOf(
            CatalogItem("gingerscope", "Gingerscope", GameId.MM2, "Ancient", 17_000.0, valueLow = 14_000.0, valueHigh = 18_000.0, demand = "6/10"),
            CatalogItem("travelers-axe", "Traveler's Axe", GameId.MM2, "Ancient", 6_580.0, valueLow = 6_000.0, valueHigh = 7_100.0, demand = "7/10"),
            CatalogItem("celestial", "Celestial", GameId.MM2, "Ancient", 1_980.0, valueLow = 1_900.0, valueHigh = 2_200.0, demand = "5/10"),
            CatalogItem("xenoknife", "Xenoknife", GameId.MM2, "Godly", 400.0, valueLow = 340.0, valueHigh = 430.0, demand = "5/10"),
            CatalogItem("xenoshot", "Xenoshot", GameId.MM2, "Godly", 400.0, valueLow = 350.0, valueHigh = 430.0, demand = "4/10"),
            CatalogItem("harvester", "Harvester", GameId.MM2, "Ancient", 343.0, valueLow = 270.0, valueHigh = 343.0, demand = "3/10"),
            CatalogItem("icebreaker", "Icebreaker", GameId.MM2, "Ancient", 64.0, valueLow = 58.0, valueHigh = 70.0, demand = "1/10"),
            CatalogItem("elderwood-scythe", "Elderwood Scythe", GameId.MM2, "Ancient", 35.0, valueLow = 32.0, valueHigh = 38.0, demand = "1/10"),
            CatalogItem("palms-gun", "Palms (Gun)", GameId.MM2, "Legendary", 0.37),
            CatalogItem("palms-knife", "Palms (Knife)", GameId.MM2, "Legendary", 0.25, valueLow = 0.17, valueHigh = 0.33, demand = "1/10"),
            CatalogItem("bubbles", "Bubbles", GameId.MM2, "Legendary", 0.25, valueLow = 0.17, valueHigh = 0.32, demand = "2/10"),
            CatalogItem("viper", "Viper", GameId.MM2, "Legendary", 0.11),
            CatalogItem("rune", "Rune", GameId.MM2, "Legendary", 0.11),
            CatalogItem("elite", "Elite", GameId.MM2, "Legendary", 0.08),
            CatalogItem("robot", "Robot", GameId.MM2, "Rare", 0.06),
            CatalogItem("spring", "Spring", GameId.MM2, "Rare", 0.06, valueLow = 0.04, valueHigh = 0.07, demand = "1/10"),
            CatalogItem("painted-gun", "Painted (Gun)", GameId.MM2, "Uncommon", 0.02),
            CatalogItem("graffiti", "Graffiti", GameId.MM2, "Uncommon", 0.0036),
        )
        GameId.ADOPTME -> listOf(
            CatalogItem("bat-dragon", "Bat Dragon", GameId.ADOPTME, "Legendary", 882.75, demand = "6/10", variants = mapOf("FR" to 882.75, "NFR" to 1993.75, "MFR" to 5665.0, "N" to 2117.5, "M" to 6352.5)),
            CatalogItem("shadow-dragon", "Shadow Dragon", GameId.ADOPTME, "Legendary", 618.75, demand = "7/10", variants = mapOf("FR" to 618.75, "NFR" to 1196.25, "MFR" to 2860.0, "N" to 1724.25, "M" to 4812.5)),
            CatalogItem("giraffe", "Giraffe", GameId.ADOPTME, "Legendary", 431.75, demand = "7/10", variants = mapOf("FR" to 431.75, "NFR" to 811.25, "MFR" to 2488.75)),
            CatalogItem("frost-dragon", "Frost Dragon", GameId.ADOPTME, "Legendary", 310.75, demand = "7/10", variants = mapOf("FR" to 310.75, "NFR" to 503.25, "MFR" to 1372.25, "N" to 602.25, "M" to 2409.0)),
            CatalogItem("owl", "Owl", GameId.ADOPTME, "Legendary", 229.075, demand = "6/10", variants = mapOf("FR" to 229.075, "NFR" to 530.75, "MFR" to 1575.75)),
            CatalogItem("parrot", "Parrot", GameId.ADOPTME, "Legendary", 188.375, demand = "7/10", variants = mapOf("FR" to 188.375, "NFR" to 360.25, "MFR" to 899.25)),
            CatalogItem("arctic-fox", "Arctic Fox", GameId.ADOPTME, "Ultra-Rare", 12.2375, variants = mapOf("FR" to 12.2375, "NFR" to 25.355, "MFR" to 82.775)),
            CatalogItem("dog", "Dog", GameId.ADOPTME, "Common", 0.4758, variants = mapOf("FR" to 0.4758, "NFR" to 0.7563, "MR" to 1.0175, "M" to 0.3218)),
            CatalogItem("ox", "Ox", GameId.ADOPTME, "Rare", 0.5528, variants = mapOf("FR" to 0.5528, "NFR" to 1.0945, "MR" to 2.805)),
            CatalogItem("donkey", "Donkey", GameId.ADOPTME, "Uncommon", 0.4923, variants = mapOf("FR" to 0.4923, "NFR" to 0.7783, "MR" to 1.43)),
            CatalogItem("mouse", "Mouse", GameId.ADOPTME, "Common", 0.4758),
            CatalogItem("cracked-egg", "Cracked Egg", GameId.ADOPTME, "Common", 0.0233),
        )
    }
}
