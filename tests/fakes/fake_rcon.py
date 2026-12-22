"""A threaded RCON server speaking the Minecraft (Source) RCON protocol, for tests.

    srv = FakeRconServer(port=0, password="pw", handler=lambda cmd: "answer")
    srv.start(); ... srv.commands  # every command received, in order
    srv.stop()

The default handler answers list, save-all, save-off, save-on, stop and tellraw the way a server does; set
srv.players to change who is online. A handler returning None closes the connection (like a server going down).
"""
import socket
import struct
import threading


class FakeRconServer:
    def __init__(self, host="127.0.0.1", port=0, password="test", handler=None):
        self.password = password
        self.handler = handler or self.default_handler
        self.players = []
        self.commands = []
        self.on_stop = None
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind((host, port))
        self.sock.listen(16)
        self.port = self.sock.getsockname()[1]
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self.thread = None

    def default_handler(self, cmd):
        word = cmd.split(" ", 1)[0]
        if word == "list":
            names = ", ".join(self.players)
            return f"There are {len(self.players)} of a max of 20 players online: {names}"
        if word == "save-all":
            return "Saving the game (this may take a moment!)Saved the game"
        if word == "save-off":
            return "Automatic saving is now disabled"
        if word == "save-on":
            return "Automatic saving is now enabled"
        if word == "stop":
            if self.on_stop:
                self.on_stop()
            return "Stopping the server"
        if word in ("tellraw", "say", "tell", "msg"):
            return ""
        return f"Unknown or incomplete command: {cmd}"

    # ---------- protocol ----------
    @staticmethod
    def _recv_exact(conn, n):
        buf = b""
        while len(buf) < n:
            chunk = conn.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("closed")
            buf += chunk
        return buf

    @staticmethod
    def _send(conn, rid, kind, body):
        data = struct.pack("<ii", rid, kind) + body.encode("utf-8") + b"\x00\x00"
        conn.sendall(struct.pack("<i", len(data)) + data)

    def _serve(self, conn):
        authed = False
        try:
            while not self._stop.is_set():
                size = struct.unpack("<i", self._recv_exact(conn, 4))[0]
                payload = self._recv_exact(conn, size)
                rid, kind = struct.unpack("<ii", payload[:8])
                body = payload[8:-2].decode("utf-8", errors="replace")
                if kind == 3:
                    authed = body == self.password
                    self._send(conn, rid if authed else -1, 2, "")
                    continue
                if not authed:
                    self._send(conn, -1, 2, "")
                    continue
                with self._lock:
                    self.commands.append(body)
                answer = self.handler(body)
                if answer is None:
                    break
                self._send(conn, rid, 0, answer)
        except (ConnectionError, OSError, struct.error):
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _accept(self):
        self.sock.settimeout(0.2)
        while not self._stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            conn.settimeout(10)
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def start(self):
        self.thread = threading.Thread(target=self._accept, daemon=True)
        self.thread.start()
        return self

    def stop(self):
        self._stop.set()
        try:
            self.sock.close()
        except OSError:
            pass
        if self.thread:
            self.thread.join(2)
