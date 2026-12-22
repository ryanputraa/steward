"""Helpers shared by the installers: progress reports, safe archive extraction, running an installer process.

A progress callback is progress(fraction, message): fraction from 0 to 1 or None, message a line for the log or
None. scaled() maps a part of the work onto a slice of the whole bar.
"""
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import zipfile

from steward.install.net import UserError

WIN = sys.platform.startswith("win")


def report(progress, frac=None, msg=None):
    if progress:
        progress(frac, msg)


def scaled(progress, start, end):
    """A callback for one part of the work, mapped onto start..end of the whole."""
    def cb(frac=None, msg=None):
        if progress:
            progress(None if frac is None else start + (end - start) * max(0.0, min(1.0, frac)), msg)
    return cb


def bytes_cb(progress, label=None):
    """A net.download progress callback (done, total) that reports a fraction."""
    def cb(done, total):
        if progress and total:
            progress(done / total, None)
    return cb


def safe_join(base, rel):
    """base/rel, refusing absolute paths, drive letters and .. that would leave base."""
    rel = rel.replace("\\", "/")
    if rel.startswith("/") or (len(rel) > 1 and rel[1] == ":") or any(p == ".." for p in rel.split("/")):
        raise UserError(f"Refused a file with an unsafe path: {rel}")
    out = os.path.normpath(os.path.join(base, rel))
    root = os.path.normpath(base)
    if os.path.commonpath([out, root]) != root:
        raise UserError(f"Refused a file with an unsafe path: {rel}")
    return out


def extract_zip(zf_path, dest, prefix="", strip=""):
    """Extracts the members under prefix (removing prefix and then strip from their names) into dest. Returns count."""
    n = 0
    with zipfile.ZipFile(zf_path) as z:
        for info in z.infolist():
            name = info.filename.replace("\\", "/")
            if prefix:
                if not name.startswith(prefix):
                    continue
                name = name[len(prefix):]
            if strip:
                if not name.startswith(strip):
                    continue
                name = name[len(strip):]
            if not name or name.endswith("/"):
                if name:
                    os.makedirs(safe_join(dest, name), exist_ok=True)
                continue
            out = safe_join(dest, name)
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with z.open(info) as src, open(out, "wb") as f:
                shutil.copyfileobj(src, f)
            mode = (info.external_attr >> 16) & 0o777
            if mode and not WIN:
                os.chmod(out, mode | stat.S_IRUSR | stat.S_IWUSR)
            n += 1
    return n


def extract_tar(tar_path, dest):
    """Extracts a .tar.gz into dest, refusing members that would land outside it."""
    os.makedirs(dest, exist_ok=True)
    with tarfile.open(tar_path, "r:*") as t:
        if hasattr(tarfile, "data_filter"):
            t.extractall(dest, filter="data")
        else:                                   # older 3.11 builds: check by hand
            for m in t.getmembers():
                safe_join(dest, m.name)
                if (m.issym() or m.islnk()) and (os.path.isabs(m.linkname) or ".." in m.linkname.split("/")):
                    raise UserError(f"Refused an archive link with an unsafe target: {m.name}")
            t.extractall(dest)


def single_top_dir(path):
    """If path holds exactly one folder and nothing else, that folder; else path."""
    try:
        items = [i for i in os.listdir(path) if not i.startswith("__MACOSX")]
    except OSError:
        return path
    if len(items) == 1 and os.path.isdir(os.path.join(path, items[0])):
        return os.path.join(path, items[0])
    return path


def clear_quarantine(path, mac=None):
    """macOS: removes the quarantine mark from a program Steward downloaded (and everything under a folder), so
    Gatekeeper doesn't refuse to run it. Python's own downloads don't set the mark, but a file that arrived through
    a browser or a copied folder may carry it. Best effort; nothing elsewhere."""
    if not (sys.platform == "darwin" if mac is None else mac):
        return False
    try:
        r = subprocess.run(["xattr", "-dr", "com.apple.quarantine", path], capture_output=True, timeout=60)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def move_contents(src, dest):
    """Moves everything in src into dest, replacing files of the same name."""
    os.makedirs(dest, exist_ok=True)
    for name in os.listdir(src):
        s, d = os.path.join(src, name), os.path.join(dest, name)
        if os.path.isdir(s) and os.path.isdir(d):
            move_contents(s, d)
            shutil.rmtree(s, ignore_errors=True)
        else:
            if os.path.isdir(d):
                shutil.rmtree(d)
            elif os.path.exists(d):
                os.remove(d)
            shutil.move(s, d)


def run_logged(cmd, cwd, progress=None, timeout=1800, env=None):
    """Runs cmd, passing each output line to progress as a log line. Raises UserError when it fails."""
    kw = {}
    if WIN:
        kw["creationflags"] = 0x08000000
    try:
        p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             text=True, encoding="utf-8", errors="replace", env=env, **kw)
    except OSError as e:
        raise UserError(f"Couldn't run {os.path.basename(cmd[0])}: {e.strerror or e}")
    tail = []
    try:
        import threading
        timer = threading.Timer(timeout, p.kill)
        timer.start()
        for line in p.stdout:
            line = line.rstrip()
            if line:
                tail = (tail + [line])[-20:]
                report(progress, None, line)
        p.wait()
    finally:
        timer.cancel()
    if p.returncode != 0:
        raise UserError(f"{os.path.basename(cmd[0])} stopped with exit code {p.returncode}. "
                        + (f"Last lines: {' | '.join(tail[-3:])}" if tail else ""))
    return tail
