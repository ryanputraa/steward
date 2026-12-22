import pytest
from fake_rcon import FakeRconServer

from steward import actions
from steward.control import queue


@pytest.fixture
def rcon_srv(home):
    srv = FakeRconServer(port=home.port, password="test").start()
    yield srv
    srv.stop()


def test_queue_waits_for_an_empty_server(home, rcon_srv):
    queue._empty_since.clear()
    queue.add(home.inst, ["/reload"], "new recipes", "Alex")
    queue.add(home.inst, ["kubejs reload server_scripts", "say done"], asker="Sam")
    assert len(queue.items(home.inst)) == 2
    t = 1000.0
    rcon_srv.players = ["Alex"]
    assert queue.tick(home.inst, now=t) == []                   # someone is on (asked over RCON)
    assert rcon_srv.commands == ["list"]
    rcon_srv.players = []
    assert queue.tick(home.inst, now=t + 10) == []              # empty, but not for a minute yet
    assert queue.tick(home.inst, now=t + 40, players=["Alex"]) == []   # back on: the minute starts again
    assert queue.tick(home.inst, now=t + 50) == []
    assert queue.tick(home.inst, now=t + 100) == []
    assert queue.tick(home.inst, now=t + 111) == ["reload", "kubejs reload server_scripts", "say done"]
    assert rcon_srv.commands[-3:] == ["reload", "kubejs reload server_scripts", "say done"]
    assert queue.items(home.inst) == []
    rows = actions.recent(10, home.inst)
    assert [(r["what"], r["asker"]) for r in rows] == [("reload", "Alex"), ("kubejs reload server_scripts", "Sam"),
                                                        ("say done", "Sam")]
    assert queue.tick(home.inst, now=t + 200) == []


def test_queue_keeps_commands_when_the_server_is_down(home):
    queue._empty_since.clear()
    queue.add(home.inst, "reload")
    assert queue.tick(home.inst, now=0) == []                  # nobody answers: nothing runs, nothing lost
    assert queue.tick(home.inst, now=0, players=[]) == []
    assert queue.tick(home.inst, now=100, players=[]) == []     # RCON down at run time: kept
    assert queue.items(home.inst)[0]["commands"] == ["reload"]


def test_queue_cli(home, capsys):
    assert queue.main(["add", "reload", "--reason", "recipes"]) == 0
    assert queue.main(["list"]) == 0
    assert "/reload" in capsys.readouterr().out
    assert queue.main(["clear"]) == 0
    assert queue.items(home.inst) == []
