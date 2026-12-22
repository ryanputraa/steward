"""Claude in the game: the bridge between the server's chat and the user's own Claude Code.

    runner.py         runs `claude -p` headless for one message: flags per role, environment, timeout, errors
    conversations.py  public chat (wake word, follow-up window, bursts), private /claude chats, panel, watchdog
    roles.py          owner, op (checked by UUID against ops.json), guest
    limits.py         requests per hour and per day
    costs.py          what each answer cost
    service.py        Bridge: reads chat lines and the /claude inbox, runs conversations, posts answers
    ask.py            steward ask: one exchange from the terminal, for testing (never posts to the game)
    prompts/          the system prompt, characters (personas) and cheat guard levels

The bridge's own log is Steward/logs/bridge.log. API keys never go into it.
"""
import os
import threading
import time

_log_lock = threading.Lock()
def redact(text):
    from steward import redact as _r
    return _r.text(text)


def log(msg):
    """One line (or block) in Steward/logs/bridge.log. Never raises."""
    try:
        from steward import config
        os.makedirs(config.logs_dir(), exist_ok=True)
        with _log_lock, open(os.path.join(config.logs_dir(), "bridge.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + redact(msg) + "\n")
    except Exception:
        pass
