import json
import os

from nbtwriter import Byte, Float, Short, write_dat
from steward import rcon
from steward.world import mc, players

UUID = "0f0e0d0c-0000-1111-2222-333344445555"


def make_player(inst):
    with open(inst.path("usercache.json"), "w", encoding="utf-8") as f:
        json.dump([{"name": "Alex", "uuid": UUID, "expiresOn": "x"}, {"name": "Ghost", "uuid": "no-save"}], f)
    write_dat(os.path.join(inst.world_dir, "playerdata", UUID + ".dat"), {
        "Pos": [10.5, 70.0, -20.3], "Dimension": "minecraft:the_nether", "Health": Float(18.0), "foodLevel": 17,
        "XpLevel": 12, "SpawnX": 1, "SpawnY": 64, "SpawnZ": 2,
        "Inventory": [{"Slot": Byte(0), "id": "minecraft:diamond_pickaxe", "count": 1,
                       "components": {"minecraft:enchantments": {"levels": {"minecraft:efficiency": 5}}}},
                      {"Slot": Byte(5), "id": "minecraft:torch", "count": 32}],
        "EnderItems": [{"Slot": Byte(0), "id": "minecraft:emerald", "count": 3}],
    })
    os.makedirs(os.path.join(inst.world_dir, "stats"), exist_ok=True)
    with open(os.path.join(inst.world_dir, "stats", UUID + ".json"), "w") as f:
        json.dump({"stats": {"minecraft:custom": {"minecraft:play_time": 144000, "minecraft:deaths": 3},
                             "minecraft:mined": {"minecraft:stone": 500, "minecraft:diamond_ore": 4}}}, f)


def out_of(capsys, fn, *a, **kw):
    capsys.readouterr()
    fn(*a, **kw)
    return capsys.readouterr().out


def test_players_offline(inst, capsys, monkeypatch):
    make_player(inst)
    monkeypatch.setattr(players, "online", lambda inst=None: set())
    assert set(players.everyone(inst)) == {"alex"}
    out = out_of(capsys, players.cmd_list, inst)
    assert "- Alex: last seen just now; 2.0 h played; logged out at 10 70 -21 in the the_nether; 3 deaths" in out
    out = out_of(capsys, players.cmd_info, "alex", inst)
    assert "Respawn point (bed or anchor): 1 64 2" in out and "Health 18/20, food 17/20, XP level 12" in out
    assert "Mined most: 500 Stone, 4 Diamond Ore" in out
    out = out_of(capsys, players.cmd_inv, "Alex", True, inst)
    assert "[slot 0] 1 Diamond Pickaxe (enchanted: efficiency 5)" in out and "3 Emerald" in out
    out = out_of(capsys, players.cmd_stats, "Alex", "diamond", inst)
    assert "mined: Diamond Ore 4" in out
    assert players.main(["info", "Nobody"]) == 1


DATA = {
    "Pos": "Alex has the following entity data: [100.5d, 64.0d, -3.7d]",
    "Dimension": 'Alex has the following entity data: "minecraft:overworld"',
    "Rotation": "Alex has the following entity data: [95.0f, 10.0f]",
    "SelectedItemSlot": "Alex has the following entity data: 1",
    "Inventory": ('Alex has the following entity data: [{Slot: 0b, id: "minecraft:bread", count: 12}, '
                  '{Slot: 1b, id: "minecraft:iron_sword", count: 1, components: {"minecraft:damage": 7, '
                  '"minecraft:custom_name": \'{"text":"Stabby"}\'}}, {Slot: 103b, id: "minecraft:iron_helmet", count: 1}]'),
    "SelectedItem": "Found no elements matching SelectedItem",
    "equipment": "Found no elements matching equipment",
    "EnderItems": 'Alex has the following entity data: [{Slot: 0b, id: "minecraft:emerald", count: 3}]',
}


def fake_rcon(monkeypatch, online=True):
    sent = []

    def run_many(cmds, inst=None, log=False):
        sent.extend(cmds)
        out = []
        for c in cmds:
            path = c.split()[-1]
            out.append(DATA.get(path, "") if online else "No entity was found")
        return out
    monkeypatch.setattr(rcon, "run_many", run_many)
    monkeypatch.setattr(rcon, "run", lambda c, inst=None, log=False: run_many([c])[0])
    return sent


def test_mc_live(inst, monkeypatch):
    sent = fake_rcon(monkeypatch)
    assert mc.data("Alex", "Pos") == [100.5, 64.0, -3.7]
    assert mc.cmd_where("Alex") == "Alex is in minecraft:overworld at 100 64 -4, facing west (-X) (yaw 95, pitch 10)"
    inv = mc.cmd_inv("Alex", ender=True)
    assert "[hotbar 1] 1 x minecraft:iron_sword (named Stabby; damage 7)" in inv
    assert "[helmet 103]" in inv and "[ender chest 0] 3 x minecraft:emerald" in inv
    assert mc.cmd_held("Alex") == "Alex holds 1 x minecraft:iron_sword (named Stabby; damage 7)"
    ctx = mc.player_context("Alex")
    assert ctx.startswith("Alex is in minecraft:overworld at 100 64 -4")
    assert "Holding: 1 x minecraft:iron_sword" in ctx
    assert "Inventory (2 of 36 slots used): 12 minecraft:bread, 1 minecraft:iron_sword." in ctx
    assert all(c.startswith("data get entity Alex ") for c in sent)


def test_mc_offline_and_failures(inst, monkeypatch):
    fake_rcon(monkeypatch, online=False)
    assert mc.cmd_where("Alex") == "Alex isn't online."
    assert mc.player_context("Alex") == ""

    def broken(*a, **kw):
        raise rcon.RconError("RCON is not enabled")
    monkeypatch.setattr(rcon, "run_many", broken)
    assert mc.player_context("Alex") == ""
    assert mc.main(["where", "Alex"]) == 1
