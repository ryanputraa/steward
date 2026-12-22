"""The nightly restart, delays, and "restart needed".

    steward plan                    when the next restart is, and why
    steward plan delay [MINUTES]    push tonight's restart back (default 30; at most schedule.max_delay_h in all);
                                    tells everyone in chat
    steward plan need "REASON"      a restart is needed (a mod or config change): it happens the next time nobody
                                    is online, or at the nightly restart at the latest
    steward plan clear              forget a "restart needed"

The rules (Steward's scheduler checks them every 30 seconds):
    - at schedule.nightly_restart, if the server has been up schedule.nightly_min_uptime_h or more (or a restart is
      needed): warn at schedule.warn_minutes, then restart. With nobody online it just restarts.
    - whenever nobody has been online for schedule.empty_for_min and the server has been up
      schedule.quiet_restart_uptime_h (or a restart is needed): restart quietly.
    - a needed restart that players keep putting off happens at the latest schedule.max_delay_h after it was asked
      for (with warnings), even with no nightly restart set.
State: data/<server>/restart_plan.json.
"""
import datetime
import json
import os
import sys
import threading
import time

from steward import config
from steward import fsutil

PIN_BEFORE = 15 * 60      # tonight's restart is pinned this long before it, so it doesn't jump to tomorrow


def _path(inst):
    return inst.data("restart_plan.json")


