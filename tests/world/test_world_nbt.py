import os
from array import array

import pytest

from nbtwriter import Byte, Float, List, Long, Short, dumps, write_dat, write_region
from steward.world import nbt


SAMPLE = {
    "b": Byte(-3), "s": Short(1234), "i": 70000, "l": Long(-(1 << 40)), "f": Float(1.5), "d": 2.25,
    "bytes": b"\x01\x02\xff", "str": "héllo", "ints": array("i", [1, -2, 3]), "longs": array("q", [1 << 50, -7]),
    "list": List([1, 2, 3]), "empty": List([], kind=0), "strings": ["a", "b"],
    "nested": {"deep": {"x": 1, "y": [{"id": "minecraft:stone", "count": 2}]}},
    "after": "end",
}


def test_round_trip_every_tag():
    got = nbt.parse(dumps(SAMPLE))
    assert got["b"] == -3 and got["s"] == 1234 and got["i"] == 70000 and got["l"] == -(1 << 40)
    assert got["f"] == 1.5 and got["d"] == 2.25
    assert got["bytes"] == b"\x01\x02\xff" and got["str"] == "héllo"
    assert list(got["ints"]) == [1, -2, 3] and list(got["longs"]) == [1 << 50, -7]
    assert got["list"] == [1, 2, 3] and got["empty"] == [] and got["strings"] == ["a", "b"]
    assert got["nested"]["deep"]["y"][0]["count"] == 2
    assert got["after"] == "end"


def test_keep_skips_everything_else():
    got = nbt.parse(dumps(SAMPLE), {"after", "i"})
    assert got == {"after": "end", "i": 70000}


def test_nested_keep():
    root = {"Level": {"TileEntities": [{"id": "minecraft:chest", "x": 1, "y": 2, "z": 3}], "Sections": [1, 2],
                      "InhabitedTime": Long(5)}, "DataVersion": 1343}
    got = nbt.parse(dumps(root), {"Level": {"TileEntities": None, "InhabitedTime": None}})
    assert got == {"Level": {"TileEntities": [{"id": "minecraft:chest", "x": 1, "y": 2, "z": 3}], "InhabitedTime": 5}}


def test_read_gzipped_dat(tmp_path):
    p = str(tmp_path / "p.dat")
    write_dat(p, {"Pos": [1.5, 64.0, -2.5], "Dimension": "minecraft:overworld"})
    d = nbt.read_file(p, {"Pos"})
    assert d == {"Pos": [1.5, 64.0, -2.5]}


def test_region_file(tmp_path):
    p = str(tmp_path / "r.0.0.mca")
    write_region(p, {(1, 2): {"xPos": 1, "zPos": 2, "big": b"x" * 10000}, (31, 31): {"xPos": 31}}, timestamp=42)
    head = nbt.region_header(p)
    assert len(head) == 1024
    assert head[2 * 32 + 1][0] > 0 and head[2 * 32 + 1][2] == 42
    assert head[0][0] == 0
    assert nbt.read_chunk(p, 2 * 32 + 1, {"zPos"}) == {"zPos": 2}
    assert nbt.read_chunk(p, 1023)["xPos"] == 31
    assert nbt.read_chunk(p, 0) is None


def test_snbt_data_get_output():
    text = ('[{Slot: 0b, id: "minecraft:diamond_sword", count: 1, components: {"minecraft:damage": 5, '
            '"minecraft:custom_name": \'{"text":"Bob\\\'s"}\'}}, {Slot: 103b, id: "minecraft:iron_helmet", count: 1}]')
    got = nbt.snbt(text)
    assert got[0]["Slot"] == 0 and got[0]["components"]["minecraft:damage"] == 5
    assert got[0]["components"]["minecraft:custom_name"] == '{"text":"Bob\'s"}'
    assert got[1]["Slot"] == 103
    assert nbt.snbt("[0.5d, 64.0d, -3.25d]") == [0.5, 64.0, -3.25]
    assert nbt.snbt("[I; 1, -2, 3]") == [1, -2, 3]
    assert nbt.snbt('"minecraft:the_nether"') == "minecraft:the_nether"
    assert nbt.snbt("{a: 1.0E-5f, b: true, c: 3L}") == {"a": 1e-5, "b": True, "c": 3}


def test_snbt_ftb_file_without_commas():
    text = """{
        chunks: {
            "minecraft:overworld": [
                { x: 10, z: -3, time: 1700000000000L }
                { x: 11, z: -3, force_loaded: 1L }
            ]
        }
    }"""
    got = nbt.snbt(text)
    assert got["chunks"]["minecraft:overworld"][1] == {"x": 11, "z": -3, "force_loaded": 1}
