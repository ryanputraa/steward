package dev.steward.companion;

import com.mojang.brigadier.CommandDispatcher;
import dev.steward.companion.core.DumpWriter;
import dev.steward.companion.core.Log;
import dev.steward.companion.core.RequestWriter;
import dev.steward.companion.core.StewardDirs;
import net.minecraft.commands.CommandSourceStack;
import net.minecraft.server.MinecraftServer;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.nio.file.Path;

/**
 * Shared state and the three hooks the loader entrypoints call. Every hook catches everything: an exception
 * thrown out of a server event handler can take the whole server down.
 */
public final class StewardCompanion {

    public static final String MOD_ID = "steward";

    private static final Logger LOGGER = LoggerFactory.getLogger("Steward");

    private static volatile String version = "unknown";
    private static volatile StewardDirs dirs;
    private static volatile RequestWriter requests;
    private static volatile DumpWriter dumps;

    private StewardCompanion() {
    }

    /**
     * Called once from the loader entrypoint.
     *
     * @param serverDir the server folder (the game directory on a dedicated server)
     * @param modVersion this mod's version from the loader's metadata
     */
    public static synchronized void init(Path serverDir, String modVersion) {
        Log.install(new Log.Sink() {
            @Override
            public void info(String message) {
                LOGGER.info(message);
            }

            @Override
            public void warn(String message, Throwable error) {
                if (error == null) LOGGER.warn(message);
                else LOGGER.warn(message, error);
            }

            @Override
            public void error(String message, Throwable error) {
                if (error == null) LOGGER.error(message);
                else LOGGER.error(message, error);
            }
        });
        if (modVersion != null && !modVersion.isBlank()) version = modVersion;
        StewardDirs d = new StewardDirs(serverDir);
        dirs = d;
        requests = new RequestWriter(d.inbox());
        dumps = new DumpWriter(d.dumps());
        Log.info("steward companion " + version + ": requests go to " + d.inbox() + ", dumps to " + d.dumps());
    }

    public static String version() {
        return version;
    }

    public static StewardDirs dirs() {
        return dirs;
    }

    static RequestWriter requests() {
        RequestWriter r = requests;
        if (r == null) throw new IllegalStateException("steward companion was not initialised");
        return r;
    }

    static DumpWriter dumps() {
        DumpWriter d = dumps;
        if (d == null) throw new IllegalStateException("steward companion was not initialised");
        return d;
    }

    // ---- hooks for the loader entrypoints -------------------------------------------------------------------

    /** Registers /claude and /steward. */
    public static void registerCommands(CommandDispatcher<CommandSourceStack> dispatcher) {
        try {
            StewardCommands.register(dispatcher);
        } catch (Throwable t) {
            Log.error("could not register the /claude and /steward commands", t);
        }
    }

    /** The server has finished starting: write the dumps. Must be called on the server thread. */
    public static void onServerStarted(MinecraftServer server) {
        try {
            StewardDumps.dumpAll(server, "server started");
        } catch (Throwable t) {
            Log.error("dump after server start failed", t);
        }
    }

    /** Data packs were reloaded (/reload): write the dumps again. Must be called on the server thread. */
    public static void onDataPacksReloaded(MinecraftServer server) {
        try {
            StewardDumps.dumpAll(server, "data pack reload");
        } catch (Throwable t) {
            Log.error("dump after data pack reload failed", t);
        }
    }
}
