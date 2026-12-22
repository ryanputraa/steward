import json
import os
import time
import zipfile

from kn_fakepack import FABRIC, make_jar


def kb(*parts):
    return os.path.join(os.environ["STEWARD_HOME"], "data", "main", "knowledge", *parts)


def read(*parts):
    with open(kb(*parts), encoding="utf-8") as f:
        return f.read()


def test_build_writes_everything(built):
    _, s = built
    assert s["mods"] == 3 and s["quest_chapters"] == 1 and s["quests"] == 3
    assert s["jar_recipes"] == 4          # the recipe for a mod that isn't loaded is left out
    assert s["loot_modifiers"] == 1 and s["ore_blocks"] == 1
    mods = read("mods.md")
    assert "- Widgets (widgets) 1.4.2: Adds presses" in mods          # ${file.jarVersion} from the manifest
    assert "- Gear Lib (gearlib) 2.0 [library]" in mods               # bundled in META-INF/jarjar
    assert "- Fab Thing (fabthing) 2.3.4: Coils" in mods              # fabric.mod.json
    widgets = read("mods", "widgets.md")
    assert "### Sprockets" in widgets and "powered by a hand crank" in widgets
    assert "$(" not in widgets and "La presse" not in widgets           # formatting gone, French book skipped
    assert "gearlib-2.0.jar (inside widgets-1.4.2.jar)" in read("mods", "gearlib.md")
    assert "Spins when a crank turns it" in widgets                    # tooltip from the language file
    items = dict(line.split("\t")[:2] for line in read("items.tsv").splitlines())
    assert items["minecraft:hopper"] == "Hopper" and items["widgets:sprocket"] == "Brass Sprocket"
    assert items["fabthing:copper_coil"] == "Copper Coil"
    chunks = [json.loads(x) for x in read("chunks.jsonl").splitlines()]
    assert any(c["src"] == "Widgets (widgets) > guide: Sprockets" for c in chunks)
    assert any(c["src"] == "Quest chapter: Getting Started > Spin Up" and "Brass Sprockets" in c["text"]
               for c in chunks)
    q = read("quests", "getting_started.md")
    assert "## Iron Age" in q and "Rewards: 2 x Diamond" in q and "&a" not in q
    book = json.loads(read("quests.json"))
    assert book[0]["group"] == "Main" and [x["title"] for x in book[0]["quests"]] == ["Iron Age", "Spin Up", "Coiled"]
    assert "Getting Started (1 quests)" in widgets


def test_tags_from_jars(built):
    tags = json.loads(read("item_tags_from_jars.json"))
    assert tags["c:plates/iron"] == ["widgets:iron_plate"]
    # a #tag inside a tag is expanded; an optional entry from a mod that isn't there is dropped
    assert tags["widgets:metal_things"] == ["widgets:iron_plate", "minecraft:copper_ingot"]
    recs = {r["id"] for r in json.loads(read("recipes_from_jars.json"))["recipes"]}
    assert {"minecraft:hopper", "widgets:iron_plate", "widgets:sprocket", "fabthing:copper_coil"} == recs


def test_incremental_rebuild(built):
    server, _ = built
    from steward.knowledge import build
    assert not build.needs_rebuild()
    again = build.build(log=lambda *a: None)
    assert again["jars_read"] == 0                 # everything from the cache
    time.sleep(0.01)
    files = dict(FABRIC)
    files["assets/fabthing/lang/en_us.json"] = {"item.fabthing.copper_coil": "Copper Coil",
                                                "item.fabthing.zapper": "Zapper"}
    make_jar(str(server / "mods" / "fabthing-2.3.4.jar"), files)
    assert build.needs_rebuild()
    third = build.build(log=lambda *a: None)
    assert third["jars_read"] == 1
    assert "fabthing:zapper\tZapper" in read("items.tsv")
    os.remove(server / "mods" / "fabthing-2.3.4.jar")
    assert build.needs_rebuild()
    fourth = build.build(log=lambda *a: None)
    assert fourth["mods"] == 2 and "fabthing" not in read("mods.md")
    assert len(os.listdir(kb(".cache", "jars"))) == 2          # vanilla and widgets; the removed jar is forgotten


def test_quest_book_change_needs_rebuild(built):
    server, _ = built
    from steward.knowledge import build
    time.sleep(0.01)
    (server / "config/ftbquests/quests/lang/en_us.snbt").write_text("{ }")
    assert build.needs_rebuild()


def test_status(built):
    from steward.knowledge import build
    s = build.status()
    assert "3 mods" in s and "from the jars (scripts may change these)" in s and "Up to date" in s


def test_other_loaders_metadata():
    from steward.knowledge import jars

    def entries(files):
        return jars.mod_entries(set(files), lambda n: files[n], "x-1.0.jar")
    quilt = {"quilt.mod.json": json.dumps({"quilt_loader": {"id": "qmod", "version": "1.2", "metadata": {
        "name": "Q Mod", "description": "Quilted.", "contributors": {"Ann": "Owner"}}}}).encode()}
    assert entries(quilt)[0] == {"id": "qmod", "name": "Q Mod", "version": "1.2", "description": "Quilted.",
                                 "url": "", "authors": "Ann"}
    paper = {"plugin.yml": b"name: Essentials\nversion: 2.20\ndescription: Basic commands\nauthor: Team\n"}
    assert entries(paper)[0]["id"] == "essentials" and entries(paper)[0]["version"] == "2.20"
    forge = {"META-INF/mods.toml": b'[[mods]]\nmodId="oldmod"\nversion="${file.jarVersion}"\n'
                                   b'displayName="Old Mod"\n[broken toml', "META-INF/MANIFEST.MF": b""}
    e = entries(forge)[0]
    assert e["id"] == "oldmod" and e["name"] == "Old Mod" and e["version"] == "1.0"   # regex fallback, jar name


def test_legacy_lang_and_bundler_jar(pack, tmp_path):
    from steward.knowledge import jars
    u = jars.extract(["assets/oldmod/lang/en_US.lang"], lambda n: b"item.gizmo.name=Gizmo\n# comment\n",
                     "old.jar", "mod")
    assert u["langs"]["oldmod"] == {"item.gizmo.name": "Gizmo"}
    # a vanilla bundler jar (server.jar) keeps the real server under META-INF/versions
    from kn_fakepack import VANILLA, jar_bytes
    os.remove(pack / "libraries/net/minecraft/server/1.21.1/server-1.21.1-extra.jar")
    with zipfile.ZipFile(pack / "server.jar", "w") as z:
        z.writestr("META-INF/versions/1.21.1/server-1.21.1.jar", jar_bytes(VANILLA))
    from steward.knowledge import common
    path, inner = jars.vanilla_jar(common.active())
    assert path.endswith("server.jar") and inner == "META-INF/versions/1.21.1/server-1.21.1.jar"
    from steward.knowledge import build
    s = build.build(log=lambda *a: None)
    assert "minecraft:hopper\tHopper" in read("items.tsv") and s["jar_recipes"] == 4
