package dev.steward.companion.core;

import java.nio.file.Path;
import java.util.Objects;

/** The folders Steward shares with the server: {@code <server>/steward/inbox} and {@code <server>/steward/dumps}. */
public final class StewardDirs {

    private final Path serverDir;

    public StewardDirs(Path serverDir) {
        this.serverDir = Objects.requireNonNull(serverDir, "serverDir").toAbsolutePath().normalize();
    }

    public Path serverDir() {
        return serverDir;
    }

    public Path root() {
        return serverDir.resolve("steward");
    }

    /** Request files from /claude, read (and deleted) by the Steward bridge. */
    public Path inbox() {
        return root().resolve("inbox");
    }

    /** Recipe, tag, item and block dumps, read by Steward's knowledge build and chat. */
    public Path dumps() {
        return root().resolve("dumps");
    }
}
