import hashlib
import io
import os
import shutil
import subprocess
import zipfile

import pytest

from steward.sources import decompile, search

TOML = '[[mods]]\nmodId="{mid}"\ndisplayName="{mid}"\nversion="1.0"\n'


def write_jar(path, mid=None, lang=None, extra=None, fabric=None, inner=None):
    with zipfile.ZipFile(path, "w") as z:
        if mid:
            z.writestr("META-INF/neoforge.mods.toml", TOML.format(mid=mid))
        if fabric:
            z.writestr("fabric.mod.json", '{"schemaVersion": 1, "id": "%s"}' % fabric)
        if lang:
            ns, body = lang
            z.writestr(f"assets/{ns}/lang/en_us.json", body)
        for n, body in (extra or {}).items():
            z.writestr(n, body)
        for n, data in (inner or {}).items():
            z.writestr(n, data)


def jar_bytes(**kw):
    buf = io.BytesIO()
    write_jar(buf, **kw)
    return buf.getvalue()


def test_find_mods_tells_content_from_libraries(inst):
    mods = inst.mods_dir
    write_jar(os.path.join(mods, "coolmod-1.2.jar"), mid="coolmod", lang=("coolmod", '{"item.coolmod.gem": "Gem"}'))
    write_jar(os.path.join(mods, "somelib-3.0.jar"), mid="somelib", lang=("somelib", '{"config.somelib.x": "X"}'))
    write_jar(os.path.join(mods, "guidebook.jar"), mid="guides",
              extra={"assets/guides/patchouli_books/main/en_us/entries/a.json": "{}"})
    write_jar(os.path.join(mods, "fabby.jar"), fabric="fabby", lang=("fabby", '{"block.fabby.pipe": "Pipe"}'))
    write_jar(os.path.join(mods, "bundle.jar"), mid="bundle",
              inner={"META-INF/jarjar/inside.jar": jar_bytes(mid="inside", lang=("inside", '{"item.inside.a": "A"}')),
                     "META-INF/jarjar/coolmod.jar": jar_bytes(mid="coolmod")})
    with open(os.path.join(mods, "notes.txt"), "w") as f:
        f.write("not a jar")
    found = {m["id"]: m for m in decompile.find_mods(inst)}
    assert set(found) == {"coolmod", "somelib", "guides", "fabby", "bundle", "inside"}
    assert not found["coolmod"]["library"] and found["coolmod"]["inner"] is None      # its own jar wins
    assert found["somelib"]["library"] and found["bundle"]["library"]
    assert not found["guides"]["library"] and not found["fabby"]["library"]
    assert not found["inside"]["library"] and found["inside"]["inner"] == "META-INF/jarjar/inside.jar"


def test_settings_decide(inst, monkeypatch):
    from steward import config
    assert decompile.allowed(inst)[0]
    config.set_value("knowledge.decompile", "off")
    ok, why = decompile.allowed(config.instance())
    assert not ok and "turned off" in why
    config.set_value("knowledge.decompile", "auto")
    monkeypatch.setattr(decompile.background, "total_gb", lambda: 8.0)
    assert not decompile.allowed(config.instance())[0]
    monkeypatch.setattr(decompile.background, "total_gb", lambda: 32.0)
    assert decompile.allowed(config.instance())[0]


def test_decompiler_download_is_checked(inst):
    data = b"pretend jar"
    good = hashlib.sha1(data).hexdigest()

    def fetch(sha):
        def f(url, timeout=60):
            return (sha + "  cfr-0.152.jar\n").encode() if url.endswith(".sha1") else data
        return f
    with pytest.raises(decompile.Problem):
        decompile.decompiler("cfr", fetch=fetch("0" * 40))
    path = decompile.decompiler("cfr", fetch=fetch(good))
    assert open(path, "rb").read() == data
    assert path.startswith(os.path.join(os.environ["STEWARD_HOME"], "runtime", "decompilers"))
    assert decompile.decompiler("cfr", fetch=None) == path            # cached: no second download


def test_status_and_usage(inst, capsys):
    write_jar(os.path.join(inst.mods_dir, "coolmod.jar"), mid="coolmod", lang=("coolmod", '{"item.coolmod.gem": "G"}'))
    text = decompile.status(inst)
    assert "1 mods in the pack: 1 with content" in text and "0 decompiled" in text
    assert decompile.main([]) == 1
    assert "steward decompile run" in capsys.readouterr().out


def get_decompilers(request, *names):
    """Both decompilers in this test's runtime folder: from pytest's cache when an earlier run downloaded them
    (Maven Central rate-limits repeated downloads), else downloaded and checked now. Skips when offline."""
    cache = str(request.config.cache.mkdir("steward-decompilers"))
    folder = os.path.join(os.environ["STEWARD_HOME"], "runtime", "decompilers")
    os.makedirs(folder, exist_ok=True)
    for name in names:
        group, ver, pattern = decompile.DECOMPILERS[name]
        fname = pattern.format(v=ver)
        if os.path.exists(os.path.join(cache, fname)):
            shutil.copy(os.path.join(cache, fname), os.path.join(folder, fname))
            continue
        try:
            path = decompile.decompiler(name)
        except decompile.Problem as e:
            pytest.skip(f"Maven Central isn't reachable: {e}")
        shutil.copy(path, os.path.join(cache, fname))


