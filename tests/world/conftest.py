"""A Steward home in a temp folder, with one server whose world the tests write."""
import json
import os

import pytest


@pytest.fixture
def inst(tmp_path, monkeypatch):
    home = tmp_path / "home"
    server = tmp_path / "server"
    home.mkdir()
    server.mkdir()
    (server / "server.properties").write_text("level-name=world\nenable-rcon=false\n", encoding="utf-8")
    (home / "steward.json").write_text(json.dumps({"active": "main", "servers": {"main": {"dir": str(server)}}}),
                                       encoding="utf-8")
    monkeypatch.setenv("STEWARD_HOME", str(home))
    from steward import config
    from steward.world import world
    monkeypatch.setattr(world, "_names", {"minecraft:chest": "Chest", "minecraft:diamond": "Diamond",
                                          "minecraft:diamond_ore": "Diamond Ore",
                                          "minecraft:deepslate_diamond_ore": "Deepslate Diamond Ore",
                                          "minecraft:furnace": "Furnace", "minecraft:oak_sign": "Oak Sign"})
    i = config.instance()
    os.makedirs(i.world_dir, exist_ok=True)
    return i
