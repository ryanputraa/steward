"""The pack knowledge: what the pack itself says about its mods, items, recipes, loot and quests.

    build.py       reads the jars, guide books and quest book into Steward/data/<server>/knowledge (incremental)
    build_loot.py  loot tables, loot modifiers and ore generation (run by build.py)
    recipes.py     recipes and tags (the companion mod's dump, or the jars when there is none)
    loot.py        where items come from
    modinfo.py     the mods, guide books, manuals and quest book, searchable
    lookup.py      everything about one item in one call
    quests.py      the quest book and each player's progress
    search.py      BM25F passage search
    reference.py   what the bridge hands Claude with each request
    items.py       item ids <-> English names (for chat formatting)
"""