@pytest.mark.skipif(not shutil.which("javac") or not shutil.which("java"), reason="needs a JDK")
def test_decompile_a_real_jar(inst, tmp_path, request):
    get_decompilers(request, "vineflower", "cfr")
    src = tmp_path / "src" / "com" / "example"
    src.mkdir(parents=True)
    (src / "Gem.java").write_text("package com.example;\npublic class Gem {\n"
                                  "    public static final int SPARKLE_TICKS = 4242;\n"
                                  "    public int shine(int x) { return x * SPARKLE_TICKS; }\n}\n")
    classes = tmp_path / "classes"
    subprocess.run(["javac", "--release", "17", "-d", str(classes), str(src / "Gem.java")], check=True,
                   capture_output=True)
    with zipfile.ZipFile(os.path.join(inst.mods_dir, "gemmod-1.0.jar"), "w") as z:
        z.write(classes / "com" / "example" / "Gem.class", "com/example/Gem.class")
        z.writestr("META-INF/neoforge.mods.toml", TOML.format(mid="gemmod"))
        z.writestr("assets/gemmod/lang/en_us.json", '{"item.gemmod.gem": "Gem"}')
        z.writestr("data/gemmod/recipe/gem.json", '{"type": "minecraft:crafting_shaped", "sparkle": true}')
    assert decompile.run(inst, quiet=True) == 0
    dest = os.path.join(inst.sources_dir, "gemmod")
    assert os.path.exists(os.path.join(dest, ".done")) and os.path.exists(os.path.join(dest, "tri_files.tsv"))
    out = search.search("SPARKLE_TICKS", inst=inst)
    assert "gemmod/com/example/Gem.java:" in out and "4242" in out
    assert "gemmod/_files/data/gemmod/recipe/gem.json:1:" in search.search('"sparkle"', inst=inst)
    # a second run has nothing to do; a changed jar is done again
    log_before = open(os.path.join(inst.sources_dir, "_progress.log")).read()
    assert decompile.run(inst, quiet=True) == 0
    assert open(os.path.join(inst.sources_dir, "_progress.log")).read() == log_before
    os.utime(os.path.join(inst.mods_dir, "gemmod-1.0.jar"), (1, 1))
    decompile.run(inst, quiet=True)
    assert open(os.path.join(inst.sources_dir, "_progress.log")).read().count("gemmod: indexed") == 2
    os.remove(os.path.join(inst.mods_dir, "gemmod-1.0.jar"))
    decompile.run(inst, quiet=True)
    assert not os.path.exists(dest)


@pytest.mark.skipif(not shutil.which("javac") or not shutil.which("java"), reason="needs a JDK")
def test_cfr_paths(inst, tmp_path, monkeypatch, request):
    """CFR alone (a Java older than 17), and CFR's second pass over a class Vineflower marked as failed."""
    get_decompilers(request, "cfr")
    src = tmp_path / "src" / "net" / "x"
    src.mkdir(parents=True)
    (src / "Tool.java").write_text("package net.x;\npublic class Tool { public int reach() { return 77123; } }\n")
    subprocess.run(["javac", "--release", "17", "-d", str(tmp_path / "c"), str(src / "Tool.java")], check=True,
                   capture_output=True)
    jar = os.path.join(inst.mods_dir, "tool.jar")
    with zipfile.ZipFile(jar, "w") as z:
        z.write(tmp_path / "c" / "net" / "x" / "Tool.class", "net/x/Tool.class")
        z.writestr("META-INF/neoforge.mods.toml", TOML.format(mid="toolmod"))
        z.writestr("assets/toolmod/lang/en_us.json", '{"item.toolmod.tool": "Tool"}')
    java = shutil.which("java")
    monkeypatch.setattr(decompile, "find_java", lambda inst=None: (java, 11))
    assert decompile.run(inst, quiet=True) == 0
    assert "toolmod/net/x/Tool.java:" in search.search("77123", inst=inst)

    dest = str(tmp_path / "second")
    os.makedirs(os.path.join(dest, "net", "x"))
    with open(os.path.join(dest, "net", "x", "Tool.java"), "w") as f:
        f.write("class Tool {\n  // $VF: Couldn't be decompiled\n}\n")
    assert decompile.failed_classes(dest) == ["net.x.Tool"]
    decompile.second_pass("toolmod", jar, dest, java, inst)
    cfr = open(os.path.join(dest, "net", "x", "Tool.cfr.java")).read()
    assert cfr.startswith("// Second decompile, with CFR") and "77123" in cfr
