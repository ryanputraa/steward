package dev.steward.companion.core;

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;
import com.google.gson.JsonObject;

import java.io.IOException;
import java.nio.file.Path;
import java.util.Objects;
import java.util.concurrent.atomic.AtomicLong;
import java.util.function.LongSupplier;

/**
 * Drops one /claude request into the inbox as {@code <epoch ms>_<counter>.json}:
 * {@code {"kind", "value", "name", "uuid", "time"}}, the same shape the KubeJS script wrote.
 */
public final class RequestWriter {

    /** Request kinds the bridge understands. */
    public static final String ASK = "ask";
    public static final String HELP = "help";
    public static final String STATUS = "status";
    public static final String STOP = "stop";
    public static final String FORGET = "forget";
    public static final String PERSONA = "persona";
    public static final String LISTEN = "listen";
    public static final String GUARD = "guard";

    /** Who sent a request. The console (and RCON, command blocks, functions) is "console" with no uuid. */
    public record Requester(String name, String uuid) {
        public static final Requester CONSOLE = new Requester("console", "");

        public Requester {
            name = name == null ? "" : name;
            uuid = uuid == null ? "" : uuid;
        }
    }

    private static final Gson GSON = new GsonBuilder().disableHtmlEscaping().create();

    private final Path inbox;
    private final LongSupplier clock;
    private final AtomicLong counter = new AtomicLong();

    public RequestWriter(Path inbox) {
        this(inbox, System::currentTimeMillis);
    }

    public RequestWriter(Path inbox, LongSupplier clock) {
        this.inbox = Objects.requireNonNull(inbox, "inbox");
        this.clock = Objects.requireNonNull(clock, "clock");
    }

    public Path inbox() {
        return inbox;
    }

    /** The JSON body of a request. A null value is written as "". */
    public static JsonObject toJson(String kind, String value, Requester who, long time) {
        JsonObject o = new JsonObject();
        o.addProperty("kind", kind);
        o.addProperty("value", value == null ? "" : value);
        o.addProperty("name", who.name());
        o.addProperty("uuid", who.uuid());
        o.addProperty("time", time);
        return o;
    }

    /** Writes the request file and returns its path. Small enough to write on the calling thread. */
    public Path write(String kind, String value, Requester who) throws IOException {
        Objects.requireNonNull(kind, "kind");
        if (who == null) who = Requester.CONSOLE;
        long time = clock.getAsLong();
        long n = counter.incrementAndGet();
        Path target = inbox.resolve(time + "_" + n + ".json");
        AtomicFiles.writeString(target, GSON.toJson(toJson(kind, value, who, time)));
        return target;
    }
}
