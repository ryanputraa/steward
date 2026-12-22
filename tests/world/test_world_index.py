import json
import os

from nbtwriter import Long, pack_states, write_dat, write_region
from steward.world import world


def chest(x, y, z, items):
    return {"id": "minecraft:chest", "x": x, "y": y, "z": z,
            "Items": [{"Slot": i, "id": iid, "count": n} for i, (iid, n) in enumerate(items)]}


def make_world(inst, ts=1000):
    w = inst.world_dir
    region = os.path.join(w, "region", "r.0.0.mca")
    sign = {"id": "minecraft:sign", "x": 20, "y": 70, "z": 5,
            "front_text": {"messages": ['{"text":"Storage"}', '""', '""', '""']}}
    write_region(region, {
        (0, 0): {"DataVersion": 3953, "InhabitedTime": Long(100000),
                 "block_entities": [chest(3, 64, 4, [("minecraft:diamond", 5), ("minecraft:stone", 64)]),
                                    {"id": "minecraft:furnace", "x": 8, "y": 64, "z": 8, "CustomName": '{"text":"Smelty"}'}]},
        (1, 0): {"DataVersion": 3953, "InhabitedTime": Long(0), "block_entities": [sign]},
    }, timestamp=ts)
    # the nether in a modded custom dimension folder, and a pre-1.18 chunk layout
    write_region(os.path.join(w, "DIM-1", "region", "r.-1.0.mca"), {
        (31, 0): {"DataVersion": 2586, "Level": {"InhabitedTime": Long(0), "Sections": [],
                                                 "TileEntities": [chest(-1, 40, 2, [("minecraft:diamond", 2)])]}}},
        timestamp=ts)
    write_region(os.path.join(w, "dimensions", "mymod", "deep", "dark", "region", "r.0.0.mca"), {
        (0, 0): {"block_entities": [chest(1, 1, 1, [("minecraft:gold_ingot", 9)])]}}, timestamp=ts)
    return region


def run(capsys, fn, *a):
    capsys.readouterr()
    fn(*a)
    return capsys.readouterr().out


def test_dimensions(inst):
    make_world(inst)
    dims = world.dimensions(inst)
    assert set(dims) == {"minecraft:overworld", "minecraft:the_nether", "mymod:deep/dark"}
    assert world.dim_id("nether", inst) == "minecraft:the_nether"
    assert world.dim_id("deep/dark", inst) == "mymod:deep/dark"


def test_index_and_queries(inst, capsys):
    make_world(inst)
    out = run(capsys, world.cmd_index, False, 0, inst, 0)
    assert "3 changed chunks" not in out and "block entities indexed" in out
    db = world.connect(inst)
    assert db.execute("SELECT COUNT(*) FROM be").fetchone()[0] == 5
    out = run(capsys, world.cmd_find, ["chest", "--near", "0,0"], inst)
    assert "Chest (minecraft:chest) at 3 64 4 in the overworld" in out
    assert "holds 64 Stone, 5 Diamond" in out
    assert "players spent 1 h here" in out
    out = run(capsys, world.cmd_find, ["Smelty"], inst)
    assert 'named "Smelty"' in out
    out = run(capsys, world.cmd_find, ["storage"], inst)
    assert 'says "Storage"' in out
    out = run(capsys, world.cmd_stored, ["diamond"], inst)
    assert out.startswith("7 Diamond in 2 containers: 5 where players spend time")
    assert "2 in Chest at -1 40 2 in the the_nether" in out
    out = run(capsys, world.cmd_at, ["3", "64", "4"], inst)
    assert "5 Diamond (minecraft:diamond)" in out
    out = run(capsys, world.cmd_around, ["10,10", "--radius", "20"], inst)
    assert "3 block entities" in out and "Stored around there" in out
    out = run(capsys, world.cmd_find, ["chest", "--dim", "deep/dark"], inst)
    assert "1 found" in out and "9 Gold Ingot" in out


def test_index_is_incremental(inst, capsys):
    make_world(inst)
    world.cmd_index(True, 0, inst, 0)
    out = run(capsys, world.cmd_index, False, 0, inst, 0)
    assert out.startswith("0 changed chunks in 0 region files")
    # a chunk saved again with different contents is read again; one deleted leaves the index
    region = os.path.join(inst.world_dir, "region", "r.0.0.mca")
    write_region(region, {(0, 0): {"InhabitedTime": Long(0), "block_entities": []}}, timestamp=2000)
    out = run(capsys, world.cmd_index, False, 0, inst, 0)
    assert out.startswith("1 changed chunks in 1 region files")
    db = world.connect(inst)
    assert db.execute("SELECT COUNT(*) FROM be WHERE dim='minecraft:overworld'").fetchone()[0] == 0
    os.remove(os.path.join(inst.world_dir, "DIM-1", "region", "r.-1.0.mca"))
    world.cmd_index(True, 0, inst, 0)
    assert db.execute("SELECT COUNT(*) FROM be WHERE dim='minecraft:the_nether'").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM chunks WHERE dim='minecraft:the_nether'").fetchone()[0] == 0


