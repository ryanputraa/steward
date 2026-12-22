"""The panel's file browser: browse, open, edit, upload, download, rename and delete inside the server folder and
nowhere else on the computer.

Every path the panel sends is relative to the server folder. A path that leads out of it (.., a drive letter, or a
link or junction whose target is outside) is refused. Deleting moves things to .steward_trash in the server folder,
in a folder named by when they were deleted, where Put back returns them; deleting inside the trash is for good.

    fb = Browser(inst.server_dir)
    fb.listing("config")
    fb.action({"action": "delete", "path": "config/old.toml"})
"""
import os
import re
import shutil
import time
import zipfile

from steward import fsutil

TRASH = ".steward_trash"
TEXT_MAX = 4 * 2 ** 20          # bigger text files open read only, showing the end (logs)
UPLOAD_MAX = 4 * 2 ** 30
KEEP_FREE = 2 * 2 ** 30         # uploads leave at least this much space on the disk
BAD_NAME = re.compile(r'[<>:"|?*\x00-\x1f]|[. ]$|^(con|prn|aux|nul|com\d|lpt\d)(\..*)?$', re.I)
IMAGES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
          ".webp": "image/webp"}


class Denied(Exception):
    """A request the panel refuses; the message is shown to the user."""


def _norm(p):
    return os.path.normcase(p)


def _is_link(path):
    return os.path.islink(path) or (hasattr(os.path, "isjunction") and os.path.isjunction(path))


def ext(name):
    n = name.lower()
    if n.endswith(".disabled"):
        return ".disabled"
    return os.path.splitext(n)[1]


def _decode(data):
    if b"\x00" in data[:8192]:
        return "", False
    try:
        return data.decode("utf-8"), True
    except UnicodeDecodeError as e:
        if e.start > len(data) - 4:               # cut through a character at the end
            return data[:e.start].decode("utf-8", errors="replace"), True
        try:
            return data.decode("cp1252"), True
        except UnicodeDecodeError:
            return "", False


