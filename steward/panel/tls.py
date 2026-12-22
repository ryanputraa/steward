"""The panel's HTTPS certificate: Steward/secrets/tls/cert.pem and key.pem.

A certificate already there is used as it is (hosting puts a Let's Encrypt one there when a domain is set).
Without one, a self-signed pair is made with the openssl command when the computer has it. The listener re-reads
the files when they change, so a renewed certificate is used without a restart.
"""
import ipaddress
import os
import shutil
import socket
import ssl
import subprocess

from steward import config

STATUS = {"enabled": False, "running": False, "port": None, "reason": "", "self_signed": None}


def paths():
    d = os.path.join(config.secrets_dir(), "tls")
    return os.path.join(d, "cert.pem"), os.path.join(d, "key.pem")


def _names():
    """The names and addresses the self-signed certificate is made for."""
    names, ips = {"localhost", socket.gethostname()}, {"127.0.0.1"}
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:
        import psutil
        for addrs in psutil.net_if_addrs().values():
            for a in addrs:
                if a.family == socket.AF_INET:
                    ips.add(a.address)
    except Exception:
        pass
    public = (config.get("hosting.public_address") or "").strip()
    if public:
        try:
            ipaddress.ip_address(public)
            ips.add(public)
        except ValueError:
            names.add(public)
    return sorted(n for n in names if n), sorted(ips)


def find_openssl():
    """openssl on PATH, or on Windows the one Git for Windows ships (Claude Code needs Git there, but Git puts
    only its cmd folder on PATH)."""
    exe = shutil.which("openssl")
    if exe or not config.is_windows():
        return exe
    roots = [os.environ.get(k) for k in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)", "LOCALAPPDATA")]
    git = shutil.which("git")
    if git:                                     # ...\Git\cmd\git.exe
        roots.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(git))))
    for r in filter(None, roots):
        for sub in (("Git", "mingw64", "bin"), ("Git", "usr", "bin"), ("Programs", "Git", "mingw64", "bin")):
            c = os.path.join(r, *sub, "openssl.exe")
            if os.path.isfile(c):
                return c
    return None


def ensure_cert():
    """(cert, key) paths, making a self-signed pair if none is there. Raises RuntimeError with a plain reason."""
    cert, key = paths()
    if os.path.exists(cert) and os.path.exists(key):
        return cert, key
    exe = find_openssl()
    if not exe:
        raise RuntimeError("HTTPS is off: there's no certificate yet, and this computer has no openssl command "
                           "to make one. Set a domain under Hosting to get one, or install OpenSSL.")
    os.makedirs(os.path.dirname(cert), exist_ok=True)
    names, ips = _names()
    san = ",".join([f"DNS:{n}" for n in names] + [f"IP:{i}" for i in ips])
    base = [exe, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256", "-days", "3650",
            "-keyout", key, "-out", cert, "-subj", "/CN=Steward panel"]
    kw = dict(capture_output=True, timeout=60)
    if os.name == "nt":
        kw["creationflags"] = 0x08000000
    try:
        r = subprocess.run(base + ["-addext", f"subjectAltName={san}"], **kw)
        if r.returncode != 0:          # OpenSSL before 1.1.1 has no -addext
            r = subprocess.run(base, **kw)
    except (OSError, subprocess.SubprocessError) as e:
        raise RuntimeError(f"HTTPS is off: openssl couldn't make a certificate ({e}).")
    if r.returncode != 0 or not (os.path.exists(cert) and os.path.exists(key)):
        msg = (r.stderr or b"").decode("utf-8", "replace").strip().splitlines()[-1:] or ["no details"]
        raise RuntimeError(f"HTTPS is off: openssl couldn't make a certificate ({msg[0]}).")
    if os.name != "nt":
        os.chmod(key, 0o600)
    with open(os.path.join(os.path.dirname(cert), "self_signed"), "w") as f:
        f.write("made by Steward\n")
    return cert, key


def self_signed():
    cert, _ = paths()
    return os.path.exists(os.path.join(os.path.dirname(cert), "self_signed"))


class Context:
    """An SSL context that follows the files on disk."""

    def __init__(self):
        self._ctx, self._stamp = None, None

    def get(self):
        cert, key = paths()
        stamp = (os.path.getmtime(cert), os.path.getmtime(key))
        if stamp != self._stamp:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            ctx.load_cert_chain(cert, key)
            self._ctx, self._stamp = ctx, stamp
        return self._ctx
