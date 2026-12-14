"""Offline checks for the two free recipe indexes shown in Eat."""
import json
from collections import Counter
from urllib.parse import urlsplit

from ui.recipe_index import OUTPUT
from ui.server import STATIC


def test_recipe_citations_are_unique_and_link_to_individual_dishes():
    rows = json.loads(OUTPUT.read_text(encoding="utf-8"))
    assert OUTPUT == STATIC / "views" / "recipes.json"
    assert len({r["url"] for r in rows}) == len(rows)
    counts = Counter()
    for row in rows:
        assert row["name"].strip()
        url = urlsplit(row["url"])
        assert url.scheme == "https" and not url.query and not url.fragment
        parts = url.path.strip("/").split("/")
        assert parts[-1]
        if url.netloc == "myplate.food":
            assert len(parts) == 2 and parts[0] == "recipes"
        else:
            assert url.netloc == "publicdomainrecipes.com" and len(parts) == 1
        counts[url.netloc] += 1
    assert counts["myplate.food"] >= 1072
    assert counts["publicdomainrecipes.com"] >= 447


def test_library_groceries_servings_and_sources():
    from meal_agent import evals, interactive
    from ui import dinners

    household, _, scope, _ = evals.setup()
    unrestricted = household.model_copy(update={"people": [
        p.model_copy(update={"strict_restrictions": []}) for p in household.people]})
    scope = scope.model_copy(update={"max_cook_minutes": 60, "cap_cents": 100000})
    recipes = dinners.recipes(unrestricted)
    links = {row["url"] for row in json.loads(OUTPUT.read_text())}
    assert len(recipes) == len(evals.load("dinners.json")) >= 35
    for store in [evals.make_store(), interactive.second_store()]:
        for recipe in recipes:
            assert dinners.source(recipe.id) in links
            assert all(dinners.records()[recipe.id]["steps"])
            reason, total = dinners.check([recipe], unrestricted, scope, {}, store)
            assert reason is None and total > 0, recipe.id


def test_household_dinner_selection_and_post_revalidation(tmp_path):
    from ui.runs import BridgeError, Runs
    from ui.server import ideas_api
    import pytest

    runs = Runs(tmp_path, local=True)

    def cards():
        return {c["recipe_id"]: c for c in ideas_api(runs, "GET", ["library"], {}, None)["recipes"]}

    def select(rid, action="want"):
        return ideas_api(runs, "POST", [action], {}, lambda: {"recipe_id": rid})

    initial = cards()
    assert sum(c["can_plan"] for c in initial.values()) >= 30
    for rid in ("pdr_chicken-satay", "pdr_autumn-soup", "pdr_zaatar-chicken-bulgur-bowls"):
        assert initial[rid]["reason"]
        with pytest.raises(BridgeError):
            select(rid)
    rid = "pdr_aglio-e-olio"
    select(rid)
    assert cards()[rid]["added"]
    assert runs.run_args({})["extra_recipes"][0]["id"] == rid
    select(rid, "remove")
    assert not cards()[rid]["added"]
    assert "extra_recipes" not in runs.run_args({})
    runs.home.save({"people": [{"name": "Sam", "strict_restrictions": ["wheat"]}], "cap_cents": 10000})
    with pytest.raises(BridgeError):
        select(rid)


def test_seven_selected_dinners_reach_the_hosted_menu(tmp_path):
    from ui.hosted import DemoRuns
    from ui.server import ideas_api

    runs = DemoRuns(tmp_path, local=True)
    runs.now = 100000
    runs.home.save({"people": [{"name": "Sam"}], "cap_cents": 50000,
                    "meals_per_week": 7, "max_cook_minutes": 30})
    chosen = []
    for _ in range(7):
        cards = ideas_api(runs, "GET", ["library"], {"scenario": ["normal"]}, None)["recipes"]
        card = next(c for c in cards if c["can_plan"] and not c["added"])
        chosen.append(card["recipe_id"])
        ideas_api(runs, "POST", ["want"], {},
                  lambda: {"recipe_id": chosen[-1], "scenario": "normal"})
    run = runs.start({"scenario": "normal"})
    plan = next(e["data"]["plan"] for e in run.events if e["type"] == "plan")
    assert set(plan["meals"].values()) == set(chosen)
