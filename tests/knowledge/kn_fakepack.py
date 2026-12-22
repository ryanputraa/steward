"""The fake pack the knowledge tests build on: a vanilla server jar, a NeoForge mod (with a bundled library, a
Patchouli book, recipes, tags, loot), a Fabric mod and an FTB Quests book (conftest.py adds the player's progress
and a world datapack)."""
import io
import json
import os
import zipfile

PLAYER_UUID = "11111111-2222-3333-4444-555555555555"


def make_jar(path, files):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            if isinstance(data, (dict, list)):
                data = json.dumps(data)
            z.writestr(name, data)


def jar_bytes(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, json.dumps(data) if isinstance(data, (dict, list)) else data)
    return buf.getvalue()


VANILLA = {
    "assets/minecraft/lang/en_us.json": {
        "item.minecraft.iron_ingot": "Iron Ingot", "item.minecraft.stick": "Stick",
        "item.minecraft.diamond": "Diamond", "block.minecraft.hopper": "Hopper", "block.minecraft.chest": "Chest",
        "block.minecraft.iron_ore": "Iron Ore", "block.minecraft.stone": "Stone",
        "item.minecraft.copper_ingot": "Copper Ingot"},
    "data/minecraft/recipe/hopper.json": {
        "type": "minecraft:crafting_shaped", "pattern": ["I I", "ICI", " I "],
        "key": {"I": {"tag": "c:ingots/iron"}, "C": {"item": "minecraft:chest"}},
        "result": {"id": "minecraft:hopper", "count": 1}},
    "data/minecraft/loot_table/chests/simple_dungeon.json": {
        "type": "minecraft:chest",
        "pools": [{"rolls": 2, "entries": [{"type": "minecraft:item", "name": "minecraft:diamond", "weight": 1},
                                           {"type": "minecraft:item", "name": "minecraft:stick", "weight": 3}]}]},
    "data/minecraft/worldgen/configured_feature/ore_iron.json": {
        "type": "minecraft:ore", "config": {"size": 9, "targets": [
            {"target": {"predicate_type": "minecraft:tag_match", "tag": "minecraft:stone_ore_replaceables"},
             "state": {"Name": "minecraft:iron_ore"}}]}},
    "data/minecraft/worldgen/placed_feature/ore_iron_middle.json": {
        "feature": "minecraft:ore_iron", "placement": [
            {"type": "minecraft:count", "count": 10},
            {"type": "minecraft:height_range", "height": {"type": "minecraft:trapezoid",
                                                         "min_inclusive": {"absolute": -24},
                                                         "max_inclusive": {"absolute": 56}}}]},
    "data/minecraft/worldgen/biome/plains.json": {"features": [[], ["minecraft:ore_iron_middle"]]},
}

WIDGETS = {
    "META-INF/MANIFEST.MF": "Manifest-Version: 1.0\nImplementation-Version: 1.4.2\n",
    "META-INF/neoforge.mods.toml": '''modLoader="javafml"
loaderVersion="[4,)"
license="MIT"
issueTrackerURL="https://example.invalid/widgets/issues"
[[mods]]
modId="widgets"
version="${file.jarVersion}"
displayName="Widgets"
authors="Someone"
description=\'\'\'Adds presses, sprockets and other small machines.\'\'\'
''',
    "assets/widgets/lang/en_us.json": {
        "item.widgets.iron_plate": "Iron Plate", "item.widgets.sprocket": "Brass Sprocket",
        "block.widgets.press": "Widget Press",
        "tooltip.widgets.sprocket": "Spins when a crank turns it. Chain several to carry rotation far away.",
        "widgets.misc.short": "ok"},
    "assets/widgets/patchouli_books/manual/en_us/entries/sprockets.json": {
        "name": "Sprockets", "icon": "widgets:sprocket",
        "pages": [{"type": "patchouli:text",
                   "text": "A $(item)Brass Sprocket$() spins when powered by a hand crank. Place it beside a "
                           "gearbox and the crank's rotation reaches every widget press in the chain.$(br2)"
                           "Sprockets never wear out."}]},
    "assets/widgets/patchouli_books/manual/en_us/entries/press.json": {
        "name": "The Widget Press",
        "pages": [{"type": "patchouli:text",
                   "text": "The Widget Press flattens ingots into plates. Feed it iron ingots from a hopper and "
                           "collect iron plates underneath."}]},
    "assets/widgets/patchouli_books/manual/fr_fr/entries/press.json": {
        "name": "La presse", "pages": [{"text": "Ceci ne doit pas apparaître dans le texte anglais du tout."}]},
    "data/widgets/recipe/iron_plate.json": {
        "type": "widgets:pressing", "ingredients": [{"tag": "c:ingots/iron"}],
        "results": [{"id": "widgets:iron_plate", "count": 1}]},
    "data/widgets/recipe/sprocket.json": {
        "type": "minecraft:crafting_shaped", "pattern": [" P ", "PSP", " P "],
        "key": {"P": {"tag": "c:plates/iron"}, "S": {"item": "minecraft:stick"}},
        "result": {"id": "widgets:sprocket", "count": 2}},
    "data/widgets/recipe/compat_gizmo.json": {
        "type": "minecraft:crafting_shapeless", "neoforge:conditions": [
            {"type": "neoforge:mod_loaded", "modid": "missingmod"}],
        "ingredients": [{"item": "widgets:sprocket"}], "result": {"id": "missingmod:gizmo"}},
    "data/c/tags/item/plates/iron.json": {"values": ["widgets:iron_plate"]},
    "data/c/tags/item/ingots/iron.json": {"values": ["minecraft:iron_ingot"]},
    "data/widgets/tags/item/metal_things.json": {
        "values": ["#c:plates/iron", {"id": "othermod:alloy", "required": False}, "minecraft:copper_ingot"]},
    "data/widgets/loot_table/chests/workshop.json": {
        "type": "minecraft:chest",
        "pools": [{"rolls": 1, "entries": [{"type": "minecraft:item", "name": "widgets:sprocket", "weight": 1,
                                            "functions": [{"function": "minecraft:set_count",
                                                           "count": {"min": 1, "max": 3}}]},
                                           {"type": "minecraft:empty", "weight": 1}]}]},
    "data/neoforge/loot_modifiers/global_loot_modifiers.json": {"entries": ["widgets:sprocket_in_dungeons"]},
    "data/widgets/loot_modifiers/sprocket_in_dungeons.json": {
        "type": "widgets:add_item", "conditions": [
            {"condition": "neoforge:loot_table_id", "loot_table_id": "minecraft:chests/simple_dungeon"}],
        "item": "widgets:sprocket"},
    "META-INF/jarjar/gearlib-2.0.jar": jar_bytes({
        "META-INF/neoforge.mods.toml": '[[mods]]\nmodId="gearlib"\nversion="2.0"\ndisplayName="Gear Lib"\n'
                                       'description="Shared gear code."\n'}),
}

