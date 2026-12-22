import sys
import types


def fake_mc(monkeypatch, fn):
    mod = types.ModuleType("steward.world.mc")
    mod.player_context = fn
    monkeypatch.setitem(sys.modules, "steward.world.mc", mod)
    try:
        import steward.world
        monkeypatch.setattr(steward.world, "mc", mod, raising=False)
    except ImportError:
        pass


def test_item_cards_and_passages(built, monkeypatch):
    fake_mc(monkeypatch, lambda name: f"{name}: in the overworld at 10, 64, -5, holding nothing.")
    from steward.knowledge.reference import Reference
    ref = Reference()
    out = ref.build([{"name": "Alex", "text": "claude how do I make a brass sprocket"}], ["Alex"])
    assert out.startswith("The people asking:\nAlex: in the overworld at 10, 64, -5")
    assert "Items named in the message:\nBrass Sprocket: widgets:sprocket (from Widgets)" in out
    assert "- [Crafting table] 4 x any Iron Plate (#c:plates/iron), 1 x Stick -> 2 x Brass Sprocket" in out
    out = ref.build([{"name": "Alex", "text": "does a sprocket need a hand crank and a gearbox?"}], ["Alex"],
                    live=False)
    assert "From the pack's guide books" in out and "[Widgets (widgets) > guide: Sprockets]" in out
    assert "The people asking" not in out


def test_quest_context_and_verbs(built, monkeypatch):
    fake_mc(monkeypatch, lambda name: "")
    from steward.knowledge.reference import Reference
    out = Reference().build([{"name": "Alex", "text": "what quest should I do next, and how do I press an iron "
                                                      "ingot?"}], ["Alex"])
    assert "Alex's quest book:\nQuests Alex can do now" in out
    assert "Recipes that press it, as the message asks:" in out


def test_works_without_world_module(built, monkeypatch):
    def broken(name):
        raise ConnectionRefusedError("server is down")
    fake_mc(monkeypatch, broken)
    from steward.knowledge.reference import Reference, player_context
    assert player_context("Alex") == ""
    assert "Brass Sprocket" in Reference().build([{"name": "Alex", "text": "brass sprocket?"}], ["Alex"])


def test_nothing_relevant(built):
    from steward.knowledge.reference import Reference
    assert Reference().build([{"name": "Alex", "text": "hi there, the server lag is bad"}], ["Alex"],
                             live=False) == ""


def test_search_without_snowball(built, monkeypatch):
    import importlib
    import steward.knowledge.search as S
    monkeypatch.setitem(sys.modules, "snowballstemmer", None)
    try:
        importlib.reload(S)
        assert S.STEMMER == "suffix" and S.stem("sprockets") == "sprocket" and S.stem("running") == "run"
        hits = S.Search().ranked("sprockets crank", k=2)
        assert hits and "Sprocket" in hits[0][1]
    finally:
        monkeypatch.undo()
        importlib.reload(S)
