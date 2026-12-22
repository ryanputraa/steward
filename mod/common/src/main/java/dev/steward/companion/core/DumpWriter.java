package dev.steward.companion.core;

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;
import com.google.gson.JsonElement;
import com.google.gson.stream.JsonWriter;

import java.nio.file.Path;
import java.time.OffsetDateTime;
import java.time.temporal.ChronoUnit;
import java.util.Objects;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.ThreadFactory;

/**
 * Serializes and writes dump files on one background thread, so the server thread only gathers the data.
 * Jobs run in the order they were submitted, so a later dump (after /reload) always lands after an earlier one.
 */
public final class DumpWriter {

    private static final Gson GSON = new GsonBuilder().disableHtmlEscaping().serializeNulls().create();

    private final Path dir;
    private final ExecutorService executor;

    public DumpWriter(Path dir) {
        this.dir = Objects.requireNonNull(dir, "dir");
        ThreadFactory factory = runnable -> {
            Thread t = new Thread(runnable, "Steward dump writer");
            t.setDaemon(true); // never keeps the server from shutting down
            t.setPriority(Thread.MIN_PRIORITY);
            return t;
        };
        this.executor = Executors.newSingleThreadExecutor(factory);
    }

    public Path dir() {
        return dir;
    }

    /** Current local time as ISO-8601 with offset, e.g. 2026-12-17T10:15:30+01:00. */
    public static String isoNow() {
        return OffsetDateTime.now().truncatedTo(ChronoUnit.SECONDS).toString();
    }

    /**
     * Writes {@code root} to {@code <dir>/<fileName>} in the background. {@code what} is a short description for
     * the log line ("1234 recipes"). Never throws; failures are logged.
     */
    public Future<?> submit(String fileName, JsonElement root, String what) {
        Objects.requireNonNull(fileName, "fileName");
        Objects.requireNonNull(root, "root");
        try {
            return executor.submit(() -> writeNow(fileName, root, what));
        } catch (Throwable t) {
            Log.error("could not queue " + fileName, t);
            return null;
        }
    }

    /** Writes on the calling thread. Never throws; failures are logged. Returns whether it was written. */
    public boolean writeNow(String fileName, JsonElement root, String what) {
        Path target = dir.resolve(fileName);
        try {
            long start = System.nanoTime();
            AtomicFiles.write(target, writer -> {
                JsonWriter json = GSON.newJsonWriter(writer);
                GSON.toJson(root, json);
                json.flush();
            });
            long ms = (System.nanoTime() - start) / 1_000_000L;
            Log.info("wrote " + (what == null ? fileName : what) + " to " + target + " (" + ms + " ms)");
            return true;
        } catch (Throwable t) {
            Log.error("could not write " + target, t);
            return false;
        }
    }
}
