"""What each answer cost, from Claude Code's own figures, in Steward/data/<server>/costs.jsonl.

Claude Code reports total_cost_usd for the whole session so far, resumed runs included, so one answer's cost is
the difference from the last total seen for that session (kept in claude/session_costs.json). A session seen for
the first time after a resume is priced from that run's tokens instead. With a Claude account the figure is what
the same work would cost through the API, not money spent; with an API key it's what the user pays.

    costs.record(data, thread="public", asker="Alex", fresh=False)
    costs.summary(days=30) -> {"total", "by_day": [{day, cost, answers}], "recent": [{ts, thread, cost, steps}]}
"""
import json
import os
import threading
import time

from steward import config
from steward import fsutil

# per million tokens, for when Claude Code's own total can't be used (Sonnet list prices)
PRICES = {"input": 3.0, "cache_1h": 6.0, "cache_5m": 3.75, "cache_read": 0.30, "output": 15.0}
_lock = threading.Lock()


def price(u):
    cc = u.get("cache_creation") or {}
    one_hour = cc.get("ephemeral_1h_input_tokens", u.get("cache_creation_input_tokens", 0)) or 0
    five_min = cc.get("ephemeral_5m_input_tokens", 0) or 0
    return ((u.get("input_tokens", 0) or 0) * PRICES["input"] + one_hour * PRICES["cache_1h"] +
            five_min * PRICES["cache_5m"] + (u.get("cache_read_input_tokens", 0) or 0) * PRICES["cache_read"] +
            (u.get("output_tokens", 0) or 0) * PRICES["output"]) / 1e6


def _path(inst):
    return inst.data("costs.jsonl")


def record(data, thread="", asker="", fresh=False, inst=None, model=None):
    """Records one run; returns the row (or None when it couldn't be recorded)."""
    inst = inst or config.instance()
    try:
        u = data.get("usage") or {}
        sid = data.get("session_id") or ""
        total = float(data.get("total_cost_usd") or 0)
        seen_path = inst.data("claude", "session_costs.json")
        with _lock:
            try:
                with open(seen_path, encoding="utf-8") as f:
                    seen = json.load(f)
            except (OSError, ValueError):
                seen = {}
            prev = seen.get(sid)
            if fresh:
                cost = total
            elif prev is not None and total >= prev:
                cost = total - prev
            else:
                cost = price(u) if u else total
            if sid:
                seen[sid] = total
                if len(seen) > 500:
                    seen = dict(list(seen.items())[-300:])
                os.makedirs(os.path.dirname(seen_path), exist_ok=True)
                tmp = seen_path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(seen, f)
                fsutil.replace(tmp, seen_path)
            models = sorted((data.get("modelUsage") or {}).keys())
            row = {"ts": round(time.time(), 1), "thread": thread, "asker": asker, "cost": round(max(0.0, cost), 5),
                   "steps": data.get("num_turns"), "model": (models[0] if len(models) == 1 else ", ".join(models))
                   or model or (inst.settings.get("claude") or {}).get("model") or "",
                   "ms": data.get("duration_ms"), "input": u.get("input_tokens", 0),
                   "cache_write": u.get("cache_creation_input_tokens", 0),
                   "cache_read": u.get("cache_read_input_tokens", 0), "output": u.get("output_tokens", 0)}
            os.makedirs(inst.data_dir, exist_ok=True)
            with open(_path(inst), "a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
        return row
    except Exception:
        return None


def rows(days=30, inst=None):
    inst = inst or config.instance()
    since = time.time() - days * 86400
    out = []
    try:
        with open(_path(inst), encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict) and float(r.get("ts") or 0) >= since:
                    out.append(r)
    except OSError:
        pass
    return out


def summary(days=30, inst=None):
    rs = rows(days, inst)
    by = {}
    for r in rs:
        day = time.strftime("%Y-%m-%d", time.localtime(r["ts"]))
        d = by.setdefault(day, {"day": day, "cost": 0.0, "answers": 0})
        d["cost"] += float(r.get("cost") or 0)
        d["answers"] += 1
    by_day = [dict(d, cost=round(d["cost"], 4)) for _, d in sorted(by.items())]
    recent = [{"ts": r["ts"], "thread": r.get("thread", ""), "asker": r.get("asker", ""), "cost": r.get("cost", 0),
               "steps": r.get("steps"), "model": r.get("model", "")} for r in reversed(rs[-200:])]
    return {"total": round(sum(float(r.get("cost") or 0) for r in rs), 4), "by_day": by_day, "recent": recent}
