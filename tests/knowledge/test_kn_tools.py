def test_loot_where_ore_table(built):
    from steward.knowledge import loot
    d = loot.cmd_where("diamond")
    assert d.startswith("Where to find Diamond (minecraft:diamond):") and "- chest: simple dungeon (44%)" in d
    s = loot.cmd_where("brass sprocket")
    assert "workshop (widgets) (50%, 1-3 at a time)" in s
    assert "simple dungeon (chance set by the mod, added by widgets)" in s          # the global loot modifier
    assert "- fishing: fishing treasure (100%)" in loot.cmd_where("iron plate")      # from the world's datapack
    assert "No loot table gives Hopper" in loot.cmd_where("hopper")
    ore = loot.cmd_ore("iron ore")
    assert "10 per chunk, heights y -24 to y 56 (most in the middle); vein size 9; in minecraft:plains" in ore
    assert "minecraft:chests/simple_dungeon (chest):" in loot.cmd_table(["dungeon"])


def test_modinfo(built):
    from steward.knowledge import modinfo
    s = modinfo.cmd_search(["hand", "crank"])
    assert "[Widgets (widgets) > Sprockets]" in s
    mod = modinfo.cmd_mod("widgets")
    assert mod.startswith("# Widgets (widgets)") and "Pages: The Widget Press; Sprockets" in mod
    assert modinfo.cmd_mod("Fab Thing").startswith("# Fab Thing (fabthing)")
    assert "Iron Plate  widgets:iron_plate  (mod: widgets)" in modinfo.cmd_item("iron plate")
    assert modinfo.cmd_mods("copper").startswith("- Fab Thing (fabthing)")
    q = modinfo.cmd_search(["gearbox"], folder="quests")
    assert "Spin Up" in q and "Sprockets" not in q.split("\n")[0]
    # no paragraph has every word: the ranked search gives the closest passages
    near = modinfo.cmd_search(["sprokets", "gearbox", "zeppelin"])
    assert near.startswith("No paragraph has all of") and "Sprocket" in near
    assert modinfo.cmd_search(["sprocket"], mod="nosuchmod") == "No mod called 'nosuchmod'."


def test_lookup(built):
    from steward.knowledge import lookup
    out = lookup.lookup("brass sprocket")
    assert out.startswith("Brass Sprocket: widgets:sprocket (from Widgets)")
    assert "4 x any Iron Plate (#c:plates/iron), 1 x Stick -> 2 x Brass Sprocket" in out
    assert "WHERE IT'S FOUND" in out and "workshop (widgets)" in out
    assert "powered by a hand crank" in out
    amb = lookup.lookup("iron")
    assert amb.startswith("Items matching that:") and "Showing the closest" in amb


def test_quests(built):
    from steward.knowledge import quests
    nxt = quests.cmd_next("alex")
    assert "Quests Alex can do now" in nxt and "Getting Started > Spin Up: 4 x Brass Sprocket" in nxt
    assert "[1/4]" in nxt and "Coiled" not in nxt
    assert "- Main > Getting Started: 1/3" in quests.cmd_progress("Alex")
    q = quests.cmd_quest("Alex", ["coiled"])
    assert "(Alex: locked)" in q and "Needs first: Spin Up (not done)" in q
    assert "- Alex: done" in quests.cmd_who(["iron", "age"])
    assert "Getting Started > Iron Age" in quests.cmd_recent("Alex")
    assert "- Main > Getting Started: 3 quests" == quests.cmd_book()
    assert quests.main(["next", "Nobody"]) == 1


def test_items(built):
    from steward.knowledge import items
    assert items.resolve("Brass Sprocket") == "widgets:sprocket"
    assert items.resolve("minecraft:hopper") == "minecraft:hopper"
    assert items.resolve("minecraft:not_real") is None
    assert items.resolve("no such item") is None
    assert "widgets:sprocket" in items.real_ids()
    assert items.name_of("mymod:fancy_thing") == "Fancy Thing"
    assert items.mod_names()["widgets"] == "Widgets"
    # minecraft first, then the namespace most common among the tag's members, then the shortest
    pool = ["aaa:iron_plate", "unify:iron_plate", "unify:gold_plate", "unify:copper_plate"]
    assert items.prefer(["aaa:iron_plate", "unify:iron_plate"], pool=pool)[0] == "unify:iron_plate"
    assert items.prefer(["unify:x", "minecraft:x"], pool=pool)[0] == "minecraft:x"


def test_cli(built, capsys):
    from steward import cli
    assert cli.main(["recipes", "make", "iron", "plate"]) == 0
    assert "Widgets pressing" in capsys.readouterr().out
    assert cli.main(["lookup"]) == 0
    assert "steward lookup ITEM" in capsys.readouterr().out
    assert cli.main(["knowledge", "status"]) == 0
    assert "Up to date" in capsys.readouterr().out
    for tool in ("modinfo", "loot", "quests", "recipes", "knowledge"):
        cli.main([tool])
        assert "steward " in capsys.readouterr().out


def test_snbt():
    from steward.knowledge import snbt
    d = snbt.parse('{ a: 1L, "b c": [I; 1, 2], d: [{ e: "x\\"y" }], f: \'it\\\'s\' }')
    assert d == {"a": "1L", "b c": ["1", "2"], "d": [{"e": 'x"y'}], "f": "it's"}
