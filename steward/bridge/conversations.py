"""Claude's conversations, each with its own Claude Code session and notes, which never see each other:

    public     the game chat. When someone says a wake word (at the start or the end of a message), the bridge
               collects a burst: messages from the people in the conversation until the chat has been quiet for
               bridge.quiet_s seconds (or bridge.max_wait_s passed since the first one), sent as one request.
               Answers go to everyone. After an answer a follow-up window stays open for bridge.window_s seconds,
               extended with each exchange up to bridge.window_max_s after the conversation started: the same
               people's messages are sent without the wake word, and Claude replies [silent] when none of it is
               meant for it.
    player-*   one per player who uses /claude <message> (the companion mod drops a request in the inbox).
               Answers go only to that player.
    panel      the control panel (and steward ask from the terminal, as the owner). Answers show in the panel only.
    watchdog   crash, lag and error reports. The answer goes to the panel, and a short note to the ops online.

Conversations answer in parallel (claude.max_parallel at most), one request at a time within each. Each keeps
its session in Steward/data/<server>/claude/state.json, with its last few exchanges (bridge.recent) so a fresh
session starts with a short summary of where things were.
"""
import collections
import json
import os
import re
import threading

from steward import fsutil

GREETINGS = r"(?:(?:hey|hi|yo|oi|ok|okay)\W+)?"


def _words(words):
    words = [w.strip() for w in (words or []) if isinstance(w, str) and w.strip()] or ["claude"]
    return "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))


def wake_regex(words):
    """A message that starts or ends with a wake word ("Claude, how do I...", "how do I ... claude?")."""
    w = _words(words)
    return re.compile(rf"^\W*{GREETINGS}(?:{w})\b|\b(?:{w})\W*$", re.I)


def local_regex(words):
    """"Claude stop", "claude forget": handled by the bridge itself, without asking Claude."""
    return re.compile(rf"^\W*{GREETINGS}(?:{_words(words)})\W+(stop|cancel|forget)\W*$", re.I)


def is_silent(reply):
    r = (reply or "").strip()
    return not r or r == "[silent]" or r.endswith("[silent]")


class Convo:
    """One conversation: public chat, one player's private chat, the panel, the watchdog or a terminal test."""

    def __init__(self, key, kind, who=None):
        self.key, self.kind, self.who = key, kind, who
        self.queue = collections.deque()          # jobs: {"batch": [entries], "woke": bool}
        self.running, self.proc, self.cancelled = False, None, False
        self.started_at = 0.0
        self.side = False                         # a side run answering public chat while the main run is busy

    @property
    def label(self):
        return {"public": "public chat", "panel": "panel", "watchdog": "watchdog",
                "test": "a test from the terminal"}.get(self.kind, f"private chat with {self.who}")

    @property
    def reply_to(self):
        """Where answers (and `steward chat` during the run) go."""
        if self.kind in ("panel", "test"):
            return "#none"
        if self.kind == "watchdog":
            return "@ops"
        return self.who if self.kind == "player" else "@a"

    def __repr__(self):
        return f"Convo({self.key!r}, running={self.running}, queued={len(self.queue)})"


class PublicChat:
    """The state of the public conversation: recent chat, the burst being collected, who's in the conversation
    and until when the follow-up window is open. Times are passed in, so the logic is easy to test."""

    def __init__(self, history=25):
        self.history = collections.deque(maxlen=max(10, int(history)) + 20)
        self.burst, self.burst_first, self.burst_last, self.burst_woke = [], 0.0, 0.0, False
        self.participants, self.window_until, self.convo_started = set(), 0.0, 0.0

    def in_convo(self, name, now, active):
        return name in self.participants and (now < self.window_until or active)

    def wake(self, name, now, active):
        """Someone said the wake word: a new conversation unless one is going on."""
        if not (self.participants and (now < self.window_until or active)):
            self.participants, self.convo_started = set(), now
        self.participants.add(name)

    def add(self, entry, now, woke):
        if not self.burst:
            self.burst_first = now
        self.burst.append(entry)
        self.burst_last = now
        self.burst_woke = self.burst_woke or woke

    def due(self, now, quiet_s, max_wait_s):
        return bool(self.burst) and (now - self.burst_last >= quiet_s or now - self.burst_first >= max_wait_s)

    def take(self):
        job = {"batch": self.burst, "woke": self.burst_woke}
        self.burst, self.burst_woke = [], False
        return job

    def answered(self, now, window_s, window_max_s):
        """After an answer: the window opens (again), but never past window_max_s from the conversation's start."""
        end = min(now + window_s, self.convo_started + window_max_s)
        self.window_until = end if end > now else 0.0

    def close_if_idle(self, now, active):
        if not active and not self.burst and now >= self.window_until:
            self.participants.clear()

    def clear(self):
        self.burst, self.burst_woke = [], False
        self.window_until = 0.0


class State:
    """Each conversation's saved state (session id, last activity, recent exchanges, a request in flight)."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                s = json.load(f)
            return s if isinstance(s, dict) else {}
        except (OSError, ValueError):
            return {}

    def get(self, key):
        with self.lock:
            return dict(self._load().get("threads", {}).get(key) or {})

    def threads(self):
        with self.lock:
            return dict(self._load().get("threads", {}))

    def update(self, key, **changes):
        """Merges changes in (None removes a field) and saves. Returns the thread's new state."""
        with self.lock:
            s = self._load()
            t = s.setdefault("threads", {}).setdefault(key, {})
            for k, v in changes.items():
                if v is None:
                    t.pop(k, None)
                else:
                    t[k] = v
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = f"{self.path}.{os.getpid()}.{threading.get_ident()}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(s, f, indent=1)
            fsutil.replace(tmp, self.path)
            return dict(t)
