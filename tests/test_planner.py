import pytest

from meal_agent import planner
from meal_agent.evals import setup
from meal_agent.models import PantryItem


@pytest.fixture
def world():
    household, recipes, scope, _ = setup()
    return household, recipes, scope


def stock(**items):
    return {k: PantryItem(ingredient=k, quantity=q, unit="x", confirmed=c) for k, (q, c) in items.items()}


def test_strict_restriction_is_a_hard_filter(world):
    household, recipes, scope = world
    # peanut_noodles ranks as high as the others on likes, but p2 has a strict peanut restriction.
    p = planner.plan(household, scope, recipes, {})
    assert "peanut_noodles" not in p.meals.values()


def test_scales_combines_and_subtracts_pantry(world):
    household, recipes, scope = world
    p = planner.plan(household, scope, recipes, stock(rice=(0.25, True)))
    rice = next(l for l in p.ingredients if l.ingredient == "rice")
    assert rice.quantity == 1.0 and rice.meal_ids == ["dinner-1", "dinner-2"]
    assert next(l for l in p.to_buy if l.ingredient == "rice").quantity == 0.75
    assert p.questions == []  # confirmed stock is never asked about


def test_estimate_gets_cushion_and_one_question(world):
    household, recipes, scope = world
    # A2: 1 estimated cup with a 15% cushion leaves 0.85 usable for 1 cup needed: ask once.
    p = planner.plan(household, scope, recipes, stock(rice=(1, False)))
    assert [q.ingredient for q in p.questions] == ["rice"]
    assert next(l for l in p.to_buy if l.ingredient == "rice").quantity == pytest.approx(0.15)


def test_replan_changes_only_the_affected_meal(world):
    household, recipes, scope = world
    p = planner.plan(household, scope, recipes, {})
    excluded = {}
    p2 = planner.replan(p, ["dinner-2"], household, scope, recipes, {}, excluded)
    assert p2.meals["dinner-1"] == p.meals["dinner-1"]
    assert p2.meals["dinner-2"] != p.meals["dinner-2"]
    assert p2.version == p.version + 1
    with pytest.raises(planner.NoEligibleRecipe):  # never falls back to peanut_noodles
        planner.replan(p2, ["dinner-2"], household, scope, recipes, {}, excluded)
