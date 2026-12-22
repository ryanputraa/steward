"""Helpers for the panel tests: an HTTP client that keeps the login cookie, a stand-in for Claude, and
starting the panel in a thread."""
import http.client
import json
import socket
import threading
import time


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


PROPS = "#Minecraft server properties\nmotd=A Minecraft Server\nmax-players=20\ndifficulty=easy\n" \
        "enable-rcon=true\nrcon.password=secret\nrcon.port=25575\nwhite-list=false\nlevel-name=world\n"


class Client:
    def __init__(self, port, https=False):
        self.port, self.https, self.cookie = port, https, None

    def request(self, method, path, body=None, headers=None, raw=None):
        if self.https:
            import ssl
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            c = http.client.HTTPSConnection("127.0.0.1", self.port, timeout=10, context=ctx)
        else:
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": f"127.0.0.1:{self.port}"}
        if self.cookie:
            h["Cookie"] = self.cookie
        data = raw
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        h.update(headers or {})
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        out = r.read()
        set_cookie = r.getheader("Set-Cookie")
        if set_cookie:
            self.cookie = set_cookie.split(";", 1)[0]
        c.close()
        try:
            parsed = json.loads(out)
        except ValueError:
            parsed = out
        return r.status, parsed, r

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, body=None, panel=True, headers=None, raw=None):
        h = {"X-Panel": "1"} if panel else {}
        h.update(headers or {})
        return self.request("POST", path, body if raw is None else None, h, raw=raw)


class FakeBridge:
    def __init__(self):
        self.history, self.calls = [], []

    def panel_ask(self, text):
        self.calls.append(("ask", text))
        self.history.append({"ts": time.time(), "role": "user", "text": text})
        self.history.append({"ts": time.time(), "role": "claude", "text": "Done: " + text})
        return "queued"

    def panel_stop(self):
        self.calls.append(("stop",))

    def panel_forget(self):
        self.calls.append(("forget",))
        self.history.clear()

    def status(self):
        return {"busy": False, "model": "sonnet"}

    def panel_history(self, n):
        return self.history[-n:]


def start_panel():
    from steward.panel import server
    stop = threading.Event()
    t = threading.Thread(target=server.serve, args=(stop,), daemon=True)
    t.start()
    return stop, t


def wait_up(port, https=False):
    end = time.time() + 10
    while time.time() < end:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
            return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError("the panel didn't start")
