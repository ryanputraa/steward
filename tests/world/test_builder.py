import itertools
import json
import re

import pytest

from steward import builder, rcon


def boxes_cover(parts, box):
    """Every block of box exactly once."""
    seen = set()
    for x1, y1, z1, x2, y2, z2 in parts:
        for p in itertools.product(range(x1, x2 + 1), range(y1, y2 + 1), range(z1, z2 + 1)):
            assert p not in seen, f"{p} twice"
            seen.add(p)
    x1, y1, z1, x2, y2, z2 = box
    return seen == set(itertools.product(range(x1, x2 + 1), range(y1, y2 + 1), range(z1, z2 + 1)))


@pytest.mark.parametrize("box,limit", [((0, 0, 0, 9, 9, 9), 100), ((0, 0, 0, 4, 30, 30), 50),
                                       ((-5, -3, 2, 7, 60, 3), 20), ((0, 0, 0, 0, 0, 0), 1),
                                       ((0, 0, 0, 3, 3, 3), 1000)])
def test_slices_cover_exactly_within_limit(box, limit):
    parts = list(builder.slices(*box, limit=limit))
    assert all((p[3] - p[0] + 1) * (p[4] - p[1] + 1) * (p[5] - p[2] + 1) <= limit for p in parts)
    assert boxes_cover(parts, box)


def test_real_limit_slices():
    box = (0, -64, 0, 99, 319, 99)               # 3.84 million blocks
    parts = list(builder.slices(*box))
    assert all((p[3] - p[0] + 1) * (p[4] - p[1] + 1) * (p[5] - p[2] + 1) <= builder.LIMIT for p in parts)
    assert sum((p[3] - p[0] + 1) * (p[4] - p[1] + 1) * (p[5] - p[2] + 1) for p in parts) == 100 * 384 * 100


@pytest.mark.parametrize("box", [(0, 0, 0, 5, 5, 5), (0, 0, 0, 1, 4, 6), (0, 0, 0, 7, 0, 3), (2, 2, 2, 3, 3, 3)])
def test_shell_is_the_outside(box):
    x1, y1, z1, x2, y2, z2 = box
    want = {p for p in itertools.product(range(x1, x2 + 1), range(y1, y2 + 1), range(z1, z2 + 1))
            if p[0] in (x1, x2) or p[1] in (y1, y2) or p[2] in (z1, z2)}
    got, n = set(), 0
    for b in builder.shell(*box):
        pts = set(itertools.product(range(b[0], b[3] + 1), range(b[1], b[4] + 1), range(b[2], b[5] + 1)))
        assert not pts & got
        got |= pts
    assert got == want


def test_big_hollow_fill_is_split():
    op = {"fill": [0, 0, 0, 9, 9, 9], "block": "minecraft:glass", "mode": "hollow"}
    cmds = builder.fill_commands("minecraft:overworld", op, limit=50)
    glass = [c for c in cmds if "minecraft:glass" in c]
    air = [c for c in cmds if "minecraft:air" in c]
    assert glass and air
    for c in cmds:
        x1, y1, z1, x2, y2, z2 = map(int, re.findall(r"fill (\S+) (\S+) (\S+) (\S+) (\S+) (\S+)", c)[0])
        assert (x2 - x1 + 1) * (y2 - y1 + 1) * (z2 - z1 + 1) <= 50
    small = builder.fill_commands("minecraft:overworld", dict(op, fill=[0, 0, 0, 2, 2, 2]))
    assert small == ["execute in minecraft:overworld run fill 0 0 0 2 2 2 minecraft:glass hollow"]


def test_parse_plan():
    p = builder.parse_plan({"name": "wall", "dimension": "the_nether", "ops": [
        {"fill": [5, 70, 5, 0, 64, 0], "block": "minecraft:stone"},
        {"set": [10, 80, 10], "block": "minecraft:lantern[hanging=true]"},
        {"cmd": "/say hi"}]})
    assert p["dimension"] == "minecraft:the_nether"
    assert p["ops"][0]["fill"] == [0, 64, 0, 5, 70, 5] and p["ops"][0]["mode"] == "replace"
    assert p["ops"][2] == {"cmd": "say hi"}
    assert p["box"] == (0, 64, 0, 10, 80, 10) and p["volume"] == 11 * 17 * 11
    assert builder.parse_plan(json.dumps({"ops": [{"cmd": "say x"}]}))["box"] is None


@pytest.mark.parametrize("plan,msg", [
    ({}, "no \"ops\""),
    ({"ops": [{"fill": [0, 0, 0, 1, 1], "block": "minecraft:stone"}]}, "needs 6 numbers"),
    ({"ops": [{"fill": [0, 0, 0, 1, 1, 1.5], "block": "minecraft:stone"}]}, "whole numbers"),
    ({"ops": [{"set": [0, 0, 0]}]}, "needs a block"),
    ({"ops": [{"set": [0, 0, 0], "fill": [0, 0, 0, 1, 1, 1], "block": "a"}]}, "exactly one"),
    ({"ops": [{"fill": [0, 0, 0, 1, 1, 1], "block": "minecraft:stone", "mode": "destroy"}]}, "mode must be"),
    ({"ops": [{"fill": [0, 0, 0, 2000, 10, 200], "block": "minecraft:stone"}]}, "split it"),
    ({"ops": [{"cmd": "say " + "x" * 2000}]}, "too long"),
    ({"dimension": "bad dim!", "ops": [{"cmd": "say"}]}, "isn't a dimension"),
])
def test_parse_plan_errors(plan, msg):
    with pytest.raises(builder.PlanError) as e:
        builder.parse_plan(plan)
    assert msg in str(e.value)