def test_index_with_worker_processes(inst, capsys):
    make_world(inst)
    world.cmd_index(True, 2, inst, 0)
    db = world.connect(inst)
    assert db.execute("SELECT COUNT(*) FROM be").fetchone()[0] == 5


def test_needs_index_first(inst, capsys):
    out = run(capsys, world.main, ["find", "chest"])
    assert "hasn't been indexed yet" in out


def test_blocks_scan(inst, capsys):
    indices = [0] * 4096
    # palette index 1 = diamond ore at (x=2, y=5, z=7) of the section; index 2 = deepslate diamond ore once
    indices[(5 << 8) | (7 << 4) | 2] = 1
    indices[(1 << 8) | (1 << 4) | 1] = 2
    section = {"Y": 0,
               "block_states": {"palette": [{"Name": "minecraft:stone"}, {"Name": "minecraft:diamond_ore"},
                                            {"Name": "minecraft:deepslate_diamond_ore"}],
                                "data": pack_states(indices, 4)}}
    air = {"Y": 1, "block_states": {"palette": [{"Name": "minecraft:air"}]}}
    write_region(os.path.join(inst.world_dir, "region", "r.0.0.mca"),
                 {(1, 1): {"DataVersion": 3953, "sections": [section, air]}})
    out = run(capsys, world.cmd_blocks, ["diamond", "ore", "--near", "0,0,0"], inst)
    assert "2 blocks of" in out
    assert "- 18 5 23," in out and "- 17 1 17," in out


def test_blocks_old_spanning_layout():
    # 1.13-1.15: 5 bits per block, values cross long boundaries
    bits = 5
    vals = [(i * 7) % 17 for i in range(4096)]
    big = 0
    for i, v in enumerate(vals):
        big |= v << (i * bits)
    words = [(big >> (64 * k)) & ((1 << 64) - 1) for k in range(4096 * bits // 64)]
    words = [w - (1 << 64) if w >= 1 << 63 else w for w in words]
    pal = [{"Name": f"minecraft:b{i}"} for i in range(17)]
    sec = {"Y": 0, "Palette": pal, "BlockStates": words}
    hits = world.section_hits(sec, lambda n: n == "minecraft:b16", spanning=True)
    want = [(i & 15, i >> 8, (i >> 4) & 15) for i, v in enumerate(vals) if v == 16]
    assert sorted(hits) == sorted(want) and hits


def test_bases_and_waystones(inst, capsys):
    (open(inst.path("usercache.json"), "w")).write(json.dumps([{"name": "Alex", "uuid": "u-1"}]))
    out = run(capsys, world.cmd_bases, inst)
    assert "no FTB Chunks data" in out
    os.makedirs(os.path.join(inst.world_dir, "ftbchunks"))
    with open(os.path.join(inst.world_dir, "ftbchunks", "u-1.snbt"), "w") as f:
        f.write('{\n chunks: {\n  "minecraft:overworld": [\n   { x: 2, z: 3 }\n   { x: 3, z: 3, force_loaded: 1L }\n  ]\n }\n}')
    out = run(capsys, world.cmd_bases, inst)
    assert "Alex: 2 claimed chunks in the overworld" in out and "1 force loaded" in out
    out = run(capsys, world.cmd_waystones, inst)
    assert "no waystones data" in out
    write_dat(os.path.join(inst.world_dir, "data", "waystones.dat"),
              {"data": {"Waystones": [{"NameV2": '{"text":"Home"}', "BlockPos": [1, 2, 3],
                                       "World": "minecraft:overworld", "OwnerUsername": "Alex",
                                       "Type": "waystones:waystone", "Origin": "PLAYER"}]}})
    out = run(capsys, world.cmd_waystones, inst)
    assert "Home: 1 2 3 in the overworld, player waystone, placed by Alex" in out


def test_main_usage(inst, capsys):
    assert world.main([]) == 1
    assert "steward world find" in capsys.readouterr().out