# unrelated guide pages, so the passage search has a corpus big enough for its tuned cutoffs
TOPICS = ["farming wheat and carrots", "taming wolves with bones", "brewing potions at a stand",
          "trading with villagers for emeralds", "building a nether portal from obsidian",
          "enchanting tables and bookshelves", "fishing rods and lures", "beacons and their pyramids",
          "minecarts on powered rails", "redstone comparators and repeaters", "elytra and fireworks",
          "shulker boxes in the end city", "copper golems and lightning rods", "sniffer eggs and ancient seeds",
          "armor trims at the smithing table", "bees and honey bottles", "frogs and froglights",
          "goat horns and their sounds", "axolotls in lush caves", "candles and cakes", "bundles of items",
          "maps and cartography tables", "lodestones and compasses", "respawn anchors and glowstone",
          "netherite scraps from ancient debris", "warden and sculk shriekers", "allays and note blocks",
          "camels and desert villages", "trial chambers and vaults", "breeze rods and wind charges"]
for _i, _t in enumerate(TOPICS):
    WIDGETS[f"assets/widgets/patchouli_books/manual/en_us/entries/topic{_i}.json"] = {
        "name": _t.title(), "pages": [{"text": f"This page covers {_t}. Players often ask about {_t} when they "
                                               f"start a new world, so the notes here keep it short and simple."}]}

FABRIC = {
    "fabric.mod.json": {"schemaVersion": 1, "id": "fabthing", "version": "2.3.4", "name": "Fab Thing",
                        "description": "Coils and copper gadgets.", "authors": ["Coiler", {"name": "Helper"}],
                        "contact": {"homepage": "https://example.invalid/fabthing"}},
    "assets/fabthing/lang/en_us.json": {"item.fabthing.copper_coil": "Copper Coil"},
    "data/fabthing/recipes/copper_coil.json": {
        "type": "minecraft:crafting_shapeless", "ingredients": [{"item": "minecraft:copper_ingot"},
                                                                {"item": "minecraft:stick"}],
        "result": {"item": "fabthing:copper_coil", "count": 3}},
}

QUEST_CHAPTER = """{
	default_hide_dependency_lines: false
	filename: "getting_started"
	group: "1A2B3C4D5E6F7A8B"
	id: "0123456789ABCDEF"
	order_index: 0
	quests: [
		{
			id: "1111111111111111"
			tasks: [{ id: "AAAA000000000001", item: { count: 1, id: "minecraft:iron_ingot" }, type: "item" }]
			rewards: [{ id: "BBBB000000000001", item: "minecraft:diamond", count: 2, type: "item" }]
		}
		{
			dependencies: ["1111111111111111"]
			id: "2222222222222222"
			tasks: [{ id: "AAAA000000000002", item: "widgets:sprocket", count: 4L, type: "item" }]
		}
		{
			dependencies: ["2222222222222222"]
			id: "3333333333333333"
			tasks: [{ id: "AAAA000000000003", item: "fabthing:copper_coil", type: "item" }]
		}
	]
}
"""

QUEST_LANG = """{
	chapter.0123456789ABCDEF.title: "Getting Started"
	chapter_group.1A2B3C4D5E6F7A8B.title: "Main"
	quest.1111111111111111.title: "Iron Age"
	quest.1111111111111111.quest_desc: ["Smelt your first iron ingot.", "", "Every machine starts here."]
	quest.2222222222222222.title: "Spin Up"
	quest.2222222222222222.quest_desc: ["Press iron plates and craft &aBrass Sprockets&r for your first gearbox."]
	quest.3333333333333333.title: "Coiled"
}
"""

