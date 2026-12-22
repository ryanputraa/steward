"""The control panel's web server: the JSON API (api.py) and the page itself (web/).

    from steward.panel import server
    server.serve(stop_event)      # until stop_event is set (or forever without one)

It listens on 127.0.0.1:<panel.port>, or on every address when panel.remote is on, plus HTTPS on
panel.https_port when panel.https is on. On this computer no login is needed; other devices log in with the panel
password (auth.py). Every POST must carry the header X-Panel: 1, which the panel's own page adds and a form or
script on another website can't (the browser would have to ask first, and the panel never agrees), so other
websites can't make the panel do anything.
"""
import http.server
import json
import logging
import os
import shutil
import socket
import socketserver
import threading
import urllib.parse

from steward import config
from steward.panel import api, auth, tls
from steward.panel.files import IMAGES, Denied, ext

log = logging.getLogger("steward.panel")
WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
JSON_MAX = 12 * 2 ** 20
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon",
         ".json": "application/json", ".webmanifest": "application/manifest+json"}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https:; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


def _q(q, name, default=""):
    return (q.get(name) or [default])[0]


def _int(v, default, lo, hi):
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "Steward"
    sys_version = ""

    def log_message(self, *a):
        pass

    # ---------- who is asking ----------
    def tls(self):
        return getattr(self.server, "is_tls", False)

    def client_ip(self):
        return self.client_address[0]

    def local(self):
        return auth.is_local(self.client_ip())

    def access(self):
        return auth.access(self.client_ip(), self.headers.get("Host"), self.headers.get("Cookie"),
                           getattr(self.server, "ports", ()))

    def same_origin(self):
        """A browser names the page a POST comes from; it must be the panel's own address."""
        origin = self.headers.get("Origin")
        if not origin or origin == "null":
            return origin is None
        return urllib.parse.urlparse(origin).netloc.lower() == (self.headers.get("Host") or "").lower()

    # ---------- answers ----------
    def end_headers(self):
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        super().end_headers()

    def send_json(self, data, code=200, headers=None):
        body = json.dumps(data, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > JSON_MAX:
            raise Denied("That's too much to send at once.")
        try:
            data = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            raise Denied("The panel sent something it couldn't read.")
        if not isinstance(data, dict):
            raise Denied("The panel sent something it couldn't read.")
        return data

    def send_file(self, real, q):
        size = os.path.getsize(real)
        name = os.path.basename(real)
        inline = _q(q, "inline") == "1" and ext(name) in IMAGES
        self.send_response(200)
        self.send_header("Content-Type", IMAGES[ext(name)] if inline else "application/octet-stream")
        self.send_header("Content-Disposition", ("inline" if inline else "attachment") +
                         "; filename*=UTF-8''" + urllib.parse.quote(name))
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with open(real, "rb") as f:
            shutil.copyfileobj(f, self.wfile, 2 ** 20)

    def send_zip(self, fb, real):
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" +
                         urllib.parse.quote((os.path.basename(real) or "server") + ".zip"))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")       # no length known: the end of the connection ends the file
        self.end_headers()
        fb.stream_zip(real, self.wfile)

    def send_static(self, path):
        rel = path.strip("/") or "index.html"
        full = os.path.realpath(os.path.join(WEB, *[p for p in rel.split("/") if p not in ("", ".", "..")]))
        if not full.startswith(os.path.realpath(WEB) + os.sep) or not os.path.isfile(full):
            if "." in os.path.basename(rel):            # a missing file, not a page of the app
                return self.send_json({"error": "not found"}, 404)
            full = os.path.join(WEB, "index.html")
        with open(full, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", TYPES.get(os.path.splitext(full)[1].lower(), "application/octet-stream"))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def bad_host(self):
        port = self.server.server_address[1]
        return self.send_json({"ok": False, "error": f"Open the panel at http://127.0.0.1:{port}/"}, 403)

    # ---------- GET ----------
    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(url.query)
        who = self.access()
        if who == "bad_host":
            return self.bad_host()
        if not url.path.startswith("/api/"):
            return self.send_static(url.path)
        if url.path == "/api/me":
            authed = who == "ok"
            return self.send_json({"authed": authed, "local": self.local(), "password_set": auth.password_set(),
                                   "tls": self.tls(), "setup_needed": api.setup_needed() if authed else None})
        if who != "ok":
            return self.send_json({"ok": False, "error": "login"}, 401)
        try:
            if url.path == "/api/files/download":
                fb = api.browser()
                real, kind = fb.open_download(_q(q, "path"))
                try:
                    return self.send_file(real, q) if kind == "file" else self.send_zip(fb, real)
                except OSError:
                    return                   # the browser stopped the download
            routes = {
                "/api/state": api.state,
                "/api/setup": api.setup_get,
                "/api/setup/packs": lambda: api.pack_search(_q(q, "source", "modrinth"), _q(q, "q"),
                                                            _int(_q(q, "limit"), 20, 1, 50)),
                "/api/setup/versions": lambda: api.pack_versions(_q(q, "source"), _q(q, "id")),
                "/api/setup/mc_versions": lambda: api.mc_versions(_q(q, "loader")),
                "/api/setup/loader_versions": lambda: api.loader_versions(_q(q, "loader"), _q(q, "mc")),
                "/api/jobs": lambda: api.job_status(_q(q, "id")),
                "/api/players": api.players,
                "/api/log": lambda: api.log_lines(_q(q, "cursor")),
                "/api/claude": lambda: api.claude_get(_int(_q(q, "n"), 80, 1, 500)),
                "/api/settings": api.settings_get,
                "/api/backups": api.backups_get,
                "/api/changes": lambda: api.changes_get(_int(_q(q, "n"), 50, 1, 500)),
                "/api/activity": lambda: api.activity_get(_int(_q(q, "n"), 300, 1, 5000)),
                "/api/costs": lambda: api.costs_get(_int(_q(q, "days"), 30, 1, 365)),
                "/api/hosting": api.hosting_get,
                "/api/files": lambda: api.browser().listing(_q(q, "path")),
                "/api/files/read": lambda: api.browser().read_text(_q(q, "path")),
            }
            if url.path in routes:
                return self.send_json(routes[url.path]())
            return self.send_json({"ok": False, "error": "not found"}, 404)
        except Exception as e:
            return self.fail(e, url.path)

    def fail(self, e, path):
        if isinstance(e, api.Unavailable):
            return self.send_json({"ok": False, "error": str(e), "unavailable": True})
        if isinstance(e, Denied):
            return self.send_json({"ok": False, "error": str(e)}, 403 if self.command == "GET" else 200)
        if any(c.__name__ == "UserError" for c in type(e).__mro__):
            # steward.install.net.UserError and its kinds (NetError, HashMismatch): already plain words
            return self.send_json({"ok": False, "error": str(e)})
        if isinstance(e, OSError) and path.startswith("/api/files"):
            return self.send_json({"ok": False, "error": f"The computer said: {e.strerror or e}"})
        log.exception("panel request %s failed", path)
        return self.send_json({"ok": False, "error": f"Something went wrong: {type(e).__name__}: {e}"}, 500)

    # ---------- POST ----------
    def do_POST(self):
        url = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(url.query)
        who = self.access()
        if who == "bad_host":
            return self.bad_host()
        if self.headers.get("X-Panel") != "1" or not self.same_origin():
            return self.send_json({"ok": False, "error": "Not from the panel."}, 403)
        try:
            if url.path == "/api/login":
                return self.login(self.read_json())
            if who != "ok":
                return self.send_json({"ok": False, "error": "login"}, 401)
            if url.path == "/api/logout":
                auth.end_session(auth.cookie_sid(self.headers.get("Cookie")))
                return self.send_json({"ok": True}, headers={
                    "Set-Cookie": f"{auth.COOKIE}=; Max-Age=0; Path=/; HttpOnly; SameSite=Strict"})
            if url.path == "/api/files/upload":       # the body is the file itself, saved as it arrives
                return self.send_json(api.browser().upload(_q(q, "path"), _q(q, "name"),
                                                           int(self.headers.get("Content-Length") or 0), self.rfile,
                                                           _q(q, "overwrite") == "1"))
            body = self.read_json()
            local = self.local()
            routes = {
                "/api/server": lambda: api.server_action(body),
                "/api/command": lambda: api.command(body),
                "/api/player": lambda: api.player_action(body),
                "/api/claude": lambda: api.claude_post(body),
                "/api/settings": lambda: api.settings_post(body),
                "/api/backups": lambda: api.backups_post(body),
                "/api/changes": lambda: api.changes_post(body),
                "/api/setup": lambda: api.setup_post(body),
                "/api/hosting": lambda: api.hosting_post(body, local),
                "/api/password": lambda: api.password_post(body, local),
                "/api/files": lambda: api.browser().action(body),
            }
            if url.path in routes:
                return self.send_json(routes[url.path]())
            return self.send_json({"ok": False, "error": "not found"}, 404)
        except Exception as e:
            return self.fail(e, url.path)

    def login(self, body):
        if self.local():
            return self.send_json({"ok": True})
        ok, error, code, sid = auth.login(self.client_ip(), body.get("password", ""))
        if not ok:
            log.info("wrong panel password from %s", self.client_ip())
            return self.send_json({"ok": False, "error": error}, code)
        log.info("panel login from %s", self.client_ip())
        secure = "; Secure" if self.tls() else ""
        return self.send_json({"ok": True}, headers={
            "Set-Cookie": f"{auth.COOKIE}={sid}; Max-Age={auth.SESSION_DAYS * 86400}; Path=/; HttpOnly; "
                          f"SameSite=Strict{secure}"})


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    # on Windows SO_REUSEADDR lets a second program take the same port, so it stays off there
    allow_reuse_address = os.name != "nt"
    is_tls = False
    ports = ()

    def handle_error(self, request, client_address):
        pass                         # dropped connections and scanners: nothing to report


class TLSServer(Server):
    """The same panel over HTTPS. Each connection is wrapped with the certificate as it is on disk then, so a
    renewed certificate is used without a restart; the handshake runs in the connection's own thread, so a slow
    or broken client can't hold up the others."""
    is_tls = True

    def __init__(self, *a, **kw):
        self.ctx = tls.Context()
        super().__init__(*a, **kw)

    def get_request(self):
        sock, addr = self.socket.accept()
        sock.settimeout(30)
        return self.ctx.get().wrap_socket(sock, server_side=True, do_handshake_on_connect=False), addr


def make_servers(settings=None):
    """The listeners for the panel settings: [http] or [http, https]. Raises OSError if the port is taken."""
    p = (settings or config.load())["panel"]
    host = "0.0.0.0" if p.get("remote") else "127.0.0.1"
    ports = (int(p["port"]), int(p["https_port"]))
    httpd = Server((host, ports[0]), Handler)
    httpd.ports = ports
    out = [httpd]
    tls.STATUS.update(enabled=bool(p.get("https")), running=False, port=ports[1], reason="")
    if p.get("https"):
        try:
            tls.ensure_cert()
            tls.Context().get()           # a broken certificate shows here, not at the first visitor
            httpsd = TLSServer((host, ports[1]), Handler)
            httpsd.ports = ports
            out.append(httpsd)
            tls.STATUS.update(running=True, self_signed=tls.self_signed())
        except RuntimeError as e:
            tls.STATUS["reason"] = str(e)
        except OSError as e:
            tls.STATUS["reason"] = f"HTTPS is off: port {ports[1]} couldn't be used ({e.strerror or e})."
        except Exception as e:
            tls.STATUS["reason"] = f"HTTPS is off: the certificate couldn't be loaded ({e})."
        if tls.STATUS["reason"]:
            log.warning(tls.STATUS["reason"])
    else:
        tls.STATUS["reason"] = "HTTPS is turned off in the panel settings."
    return out


def serve(stop_event=None):
    """Runs the panel until stop_event is set (forever without one). Returns False if it couldn't start."""
    try:
        servers = make_servers()
    except OSError as e:
        log.error("the panel couldn't use port %s: %s", config.get("panel.port"), e)
        return False
    threads = [threading.Thread(target=s.serve_forever, name=f"panel-{s.server_address[1]}", daemon=True)
               for s in servers]
    for t in threads:
        t.start()
    log.info("panel on %s", ", ".join(f"{'https' if s.is_tls else 'http'}://{s.server_address[0]}:"
                                      f"{s.server_address[1]}" for s in servers))
    try:
        if stop_event is None:
            threading.Event().wait()
        else:
            stop_event.wait()
    finally:
        for s in servers:
            s.shutdown()
            s.server_close()
        tls.STATUS["running"] = False
    return True


def answering(port=None, timeout=1.0):
    """The panel is up on this computer."""
    port = port or config.get("panel.port")
    try:
        socket.create_connection(("127.0.0.1", int(port)), timeout=timeout).close()
        return True
    except OSError:
        return False


def main(args=None):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    return 0 if serve() else 1


if __name__ == "__main__":
    main()