class Browser:
    def __init__(self, root):
        self.root = os.path.realpath(root)

    # ---------- paths ----------
    def _within(self, real):
        r = _norm(real)
        top = _norm(self.root)
        return r == top or r.startswith(top.rstrip(os.sep) + os.sep)

    def _parts(self, rel):
        parts = [p for p in (rel or "").replace("\\", "/").split("/") if p not in ("", ".")]
        for p in parts:
            if p == ".." or BAD_NAME.search(p):
                raise Denied(f"Not a usable name: {p}")
        return parts

    def resolve(self, rel):
        """(clean relative path, real path) for a path inside the server folder, following links; Denied when
        it, or what it leads to, is outside."""
        parts = self._parts(rel)
        real = os.path.realpath(os.path.join(self.root, *parts))
        if not self._within(real):
            raise Denied("That's outside the server folder.")
        return "/".join(parts), real

    def entry(self, rel):
        """(clean relative path, path) of an entry itself, not following a link at the end: what rename and
        delete act on, so deleting a link removes the link and never what it points to. Its folder must be
        inside the server folder."""
        parts = self._parts(rel)
        if not parts:
            raise Denied("That's the server folder itself.")
        parent = os.path.realpath(os.path.join(self.root, *parts[:-1]))
        if not self._within(parent):
            raise Denied("That's outside the server folder.")
        path = os.path.join(parent, parts[-1])
        if not _is_link(path) and not self._within(os.path.realpath(path)):
            raise Denied("That's outside the server folder.")
        return "/".join(parts), path

    def inside(self, path):
        """path is really in the server folder: not a link or junction that leads out of it."""
        if _is_link(path):
            return False
        return self._within(os.path.realpath(path))

    def rel_of(self, path):
        r = os.path.relpath(path, self.root).replace("\\", "/")
        return "" if r == "." else r

    # ---------- reading ----------
    def listing(self, rel):
        rel, real = self.resolve(rel)
        if not os.path.isdir(real):
            raise Denied("That folder doesn't exist.")
        out = []
        with os.scandir(real) as it:
            for e in it:
                link = e.is_symlink() or (hasattr(os.path, "isjunction") and os.path.isjunction(e.path))
                try:
                    st = e.stat()
                    is_dir = e.is_dir()
                except OSError:
                    st, is_dir = None, False
                row = {"name": e.name, "dir": is_dir, "size": None if is_dir or not st else st.st_size,
                       "mtime": st.st_mtime if st else None}
                if link:
                    row["link"] = True
                    row["outside"] = not self._within(os.path.realpath(e.path))
                out.append(row)
        out.sort(key=lambda x: (not x["dir"], x["name"].lower()))
        low = rel.lower()
        return {"path": rel, "entries": out, "mods": low == "mods", "trash": low == TRASH or low.startswith(TRASH + "/"),
                "root_name": os.path.basename(self.root) or self.root}

    def read_text(self, rel):
        rel, real = self.resolve(rel)
        if not os.path.isfile(real):
            raise Denied("That file doesn't exist.")
        st = os.stat(real)
        size = st.st_size
        e = ext(real)
        base = {"path": rel, "size": size, "mtime": str(st.st_mtime_ns), "name": os.path.basename(real)}
        if e in IMAGES:
            return dict(base, kind="image")
        if e == ".gz":
            import gzip
            try:
                with gzip.open(real, "rb") as f:
                    data = f.read(TEXT_MAX + 1)
            except (OSError, EOFError):
                return dict(base, kind="binary")
            text, ok = _decode(data[:TEXT_MAX])
            if not ok:
                return dict(base, kind="binary")
            return dict(base, kind="text", text=text, readonly=True, truncated=len(data) > TEXT_MAX,
                        note="Packed log, shown unpacked. Read only.")
        tail = size > TEXT_MAX
        with open(real, "rb") as f:
            if tail:
                f.seek(size - TEXT_MAX)
            data = f.read(TEXT_MAX)
        if tail:
            data = data[data.find(b"\n") + 1:]
        text, ok = _decode(data)
        if not ok:
            return dict(base, kind="binary")
        return dict(base, kind="text", text=text, readonly=tail, truncated=tail,
                    note="Too big to edit here; showing the last 4 MB. Download it for the whole file." if tail else "")

    def open_download(self, rel):
        """(real path, kind) with kind 'file' or 'dir'."""
        rel, real = self.resolve(rel)
        if os.path.isfile(real):
            return real, "file"
        if os.path.isdir(real):
            return real, "dir"
        raise Denied("Not found.")

    def stream_zip(self, real, out):
        """Writes folder real as a zip to the stream out as it goes (no copy on disk). Links are skipped, and so
        are files the server holds locked (session.lock). Stored without compression: worlds are compressed
        already, and the CPU is for the server."""
        base = os.path.dirname(real)
        with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED, allowZip64=True) as z:
            for d, dirs, names in os.walk(real):
                dirs[:] = [x for x in dirs if self.inside(os.path.join(d, x)) and x != TRASH]
                for name in names:
                    p = os.path.join(d, name)
                    if not self.inside(p):
                        continue
                    try:
                        z.write(p, os.path.relpath(p, base))
                    except (PermissionError, FileNotFoundError):
                        continue

    # ---------- changing ----------
    def trash_path(self, rel):
        stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
        dest = os.path.join(self.root, TRASH, stamp, *rel.split("/"))
        n = 1
        while os.path.lexists(dest):
            n += 1
            dest = os.path.join(self.root, TRASH, f"{stamp}_{n}", *rel.split("/"))
        return dest

    @staticmethod
    def _move(src, dst):
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            os.rename(src, dst)
        except PermissionError:
            raise Denied("The computer won't let go of it: the server has it open. Stop the server first.")

    @staticmethod
    def _name(body):
        name = (body.get("name") or "").strip()
        if not name or "/" in name or "\\" in name:
            raise Denied("Type a name.")
        return name

    def _cleanup_trash_folder(self, stamp_dir):
        for d, _, _ in sorted(os.walk(stamp_dir), key=lambda x: -len(x[0])):
            try:
                os.rmdir(d)                   # only empty folders go
            except OSError:
                pass

    def action(self, body):
        a = body.get("action")
        if a in ("mkdir", "newfile"):
            rel, real = self.resolve(body.get("path", ""))
            if not os.path.isdir(real):
                raise Denied("That folder doesn't exist.")
            name = self._name(body)
            _, dst = self.entry((rel + "/" if rel else "") + name)
            if os.path.lexists(dst):
                raise Denied(f"{name} is already there.")
            if a == "mkdir":
                os.makedirs(dst)
            else:
                open(dst, "x").close()
            return {"ok": True, "path": self.rel_of(dst)}

        if a in ("rename", "delete", "restore"):
            rel, path = self.entry(body.get("path", ""))
            if not os.path.lexists(path):
                raise Denied("It isn't there any more.")
            low = rel.lower()
            in_trash = low == TRASH or low.startswith(TRASH + "/")
            if a == "rename":
                name = self._name(body)
                parent = rel.rsplit("/", 1)[0] if "/" in rel else ""
                _, dst = self.entry((parent + "/" if parent else "") + name)
                if os.path.lexists(dst) and _norm(dst) != _norm(path):
                    raise Denied(f"{name} is already there.")
                self._move(path, dst)
                return {"ok": True, "path": self.rel_of(dst)}
            if a == "delete":
                if in_trash:                          # second delete: gone for good
                    try:
                        if os.path.isdir(path) and not _is_link(path):
                            shutil.rmtree(path)
                        else:
                            os.remove(path)
                    except PermissionError:
                        raise Denied("The computer won't let go of something in it.")
                    return {"ok": True, "gone": True}
                dst = self.trash_path(rel)
                self._move(path, dst)
                return {"ok": True, "trash": self.rel_of(dst)}
            # restore: .steward_trash/<when>/<original path>
            parts = rel.split("/")
            if len(parts) < 3 or parts[0].lower() != TRASH:
                raise Denied("Only things in the trash can be put back.")
            orig, dst = self.entry("/".join(parts[2:]))
            if os.path.lexists(dst):
                raise Denied(f"{orig} exists again. Rename or delete that one first.")
            self._move(path, dst)
            self._cleanup_trash_folder(os.path.join(self.root, TRASH, parts[1]))
            return {"ok": True, "path": orig}

        rel, real = self.resolve(body.get("path", ""))
        if not os.path.exists(real):
            raise Denied("It isn't there any more.")
        if a == "toggle_mod":                     # mods/x.jar <-> mods/x.jar.disabled
            if not rel.lower().startswith("mods/") or rel.count("/") != 1:
                raise Denied("Only mods can be switched off and on.")
            name = os.path.basename(real)
            dst = real[:-len(".disabled")] if name.lower().endswith(".jar.disabled") else \
                real + ".disabled" if name.lower().endswith(".jar") else None
            if not dst:
                raise Denied("That isn't a mod jar.")
            if os.path.exists(dst):
                raise Denied(f"{os.path.basename(dst)} is already there.")
            self._move(real, dst)
            return {"ok": True, "path": self.rel_of(dst)}
        if a == "save":
            if not os.path.isfile(real):
                raise Denied("That file doesn't exist.")
            if body.get("mtime") and str(os.stat(real).st_mtime_ns) != str(body["mtime"]) and not body.get("force"):
                return {"ok": False, "conflict": True,
                        "error": "Someone changed this file since you opened it. Save anyway to overwrite their change."}
            data = (body.get("text") or "").encode("utf-8")
            if len(data) > TEXT_MAX:
                raise Denied("Too big to save from here.")
            tmp = real + ".steward-save"
            with open(tmp, "wb") as f:
                f.write(data)
            try:
                fsutil.replace(tmp, real)
            except PermissionError:               # held open by the server: write over it in place
                os.remove(tmp)
                with open(real, "wb") as f:
                    f.write(data)
            return {"ok": True, "mtime": str(os.stat(real).st_mtime_ns)}
        raise Denied("Unknown action.")

    def upload(self, rel_dir, name, length, rfile, overwrite=False):
        """Saves length bytes from rfile as rel_dir/name."""
        rel_dir, dreal = self.resolve(rel_dir)
        if not os.path.isdir(dreal):
            raise Denied("That folder doesn't exist.")
        name = (name or "").strip()
        if not name or "/" in name or "\\" in name:
            raise Denied("No file name.")
        _, dst = self.entry((rel_dir + "/" if rel_dir else "") + name)
        if os.path.isdir(dst):
            raise Denied(f"There's a folder called {name} there.")
        if os.path.lexists(dst) and not overwrite:
            return {"ok": False, "exists": True, "error": f"{name} is already there."}
        if _is_link(dst):
            raise Denied(f"{name} is a link. Delete it first.")
        if length > UPLOAD_MAX:
            raise Denied("Files over 4 GB can't be uploaded here.")
        if shutil.disk_usage(dreal).free - length < KEEP_FREE:
            raise Denied("Not enough free space on the computer for that.")
        tmp = os.path.join(dreal, f".{name}.steward-upload")
        left = length
        try:
            with open(tmp, "wb") as f:
                while left > 0:
                    chunk = rfile.read(min(left, 2 ** 20))
                    if not chunk:
                        raise Denied("The upload stopped partway.")
                    f.write(chunk)
                    left -= len(chunk)
            try:
                fsutil.replace(tmp, dst)
            except PermissionError:
                raise Denied("The computer won't let go of the old file: the server has it open. Stop the server first.")
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        return {"ok": True, "path": self.rel_of(dst)}