class FakeServer:
    def __init__(self, border="59999968", forced=()):
        self.border, self.forced, self.sent, self.logged = border, set(forced), [], []

    def answer(self, c):
        if "worldborder get" in c:
            return f"The world border is currently {self.border} block(s) wide"
        if " if loaded " in c:
            return "Test passed"
        if "forceload query" in c:
            x, z = map(int, c.split()[-2:])
            return (f"Chunk at [{x >> 4}, {z >> 4}] in minecraft:overworld is marked for force loading"
                    if (x >> 4, z >> 4) in self.forced else f"Chunk at [{x >> 4}, {z >> 4}] is not marked for force loading")
        if " clone " in c:
            return "Successfully cloned 12 block(s)"
        if " fill " in c:
            return "Successfully filled 8 block(s)"
        if " setblock " in c:
            return "Changed the block at 1, 2, 3"
        if " forceload " in c:
            return "Marked chunks for force loading"
        return "ok"

    def run_many(self, cmds, inst=None, log=False):
        for c in cmds:
            assert len(c.encode()) <= rcon.MAX_BYTES
        self.sent += list(cmds)
        if log:
            self.logged += list(cmds)
        return [self.answer(c) for c in cmds]


@pytest.fixture
def server(monkeypatch, inst):
    s = FakeServer()
    monkeypatch.setattr(rcon, "run_many", s.run_many)
    return s


def test_storage_inside_or_beyond_the_border(inst, monkeypatch):
    for width, inside in (("59999968", True), ("2000000", True), ("10000", False)):
        s = FakeServer(border=width)
        monkeypatch.setattr(rcon, "run_many", s.run_many)
        row = builder.storage_row("minecraft:overworld", inst)
        assert row["inside"] is inside
        if inside:
            half = float(width) / 2
            assert abs(row["z"]) + 4096 <= half - builder.EDGE and row["z"] >= builder.MIN_FAR
            assert abs(row["x0"]) <= half and abs(row["x_max"]) <= half
        else:
            assert row["z"] == builder.FAR


def test_reserve_never_overlaps(inst, server):
    rec = {"store": {}, "builds": []}
    spots = [builder.reserve(rec, "minecraft:overworld", 100, 50, inst) for _ in range(5)]
    assert len(set(spots)) == 5
    xs = sorted(s[0] for s in spots)
    assert all(b - a >= 100 + builder.GAP for a, b in zip(xs, xs[1:]))
    rec["store"]["minecraft:overworld"]["x"] = rec["store"]["minecraft:overworld"]["x_max"] - 10
    nxt = builder.reserve(rec, "minecraft:overworld", 100, 50, inst)
    assert nxt[1] < spots[0][1] - 4096                   # a new row further in
    assert "minecraft:the_nether" not in rec["store"]
    builder.reserve(rec, "minecraft:the_nether", 10, 10, inst)
    assert "minecraft:the_nether" in rec["store"]


def test_apply_and_undo(inst, server, capsys):
    server.forced = {(0, 0)}
    plan = {"name": "hut", "ops": [{"fill": [0, 64, 0, 4, 68, 4], "block": "minecraft:oak_planks", "mode": "hollow"},
                                   {"set": [2, 65, 0], "block": "minecraft:oak_door"}, {"cmd": "say built"}]}
    assert builder.apply(plan, inst) == 0
    out = capsys.readouterr().out
    assert out.startswith("Build 1 (hut) done:") and "steward build undo 1" in out
    sent = server.sent
    first_clone = next(i for i, c in enumerate(sent) if " clone " in c)
    first_fill = next(i for i, c in enumerate(sent) if " fill " in c)
    assert first_clone < first_fill                      # the undo copy is made before anything changes
    clone = sent[first_clone]
    assert clone.startswith("execute in minecraft:overworld run clone 0 64 0 4 68 4 ")
    adds = [c for c in sent if "forceload add" in c]
    removes = [c for c in sent if "forceload remove" in c]
    assert len(removes) == 2
    assert adds[-1] == "execute in minecraft:overworld run forceload add 0 0"     # forced before: forced again
    assert all(c in server.logged for c in sent if " fill " in c or " clone " in c or " setblock " in c)
    rec = builder.load_record(inst)
    b = rec["builds"][0]
    assert b["box"] == [0, 64, 0, 4, 68, 4] and b["done"] and not b["undone"]
    store = b["store"]
    assert store[1] == 64 and abs(store[0]) < 30_000_000 and abs(store[2]) < 30_000_000

    server.sent.clear()
    assert builder.undo(None, inst) == 0
    back = [c for c in server.sent if " clone " in c]
    assert back == [f"execute in minecraft:overworld run clone {store[0]} 64 {store[2]} {store[0] + 4} 68 "
                    f"{store[2] + 4} 0 64 0 replace force"]
    assert builder.load_record(inst)["builds"][0]["undone"]
    assert builder.undo(None, inst) == 1


def test_apply_refuses_without_undo_copy(inst, server, capsys, monkeypatch):
    real = server.answer
    monkeypatch.setattr(server, "answer", lambda c: "That position is not loaded" if " clone " in c else real(c))
    assert builder.apply({"ops": [{"set": [0, 64, 0], "block": "minecraft:stone"}]}, inst) == 1
    assert "nothing was built" in capsys.readouterr().out
    assert not any(" setblock " in c for c in server.sent)
    assert any("forceload remove" in c for c in server.sent)


def test_check_command(inst, tmp_path, capsys):
    p = tmp_path / "plan.json"
    p.write_text(json.dumps({"name": "big", "ops": [{"fill": [0, 0, 0, 99, 99, 9], "block": "minecraft:stone"}]}))
    assert builder.main(["check", str(p)]) == 0
    out = capsys.readouterr().out
    assert "100x100x10 (100,000 blocks)" in out and "4 fill command(s)" in out
