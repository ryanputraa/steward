package dev.steward.companion.core;

import java.util.Objects;

/**
 * Minimal logging facade so the core classes stay free of Minecraft and logging-library imports (and can be
 * compile-checked on their own). The loader entrypoint installs a sink backed by the game's SLF4J logger.
 */
public final class Log {

    /** Where log lines go. */
    public interface Sink {
        void info(String message);

        void warn(String message, Throwable error);

        void error(String message, Throwable error);
    }

    private static volatile Sink sink = new Sink() {
        @Override
        public void info(String message) {
            System.out.println("[steward] " + message);
        }

        @Override
        public void warn(String message, Throwable error) {
            System.err.println("[steward] WARN " + message);
            if (error != null) error.printStackTrace();
        }

        @Override
        public void error(String message, Throwable error) {
            System.err.println("[steward] ERROR " + message);
            if (error != null) error.printStackTrace();
        }
    };

    private Log() {
    }

    public static void install(Sink newSink) {
        sink = Objects.requireNonNull(newSink, "sink");
    }

    public static void info(String message) {
        try {
            sink.info(message);
        } catch (Throwable ignored) {
            // logging must never be the thing that breaks the server
        }
    }

    public static void warn(String message, Throwable error) {
        try {
            sink.warn(message, error);
        } catch (Throwable ignored) {
        }
    }

    public static void error(String message, Throwable error) {
        try {
            sink.error(message, error);
        } catch (Throwable ignored) {
        }
    }
}
