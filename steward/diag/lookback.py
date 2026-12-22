"""What the server was doing at any moment in the last hour, from the flight recorder (Java Flight Recorder, which
Steward turns on when it starts the server: diagnostics.flight_recorder, last hour kept in logs/jfr).

    steward lag                       the last 5 minutes
    steward lag -10m                  the last 10 minutes
    steward lag 01:28 01:33           a window of local time (today)
    steward lag --last-run 01:28 01:33
                                      the same, from the hour before the last stop (restart or crash), which the
                                      server saves to logs/jfr/last_run.jfr
    steward lag catch                 sample the server thread now and write a lag report (what the lag catcher
                                      does by itself when the server falls behind)
    steward lag reports [N]           the lag catcher's latest reports
    steward lag heap                  is the heap (memory_gb) the right size?
    steward lag pregen [status|start|pause]
                                      pregeneration with Chunky while nobody is online

It copies the window out of the recording and reports, for the server's main thread: whose code was running, the
hottest methods, what it sat waiting for, freezes (seconds where it was blocked, usually on a chunk something asked
for before it was generated) with the code that asked, and garbage collection pauses. Nothing leaves the computer.
Needs the JDK's jfr and jcmd tools (next to the server's java, or on PATH).
"""
import collections
import os
import re
import sys
import tempfile
import time

from steward import config, server
from steward.diag import jdk_tool, run

RECORDING = "steward"
SKIP = ("java.", "jdk.", "sun.", "com.mojang.", "net.minecraft.", "net.neoforged.", "net.minecraftforge.",
        "net.fabricmc.", "it.unimi.", "com.google.", "org.spongepowered.", "cpw.mods.", "io.netty.", "org.apache.",
        "io.papermc.", "org.bukkit.", "org.quiltmc.")
IDLE = ("waitUntilNextTick", "waitLongerForTasks", "managedBlock(MinecraftServer")
CHUNK_CHAIN = re.compile(r"Level\.getChunk|LevelReader\.getChunk|getBlockState|getChunkAt|BlockGetter|ServerChunkCache")
EVENTS = "jdk.ExecutionSample,jdk.NativeMethodSample,jdk.ThreadPark,jdk.GarbageCollection"


def last_run_file(inst=None):
    inst = inst or config.instance()
    return inst.path("logs", "jfr", "last_run.jfr")


def parse_events(text):
    """`jfr print` output -> (event, thread, ms, frames, HH:MM:SS) for each event."""
    for block in re.split(r"\n(?=jdk\.\w+ \{)", text):
        m = re.match(r"\s*(jdk\.\w+) \{", block)
        if not m:
            continue
        thread = re.search(r'(?:sampledThread|eventThread) = "([^"]+)"', block)
        # a GC's duration runs to the end of its concurrent work; the pause the server felt is longestPause
        dur = re.search(r"longestPause = ([\d.]+) (ms|s|us)", block) or \
            re.search(r"duration = ([\d.]+) (ms|s|us)", block)
        when = re.search(r"startTime = (\d\d:\d\d:\d\d)", block)
        ms = float(dur.group(1)) * {"ms": 1, "s": 1000, "us": 0.001}[dur.group(2)] if dur else 0.0
        frames = []
        if "stackTrace = [" in block:
            body = block.split("stackTrace = [", 1)[1].split("\n  ]", 1)[0]
            frames = [re.sub(r"\s+line:.*", "", l.strip()) for l in body.splitlines()
                      if "line:" in l or "(" in l]
        yield m.group(1), (thread.group(1) if thread else ""), ms, frames, (when.group(1) if when else "")


def owner(frames):
    """The first frame that belongs to a mod rather than Minecraft, the loader or Java: who was running."""
    for f in frames:
        if not f.startswith(SKIP):
            return ".".join(f.split("(")[0].split(".")[:4])
    return None


def chunk_asker(frames):
    for i, f in enumerate(frames):
        if "ServerChunkCache.getChunk" in f:
            for g in frames[i + 1:]:
                if not CHUNK_CHAIN.search(g):
                    return g.split("(")[0]
            return f.split("(")[0]
    return None


