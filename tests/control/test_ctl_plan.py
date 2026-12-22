import datetime

from steward import config
from steward.control import plan

H = 3600


def at(h, m, s=0, day=17):
    return datetime.datetime(2026, 12, day, h, m, s).timestamp()


class Recorder:
    def __init__(self):
        self.restarts, self.posts = [], []

    def tick(self, inst, now, players=(), uptime=13 * H):
        return plan.tick(inst, now=now, players=list(players) if players is not None else None, uptime=uptime,
                         do_restart=lambda w, why: self.restarts.append((w, why)), post=self.posts.append)


def test_nightly_restart_when_up_long_enough_and_empty(home):
    r = Recorder()
    assert r.tick(home.inst, at(3, 30)) is None
    assert r.tick(home.inst, at(3, 59, 30)) is None
    assert not r.posts                                  # nobody on: no warnings
    assert r.tick(home.inst, at(4, 0, 1)) == "nightly"
    assert r.restarts == [(0, "nightly restart")]
    assert r.tick(home.inst, at(4, 1)) is None          # done for tonight
    assert len(r.restarts) == 1


def test_nightly_restart_skipped_after_a_recent_restart(home):
    r = Recorder()
    assert r.tick(home.inst, at(3, 50), uptime=2 * H) == "skipped"
    assert r.tick(home.inst, at(4, 0, 30), uptime=2 * H) is None
    assert not r.restarts


def test_nightly_warns_players_then_restarts_with_a_warning(home):
    r = Recorder()
    assert r.tick(home.inst, at(3, 50, 5), players=["Alex"]) == "warned"
    assert "10 minutes" in r.posts[-1]
    r.tick(home.inst, at(3, 50, 35), players=["Alex"])
    assert len(r.posts) == 1                            # each warning once
    r.tick(home.inst, at(3, 55, 5), players=["Alex"])
    r.tick(home.inst, at(3, 59, 5), players=["Alex"])
    assert ["10 minutes" in p for p in r.posts] == [True, False, False]
    assert "1 minute" in r.posts[-1]
    assert r.tick(home.inst, at(4, 0, 5), players=["Alex"]) == "nightly"
    assert r.restarts == [(30, "nightly restart")]


def test_delay_pushes_tonights_restart_back_up_to_the_max(home):
    r = Recorder()
    when, capped = plan.delay(home.inst, 30, now=at(3, 40))
    assert when == at(4, 30) and not capped
    assert r.tick(home.inst, at(4, 0, 5), players=["Alex"]) is None
    assert r.tick(home.inst, at(4, 30, 5), players=["Alex"]) == "nightly"
    when, capped = plan.delay(home.inst, 600, now=at(3, 40, day=18))
    assert when == at(7, 0, day=18) and capped           # schedule.max_delay_h = 3


def test_quiet_restart_when_empty_and_up_long(home):
    r = Recorder()
    t = at(15, 0)
    assert r.tick(home.inst, t, players=[], uptime=21 * H) is None
    assert r.tick(home.inst, t + 5 * 60, players=[], uptime=21 * H) is None
    assert r.tick(home.inst, t + 11 * 60, players=[], uptime=21 * H) == "quiet"
    assert r.restarts[0][0] == 0


def test_restart_needed_happens_when_empty(home):
    r = Recorder()
    plan.need(home.inst, "config change", now=at(15, 0))
    t = at(15, 0)
    r.tick(home.inst, t, players=[], uptime=2 * H)
    assert r.tick(home.inst, t + 11 * 60, players=[], uptime=2 * H) == "quiet"
    assert "config change" in r.restarts[0][1]


def test_restart_needed_with_players_on_waits_at_most_max_delay(home):
    config.set_value("schedule.nightly_restart", "")
    r = Recorder()
    plan.need(home.inst, "mod update", now=at(12, 0))
    assert r.tick(home.inst, at(14, 0), players=["Alex"], uptime=2 * H) is None
    assert r.tick(home.inst, at(15, 0, 1), players=["Alex"], uptime=2 * H) == "needed"
    warn, why = r.restarts[0]
    assert warn == 600 and "mod update" in why         # warned with the longest of schedule.warn_minutes
    assert r.tick(home.inst, at(15, 1), players=["Alex"], uptime=2 * H) is None


def test_not_running_or_not_answering_does_nothing(home):
    r = Recorder()
    assert r.tick(home.inst, at(4, 0, 5), uptime=None) is None
    assert r.tick(home.inst, at(4, 0, 5), players=None) is None
    assert r.tick(home.inst, at(4, 0, 5), uptime=300) is None
    assert not r.restarts


def test_mark_restarted_clears_needed_and_cli(home, capsys):
    plan.need(home.inst, "x")
    plan.mark_restarted(home.inst, "manual")
    assert plan.load(home.inst)["needed"] is None
    assert plan.main(["need", "new", "configs"]) == 0
    assert plan.load(home.inst)["needed"] == "new configs"
    assert plan.main([]) == 0
    assert "A restart is needed: new configs" in capsys.readouterr().out
    assert plan.main(["clear"]) == 0
    assert plan.load(home.inst)["needed"] is None
