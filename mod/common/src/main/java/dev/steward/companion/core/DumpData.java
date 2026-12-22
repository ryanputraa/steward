package dev.steward.companion.core;

import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;

import java.util.Collection;
import java.util.Map;
import java.util.TreeMap;
import java.util.TreeSet;

/**
 * Builds the JSON shapes of the dump files from plain Java data (strings, collections). The Minecraft side only
 * collects ids and names; everything about the file format lives here, free of Minecraft imports.
 */
public final class DumpData {

    public static final String RECIPES_FILE = "recipes.json";
    public static final String ITEM_TAGS_FILE = "item_tags.json";
    public static final String ITEMS_FILE = "items.json";
    public static final String BLOCKS_FILE = "blocks.json";

    private DumpData() {
    }

    /** One recipe for recipes.json. {@code recipe} is the recipe encoded with Recipe.CODEC (may be null). */
    public static JsonObject recipeEntry(String id, String type, JsonElement recipe) {
        JsonObject o = new JsonObject();
        o.addProperty("id", id);
        o.addProperty("type", type);
        if (recipe != null) o.add("recipe", recipe);
        return o;
    }

    /** recipes.json: {"written", "mc_version", "recipes": [...], "failed": n}. */
    public static JsonObject recipesRoot(String written, String mcVersion, JsonArray recipes, int failed) {
        JsonObject root = new JsonObject();
        root.addProperty("written", written);
        root.addProperty("mc_version", mcVersion);
        root.add("recipes", recipes);
        root.addProperty("failed", failed);
        return root;
    }

    /** item_tags.json: {tag id: [item ids]}, sorted by tag id; item ids keep the tag's own order. */
    public static JsonObject itemTags(Map<String, ? extends Collection<String>> tags) {
        JsonObject root = new JsonObject();
        for (Map.Entry<String, ? extends Collection<String>> e : new TreeMap<>(tags).entrySet()) {
            root.add(e.getKey(), stringArray(e.getValue()));
        }
        return root;
    }

    /**
     * items.json: {"items": [every item id], "names": {id: English name}}. A name that is blank or just the
     * translation key (the language data wasn't loaded) is left out.
     */
    public static JsonObject items(Collection<String> ids, Map<String, String> names, Map<String, String> keys) {
        JsonObject root = new JsonObject();
        root.add("items", stringArray(new TreeSet<>(ids)));
        JsonObject named = new JsonObject();
        for (Map.Entry<String, String> e : new TreeMap<>(names).entrySet()) {
            String key = keys == null ? null : keys.get(e.getKey());
            if (isRealName(e.getValue(), key)) named.addProperty(e.getKey(), e.getValue());
        }
        root.add("names", named);
        return root;
    }

    /** blocks.json: {"blocks": [every block id]}. */
    public static JsonObject blocks(Collection<String> ids) {
        JsonObject root = new JsonObject();
        root.add("blocks", stringArray(new TreeSet<>(ids)));
        return root;
    }

    /** False for a missing name or one that is only the untranslated key. */
    public static boolean isRealName(String name, String translationKey) {
        if (name == null) return false;
        String trimmed = name.trim();
        if (trimmed.isEmpty()) return false;
        return translationKey == null || !trimmed.equals(translationKey);
    }

    public static JsonArray stringArray(Iterable<String> values) {
        JsonArray array = new JsonArray();
        for (String v : values) array.add(v);
        return array;
    }
}
