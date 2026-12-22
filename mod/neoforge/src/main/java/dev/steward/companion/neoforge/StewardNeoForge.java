package dev.steward.companion.neoforge;

import dev.steward.companion.StewardCompanion;
import dev.steward.companion.core.Log;
import net.neoforged.api.distmarker.Dist;
import net.neoforged.bus.api.IEventBus;
import net.neoforged.fml.ModContainer;
import net.neoforged.fml.common.Mod;
import net.neoforged.fml.loading.FMLPaths;
import net.neoforged.neoforge.common.NeoForge;
import net.neoforged.neoforge.event.OnDatapackSyncEvent;
import net.neoforged.neoforge.event.RegisterCommandsEvent;
import net.neoforged.neoforge.event.server.ServerStartedEvent;

/**
 * NeoForge entrypoint. Loaded on dedicated servers only (dist), registers no network payloads, and its
 * neoforge.mods.toml sets displayTest = IGNORE_SERVER_VERSION, so clients without the mod can join.
 */
@Mod(value = StewardCompanion.MOD_ID, dist = Dist.DEDICATED_SERVER)
public final class StewardNeoForge {

    public StewardNeoForge(IEventBus modBus, ModContainer container) {
        try {
            String version = container.getModInfo().getVersion().toString();
            StewardCompanion.init(FMLPaths.GAMEDIR.get(), version);
            NeoForge.EVENT_BUS.addListener(RegisterCommandsEvent.class, StewardNeoForge::onRegisterCommands);
            NeoForge.EVENT_BUS.addListener(ServerStartedEvent.class, StewardNeoForge::onServerStarted);
            NeoForge.EVENT_BUS.addListener(OnDatapackSyncEvent.class, StewardNeoForge::onDatapackSync);
        } catch (Throwable t) {
            Log.error("steward companion failed to start; /claude and the dumps are off", t);
        }
    }

    private static void onRegisterCommands(RegisterCommandsEvent event) {
        try {
            StewardCompanion.registerCommands(event.getDispatcher());
        } catch (Throwable t) {
            Log.error("RegisterCommandsEvent handler failed", t);
        }
    }

    private static void onServerStarted(ServerStartedEvent event) {
        try {
            StewardCompanion.onServerStarted(event.getServer());
        } catch (Throwable t) {
            Log.error("ServerStartedEvent handler failed", t);
        }
    }

    /**
     * Fired with no player after /reload has finished (recipes replaced, tags bound), and once per player with
     * that player when someone joins; only the first case means the data changed.
     */
    private static void onDatapackSync(OnDatapackSyncEvent event) {
        try {
            if (event.getPlayer() != null) return;
            StewardCompanion.onDataPacksReloaded(event.getPlayerList().getServer());
        } catch (Throwable t) {
            Log.error("OnDatapackSyncEvent handler failed", t);
        }
    }
}
