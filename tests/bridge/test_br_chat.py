"""Chat formatting and posting: plain text, items with hover, links, splitting under the RCON limit, targets."""
import json

import pytest

from steward import rcon


@pytest.fixture
def items(env):
    dumps = env.server / "steward" / "dumps"
    dumps.mkdir(parents=True)
    (dumps / "items.json").write_text(json.dumps({
        "items": ["minecraft:hopper", "minecraft:iron_ingot", "minecraft:chest", "widgets:iron_plate"],
        "names": {"minecraft:hopper": "Hopper", "minecraft:iron_ingot": "Iron Ingot", "minecraft:chest": "Chest",
                  "widgets:iron_plate": "Iron Plate"}}))
    return dumps


def comps(cmd):
    return json.loads(cmd.split(" ", 2)[2])


def test_clean_strips_markdown_and_emoji():
    from steward.chat import clean
    out = clean("## Steps\n- **Mine** the *ore* with `pick` \U0001F600\u2728\n1. then [[Iron Plate]]\n---\n"
                "see [the wiki](https://example.com/x)")
    assert out == "Steps\nMine the ore with pick\n1. then [[Iron Plate]]\nsee the wiki https://example.com/x"


def test_item_hover_and_unknown_item(env, items):
    from steward import chat
    cmds = chat.commands_for("Make a [[Hopper]] from [[minecraft:iron_ingot]] and [[Unobtainium]].")
    assert len(cmds) == 1
    parts = comps(cmds[0])
    hover = [p for p in parts if isinstance(p, dict) and "hoverEvent" in p]
    assert [p["hoverEvent"]["contents"]["id"] for p in hover] == ["minecraft:hopper", "minecraft:iron_ingot"]
    assert hover[0]["text"] == "[Hopper]" and hover[0]["color"] == "yellow"
    assert "Claude tell me about Hopper" in json.dumps(hover[0])
    assert {"text": "Unobtainium"} in parts
    assert parts[2]["text"] == "Claude" and parts[2]["color"] == "#D97757"


def test_new_text_format_for_newer_versions(env, items):
    env.update(servers={"main": {"dir": str(env.server), "mc_version": "1.21.5"}})
    from steward import chat
    parts = comps(chat.commands_for("a [[Hopper]] https://example.com/x.")[0])
    item = next(p for p in parts if isinstance(p, dict) and p.get("text") == "[Hopper]")
    assert item["hover_event"] == {"action": "show_item", "id": "minecraft:hopper", "count": 1}
    link = next(p for p in parts if isinstance(p, dict) and p.get("underlined"))
    assert link["click_event"] == {"action": "open_url", "url": "https://example.com/x"}


def test_links_are_clickable(env):
    from steward import chat
    parts = comps(chat.commands_for("Wiki: https://example.com/page.")[0])
    link = [p for p in parts if isinstance(p, dict) and p.get("underlined")][0]
    assert link["text"] == "https://example.com/page"
    assert link["clickEvent"] == {"action": "open_url", "value": "https://example.com/page"}


def test_long_messages_split_under_rcon_limit(env, items):
    from steward import chat
    sentence = "This sentence talks about the [[Iron Plate]] at length, with a few more words. "
    text = sentence * 60 + " " + "x" * 3000
    cmds = chat.commands_for(text)
    assert len(cmds) > 3
    for c in cmds:
        assert len(c.encode("utf-8")) <= rcon.MAX_BYTES
    shown = "".join(chat.plain(c).replace("<Claude> ", "") for c in cmds)
    assert shown.count("[Iron Plate]") == 60          # no item token was cut in half
    assert shown.count("x") >= 3000


def test_multibyte_text_splits_by_bytes(env):
    from steward import chat
    cmds = chat.commands_for("\u00e9\u00e8\u00ea " * 600)
    assert len(cmds) > 1 and all(len(c.encode("utf-8")) <= rcon.MAX_BYTES for c in cmds)


def test_post_records_and_sends(env):
    from steward import chat
    assert chat.post("Hello **there**", "@a", "public", tries=1)
    assert env.srv.tellraws()[0].startswith("tellraw @a ")
    e = env.sent()[-1]
    assert e["to"] == "@a" and e["thread"] == "public" and e["text"] == "Hello there" and e["ts"] > 0
    assert e["lines"] == ["<Claude> Hello there"]


def test_post_to_ops_only(env):
    from steward import chat
    assert chat.post("Heads up", chat.OPS, "watchdog", tries=1)
    assert [c.split(" ")[1] for c in env.srv.tellraws()] == ["Oppy"]


def test_main_follows_the_conversation(env, monkeypatch, capsys):
    from steward import chat
    monkeypatch.setenv("STEWARD_REPLY_TO", "#none")
    assert chat.main(["hi"]) == 0 and "Not posted" in capsys.readouterr().out
    assert env.srv.tellraws() == []
    monkeypatch.setenv("STEWARD_REPLY_TO", "Guesty")
    monkeypatch.setenv("STEWARD_THREAD", "player-x")
    assert chat.main(["--to", "Oppy", "psst"]) == 0          # private conversations stay private
    assert env.srv.tellraws()[-1].startswith("tellraw Guesty ")
    monkeypatch.setenv("STEWARD_REPLY_TO", "@a")
    monkeypatch.setenv("STEWARD_ROLE", "guest")
    assert chat.main(["--to", "Oppy", "boo"]) == 0           # guests can't whisper as Claude
    assert env.srv.tellraws()[-1].startswith("tellraw @a ")
    assert env.sent()[1]["thread"] == "player-x"


def test_post_fails_cleanly_when_server_down(env):
    from steward import chat
    env.srv.stop()
    assert chat.post("hi", "@a", tries=1) is False
    assert env.sent() == []


def test_recipe_card(env, items):
    (items / "recipes.json").write_text(json.dumps({"recipes": [
        {"id": "minecraft:hopper", "type": "minecraft:crafting_shaped", "recipe": {
            "type": "minecraft:crafting_shaped", "pattern": ["I I", "ICI", " I "],
            "key": {"I": {"item": "minecraft:iron_ingot"}, "C": {"tag": "c:chests"}},
            "result": {"id": "minecraft:hopper", "count": 1}}},
        {"id": "widgets:press/plate", "type": "widgets:pressing", "recipe": {
            "type": "widgets:pressing", "ingredients": [{"item": "minecraft:iron_ingot"}],
            "results": [{"id": "widgets:iron_plate", "count": 2}]}}]}))
    (items / "item_tags.json").write_text(json.dumps({"c:chests": ["minecraft:chest"]}))
    from steward import chat
    cmds = chat.commands_for("Here: [[recipe:Hopper]]")
    assert len(cmds) == 5                                   # the message, a title line and the 3x3 grid
    assert "minecraft:hopper" in cmds[0]
    grid = [chat.plain(c) for c in cmds[2:]]
    assert grid[0].startswith("    \u25a0 \u25a1 \u25a0") and "[Iron Ingot] x5" in grid[0]
    assert "[any Chest]" in grid[1]
    assert all(len(c.encode()) <= rcon.MAX_BYTES for c in cmds)
    machine = chat.commands_for("[[recipe:widgets:press/plate]]")
    assert len(machine) == 2 and "[Iron Plate] x2" in chat.plain(machine[1])
