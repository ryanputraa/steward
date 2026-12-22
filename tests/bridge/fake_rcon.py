"""A small threaded RCON server for the bridge tests (Source RCON protocol, as Minecraft speaks it).

    srv = FakeRcon(password="pw").start()      srv.port, srv.commands (everything received), srv.stop()
    srv.online = ["Alex"]                       what `list` answers
    srv.uuids = {"Alex": "uuid-string"}         what `data get entity NAME UUID` answers
"""
import socket
import struct
import threading
import uuid as uuidlib


def uuid_to_ints(u):
    b = uuidlib.UUID(u).bytes
    return [struct.unpack(">i", b[i:i + 4])[0] for i in range(0, 16, 4)]


class FakeRcon:
    def __init__(self, password="pw"):
        self.password = password
        self.commands = []
        self.online = []
        self.uuids = {}
        self.down = False
        self.lock = threading.Lock()
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.sock.listen(16)
        self.running = False

    def start(self):
        self.running = True
        threading.Thread(target=self._accept, daemon=True).start()
        return self

    def stop(self):
        self.running = False
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass

    def answer(self, cmd):
        if cmd == "list":
            n = len(self.online)
            return f"There are {n} of a max of 20 players online: {', '.join(self.online)}"
        if cmd.startswith("data get entity ") and cmd.endswith(" UUID"):
            name = cmd.split()[3]
            if name in self.uuids:
                a, b, c, d = uuid_to_ints(self.uuids[name])
                return f"{name} has the following entity data: [I; {a}, {b}, {c}, {d}]"
            return "No entity was found"
        return ""

    def tellraws(self):
        with self.lock:
            return [c for c in self.commands if c.startswith("tellraw ")]

    def _accept(self):
        while self.running:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            if self.down:
                conn.close()
                continue
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    @staticmethod
    def _read(conn, n):
        buf = b""
        while len(buf) < n:
            chunk = conn.recv(n - len(buf))
            if not chunk:
                raise ConnectionError
            buf += chunk
        return buf

    @staticmethod
    def _send(conn, rid, kind, body):
        data = struct.pack("<ii", rid, kind) + body.encode("utf-8") + b"\x00\x00"
        conn.sendall(struct.pack("<i", len(data)) + data)

    def _serve(self, conn):
        try:
            while True:
                size = struct.unpack("<i", self._read(conn, 4))[0]
                payload = self._read(conn, size)
                rid, kind = struct.unpack("<ii", payload[:8])
                body = payload[8:-2].decode("utf-8")
                if kind == 3:
                    self._send(conn, rid if body == self.password else -1, 2, "")
                elif kind == 2:
                    with self.lock:
                        self.commands.append(body)
                    self._send(conn, rid, 0, self.answer(body))
        except (ConnectionError, OSError, struct.error):
            pass
        finally:
            conn.close()
