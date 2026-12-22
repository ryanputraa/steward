package dev.steward.companion;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.mojang.serialization.JsonOps;
import dev.steward.companion.core.DumpData;
import dev.steward.companion.core.DumpWriter;
import dev.steward.companion.core.Log;
import net.minecraft.core.Holder;
import net.minecraft.core.Registry;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.core.registries.Registries;
import net.minecraft.network.chat.Component;
import net.minecraft.resources.RegistryOps;
import net.minecraft.resources.ResourceKey;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.server.MinecraftServer;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.crafting.Recipe;
import net.minecraft.world.item.crafting.RecipeHolder;
import net.minecraft.world.level.block.Block;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;

/**
 * Writes recipes.json, item_tags.json, items.json and blocks.json to steward/dumps. The data is gathered here on
 * the server thread (recipes are encoded with Recipe.CODEC into Gson trees); turning the trees into text and
 * writing the files happens on {@link DumpWriter}'s background thread. Each file is gathered separately, so one
 * that fails doesn't stop the others, and one recipe that won't encode doesn't stop the recipe dump.
 */
final class StewardDumps {

    /** How many recipe encode failures are logged one by one before only the count is reported. */
    private static final int LOGGED_FAILURES = 10;

    private StewardDumps() {
    }

    static void dumpAll(MinecraftServer server, String reason) {
        DumpWriter writer = StewardCompanion.dumps();
        String written = DumpWriter.isoNow();
        Log.info("writing dumps (" + reason + ")");
        try {
            dumpRecipes(server, writer, written);
        } catch (Throwable t) {
            Log.error("recipe dump failed", t);
        }
        try {
            dumpItemTags(server, writer);
        } catch (Throwable t) {
            Log.error("item tag dump failed", t);
        }
        try {
            dumpItems(server, writer);
        } catch (Throwable t) {
            Log.error("item dump failed", t);
        }
        try {
            dumpBlocks(server, writer);
        } catch (Throwable t) {
            Log.error("block dump failed", t);
        }
    }

    // ---- recipes.json ---------------------------------------------------------------------------------------

    private static void dumpRecipes(MinecraftServer server, DumpWriter writer, String written) {
        RegistryOps<JsonElement> ops = server.registryAccess().createSerializationContext(JsonOps.INSTANCE);
        JsonArray recipes = new JsonArray();
        int failed = 0;
        for (RecipeHolder<?> holder : server.getRecipeManager().getRecipes()) {
            String id = "?";
            try {
                id = holder.id().toString();
                Recipe<?> recipe = holder.value();
                ResourceLocation type = BuiltInRegistries.RECIPE_TYPE.getKey(recipe.getType());
                String[] error = {null};
                Optional<JsonElement> json = Recipe.CODEC.encodeStart(ops, recipe)
                        .resultOrPartial(message -> error[0] = message);
                if (json.isEmpty()) {
                    failed++;
                    if (failed <= LOGGED_FAILURES) Log.warn("recipe " + id + " could not be encoded: " + error[0], null);
                }
                recipes.add(DumpData.recipeEntry(id, type == null ? "" : type.toString(), json.orElse(null)));
            } catch (Throwable t) {
                failed++;
                if (failed <= LOGGED_FAILURES) Log.warn("recipe " + id + " could not be encoded", t);
            }
        }
        if (failed > LOGGED_FAILURES) Log.warn(failed + " recipes could not be encoded in all", null);
        String what = recipes.size() + " recipes" + (failed > 0 ? " (" + failed + " without a body)" : "");
        writer.submit(DumpData.RECIPES_FILE,
                DumpData.recipesRoot(written, server.getServerVersion(), recipes, failed), what);
    }

    // ---- item_tags.json -------------------------------------------------------------------------------------

    private static void dumpItemTags(MinecraftServer server, DumpWriter writer) {
        Registry<Item> items = server.registryAccess().registryOrThrow(Registries.ITEM);
        Map<String, List<String>> tags = new LinkedHashMap<>();
        items.getTags().forEach(pair -> {
            try {
                List<String> ids = new ArrayList<>();
                for (Holder<Item> holder : pair.getSecond()) {
                    String itemId = holder.unwrapKey()
                            .map(key -> key.location().toString())
                            .orElseGet(() -> String.valueOf(items.getKey(holder.value())));
                    ids.add(itemId);
                }
                tags.put(pair.getFirst().location().toString(), ids);
            } catch (Throwable t) {
                Log.warn("item tag " + safeTagName(pair.getFirst()) + " skipped", t);
            }
        });
        writer.submit(DumpData.ITEM_TAGS_FILE, DumpData.itemTags(tags), tags.size() + " item tags");
    }

    private static String safeTagName(Object tagKey) {
        try {
            return String.valueOf(tagKey);
        } catch (Throwable t) {
            return "?";
        }
    }

    // ---- items.json -----------------------------------------------------------------------------------------

    private static void dumpItems(MinecraftServer server, DumpWriter writer) {
        Registry<Item> items = server.registryAccess().registryOrThrow(Registries.ITEM);
        List<String> ids = new ArrayList<>();
        Map<String, String> names = new HashMap<>();
        Map<String, String> keys = new HashMap<>();
        for (Map.Entry<ResourceKey<Item>, Item> entry : items.entrySet()) {
            String id = entry.getKey().location().toString();
            ids.add(id);
            try {
                String key = entry.getValue().getDescriptionId();
                keys.put(id, key);
                names.put(id, Component.translatable(key).getString());
            } catch (Throwable t) {
                // no name for this one; the id is still listed
            }
        }
        writer.submit(DumpData.ITEMS_FILE, DumpData.items(ids, names, keys), ids.size() + " items");
    }

    // ---- blocks.json ----------------------------------------------------------------------------------------

    private static void dumpBlocks(MinecraftServer server, DumpWriter writer) {
        Registry<Block> blocks = server.registryAccess().registryOrThrow(Registries.BLOCK);
        List<String> ids = new ArrayList<>();
        for (ResourceLocation id : blocks.keySet()) ids.add(id.toString());
        writer.submit(DumpData.BLOCKS_FILE, DumpData.blocks(ids), ids.size() + " blocks");
    }
}
