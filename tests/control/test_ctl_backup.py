import json
import os
import time

import pytest
from fake_rcon import FakeRconServer

from steward import server
from steward.control import backup


def make_server_files(home):
    s = home.server
    (s / "world" / "region").mkdir(parents=True)
    (s / "world" / "level.dat").write_bytes(b"level" * 50)
    (s / "world" / "region" / "r.0.0.mca").write_bytes(b"\1" * 4096)
    (s / "world" / "session.lock").write_bytes(b"x")
    (s / "config").mkdir()
    (s / "config" / "mod.toml").write_text("a = 1\n")
    (s / "logs").mkdir()
    (s / "logs" / "latest.log").write_text("log\n")
    (s / "mods").mkdir()
    (s / "mods" / "coolmod.jar").write_bytes(b"jar")
    (s / "server.jar").write_bytes(b"jar")
    (s / ".steward_trash").mkdir()
    (s / ".steward_trash" / "old.txt").write_text("trash")


def snap(home, bid, *rel):
    return os.path.join(home.inst.backups_dir, bid, "files", *rel)


def test_incremental_backup_hard_links_unchanged_files(home):
    make_server_files(home)
    b1 = backup.backup(home.inst, "first")
    assert os.path.exists(snap(home, b1, "world", "level.dat"))
    assert os.path.exists(snap(home, b1, "config", "mod.toml"))
    assert os.path.exists(snap(home, b1, "server.properties"))
    for skipped in (("logs",), ("mods",), ("server.jar",), (".steward_trash",), ("world", "session.lock")):
        assert not os.path.exists(snap(home, b1, *skipped))
    (home.server / "world" / "level.dat").write_bytes(b"changed" * 60)
    b2 = backup.backup(home.inst, "second")
    assert b2 != b1
    region = ("world", "region", "r.0.0.mca")
    same = os.stat(snap(home, b1, *region)), os.stat(snap(home, b2, *region))
    assert same[0].st_ino == same[1].st_ino                    # unchanged: hard link
    a, b = os.stat(snap(home, b1, "world", "level.dat")), os.stat(snap(home, b2, "world", "level.dat"))
    assert a.st_ino != b.st_ino                                # changed: a fresh copy
    rows = backup.list_backups(home.inst)
    assert [r["id"] for r in rows] == [b2, b1]
    assert rows[0]["size_bytes"] == len(b"changed" * 60)       # only the changed file takes new space
    assert rows[0]["total_bytes"] > rows[0]["size_bytes"]
    meta = json.load(open(os.path.join(home.inst.backups_dir, b2, "meta.json")))
    assert meta["mods"] == [{"name": "coolmod.jar", "size": 3}]


def test_backup_falls_back_to_copies_without_hard_links(home, monkeypatch):
    make_server_files(home)
    b1 = backup.backup(home.inst)

    def no_links(a, b):
        raise OSError("hard links not supported")
    monkeypatch.setattr(os, "link", no_links)
    b2 = backup.backup(home.inst)
    assert os.stat(snap(home, b1, "world", "level.dat")).st_ino != os.stat(snap(home, b2, "world", "level.dat")).st_ino
    assert open(snap(home, b2, "world", "level.dat"), "rb").read() == b"level" * 50


def test_backup_pauses_saving_while_the_server_runs(home, monkeypatch):
    make_server_files(home)
    srv = FakeRconServer(port=home.port, password="test").start()
    try:
        monkeypatch.setattr(server, "find", lambda inst=None: object())
        backup.backup(home.inst)
        assert srv.commands == ["save-off", "save-all flush", "save-on"]
    finally:
        srv.stop()


def test_restore_refuses_while_running(home, monkeypatch):
    make_server_files(home)
    bid = backup.backup(home.inst)
    monkeypatch.setattr(server, "find", lambda inst=None: object())
    assert "Stop the server first" in backup.restore(bid, home.inst)
    assert (home.server / "world" / "level.dat").read_bytes() == b"level" * 50


def test_restore_puts_the_world_back_and_keeps_the_current_one(home):
    make_server_files(home)
    bid = backup.backup(home.inst)
    (home.server / "world" / "level.dat").write_bytes(b"griefed")
    (home.server / "world" / "new.dat").write_bytes(b"new")
    (home.server / "config" / "mod.toml").write_text("a = 2\n")
    msg = backup.restore(bid, home.inst)
    assert "Restored" in msg
    assert (home.server / "world" / "level.dat").read_bytes() == b"level" * 50
    assert not (home.server / "world" / "new.dat").exists()
    assert (home.server / "config" / "mod.toml").read_text() == "a = 2\n"      # world only by default
    aside = [d for d in os.listdir(home.server / ".steward_trash") if d.startswith("before-restore-")]
    assert len(aside) == 1
    assert (home.server / ".steward_trash" / aside[0] / "world" / "level.dat").read_bytes() == b"griefed"
    backup.restore(bid, home.inst, everything=True)
    assert (home.server / "config" / "mod.toml").read_text() == "a = 1\n"
    assert "no backup" in backup.restore("nope", home.inst).lower()


def test_prune_keeps_newest_three(home):
    make_server_files(home)
    ids = [backup.backup(home.inst) for _ in range(5)]
    old = time.time() - 30 * 86400
    for i, bid in enumerate(ids):
        p = os.path.join(home.inst.backups_dir, bid, "meta.json")
        m = json.load(open(p))
        m["time"] = old + i
        json.dump(m, open(p, "w"))
    dropped = backup.prune(home.inst, keep_days=14)
    assert sorted(dropped) == sorted(ids[:2])
    assert len(backup.list_backups(home.inst)) == 3


def test_make_backup_for_the_panel(home):
    make_server_files(home)
    assert "made" in backup.make_backup("panel", home.inst, wait=True)
    msg = backup.make_backup("panel", home.inst)
    assert "started" in msg.lower() or "already" in msg.lower()
    t = time.time()
    while backup._busy.locked() and time.time() - t < 5:
        time.sleep(0.02)
    assert len(backup.list_backups(home.inst)) == 2


@pytest.mark.parametrize("args", [["list"], ["make", "test"], ["prune"]])
def test_backup_cli(home, args):
    make_server_files(home)
    assert backup.main(args) == 0
