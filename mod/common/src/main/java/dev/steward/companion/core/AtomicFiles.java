package dev.steward.companion.core;

import java.io.IOException;
import java.io.Writer;
import java.nio.charset.StandardCharsets;
import java.nio.file.AtomicMoveNotSupportedException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.nio.file.StandardOpenOption;

/**
 * Writes a file so that a reader never sees it half written: the content goes to a temporary file in the same
 * folder, which is then renamed over the target in one step.
 *
 * <p>The temporary name starts with a dot and ends in ".tmp" (".name.json.tmp"), so a reader that lists
 * "*.json" never picks it up.
 */
public final class AtomicFiles {

    private AtomicFiles() {
    }

    /** The temporary file used while writing {@code target}. */
    public static Path tempFor(Path target) {
        return target.resolveSibling("." + target.getFileName() + ".tmp");
    }

    public static void writeString(Path target, String content) throws IOException {
        write(target, writer -> writer.write(content));
    }

    /** Something that writes the file's content. */
    @FunctionalInterface
    public interface Content {
        void writeTo(Writer writer) throws IOException;
    }

    /** Streams the content into the temporary file, then renames it over {@code target}. */
    public static void write(Path target, Content content) throws IOException {
        Path dir = target.toAbsolutePath().getParent();
        if (dir != null) Files.createDirectories(dir);
        Path tmp = tempFor(target);
        try {
            try (Writer writer = Files.newBufferedWriter(tmp, StandardCharsets.UTF_8,
                    StandardOpenOption.CREATE, StandardOpenOption.TRUNCATE_EXISTING, StandardOpenOption.WRITE)) {
                content.writeTo(writer);
            }
            moveIntoPlace(tmp, target);
        } catch (IOException | RuntimeException e) {
            try {
                Files.deleteIfExists(tmp);
            } catch (IOException ignored) {
            }
            throw e;
        }
    }

    private static void moveIntoPlace(Path tmp, Path target) throws IOException {
        try {
            Files.move(tmp, target, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
        } catch (AtomicMoveNotSupportedException e) {
            // Some file systems can't rename atomically; a plain replace is the best left to do.
            Files.move(tmp, target, StandardCopyOption.REPLACE_EXISTING);
        }
    }
}
