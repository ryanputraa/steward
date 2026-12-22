import json
import os
import time
import zipfile

from steward import config, modpatch, server
from steward.control.watchdog import Watchdog


def make_jar(path, mod_id, version, mixins=True):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("fabric.mod.json", json.dumps({"id": mod_id, "version": version,
                                                  "mixins": [f"{mod_id}.mixins.json"] if mixins else []}))
        if mixins:
            z.writestr(f"{mod_id}.mixins.json", "{}")
        z.writestr(f"com/example/{mod_id}/Main.class", version)
    return str(path)


def setup_mods(home):
    mods = home.inst.mods_dir
    os.makedirs(mods, exist_ok=True)
    make_jar(os.path.join(mods, "coolmod-1.0.jar"), "coolmod", "1.0")
    patched = make_jar(home.tmp / "coolmod-1.0-fixed.jar", "coolmod", "1.0-fixed")
    return mods, patched


def state(home, name):
    return next(p for p in config.instance().cfg["patches"] if p["name"] == name)


def test_stage_apply_and_revert_on_crash(home):
    mods, patched = setup_mods(home)
    msg = modpatch.stage(home.inst, patched, "coolmod-1.0.jar", "coolfix")
    assert "next server start" in msg
    p = state(home, "coolfix")
    assert p["staged"] and "coolmod" in p["ids"] and "coolmod.mixins.json" in p["ids"]
    assert os.path.exists(home.inst.data("patches", "staged", "coolmod-1.0-fixed.jar"))
    assert os.path.exists(os.path.join(mods, "coolmod-1.0.jar"))        # nothing changes until the start

    done = modpatch.apply_pending(home.inst)
    assert done == ["coolmod-1.0.jar -> coolmod-1.0-fixed.jar"]
    assert sorted(os.listdir(mods)) == ["coolmod-1.0-fixed.jar"]
    assert os.path.exists(home.inst.data("patches", "originals", "coolmod-1.0.jar"))
    assert state(home, "coolfix")["state"] == "trial"
    assert modpatch.apply_pending(home.inst) == []                     # nothing left to do

    assert modpatch.on_crash(home.inst, "java.lang.OutOfMemoryError: Java heap space") is None
    msg = modpatch.on_crash(home.inst, "Mixin apply for mod coolmod failed coolmod.mixins.json: "
                                       "org.spongepowered.asm.mixin.injection.throwables.InvalidInjectionException")
    assert "coolfix" in msg and "coolmod-1.0.jar" in msg
    assert sorted(os.listdir(mods)) == ["coolmod-1.0.jar"]
    assert state(home, "coolfix")["state"] == "reverted"
    assert modpatch.on_crash(home.inst, "coolmod again") is None       # nothing on trial any more


def test_mixin_failure_naming_nothing_still_reverts_a_trial_patch(home):
    mods, patched = setup_mods(home)
    modpatch.stage(home.inst, patched, "coolmod-1.0.jar", "coolfix")
    modpatch.apply_pending(home.inst)
    msg = modpatch.on_crash(home.inst, "Caused by: org.spongepowered.asm.mixin.transformer.throwables."
                                       "MixinTransformerError: An unexpected critical error was encountered")
    assert msg and "mixin failure" in msg


def test_revert_cli_and_kept_after_30_minutes(home, monkeypatch, capsys):
    mods, patched = setup_mods(home)
    modpatch.stage(home.inst, patched, "coolmod-1.0.jar", "coolfix")
    modpatch.apply_pending(home.inst)

    class P:
        def create_time(self):
            return time.time() + 5
    monkeypatch.setattr(server, "find", lambda inst=None: P())
    assert modpatch.confirm_good(home.inst) == []
    assert modpatch.confirm_good(home.inst, now=time.time() + 31 * 60) == ["coolfix"]
    assert state(home, "coolfix")["state"] == "kept"
    # with the server running a revert waits for the next start
    assert "next server start" in modpatch.revert(config.instance(), "coolfix")
    monkeypatch.setattr(server, "find", lambda inst=None: None)
    assert modpatch.apply_pending(config.instance()) == ["reverted coolfix"]
    assert sorted(os.listdir(mods)) == ["coolmod-1.0.jar"]
    assert modpatch.main(["list"]) == 0
    assert "reverted" in capsys.readouterr().out


def test_server_start_applies_and_watchdog_reverts(fake_mc, home):
    """The whole loop: a staged patch goes in at start, the server crashes on it, the watchdog takes it out."""
    mods, patched = setup_mods(home)
    modpatch.stage(home.inst, patched, "coolmod-1.0.jar", "coolfix")
    fake_mc.control(crash_after_s=0.2)
    notes = []
    w = Watchdog(home.inst, notify=lambda k, t: notes.append(t), start=lambda inst: notes.append("restarted"))
    fake_mc.start()
    assert sorted(os.listdir(mods)) == ["coolmod-1.0-fixed.jar"]
    t = time.time()
    while not notes and time.time() - t < 10:
        w.tick()
        time.sleep(0.03)
    assert notes == ["restarted"]
    assert sorted(os.listdir(mods)) == ["coolmod-1.0.jar"]
    assert "coolfix was taken out" in w.events[-1]["text"]
