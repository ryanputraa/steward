"""Who is asking: the owner, an op, or a guest.

    owner   the control panel, the terminal (steward ask) and the watchdog
    op      a player whose real UUID is in the server's ops.json
    guest   everyone else

A player's UUID is never taken from their name: a /claude request carries the UUID the server knows the player
by (the companion mod writes it), and for public chat it's read from the running server with
`data get entity NAME UUID` (an int array, turned into a UUID here). In offline mode anyone can pick any name,
but the UUID the server gives them is still the one that has to be in ops.json. Answers are cached for 10 minutes;
a failed lookup (server not answering) isn't cached and counts as a guest.
"""
import json
import os
import re
import struct
import threading
import time
import uuid as uuidlib

from steward import config, rcon

CACHE_S = 600
UUID_ARRAY = re.compile(r"\[I;\s*(-?\d+),\s*(-?\d+),\s*(-?\d+),\s*(-?\d+)\s*\]")


def int_array_to_uuid(ints):
    return str(uuidlib.UUID(bytes=b"".join(struct.pack(">i", int(x)) for x in ints)))


def parse_uuid(out):
    m = UUID_ARRAY.search(out or "")
    return int_array_to_uuid(m.groups()) if m else None


class Roles:
    def __init__(self, inst=None):
        self.inst = inst or config.instance()
        self.lock = threading.Lock()
        self.uuids = {}            # name lower -> (uuid or None, when)
        self.ops_key, self.ops = None, set()

    def op_uuids(self):
        path = self.inst.path("ops.json")
        try:
            st = os.stat(path)
            key = (st.st_mtime_ns, st.st_size)
        except OSError:
            return set()
        with self.lock:
            if key != self.ops_key:
                try:
                    with open(path, encoding="utf-8") as f:
                        self.ops = {str(o.get("uuid", "")).lower() for o in json.load(f) if isinstance(o, dict)}
                except (OSError, ValueError, AttributeError):
                    self.ops = set()
                self.ops_key = key
            return set(self.ops)

    def is_op_uuid(self, player_uuid):
        u = str(player_uuid or "").strip().lower()
        if not u:
            return False
        try:
            u = str(uuidlib.UUID(u))
        except ValueError:
            return False
        return u in self.op_uuids()

    def uuid_of(self, name):
        """The UUID the running server knows this online player by, or None."""
        key = (name or "").lower()
        now = time.time()
        with self.lock:
            hit = self.uuids.get(key)
            if hit and now - hit[1] < CACHE_S:
                return hit[0]
        if not re.fullmatch(r"[A-Za-z0-9_]{1,16}", name or ""):
            return None
        try:
            out = rcon.run(f"data get entity {name} UUID", self.inst)
        except (OSError, rcon.RconError):
            return None                              # not cached: try again next time
        u = parse_uuid(out)
        with self.lock:
            self.uuids[key] = (u, now)
        return u

    def role_for_name(self, name):
        return "op" if self.is_op_uuid(self.uuid_of(name)) else "guest"

    def role_for_uuid(self, player_uuid):
        return "op" if self.is_op_uuid(player_uuid) else "guest"

    def forget(self, name=None):
        with self.lock:
            if name:
                self.uuids.pop(name.lower(), None)
            else:
                self.uuids.clear()


def access(role, settings=None):
    """The access a role's Claude run gets: owner, op or guest (ops get the owner's with ops_full_access)."""
    settings = settings or config.load()
    if role == "op" and (settings.get("bridge") or {}).get("ops_full_access"):
        return "owner"
    return role if role in ("owner", "op", "guest") else "guest"
