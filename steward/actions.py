"""The action log: every server command Claude (or Steward) runs, with the conversation and who asked.

The bridge sets STEWARD_THREAD and STEWARD_ASKER in the environment of each Claude run, so anything run from
there is attributed. Lines are JSON, one per command, in data/<server>/actions.jsonl.
"""
import json
import os
import threading
import time

_lock = threading.Lock()


def who():
    return os.environ.get("STEWARD_ASKER") or "", os.environ.get("STEWARD_THREAD") or ""


def record(kind, what, result=None, inst=None, asker=None, thread=None):
    """asker and thread default to the environment the bridge sets (STEWARD_ASKER, STEWARD_THREAD)."""
    from steward import config
    inst = inst or config.instance()
    env_asker, env_thread = who()
    asker, thread = asker or env_asker, thread or env_thread
    from steward import redact
    row = {"ts": round(time.time(), 3), "kind": kind, "what": redact.text(what), "thread": thread or "steward",
           "asker": asker or "steward"}
    if result is not None:
        row["result"] = redact.text(str(result)[:500])
    try:
        os.makedirs(inst.data_dir, exist_ok=True)
        with _lock, open(inst.data("actions.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def recent(n=50, inst=None, match=None):
    from steward import config
    inst = inst or config.instance()
    try:
        with open(inst.data("actions.jsonl"), encoding="utf-8") as f:
            rows = [json.loads(l) for l in f if l.strip()]
    except (OSError, ValueError):
        return []
    if match:
        m = match.lower()
        rows = [r for r in rows if m in json.dumps(r).lower()]
    return rows[-n:]
