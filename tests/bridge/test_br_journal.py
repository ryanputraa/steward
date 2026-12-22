"""The change journal: snapshots before and after a run, the diff, undo."""
import os

from steward import journal


def setup_files(server):
    (server / "config").mkdir(exist_ok=True)
    (server / "config" / "a.toml").write_text("a = 1\n")
    (server / "kubejs" / "server_scripts").mkdir(parents=True)
    (server / "kubejs" / "server_scripts" / "x.js").write_text("// x\n")
    (server / "whitelist.json").write_text("[]")
    (server / "world").mkdir()
    (server / "world" / "level.json").write_text("{}")
    (server / "logs").mkdir()
    (server / "logs" / "notes.txt").write_text("log")
    (server / "mods").mkdir()
    (server / "mods" / "m.jar").write_bytes(b"PK\x03\x04")
    (server / "config" / "big.json").write_text("x" * 1_100_000)
    (server / "config" / "bin.cfg").write_bytes(b"\x00\x01binary")


def test_snapshot_tracks_only_text_files(env):
    setup_files(env.server)
    snap = journal.snapshot()
    assert set(snap) == {"config/a.toml", "kubejs/server_scripts/x.js", "whitelist.json", "server.properties",
                         "ops.json"}


def test_run_diff_and_undo(env):
    setup_files(env.server)
    t = journal.begin("public", "Oppy")
    (env.server / "config" / "a.toml").write_text("a = 2\n")
    (env.server / "config" / "new.toml").write_text("n = 1\n")
    os.remove(env.server / "whitelist.json")
    run = journal.finish(t)
    changes = {f["path"]: f["change"] for f in run["files"]}
    assert changes == {"config/a.toml": "modified", "config/new.toml": "added", "whitelist.json": "deleted"}
    assert journal.list_runs()[0]["id"] == run["id"] and run["asker"] == "Oppy" and run["thread"] == "public"
    assert "a = 2" in journal.text_diff(next(f for f in run["files"] if f["path"] == "config/a.toml"))
    msg = journal.undo(run["id"])
    assert "Put back 3 files" in msg
    assert (env.server / "config" / "a.toml").read_text() == "a = 1\n"
    assert (env.server / "whitelist.json").read_text() == "[]"
    assert not (env.server / "config" / "new.toml").exists()
    assert list((env.server / ".steward_trash").rglob("new.toml"))
    assert journal.list_runs()[0]["thread"] == "undo"          # the undo is a run of its own


def test_undo_leaves_files_changed_since(env):
    setup_files(env.server)
    t = journal.begin("panel", "Sam")
    (env.server / "config" / "a.toml").write_text("a = 2\n")
    run = journal.finish(t)
    (env.server / "config" / "a.toml").write_text("a = 3\n")
    msg = journal.undo(run["id"])
    assert "changed again since: config/a.toml" in msg
    assert (env.server / "config" / "a.toml").read_text() == "a = 3\n"


def test_nothing_changed_records_nothing(env):
    setup_files(env.server)
    t = journal.begin("public", "Oppy")
    assert journal.finish(t) is None
    assert journal.list_runs() == []


def test_unchanged_files_are_not_hashed_again(env, monkeypatch):
    setup_files(env.server)
    journal.snapshot()
    hashed = []
    real = journal._hash_file
    monkeypatch.setattr(journal, "_hash_file", lambda p: hashed.append(p) or real(p))
    journal.snapshot()
    assert hashed == []
    (env.server / "config" / "a.toml").write_text("a = 99\n")
    journal.snapshot()
    assert [os.path.basename(p) for p in hashed] == ["a.toml"]


def test_changes_command(env, capsys):
    setup_files(env.server)
    t = journal.begin("public", "Oppy")
    (env.server / "config" / "a.toml").write_text("a = 5\n")
    run = journal.finish(t)
    assert journal.main(["list"]) == 0
    assert run["id"] in capsys.readouterr().out
    assert journal.main(["show", run["id"]]) == 0
    assert "+a = 5" in capsys.readouterr().out
    assert journal.main(["undo", run["id"]]) == 0
    assert "Put back 1 file" in capsys.readouterr().out
