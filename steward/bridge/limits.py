"""Rate limits for requests from the game: per op per hour, per guest per hour and per day, and in total; and
money caps: what one guest, one op, and everyone in the game together may spend in a day (bridge.guest_usd_per_day,
op_usd_per_day, game_usd_per_day), from what each answer cost (costs.jsonl, the last 24 hours).

The owner (panel, terminal) and the watchdog are never limited. Refusals are short and polite, and only go to the
player who asked.
"""
import collections
import json
import os
import threading
import time

REFUSE_DAY = "That's plenty for today, I'll be back for you tomorrow. An op can still ask me things."
REFUSE_HOUR = "I need a breather, try again in a bit."
REFUSE_TOTAL = "Taking a short break, I've been busy. Back soon."
REFUSE_SPENT = "I've used up my allowance for you today, so I'll be back for you tomorrow."
REFUSE_SPENT_ALL = "I've used up today's allowance for the whole server, so I'm off until tomorrow. {owner} can " \
                   "raise it in the control panel."
NOT_GAME = ("panel", "watchdog")          # conversations whose cost isn't the game's
TAIL_BYTES = 4_000_000                    # how much of costs.jsonl is read (far more than a day's answers)


def _usd(b, key, default):
    try:
        return max(0.0, float(b.get(key, default) or 0))
    except (TypeError, ValueError):
        return 0.0


class Limits:
    def __init__(self, inst=None):
        self.inst = inst
        self.lock = threading.Lock()
        self.per_player = collections.defaultdict(collections.deque)
        self.total = collections.deque()
        self._spent = (None, None)            # ((size, mtime), (per player, total)) for the last read

    def spent(self, now=None):
        """({player name lower: USD}, total USD) spent on game requests in the last 24 hours."""
        from steward import config
        inst = self.inst or config.instance()
        now = now or time.time()
        path = inst.data("costs.jsonl")
        try:
            st = os.stat(path)
            key = (st.st_size, st.st_mtime_ns, int(now // 60))
        except OSError:
            return {}, 0.0
        with self.lock:
            if self._spent[0] == key:
                return self._spent[1]
        per, total = collections.defaultdict(float), 0.0
        try:
            with open(path, "rb") as f:
                f.seek(max(0, st.st_size - TAIL_BYTES))
                lines = f.read().decode("utf-8", errors="replace").splitlines()
        except OSError:
            lines = []
        for line in lines:
            try:
                r = json.loads(line)
                ts, cost = float(r.get("ts") or 0), float(r.get("cost") or 0)
            except (ValueError, TypeError, AttributeError):
                continue
            thread = str(r.get("thread") or "")
            if ts < now - 86400 or thread in NOT_GAME or thread.startswith("test-"):
                continue
            total += cost
            names = [n.strip().lower() for n in str(r.get("asker") or "").split(",") if n.strip()]
            for n in names:
                per[n] += cost / len(names)
        res = (dict(per), total)
        with self.lock:
            self._spent = (key, res)
        return res

    def cost_refusal(self, name, role, settings, now=None):
        """None when the day's money caps leave room for this player, else the refusal."""
        if role == "owner":
            return None
        b = settings.get("bridge") or {}
        per, total = self.spent(now)
        cap_all = _usd(b, "game_usd_per_day", 10.0)
        if cap_all and total >= cap_all:
            return REFUSE_SPENT_ALL.format(owner=settings.get("owner") or "The owner")
        cap = _usd(b, "op_usd_per_day", 5.0) if role == "op" else _usd(b, "guest_usd_per_day", 1.0)
        if cap and per.get((name or "").lower(), 0.0) >= cap:
            return REFUSE_SPENT
        return None

    def check(self, name, role, settings, now=None):
        """None when the request may go ahead (and counts it), else the refusal to send the player."""
        if role == "owner":
            return None
        spent = self.cost_refusal(name, role, settings, now)
        if spent:
            return spent
        b = settings.get("bridge") or {}
        now = now or time.time()
        hour, day = now - 3600, now - 86400
        with self.lock:
            q = self.per_player[(name or "").lower()]
            while q and q[0] < day:
                q.popleft()
            while self.total and self.total[0] < hour:
                self.total.popleft()
            last_hour = sum(1 for t in q if t >= hour)
            guest = role != "op"
            if guest and len(q) >= int(b.get("guest_per_day", 120)):
                return REFUSE_DAY
            if last_hour >= int(b.get("guest_per_hour", 20) if guest else b.get("op_per_hour", 60)):
                return REFUSE_HOUR
            if len(self.total) >= int(b.get("total_per_hour", 300)):
                return REFUSE_TOTAL
            q.append(now)
            self.total.append(now)
            return None

    def last_hour(self, now=None):
        now = now or time.time()
        with self.lock:
            return sum(1 for t in self.total if t > now - 3600)
