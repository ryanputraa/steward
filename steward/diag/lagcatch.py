"""The lag catcher: when the server falls behind ("Can't keep up"), it catches what the server was doing, so the
cause is known instead of guessed.

The watchdog calls trigger() on each lag line (after the startup grace); at most one capture every COOLDOWN
seconds runs, in a background thread. A capture:
    - samples the server thread's call stack SAMPLES times GAP seconds apart (jcmd Thread.print) and writes a report:
      what the thread was doing (waiting for the next tick, loading or generating chunks, ticking entities or block
      entities...), which mods show up, and which code asked for a chunk that wasn't ready;
    - dumps the flight recorder's last 2 minutes next to it (jcmd JFR.dump), for `steward lag` style digging later.
Reports go to data/<server>/lag/; the newest KEEP are kept.

    steward lag catch          capture now
    steward lag reports [N]    the newest reports
"""
import collections
import logging
import os
import re
import threading
import time

from steward import config, server
from steward.diag import jdk_tool, run

log = logging.getLogger("steward.lagcatch")

SAMPLES, GAP, COOLDOWN = 20, 0.5, 120
KEEP = 20
_last = {}
_running = threading.Lock()


def lag_dir(inst):
    return inst.data("lag")


def server_stack(jcmd, pid):
    out = run([jcmd, str(pid), "Thread.print"], timeout=30).stdout
    m = re.search(r'^"Server thread".*?(?=^\s*$)', out, re.M | re.S)
    return m.group(0) if m else ""


def frames(stack):
    return [l.strip()[3:] for l in stack.splitlines() if l.strip().startswith("at ")]


def category(fr):
    j = "\n".join(fr)
    if "waitUntilNextTick" in j:
        return "idle, waiting for the next tick"
    if "ServerChunkCache.getChunk" in j:
        return "stuck waiting for a chunk (something asked for one that wasn't loaded)"
    if "ChunkSerializer.read" in j or "scheduleChunkLoad" in j:
        return "loading chunks from disk"
    if "ChunkStatus" in j or "WorldGenRegion" in j or "PlacedFeature" in j:
        return "generating chunks"
    if "tickNonPassenger" in j or "Entity.tick" in j:
        return "ticking entities"
    if "tickBlockEntities" in j or "BlockEntity" in j:
        return "ticking block entities"
    if "saveAll" in j or "ChunkMap.save" in j:
        return "saving"
    return "other: " + (fr[0][:90] if fr else "?")


def mod_of(frame):
    m = re.search(r"\((?:[A-Z]+/)?([\w.-]+)@", frame)     # "(iceandfire@2.1.3/CockatriceEntity.java:673)"
    return m.group(1) if m else None


def report_text(trigger, stacks, stamp):
    cats, mods, askers = collections.Counter(), collections.Counter(), collections.Counter()
    for s in stacks:
        fr = frames(s)
        cats[category(fr)] += 1
        for m in {mod_of(f) for f in fr} - {None, "minecraft", "neoforge", "forge", "fabricloader",
                                              "datafixerupper", "java.base"}:
            mods[m] += 1
        for i, f in enumerate(fr):
            if "ServerChunkCache.getChunk" in f:
                rest = [x for x in fr[i + 1:i + 20]
                        if not re.search(r"Level\.getChunk|LevelReader|BlockGetter|getBlockState|Lambda|getChunkAt", x)]
                if rest:
                    askers[re.sub(r"\(.*", "", rest[0])[:160]] += 1
                break
    out = [f"Lag at {stamp}: {trigger}", f"{len(stacks)} samples of the server thread", "", "What it was doing:"]
    out += [f"  {n:2}x {k}" for k, n in cats.most_common()]
    if mods:
        out += ["", "Mods in the stacks (samples they appear in):"] + [f"  {n:2}x {k}" for k, n in mods.most_common(15)]
    if askers:
        out += ["", "What asked for a chunk that wasn't ready:"] + [f"  {n:2}x {k}" for k, n in askers.most_common(10)]
    return "\n".join(out) + "\n"


def _prune(inst):
    d = lag_dir(inst)
    try:
        reports = sorted(f for f in os.listdir(d) if re.match(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d\.txt$", f))
    except OSError:
        return
    for f in reports[:-KEEP]:
        stem = f[:-4]
        for extra in (f, stem + "_stacks.txt", stem + ".jfr"):
            try:
                os.remove(os.path.join(d, extra))
            except OSError:
                pass


def capture(inst=None, trigger="lag", samples=SAMPLES, gap=GAP):
    """Samples the server now and writes a report. Returns the report's path, or None."""
    inst = inst or config.instance()
    proc = server.find(inst)
    jcmd = jdk_tool("jcmd", inst)
    if not proc or not jcmd:
        return None
    os.makedirs(lag_dir(inst), exist_ok=True)
    stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
    base = os.path.join(lag_dir(inst), stamp)
    if config.get("diagnostics.flight_recorder", True):
        try:
            run([jcmd, str(proc.pid), "JFR.dump", "name=steward", f"filename={base}.jfr", "begin=-2m"], timeout=60)
        except Exception as e:
            log.info("lag catcher: no flight recorder dump: %s", e)
    stacks = []
    for _ in range(samples):
        try:
            st = server_stack(jcmd, proc.pid)
            if st:
                stacks.append(st)
        except Exception:
            pass
        time.sleep(gap)
    with open(base + ".txt", "w", encoding="utf-8") as f:
        f.write(report_text(trigger, stacks, stamp))
        if os.path.exists(base + ".jfr"):
            f.write(f"\nFlight recording of the 2 minutes before: {base}.jfr "
                    f"(jfr print --events jdk.ExecutionSample {base}.jfr)\n")
    with open(base + "_stacks.txt", "w", encoding="utf-8") as f:
        f.write("\n\n".join(stacks))
    _prune(inst)
    return base + ".txt"


def trigger(inst, reason, now=None):
    """Starts a capture in the background unless one ran in the last COOLDOWN seconds. Returns True if started."""
    now = now or time.time()
    if now - _last.get(inst.name, 0) < COOLDOWN or _running.locked():
        return False
    _last[inst.name] = now

    def go():
        with _running:
            try:
                path = capture(inst, reason)
                if path:
                    log.info("lag catcher: %s", path)
            except Exception:
                log.exception("lag catcher failed")
    threading.Thread(target=go, name="lag-catcher", daemon=True).start()
    return True


def reports_text(inst=None, n=3):
    inst = inst or config.instance()
    d = lag_dir(inst)
    try:
        reports = sorted(f for f in os.listdir(d) if re.match(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d\.txt$", f))
    except OSError:
        reports = []
    if not reports:
        return "No lag reports yet. They're written when the server falls behind (diagnostics.lag_catcher)."
    out = []
    for f in reports[-n:]:
        with open(os.path.join(d, f), encoding="utf-8", errors="replace") as fh:
            out.append(fh.read().rstrip())
    return "\n\n".join(out) + f"\n\n({len(reports)} report(s) in {d})"
