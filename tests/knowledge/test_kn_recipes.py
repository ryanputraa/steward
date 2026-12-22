import json
import os


def test_make_and_uses_from_jars(built):
    from steward.knowledge import recipes as R
    out = R.cmd_make("iron plate")
    assert out.startswith("1 recipe(s) make Iron Plate (widgets:iron_plate)")
    assert "[Widgets pressing] 1 x any Iron Ingot (#c:ingots/iron) -> 1 x Iron Plate" in out
    uses = R.cmd_uses("iron ingot")
    assert "2 recipe(s) use Iron Ingot" in uses                      # both through the c:ingots/iron tag
    assert "Crafting table 1" in uses and "Widgets pressing 1" in uses
    assert "5 x any Iron Ingot (#c:ingots/iron), 1 x Chest -> 1 x Hopper" in uses
    assert "3 x Copper Coil" in R.cmd_make("fabthing:copper_coil")  # the old recipes/ folder name
    assert "Only crafting" in R.cmd_uses("iron ingot", only="crafting")
    assert R.cmd_tag("#c:plates/iron") == "#c:plates/iron: Iron Plate (widgets:iron_plate)"
    assert R.cmd_make("nonsense thing") == "No item called 'nonsense thing'."
    assert R.source()["dump"] is False


def test_dump_wins_over_jars(built):
    server, _ = built
    from steward.knowledge import build, recipes as R
    dumps = server / "steward" / "dumps"
    dumps.mkdir(parents=True)
    (dumps / "recipes.json").write_text(json.dumps({"written": "now", "recipes": [
        {"id": "kubejs:plate_roll", "recipe": {"type": "widgets:rolling", "ingredient": {"item": "minecraft:iron_ingot"},
                                               "result": {"id": "widgets:iron_plate", "count": 2}}}]}))
    (dumps / "item_tags.json").write_text(json.dumps({"c:plates/iron": ["widgets:iron_plate"]}))
    (dumps / "items.json").write_text(json.dumps({"items": ["widgets:iron_plate", "minecraft:iron_ingot"],
                                                  "names": {"widgets:iron_plate": "Iron Sheet"}}))
    out = R.cmd_make("widgets:iron_plate")
    assert "[Widgets rolling] 1 x Iron Ingot -> 2 x Iron Sheet" in out and "pressing" not in out
    assert R.source()["dump"] is True
    assert "the companion mod's dump" in build.status()
    os.remove(dumps / "recipes.json")
    assert "pressing" in R.cmd_make("widgets:iron_plate")            # back to the jars when the dump goes


def test_no_recipes_yet(pack):
    from steward.knowledge import recipes as R
    assert "steward knowledge build" in R.cmd_make("hopper")


def test_parse_sequenced_assembly():
    from steward.knowledge import recipes as R
    rec = {"type": "create:sequenced_assembly", "ingredient": {"item": "create:brass_sheet"},
           "transitional_item": {"id": "create:incomplete_cog"}, "loops": 3,
           "sequence": [{"type": "create:deploying", "ingredients": [{"item": "create:incomplete_cog"},
                                                                     {"item": "create:cogwheel"}]},
                        {"type": "create:pressing", "ingredients": [{"item": "create:incomplete_cog"}]}],
           "results": [{"id": "create:precision_mechanism", "chance": 0.8}]}
    ins, outs, steps = R.parse(rec)
    assert [i[0] for i in ins] == ["create:brass_sheet", "create:cogwheel"]
    assert outs == [("create:precision_mechanism", 1, 0.8)] and steps == ["deploying", "pressing"]
