"""RCON: send commands to the running server.

Connections are opened for one batch of commands and closed straight after: the server waits for RCON clients
before it can stop, which is what made shutdowns hang on my own server. A command longer than about 1,450
bytes is dropped by the server, so commands are checked against MAX_BYTES and refused if too long (chat.py splits
messages to fit).

    from steward import rcon
    rcon.run("list")                       # one command -> answer
    rcon.run_many(["save-off", "save-all flush"])
    rcon.run("give Alex minecraft:apple", log=True)   # recorded in the action log with who asked

Command line (Claude uses this):  steward rcon "command" ["command" ...]
"""
import re
import socket
import struct

from steward import config, props

MAX_BYTES = 1446


class RconError(OSError):
    pass


class Connection:
    def __init__(self, host, port, password, timeout=15):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.req = 10
        if self._packet(3, password, auth=True) is None:
            self.close()
            raise RconError("RCON password refused")

    def _read(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise RconError("connection closed")
            buf += chunk
        return buf

    def _send(self, rid, kind, body):
        data = struct.pack("<ii", rid, kind) + body.encode("utf-8") + b"\x00\x00"
        self.sock.sendall(struct.pack("<i", len(data)) + data)

    def _receive(self):
        size = struct.unpack("<i", self._read(4))[0]
        payload = self._read(size)
        return struct.unpack("<i", payload[:4])[0], payload[8:-2]

    def _packet(self, kind, body, auth=False):
        self.req += 1
        rid = self.req
        self._send(rid, kind, body)
        got_id, data = self._receive()
        if auth:
            # some servers send an empty RESPONSE_VALUE before the auth answer
            if got_id == rid and data == b"" and kind == 3:
                pass
            if got_id == -1:
                return None
            return b""
        parts = [data]
        # A long answer comes as several 4096 byte packets back to back. A full packet means more may follow; the
        # short timeout covers an answer that is an exact multiple of 4096. (Sending a second request to mark the
        # end doesn't work: the server drops the connection when two packets arrive in one read.)
        self.sock.settimeout(2)
        try:
            while len(parts[-1]) >= 4090:
                parts.append(self._receive()[1])
        except socket.timeout:
            pass
        finally:
            self.sock.settimeout(15)
        return re.sub("\u00a7.", "", b"".join(parts).decode("utf-8", errors="replace"))

    def cmd(self, command):
        command = command.lstrip("/")
        if len(command.encode("utf-8")) > MAX_BYTES:
            raise RconError(f"command is {len(command.encode('utf-8'))} bytes; the server drops anything over "
                            f"{MAX_BYTES}. Split it into smaller commands.")
        return self._packet(2, command)

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def settings(inst=None):
    """(host, port, password) from server.properties, or raises RconError when RCON is off."""
    inst = inst or config.instance()
    p = props.read(inst.props_file)
    if p.get("enable-rcon", "false").lower() != "true" or not p.get("rcon.password"):
        raise RconError("RCON is not enabled in server.properties (steward setup turns it on)")
    return "127.0.0.1", int(p.get("rcon.port") or 25575), p.get("rcon.password")


def run_many(commands, inst=None, log=False):
    """Runs the commands over one short connection and closes it. Returns the answers."""
    from steward import actions
    host, port, password = settings(inst)
    c = Connection(host, port, password)
    out = []
    try:
        for command in commands:
            answer = c.cmd(command)
            out.append(answer)
            if log:
                actions.record("rcon", command.lstrip("/"), answer, inst)
    finally:
        c.close()
    return out


def run(command, inst=None, log=False):
    return run_many([command], inst, log)[0]


def available(inst=None):
    try:
        run("list", inst)
        return True
    except (OSError, RconError):
        return False


def online_players(inst=None):
    """Names of the players online, or None when the server doesn't answer."""
    try:
        out = run("list", inst)
    except (OSError, RconError):
        return None
    m = re.search(r"There are (\d+) of a max(?:imum)? of \d+ players online:?\s*(.*)", out, re.S)
    if not m:
        m = re.search(r"online:\s*(.*)", out, re.S)
        if not m:
            return []
        names = m.group(1)
    else:
        names = m.group(2)
    return [n.strip() for n in names.split(",") if n.strip()]


# ---------- what ops may run ----------
# Owner only: commands that hand out power, take the server down or open it up, or run commands we can't see.
# Ops are trusted players, but an op's conversation can carry text other people wrote (chat, signs, books, notes),
# so Claude may be talked into a command the op never asked for. This list is a backstop, not the boundary.
OWNER_ONLY = {
    "op": "hands out op", "deop": "takes op away", "stop": "stops the server (use steward restart)",
    "ban-ip": "bans everyone on an address", "pardon-ip": "lifts an address ban",
    "save-off": "turns off world saving", "lp": "changes permissions", "luckperms": "changes permissions",
    "perm": "changes permissions", "permissions": "changes permissions", "ftbranks": "changes ranks",
}
COMMAND_BLOCK = re.compile(r"command_block|commandblock|\bCommand\s*:", re.I)


def _words(command):
    return command.strip().lstrip("/").split()


def _base(word):
    return word.lower().split(":", 1)[1] if word.lower().startswith("minecraft:") else word.lower()


def refusal(command, role="owner", players_online=None):
    """None when this role may run the command now, else the reason. The owner may run anything."""
    if role == "owner":
        return None
    if role != "op":
        return "Guests can't run server commands."
    words = _words(command)
    if not words:
        return None
    # commands that run another command: execute ... run X and return run X (1.20.3 and later). Every word "run"
    # in them is taken as a possible start of the command that runs, so a player or tag named "run" earlier in
    # the line (execute as run run op X) can't hide the real one.
    starts = [words]
    if _base(words[0]) in ("execute", "return"):
        starts += [words[i + 1:] for i, w in enumerate(words) if w.lower() == "run"]
    for ws in starts:
        if not ws or _base(ws[0]) in ("execute", "return", "run"):
            continue
        base = _base(ws[0])
        if base in OWNER_ONLY:
            return f"/{base} {OWNER_ONLY[base]}, so only the owner can run it."
        if base == "whitelist" and len(ws) > 1 and ws[1].lower() == "off":
            return "Turning the whitelist off lets anyone join, so only the owner can do it."
        if base == "reload" and players_online:
            return ("/reload freezes everyone who's online. Queue it instead: steward queue add reload "
                    "(it runs when nobody is on).")
    if COMMAND_BLOCK.search(command):
        return "Command blocks run commands nobody sees, so only the owner can place or edit them."
    return None


def main(args):
    if not args:
        print(__doc__)
        return 1
    from steward import runctx
    ctx = runctx.current()
    if ctx.role != "owner":
        online = None
        if any(_base((_words(a) or [""])[0]) in ("reload", "execute", "return") for a in args):
            online = online_players()
        for a in args:
            why = refusal(a, ctx.role, online)
            if why:
                print(f"Not run: {why}")
                return 3
    try:
        for answer in run_many(args, log=True):
            print(answer if answer.strip() else "(no output)")
    except (OSError, RconError) as e:
        print(f"RCON failed: {e}")
        return 1
    return 0