def _sec(hms):
    h, m, s = map(int, hms.split(":"))
    return h * 3600 + m * 60 + s


def _hms(n):
    return f"{n // 3600:02}:{n // 60 % 60:02}:{n % 60:02}"


def summarise(events, label, lo=None, hi=None):
    """The report, from parse_events() output; lo/hi (HH:MM:SS) limit it to a window."""
    samples, mods, top = 0, collections.Counter(), collections.Counter()
    waits, waiters, gcs = 0.0, collections.Counter(), []
    busy, idle = collections.Counter(), collections.Counter()
    native, threads = [], collections.Counter()
    for kind, thread, ms, frames, when in events:
        if lo and when and not (lo <= when <= hi):
            continue
        if kind == "jdk.GarbageCollection":
            gcs.append(ms)
            continue
        if kind == "jdk.ExecutionSample":
            threads[thread] += 1
        if thread != "Server thread":
            continue
        if kind == "jdk.NativeMethodSample":
            native.append((when, frames))
            if not any("managedBlock" in f or "ServerChunkCache.getChunk" in f for f in frames):
                busy[when] += 1
            continue
        if kind == "jdk.ThreadPark" and any(w in f for f in frames for w in IDLE):
            idle[when] += ms
            continue
        if kind == "jdk.ExecutionSample":
            if not any("ServerChunkCache.getChunk" in f for f in frames):
                busy[when] += 1
            native.append((when, frames))
            samples += 1
            mods[owner(frames) or "Minecraft / the loader itself"] += 1
            if frames:
                top[frames[0].split("(")[0]] += 1
        elif kind == "jdk.ThreadPark":
            waits += ms
            who = owner(frames) or next((f.split("(")[0] for f in frames if "ServerChunkCache.getChunk" in f), None)
            waiters[who or (frames[2].split("(")[0] if len(frames) > 2 else "?")] += ms
    out = [f"Server thread, {label}: {samples} running samples (about one every 20 ms of work)"]
    if samples:
        out.append("\nWhose code was running (share of the main thread's work):")
        out += [f"  {100 * n / samples:5.1f}%  {k}" for k, n in mods.most_common(12)]
        out.append("\nHottest single methods:")
        out += [f"  {100 * n / samples:5.1f}%  {k}" for k, n in top.most_common(8)]
    busy_threads = [(t, n) for t, n in threads.most_common(6) if t and t != "Server thread"]
    if busy_threads:
        out.append("\nBusiest other threads (samples):")
        out += [f"  {n:6}  {t}" for t, n in busy_threads]
    if waits:
        out.append(f"\nTime the main thread sat waiting mid-tick: {waits / 1000:.1f} s. Who made it wait:")
        out += [f"  {v / 1000:6.1f} s  {k}" for k, v in waiters.most_common(8)]
    seen = [_sec(k) for k in set(busy) | set(idle) if k]
    frozen, stretch = [], None
    for t in range(min(seen), max(seen) + 1) if seen else ():
        if busy[_hms(t)] <= 1 and idle[_hms(t)] < 200:
            stretch = [stretch[0] if stretch else t, t]
        else:
            if stretch:
                frozen.append(stretch)
            stretch = None
    if stretch:
        frozen.append(stretch)
    frozen = [r for r in frozen if r[1] - r[0] >= 2]
    if frozen:
        out.append("\nFreezes (the main thread blocked, neither working nor idle):")
        for a, b in frozen:
            who = collections.Counter(chunk_asker(fr) for w, fr in native if w and a <= _sec(w) <= b)
            who.pop(None, None)
            out.append(f"  {_hms(a)} to {_hms(b)}, about {b - a + 1} s" + (
                ": waiting for a chunk asked for by " + ", ".join(f"{k} ({n})" for k, n in who.most_common(3))
                if who else ""))
    if gcs:
        out.append(f"\nGarbage collection: {len(gcs)} pauses, longest {max(gcs):.0f} ms, total {sum(gcs) / 1000:.1f} s")
    if not samples and not gcs:
        out.append("\nThe recording has nothing for that window.")
    return "\n".join(out)


