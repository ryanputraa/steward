package dev.steward.companion.fabric;

import dev.steward.companion.StewardCompanion;
import dev.steward.companion.core.Log;
import net.fabricmc.api.ModInitializer;
import net.fabricmc.fabric.api.command.v2.CommandRegistrationCallback;
import net.fabricmc.fabric.api.event.lifecycle.v1.ServerLifecycleEvents;
import net.fabricmc.loader.api.FabricLoader;

/**
 * Fabric entrypoint (main only, no client code). The mod adds no registry entries and no network channels, so
 * vanilla clients can join a server that has it.
 */
public final class StewardFabric implements ModInitializer {

    @Override
    public void onInitialize() {
        try {
            String version = FabricLoader.getInstance().getModContainer(StewardCompanion.MOD_ID)
                    .map(mod -> mod.getMetadata().getVersion().getFriendlyString())
                    .orElse("unknown");
            StewardCompanion.init(FabricLoader.getInstance().getGameDir(), version);

            CommandRegistrationCallback.EVENT.register((dispatcher, registryAccess, environment) -> {
                try {
                    StewardCompanion.registerCommands(dispatcher);
                } catch (Throwable t) {
                    Log.error("command registration handler failed", t);
                }
            });

            ServerLifecycleEvents.SERVER_STARTED.register(server -> {
                try {
                    StewardCompanion.onServerStarted(server);
                } catch (Throwable t) {
                    Log.error("SERVER_STARTED handler failed", t);
                }
            });

            ServerLifecycleEvents.END_DATA_PACK_RELOAD.register((server, resourceManager, success) -> {
                try {
                    if (success) StewardCompanion.onDataPacksReloaded(server);
                } catch (Throwable t) {
                    Log.error("END_DATA_PACK_RELOAD handler failed", t);
                }
            });
        } catch (Throwable t) {
            Log.error("steward companion failed to start; /claude and the dumps are off", t);
        }
    }
}
