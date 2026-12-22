from steward.diag import heap, lagcatch, lookback

JFR_TEXT = """jdk.ExecutionSample {
  startTime = 01:28:33.123 (2026-12-06)
  sampledThread = "Server thread" (javaThreadId = 50)
  state = "STATE_RUNNABLE"
  stackTrace = [
    com.example.coolmod.CoolBlockEntity.tick(byte[], int) line: 42
    net.minecraft.world.level.Level.tickBlockEntities() line: 900
    ...
  ]
}

jdk.ExecutionSample {
  startTime = 01:28:34.000 (2026-12-06)
  sampledThread = "Server thread" (javaThreadId = 50)
  stackTrace = [
    net.minecraft.server.MinecraftServer.tickServer(java.util.function.BooleanSupplier) line: 10
  ]
}

jdk.GarbageCollection {
  startTime = 01:28:35.000 (2026-12-06)
  duration = 2.5 s
  longestPause = 120 ms
}
"""


def test_lookback_summary_from_jfr_print_output():
    events = list(lookback.parse_events(JFR_TEXT))
    assert [e[0] for e in events] == ["jdk.ExecutionSample", "jdk.ExecutionSample", "jdk.GarbageCollection"]
    assert events[0][3][0] == "com.example.coolmod.CoolBlockEntity.tick(byte[], int)"
    text = lookback.summarise(events, "test")
    assert "2 running samples" in text
    assert "50.0%  com.example.coolmod.CoolBlockEntity" in text
    assert "1 pauses, longest 120 ms" in text
    assert "nothing for that window" in lookback.summarise(events, "w", "02:00:00", "02:05:59")


def test_lookback_degrades_without_the_jdk_tools(home, monkeypatch):
    monkeypatch.setattr(lookback, "jdk_tool", lambda name, inst=None: None)
    code, text = lookback.lookback([], home.inst)
    assert code == 1 and "JDK" in text
    monkeypatch.setattr(lookback, "jdk_tool", lambda name, inst=None: "/bin/true")
    code, text = lookback.lookback([], home.inst)
    assert code == 1 and "isn't running" in text


def test_heap_parse_and_verdict():
    g1 = (" garbage-first heap   total 12582912K, used 9437184K [0x0000000500000000, 0x0000000800000000)\n"
          "  region size 8192K, 120 young (983040K), 10 survivors (81920K)\n")
    total, used, young = heap.parse_heap_info(g1)
    assert round(total) == 12 and round(used, 1) == 9.0 and round(young, 2) == 0.94
    assert "too tight" in heap.verdict(12, 10, ram_gb=32)
    assert "would do" in heap.verdict(16, 2, ram_gb=32)
    assert "about right" in heap.verdict(8, 4, ram_gb=32)
    assert "swap" in heap.verdict(14, 7, ram_gb=16)


def test_lag_report_text():
    stack = ('"Server thread" #50 prio=5\n'
             "   java.lang.Thread.State: RUNNABLE\n"
             "\tat net.minecraft.server.level.ServerChunkCache.getChunk(ServerChunkCache.java:100)\n"
             "\tat net.minecraft.world.level.Level.getChunk(Level.java:5)\n"
             "\tat com.example.coolmod.Thing.look(TRANSFORMER/coolmod@1.0/Thing.java:7)\n")
    text = lagcatch.report_text("test", [stack, stack], "2026-12-17_04-00-00")
    assert "2x stuck waiting for a chunk" in text
    assert "2x coolmod" in text
    assert "com.example.coolmod.Thing.look" in text
