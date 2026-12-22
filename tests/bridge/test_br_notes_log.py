"""steward memory and steward chatlog."""
import gzip
import json
import time


def test_memory_add_show_remove(env, monkeypatch, capsys):
    from steward import memory
    monkeypatch.setenv("STEWARD_THREAD", "public")
    assert memory.main(["add", "Oppy's", "base", "is", "at", "100", "200"]) == 0
    assert memory.main(["add", "--server", "The", "nether", "hub", "is", "at", "0", "0"]) == 0
    capsys.readouterr()
    assert memory.main(["show"]) == 0
    out = capsys.readouterr().out
    assert "1. - " in out and "nether hub" in out and "2. - " in out and "base is at 100 200" in out
    p = memory.for_prompt("public")
    assert p.index("Server notes") < p.index("Your notes for this conversation")
    assert "notes for this conversation" not in memory.for_prompt("player-abc")
    assert memory.main(["remove", "2"]) == 0
    assert memory.read("public") == []


def test_memory_private_and_guest_cant_write_server_notes(env, monkeypatch):
    from steward import memory
    monkeypatch.setenv("STEWARD_THREAD", "player-abc")
    memory.main(["add", "--server", "secret"])
    assert memory.read("server") == [] and "secret" in memory.read("player-abc")[0]
    monkeypatch.setenv("STEWARD_THREAD", "public")
    monkeypatch.setenv("STEWARD_ROLE", "guest")
    memory.main(["add", "--server", "spam"])
    assert memory.read("server") == []


def test_memory_keeps_newest_under_limit(env):
    from steward import memory
    for i in range(200):
        memory.add("public", f"note number {i} " + "x" * 40)
    lines = memory.read("public")
    assert len("\n".join(lines)) <= memory.MAX_CHARS and "note number 199" in lines[-1]


def write_logs(server):
    logs = server / "logs"
    logs.mkdir()
    today = time.strftime("%d%b%Y")
    (logs / "latest.log").write_text("\n".join([
        f"[{today} 10:00:00.000] [Server thread/INFO] [net.minecraft.server.MinecraftServer/]: <Oppy> anyone seen tin",
        f"[{today} 10:00:05.000] [Server thread/INFO] [net.minecraft.server.MinecraftServer/]: Guesty joined the game",
        f"[{today} 10:00:06.000] [Server thread/INFO] [net.minecraft.server.MinecraftServer/]: [Not Secure] <Guesty> hi all",
        f"[{today} 10:00:07.000] [Worker/INFO] [somemod/]: <Fake> not chat",
        f"[{today} 10:00:08.000] [Server thread/INFO] [net.minecraft.server.MinecraftServer/]: [Rcon] restarting soon",
    ]) + "\n")
    day = time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400))
    with gzip.open(logs / f"{day}-1.log.gz", "wt") as f:
        f.write("[09:00:00] [Server thread/INFO]: <Oppy> yesterday's tin talk\n")


def test_chatlog_reads_logs_and_sent(env, monkeypatch, capsys):
    write_logs(env.server)
    sent = env.home / "data" / "main" / "chat_sent.jsonl"
    sent.parent.mkdir(parents=True)
    now = time.time()
    sent.write_text("\n".join(json.dumps(e) for e in [
        {"ts": now, "to": "@a", "by": "Claude", "lines": ["<Claude> Tin is in the overworld."], "thread": "public"},
        {"ts": now, "to": "Guesty", "by": "Claude", "lines": ["<Claude> your private answer"], "thread": "player-x"},
        {"ts": now, "to": "Oppy", "by": "Claude", "lines": ["<Claude> Oppy's secret"], "thread": "player-y"},
    ]) + "\n")
    from steward import chatlog
    rows = chatlog.lines(14)
    whos = [r[1] for r in rows]
    assert "Fake" not in whos and "Rcon" in whos
    texts = [r[2] for r in rows]
    assert texts[0] == "yesterday's tin talk" and "hi all" in texts and "Tin is in the overworld." in texts
    monkeypatch.setenv("STEWARD_ROLE", "guest")
    monkeypatch.setenv("STEWARD_ASKER", "Guesty")
    assert chatlog.main(["search", "tin|secret|private"]) == 0
    out = capsys.readouterr().out
    assert "anyone seen tin" in out and "Oppy's secret" not in out and "your private answer" in out
    monkeypatch.setenv("STEWARD_ROLE", "owner")
    assert chatlog.main(["5", "--player", "Oppy"]) == 0
    out = capsys.readouterr().out
    assert "Oppy's secret" in out and "hi all" not in out


def test_parse_chat_variants():
    from steward.chatlog import parse_chat
    assert parse_chat("<Alex> hello") == ("Alex", "hello")
    assert parse_chat("[Not Secure] <Alex> hello") == ("Alex", "hello")
    assert parse_chat("<[Admin] Alex> hello") == ("Alex", "hello")
    assert parse_chat("Alex: hello", {"alex"}) == ("Alex", "hello")
    assert parse_chat("Alex \u00bb hello", {"alex"}) == ("Alex", "hello")
    assert parse_chat("Loading: 50%", {"alex"}) is None
    assert parse_chat("[Rcon] hello") is None
