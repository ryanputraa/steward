"""Is the server's heap (memory_gb) the right size? Advice from how full the heap stays after garbage collection.

    steward lag heap

Samples `jcmd PID GC.heap_info` a few times and takes the lowest "used minus young" reading: roughly what the
server really keeps alive (the old generation). Compared with the heap the server runs with and with the computer's
memory:
    - live data over 75% of the heap: too small, collections run back to back (lag spikes); raise memory_gb
    - live data under 30% of a heap over 6 GB: it could do with less, which leaves the computer more room
    - a heap over 75% of the computer's memory: the computer itself will swap; lower it or close other programs
"""
import re
import time

from steward import config, server
from steward.diag import jdk_tool, run

try:
    import psutil
except ImportError:
    psutil = None


def parse_heap_info(text):
    """(total GB, used GB, young GB) from GC.heap_info output (G1, Parallel, Serial, ZGC-ish), or None."""
    total = re.search(r"total (?:capacity )?(\d+)K", text)
    used = re.search(r"used (\d+)K", text)
    if not (total and used):
        return None
    young = re.search(r"(\d+) young \((\d+)K\)", text)
    young_kb = int(young.group(2)) if young else 0
    if not young:
        yg = re.search(r"(?:PSYoungGen|def new generation)\s+total \d+K, used (\d+)K", text)
        young_kb = int(yg.group(1)) if yg else 0
        tot = re.findall(r"total (\d+)K, used (\d+)K", text)
        if len(tot) >= 2 and yg:
            t = sum(int(a) for a, _ in tot[:2])
            u = sum(int(b) for _, b in tot[:2])
            return t / 2 ** 20, u / 2 ** 20, young_kb / 2 ** 20
    return int(total.group(1)) / 2 ** 20, int(used.group(1)) / 2 ** 20, young_kb / 2 ** 20


def sample(inst=None, n=6, gap=2.0):
    inst = inst or config.instance()
    proc = server.find(inst)
    jcmd = jdk_tool("jcmd", inst)
    if not proc or not jcmd:
        return None
    readings = []
    for i in range(n):
        try:
            got = parse_heap_info(run([jcmd, str(proc.pid), "GC.heap_info"], timeout=20).stdout)
            if got:
                readings.append(got)
        except Exception:
            pass
        if i < n - 1:
            time.sleep(gap)
    if not readings:
        return None
    total = max(r[0] for r in readings)
    live = min(r[1] - r[2] for r in readings)
    return {"heap_gb": round(total, 2), "live_gb": round(max(0.0, live), 2), "samples": len(readings)}


def verdict(heap_gb, live_gb, ram_gb=None, configured_gb=None):
    lines = [f"Heap {heap_gb:.1f} GB" + (f" (memory_gb {configured_gb})" if configured_gb else " (picked by Steward)")
             + f"; about {live_gb:.1f} GB stays in use after collections."]
    share = live_gb / heap_gb if heap_gb else 0
    if share > 0.75:
        more = int(min(heap_gb * 1.5, (ram_gb or heap_gb * 2) * 0.7) + 0.5)
        lines.append(f"That's {share:.0%} of the heap: too tight, garbage collection will run back to back and the "
                     f"server will stutter. Raise memory_gb to about {max(more, int(heap_gb) + 2)}.")
    elif share < 0.30 and heap_gb > 6:
        less = max(4, int(live_gb * 2.5 + 0.5))
        lines.append(f"Only {share:.0%} of the heap is really used. {less} GB would do and leaves the computer more "
                     "memory (a bigger heap than needed doesn't make the server faster).")
    else:
        lines.append(f"That's {share:.0%} of the heap: about right.")
    if ram_gb and heap_gb > ram_gb * 0.75:
        lines.append(f"The heap is more than 75% of this computer's {ram_gb:.0f} GB, so the computer itself may run "
                     "short and swap. Lower memory_gb or run fewer other programs.")
    return "\n".join(lines)


def advice(inst=None):
    inst = inst or config.instance()
    if not server.find(inst):
        return "The server isn't running; the heap can only be judged while it runs (best after an hour of play)."
    s = sample(inst)
    if not s:
        return "Couldn't read the heap: jcmd (part of a JDK) isn't there, or the server didn't answer it."
    ram = psutil.virtual_memory().total / 2 ** 30 if psutil else None
    up = server.uptime(inst) or 0
    out = verdict(s["heap_gb"], s["live_gb"], ram, inst.cfg.get("memory_gb") or None)
    if up < 3600:
        out += "\n(The server has been up less than an hour, so this is an early reading.)"
    return out