def load(inst=None):
    inst = inst or config.instance()
    try:
        with open(_path(inst), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save(inst, p):
    os.makedirs(inst.data_dir, exist_ok=True)
    tmp = _path(inst) + f".{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(p, f, indent=1)
    fsutil.replace(tmp, _path(inst))


def need(inst, reason, now=None):
    p = load(inst)
    if not p.get("needed"):
        p["needed_since"] = now or time.time()
    p["needed"] = reason or "a change that needs a restart"
    save(inst, p)
    return p


def mark_restarted(inst, why, now=None):
    """Any restart clears "restart needed" and is remembered, so the plan doesn't restart again for it."""
    p = load(inst)
    p.update({"needed": None, "needed_since": None, "last": now or time.time(), "last_why": why})
    save(inst, p)


def _sched():
    return config.load()["schedule"]


def nightly_at(now, hhmm):
    """The next nightly restart time: today's if it's still ahead, else tomorrow's. None when there is none."""
    if not hhmm:
        return None
    try:
        h, m = (int(x) for x in str(hhmm).split(":")[:2])
    except ValueError:
        return None
    d = datetime.datetime.fromtimestamp(now)
    t = d.replace(hour=h, minute=m, second=0, microsecond=0)
    if t.timestamp() <= now:
        t += datetime.timedelta(days=1)
    return t.timestamp()


def target(p, now, s=None):
    """(nightly time, when it actually happens with any delay). A delay that pushed tonight's restart past its
    time keeps counting until it's done. (None, None) when there's no nightly restart."""
    s = s or _sched()
    max_delay = float(s.get("max_delay_h", 3)) * 3600
    night = p.get("night")
    if night and night > now - max_delay - 3600 and p.get("done_for") != night:
        mid = night
    else:
        mid = nightly_at(now, s.get("nightly_restart"))
    if mid is None:
        return None, None
    delay = min(p.get("delay", 0), max_delay) if p.get("night") == mid else 0
    return mid, mid + delay


def fmt(ts):
    return time.strftime("%H:%M", time.localtime(ts))


def _default_restart(inst, warn_s, why):
    from steward.control import restart
    threading.Thread(target=restart.restart, kwargs=dict(inst=inst, warn_s=warn_s, reason=why, asker="steward",
                                                         log=lambda m: None),
                     name="planned-restart", daemon=True).start()


def _default_post(inst, text):
    from steward.control import restart
    restart.tell_all(inst, text)


def tick(inst=None, now=None, players=None, uptime=None, do_restart=None, post=None, log=None):
    """One check. players: the names online (None when the server doesn't answer); uptime in seconds (None when
    not running). do_restart(warn_s, why) and post(text) default to the real ones. Returns what it did, or None."""
    inst = inst or config.instance()
    now = now if now is not None else time.time()
    s = _sched()
    log = log or (lambda m: None)
    do_restart = do_restart or (lambda w, why: _default_restart(inst, w, why))
    post = post or (lambda text: _default_post(inst, text))
    if uptime is None or uptime < 600:
        return None                                   # not running, or still starting
    if players is None:
        return None
    p = load(inst)
    online = list(players)
    if online:
        p["empty_since"] = None
    elif not p.get("empty_since"):
        p["empty_since"] = now
    save(inst, p)
    needed = p.get("needed")
    up_h = uptime / 3600
    # quiet restart: nobody around
    if not online and p.get("empty_since") and now - p["empty_since"] >= float(s["empty_for_min"]) * 60 and \
            (up_h >= float(s["quiet_restart_uptime_h"]) or needed):
        mid, _ = target(p, now, s)
        p = load(inst)
        if mid and mid - now < 6 * 3600:
            p["done_for"] = mid                       # counts as tonight's
        save(inst, p)
        why = "quiet restart while nobody was on" + (f" ({needed})" if needed else "")
        log("restart plan: " + why)
        do_restart(0, why)
        return "quiet"
    # a needed restart players have kept putting off
    max_delay = float(s.get("max_delay_h", 3)) * 3600
    if needed and p.get("needed_since") and now - p["needed_since"] >= max_delay:
        warn = max([int(m) for m in s.get("warn_minutes") or [1]] + [1]) * 60 if online else 0
        why = f"restart needed ({needed}), put off for {max_delay / 3600:g} h"
        p["needed_since"] = now + warn + 3600             # don't fire again while this one runs
        save(inst, p)
        log("restart plan: " + why)
        do_restart(warn, why)
        return "needed"
    # the nightly restart
    mid, when = target(p, now, s)
    if mid is None or p.get("done_for") == mid:
        return None
    if mid - now <= PIN_BEFORE and p.get("night") != mid:
        p["night"], p["delay"] = mid, 0
        save(inst, p)
    if up_h < float(s["nightly_min_uptime_h"]) and not needed and now >= mid - PIN_BEFORE:
        p["done_for"] = mid
        save(inst, p)
        log(f"restart plan: skipping tonight's, the server has only been up {up_h:.1f} h")
        return "skipped"
    warned = set(p.get("warned_for", {}).get(str(int(when)), []))
    due = [int(m) for m in s.get("warn_minutes") or [] if when - int(m) * 60 <= now < when]
    if due and online and min(due) not in warned:
        m = min(due)
        post(f"Nightly restart in {m} minute{'s' if m != 1 else ''} (at {fmt(when)}, back in about 2 minutes). "
             "If you're in the middle of something, ask Claude to delay it.")
        warned |= set(due)
        p.setdefault("warned_for", {})
        p["warned_for"] = {str(int(when)): sorted(warned)}
        save(inst, p)
    if now >= when:
        p["done_for"] = mid
        p["night"] = mid
        save(inst, p)
        why = "nightly restart" + (f" ({needed})" if needed else "")
        log("restart plan: " + why)
        do_restart(30 if online else 0, why)
        return "nightly"
    return "warned" if due and online else None


def delay(inst, minutes, now=None):
    now = now or time.time()
    s = _sched()
    p = load(inst)
    mid, _ = target(p, now, s)
    if mid is None:
        return None, False
    if p.get("night") != mid:
        p["night"], p["delay"] = mid, 0
    max_delay = float(s.get("max_delay_h", 3)) * 3600
    p["delay"] = min(p.get("delay", 0) + minutes * 60, max_delay)
    save(inst, p)
    _, when = target(p, now, s)
    return when, p["delay"] >= max_delay


def status_text(inst=None, now=None):
    inst = inst or config.instance()
    now = now or time.time()
    s = _sched()
    p = load(inst)
    mid, when = target(p, now, s)
    lines = []
    if mid is None:
        lines.append("There is no nightly restart (schedule.nightly_restart is empty).")
    else:
        delayed = f" (delayed {int((when - mid) // 60)} min)" if when > mid else ""
        lines.append(f"Next nightly restart: {fmt(when)}{delayed}"
                     + (", already done for tonight" if p.get("done_for") == mid else "") + ".")
    from steward import server
    up = server.uptime(inst)
    if up is not None:
        lines.append(f"The server has been up {up / 3600:.1f} h; the nightly restart is skipped when it has been up "
                     f"less than {s['nightly_min_uptime_h']} h.")
    if p.get("needed"):
        lines.append(f"A restart is needed: {p['needed']}. It happens the next time nobody is on for "
                     f"{s['empty_for_min']} minutes" + (f", or at {fmt(when)}" if when else "") +
                     f", or {s['max_delay_h']} h after it was asked for at the latest.")
    if p.get("last"):
        lines.append(f"Last restart: {time.strftime('%m-%d %H:%M', time.localtime(p['last']))} ({p.get('last_why')}).")
    return "\n".join(lines)


def main(args):
    inst = config.instance()
    a = list(args)
    if a[:1] == ["delay"]:
        minutes = int(a[1]) if len(a) > 1 and a[1].isdigit() else 30
        when, capped = delay(inst, minutes)
        if when is None:
            print("There is no nightly restart to delay.")
            return 1
        note = " (that's as late as it goes)" if capped else ""
        print(f"Tonight's restart is now at {fmt(when)}{note}.")
        _default_post(inst, f"Tonight's restart moved to {fmt(when)}{note}.")
        return 0
    if a[:1] in (["need"], ["needed"]):
        need(inst, " ".join(a[1:]))
        s = _sched()
        _, when = target(load(inst), time.time(), s)
        print(f"Noted. It restarts the next time nobody is online for {s['empty_for_min']} minutes"
              + (f", or at {fmt(when)} at the latest." if when else f", or within {s['max_delay_h']} h."))
        return 0
    if a[:1] == ["clear"]:
        p = load(inst)
        p.update(needed=None, needed_since=None)
        save(inst, p)
        print("Cleared: no restart is needed.")
        return 0
    if a and a[0] not in ("status",):
        print(__doc__)
        return 2
    print(status_text(inst))
    return 0


if __name__ == "__main__":
    from steward import cli          # through the same per-role gate as `steward plan`
    sys.exit(cli.main(["plan"] + sys.argv[1:]))
