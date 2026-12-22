import os

from steward import server
from steward.control import scheduler as sched_mod
from steward.control.scheduler import Scheduler

S = {"backup_every_min": 60, "backup_when_empty": False}


def test_backup_rules(home):
    s = Scheduler(home.inst)
    s.state = {"last_backup": None}
    assert not s.backup_wanted(0, S, running=False)              # nothing changes while it's down
    assert s.backup_wanted(0, S, running=True)                   # never backed up: make one
    s.state = {"last_backup": 1000.0, "last_seen_online": 500.0}
    s.players = []
    assert not s.backup_wanted(1000 + 30 * 60, S, True)          # not due yet
    assert not s.backup_wanted(1000 + 61 * 60, S, True)          # nobody on since the last backup
    assert s.backup_wanted(1000 + 61 * 60, dict(S, backup_when_empty=True), True)
    s.state["last_seen_online"] = 2000.0                         # someone was on after it
    assert s.backup_wanted(1000 + 61 * 60, S, True)
    s.players = ["Alex"]
    s.state["last_seen_online"] = 500.0
    assert s.backup_wanted(1000 + 61 * 60, S, True)


def test_world_index_and_knowledge_run_in_the_background(home, monkeypatch):
    spawned = []
    s = Scheduler(home.inst, spawn=lambda job, args, log: spawned.append((job, args)) or 0)
    monkeypatch.setattr(server, "find", lambda inst=None: None)
    os.makedirs(home.inst.world_dir, exist_ok=True)
    os.makedirs(home.inst.mods_dir, exist_ok=True)
    open(os.path.join(home.inst.mods_dir, "a.jar"), "wb").write(b"a")
    s.state["mods_hash"] = "something else"
    s.tick(now=1000.0)
    assert ("world", ["world", "index", "--quiet"]) in spawned
    assert ("knowledge", ["knowledge", "build"]) in spawned
    spawned.clear()
    s.tick(now=1000.0 + sched_mod.MODS_EVERY + 1)
    assert spawned == []                                          # the mods didn't change
    open(os.path.join(home.inst.mods_dir, "b.jar"), "wb").write(b"b")
    s.tick(now=1000.0 + 2 * sched_mod.MODS_EVERY + 2)
    assert spawned == [("knowledge", ["knowledge", "build"])]
