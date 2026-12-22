"""HTTP for the installer and hosting: one small fetch function, and downloads with hash checks.

    from steward.install import net
    data = net.fetch(url)                     # bytes, with retries
    info = net.fetch_json(url)
    net.download(url, dest, sha1="...", progress=cb)   # to dest.part, checked, then renamed

Every request carries a plain User-Agent ("Steward/<version>") and nothing about the user. The tests replace
_urlopen (the one place a connection is made) with recorded answers.
"""
import hashlib
import json
import os
import time
import urllib.error
import urllib.request

from steward import __version__
from steward import fsutil

USER_AGENT = f"Steward/{__version__}"
CHUNK = 256 * 1024


class UserError(Exception):
    """Something went wrong in a way the message explains to the user in plain words."""


class NetError(UserError):
    def __init__(self, msg, status=None, body=b""):
        super().__init__(msg)
        self.status = status
        self.body = body


class HashMismatch(UserError):
    pass


def _urlopen(req, timeout):
    if os.environ.get("STEWARD_OFFLINE"):
        raise urllib.error.URLError("STEWARD_OFFLINE is set: Steward doesn't use the internet")
    return urllib.request.urlopen(req, timeout=timeout)


def _request(url, headers=None, data=None, method=None):
    if not url.lower().startswith(("https://", "http://")):
        raise NetError(f"Won't fetch {url}: only http and https addresses are used.")
    h = {"User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
    h.update(headers or {})
    if isinstance(data, (dict, list)):
        data = json.dumps(data).encode("utf-8")
        h.setdefault("Content-Type", "application/json")
    return urllib.request.Request(url, data=data, headers=h, method=method)


def _host(url):
    return urllib.request.urlparse(url).hostname or url


def _retry_wait(attempt):
    return min(8.0, 0.5 * 2 ** attempt)


def fetch(url, headers=None, data=None, method=None, timeout=30, retries=3):
    """The body of url as bytes. Retries on connection errors, 429 and 5xx; a 4xx answer fails at once."""
    last = None
    for attempt in range(retries + 1):
        try:
            with _urlopen(_request(url, headers, data, method), timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            body = b""
            try:
                body = e.read()
            except Exception:
                pass
            last = NetError(f"{_host(url)} answered {e.code} {e.reason or ''}".strip(), e.code, body)
            if e.code != 429 and e.code < 500:
                raise last
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            reason = getattr(e, "reason", e)
            last = NetError(f"Couldn't reach {_host(url)} ({reason}). Check the internet connection.")
        if attempt < retries:
            time.sleep(_retry_wait(attempt))
    raise last


def fetch_json(url, headers=None, **kw):
    h = {"Accept": "application/json"}
    h.update(headers or {})
    raw = fetch(url, h, **kw)
    try:
        return json.loads(raw.decode("utf-8"))
    except ValueError:
        raise NetError(f"{_host(url)} sent something that isn't JSON.")


def fetch_text(url, headers=None, **kw):
    return fetch(url, headers, **kw).decode("utf-8", "replace")


def file_hash(path, algo):
    h = hashlib.new(algo)
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def download(url, dest, sha1=None, sha256=None, sha512=None, progress=None, headers=None, size=None,
             timeout=60, retries=3):
    """Downloads url to dest (via dest.part), checking every hash given. progress(done_bytes, total_bytes|None).

    A file that fails a hash check is deleted and HashMismatch raised; nothing is left at dest.
    """
    want = {k: v.strip().lower() for k, v in (("sha1", sha1), ("sha256", sha256), ("sha512", sha512)) if v}
    os.makedirs(os.path.dirname(os.path.abspath(dest)) or ".", exist_ok=True)
    part = dest + ".part"
    last = None
    for attempt in range(retries + 1):
        hashers = {k: hashlib.new(k) for k in want}
        try:
            with _urlopen(_request(url, headers), timeout) as r, open(part, "wb") as f:
                hdrs = getattr(r, "headers", None)
                total = size or (_int(hdrs.get("Content-Length")) if hdrs is not None else None)
                done = 0
                while True:
                    block = r.read(CHUNK)
                    if not block:
                        break
                    f.write(block)
                    for h in hashers.values():
                        h.update(block)
                    done += len(block)
                    if progress:
                        progress(done, total)
            break
        except urllib.error.HTTPError as e:
            last = NetError(f"{_host(url)} answered {e.code} {e.reason or ''}".strip(), e.code)
            if e.code != 429 and e.code < 500:
                _rm(part)
                raise last
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            last = NetError(f"Couldn't download from {_host(url)} ({getattr(e, 'reason', e)}).")
        _rm(part)
        if attempt < retries:
            time.sleep(_retry_wait(attempt))
    else:
        raise last
    for k, h in hashers.items():
        if h.hexdigest() != want[k]:
            _rm(part)
            raise HashMismatch(f"{os.path.basename(dest)} from {_host(url)} didn't match its {k} checksum, so it "
                               f"wasn't used. It may have been damaged on the way; try again.")
    fsutil.replace(part, dest)
    return dest


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _rm(p):
    try:
        os.remove(p)
    except OSError:
        pass
