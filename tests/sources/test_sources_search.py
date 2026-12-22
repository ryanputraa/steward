import os
import random
import re

import pytest

from steward.sources import index as tri, pack, search

FILES = {
    "com/example/buoy/BuoyancyHandler.java": (
        "package com.example.buoy;\n\npublic class BuoyancyHandler {\n"
        "    public static final double RANGE = 12.5;\n"
        "    public static void register(Registry r) {\n        r.add(\"buoyancy\");\n    }\n}\n"),
    "com/example/buoy/Uses.java": "package com.example.buoy;\nclass Uses {\n    double x = BuoyancyHandler.RANGE * 2;\n}\n",
    "com/example/Other.java": "// nothing to see\r\nclass Other { int speedMultiplier = 3; }",
    "com/example/Broken.java": "class Broken {\n   // $VF: Couldn't be decompiled\n}\n",
    "com/example/Broken.cfr.java": "// Second decompile, with CFR\nclass Broken { void ok() {} }\n",
    "mixins.testmod.json": '{"package": "com.example.mixin"}\n',
    "_files/data/testmod/loot_table/chest.json": '{"pools": [{"rolls": 3, "entries": ["minecraft:diamond"]}]}\n',
    "_files/assets/testmod/lang/en_us.json": '{"item.testmod.buoy": "Buoy"}\n',
    "_files/assets/testmod/lang/de_de.json": '{"item.testmod.buoy": "Boje"}\n',
    "assets/testmod/textures/x.png": b"\x89PNG\x00\x00binary",
    "META-INF/MANIFEST.MF": "Manifest-Version: 1.0\n",
}


def make_mod(inst, mid="testmod", files=FILES):
    dest = os.path.join(inst.sources_dir, mid)
    for rel, body in files.items():
        p = os.path.join(dest, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(body if isinstance(body, bytes) else body.encode("utf-8"))
    with open(os.path.join(dest, ".done"), "w") as f:
        f.write("stamp")
    return dest


def test_pack_keeps_text_and_drops_the_rest(inst):
    dest = make_mod(inst)
    assert pack.pack(dest, log=lambda m: None)
    assert sorted(os.listdir(dest)) == [".done", "code.txt", "data.txt", "index.tsv"]
    rows = [line.rstrip("\n").split("\t") for line in open(os.path.join(dest, "index.tsv"), encoding="utf-8")]
    paths = {r[4] for r in rows}
    assert "com/example/buoy/BuoyancyHandler.java" in paths and "mixins.testmod.json" in paths
    assert "_files/data/testmod/loot_table/chest.json" in paths and "_files/assets/testmod/lang/en_us.json" in paths
    assert not any("de_de" in p or "MANIFEST" in p or p.endswith(".png") for p in paths)
    lines = search.read_file("testmod/com/example/Other.java", inst)
    assert lines == ["// nothing to see", "class Other { int speedMultiplier = 3; }"]


def test_index_and_search(inst, capsys):
    dest = make_mod(inst)
    pack.pack(dest, log=lambda m: None)
    assert not tri.fresh(dest)
    n, size = tri.build(dest)
    assert n == 8 and size > 0 and tri.fresh(dest)
    out = search.search("buoyancy")
    first = out.splitlines()[0]
    assert first.startswith("testmod/com/example/buoy/BuoyancyHandler.java:3:public class BuoyancyHandler")
    assert "testmod/com/example/buoy/Uses.java:3:" in out
    assert search.search("speedmultiplier\\s*=\\s*\\d") == \
        "testmod/com/example/Other.java:2:class Other { int speedMultiplier = 3; }"
    assert "loot_table/chest.json:1:" in search.search('"rolls": \\d', mod="testmod")
    assert search.search("zebra crossing") == "No matches."
    assert search.main(["show", "testmod/com/example/buoy/BuoyancyHandler.java:4"]) == 0
    shown = capsys.readouterr().out
    assert "    4     public static final double RANGE = 12.5;" in shown
    assert search.main(["files", "testmod", "buoy"]) == 0
    assert "testmod/com/example/buoy/Uses.java" in capsys.readouterr().out
    assert search.main(["mods"]) == 0
    assert "1 mods decompiled: testmod" in capsys.readouterr().out


def test_required_literals():
    assert search.required("buoyancy") == "buoyancy"
    assert search.required("class .*Furnace") == ("and", ["class ", "furnace"])
    assert search.required("(fo|barbaz)") is None                # "fo" gives no trigram, so any file can match
    assert search.required("(foo|barbaz)") == ("or", ["foo", "barbaz"])
    assert search.required("(fooo|barbaz)qux") == ("and", [("or", ["fooo", "barbaz"]), "qux"])
    assert search.required("a.b") is None
    assert search.required("x{0,3}hello") == "hello"
    assert search.required("[") is None


def test_index_agrees_with_reading_everything(inst):
    """The trigram filter never loses a match: indexed search == plain search, for many patterns."""
    rnd = random.Random(7)
    words = ["energy", "Capacity", "TICKS", "register", "getRange", "fluid_tank", "Buoyancy", "speed", "über",
             "ItemStack", "x", "of", "BlockEntity", "\t", "  "]
    files = {}
    for i in range(60):
        lines = [" ".join(rnd.choice(words) for _ in range(rnd.randint(0, 9))) for _ in range(rnd.randint(1, 30))]
        files[f"com/r/F{i}.java"] = "\n".join(lines) + ("\n" if i % 2 else "")
    dest = make_mod(inst, "randmod", files)
    pack.pack(dest, log=lambda m: None)
    tri.build(dest)
    patterns = ["energy", "Capacity\\s+TICKS", "get(Range|Speed)", "fluid_tank of", "regist.r", "über",
                "BlockEntity$", "^speed", "(energy|speed) x", "ItemStack.*register", "TICKS{1,2}", "nothinghere"]
    for p in patterns:
        rx = re.compile(p, re.IGNORECASE)
        fast, slow = [], []
        search.search_packed("randmod", rx, search.required(p), fast, inst)
        search.search_plain("randmod", rx, slow, inst)
        assert sorted(fast) == sorted(slow), p


def test_unindexed_and_loose_mods_still_search(inst):
    make_mod(inst, "loose", {"a/B.java": "class B { int magicNumber = 42; }\n"})
    dest = make_mod(inst, "packedonly", {"c/D.java": "class D { int magicNumber = 7; }\n"})
    pack.pack(dest, log=lambda m: None)
    out = search.search("magicNumber")
    assert "loose/a/B.java:1:" in out and "packedonly/c/D.java:1:" in out


def test_nothing_decompiled(inst, capsys):
    assert search.main(["search", "x"]) == 1
    assert "No mods are decompiled yet" in capsys.readouterr().out
