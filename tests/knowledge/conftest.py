"""Fixtures for the knowledge tests: a Steward home whose one server holds the fake pack in kn_fakepack."""
import json

import pytest

from kn_fakepack import FABRIC, PLAYER_UUID, QUEST_CHAPTER, QUEST_LANG, VANILLA, WIDGETS, make_jar  # noqa: F401


@pytest.fixture
def pack(tmp_path, monkeypatch):
    """A Steward home with one server holding the fake pack. Returns the server folder."""
    home = tmp_path / "home"
    server = tmp_path / "srv"
    home.mkdir()
    (server / "mods").mkdir(parents=True)
    monkeypatch.setenv("STEWARD_HOME", str(home))
    (home / "steward.json").write_text(json.dumps({"active": "main", "servers": {"main": {
        "dir": str(server), "loader": "neoforge", "mc_version": "1.21.1"}}}))
    (server / "server.properties").write_text("level-name=world\n")
    make_jar(str(server / "libraries/net/minecraft/server/1.21.1/server-1.21.1-extra.jar"), VANILLA)
    make_jar(str(server / "mods/widgets-1.4.2.jar"), WIDGETS)
    make_jar(str(server / "mods/fabthing-2.3.4.jar"), FABRIC)
    q = server / "config/ftbquests/quests"
    (q / "chapters").mkdir(parents=True)
    (q / "lang").mkdir()
    (q / "chapters/getting_started.snbt").write_text(QUEST_CHAPTER)
    (q / "lang/en_us.snbt").write_text(QUEST_LANG)
    (q / "chapter_groups.snbt").write_text('{ chapter_groups: [{ id: "1A2B3C4D5E6F7A8B" }] }')
    (server / "usercache.json").write_text(json.dumps([{"name": "Alex", "uuid": PLAYER_UUID,
                                                        "expiresOn": "2030-01-01"}]))
    prog = server / "world/ftbquests"
    prog.mkdir(parents=True)
    (prog / f"{PLAYER_UUID}.snbt").write_text(
        '{ completed: { "1111111111111111": 1765000000000L }, task_progress: { "AAAA000000000002": 1L } }')
    # a world datapack that adds a fishing loot table
    dp = server / "world/datapacks/extra/data/minecraft/loot_table/gameplay/fishing"
    dp.mkdir(parents=True)
    (dp / "treasure.json").write_text(json.dumps({"pools": [{"rolls": 1, "entries": [
        {"type": "minecraft:item", "name": "widgets:iron_plate"}]}]}))
    (server / "world/datapacks/extra/pack.mcmeta").write_text('{"pack": {"pack_format": 48, "description": "x"}}')
    return server


@pytest.fixture
def built(pack):
    from steward.knowledge import build
    summary = build.build(log=lambda *a: None)
    return pack, summary