def _window(a):
    """(begin, end) from the arguments: [] -> -5m; ["-10m"]; ["HH:MM", "HH:MM"]."""
    if len(a) >= 2:
        return a[0], a[1]
    return (a[0] if a else "-5m"), None


def _bounds(begin, end):
    lo = begin if begin.count(":") == 2 else (begin + ":00" if ":" in begin else None)
    hi = end if end and end.count(":") == 2 else (end + ":59" if end else "99:99:99")
    return lo, hi


def lookback(args, inst=None):
    inst = inst or config.instance()
    a = list(args)
    jfr = jdk_tool("jfr", inst)
    if not jfr:
        return 1, ("The flight recorder tools (jfr, jcmd) aren't there: they come with a JDK, not a plain Java "
                   "runtime. steward install gets a JDK; or point servers.<name>.java at one.")
    last = a[:1] == ["--last-run"]
    tmp = None
    if last:
        a = a[1:]
        path = last_run_file(inst)
        if not os.path.exists(path) or len(a) < 2:
            return 1, f"Usage: steward lag --last-run HH:MM HH:MM (the file must exist: {path})"
        begin, end = a[0], a[1]
        lo, hi = _bounds(begin, end)
    else:
        proc = server.find(inst)
        if not proc:
            return 1, "The server isn't running. For the hour before it stopped: steward lag --last-run HH:MM HH:MM"
        jcmd = jdk_tool("jcmd", inst)
        if not jcmd:
            return 1, "jcmd isn't there (it comes with a JDK), so the live recording can't be copied."
        begin, end = _window(a)
        tmp = os.path.join(tempfile.gettempdir(), f"steward_lookback_{os.getpid()}_{int(time.time())}.jfr")
        r = run([jcmd, str(proc.pid), "JFR.dump", f"name={RECORDING}", f"filename={tmp}", f"begin={begin}"]
                + ([f"end={end}"] if end else []), timeout=120)
        if not os.path.exists(tmp):
            msg = (r.stdout + r.stderr).strip()[-400:]
            hint = (" Is the flight recorder on (diagnostics.flight_recorder)? It starts with the server."
                    if "Could not find" in msg or "No recording" in msg else "")
            return 1, f"Couldn't copy the recording: {msg}{hint}"
        path = tmp
        lo = hi = None
    try:
        r = run([jfr, "print", "--events", EVENTS, "--stack-depth", "40", path], timeout=600)
        if r.returncode != 0 and not r.stdout:
            return 1, "jfr couldn't read the recording: " + r.stderr.strip()[-400:]
        label = f"{begin} to {end}" if end else f"from {begin} until now"
        return 0, summarise(parse_events(r.stdout), label, lo, hi)
    finally:
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass


def main(args):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    a = list(args)
    if a[:1] in (["-h"], ["--help"], ["help"]):
        print(__doc__)
        return 0
    if a[:1] == ["catch"]:
        from steward.diag import lagcatch
        path = lagcatch.capture(config.instance(), "asked for with steward lag catch")
        print(open(path, encoding="utf-8").read() if path and os.path.exists(path)
              else "Couldn't sample the server (is it running, and is jcmd there?).")
        return 0 if path else 1
    if a[:1] == ["reports"]:
        from steward.diag import lagcatch
        print(lagcatch.reports_text(config.instance(), int(a[1]) if len(a) > 1 and a[1].isdigit() else 3))
        return 0
    if a[:1] == ["heap"]:
        from steward.diag import heap
        print(heap.advice(config.instance()))
        return 0
    if a[:1] == ["pregen"]:
        from steward.diag import pregen
        return pregen.main(a[1:])
    code, text = lookback(a)
    print(text)
    return code


if __name__ == "__main__":
    from steward import cli          # through the same per-role gate as `steward lag`
    sys.exit(cli.main(["lag"] + sys.argv[1:]))
