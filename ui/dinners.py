"""Reviewed Public Domain Recipes adaptations, keyed by their permanent source slug."""
import json
from functools import cache

from meal_agent import evals, guardrails, planner
from meal_agent.models import Recipe
from ui import llm
from ui.recipe_index import OUTPUT


@cache
def records():
    return {"pdr_" + row["slug"]: row for row in evals.load("dinners.json")}


def source(recipe_id):
    return "https://publicdomainrecipes.com/" + records()[recipe_id]["slug"] + "/"


@cache
def titles():
    return {r["url"]: r["name"] for r in json.loads(OUTPUT.read_text(encoding="utf-8"))}


def recipes(household):
    products = evals.load("catalog.json")["products"]
    rules = {r for p in household.people for r in p.strict_restrictions}
    result = []
    for rid, row in records().items():
        if source(rid) not in titles():
            continue
        lines = []
        tags = set()
        for key, (qty, unit) in row["ingredients"].items():
            item = products.get(key)
            if not item or item.get("unit") != unit or not 0 < qty <= 1000:
                break
            tags.update(item.get("contains", []))
            lines.append(dict(ingredient=key, quantity=qty, unit=unit))
        else:
            if not lines or not 0 < row["minutes"] <= 60 or not row["steps"] or row["servings"] <= 0:
                continue
            tags.update(llm.allergens_in(list(row["ingredients"]) + list(tags), rules))
            result.append(Recipe(id=rid, name=titles()[source(rid)],
                                 kind="dinner", servings=row["servings"], prep_minutes=row["minutes"],
                                 ingredients=lines, contains=sorted(tags), tags=list(row["ingredients"])))
    return result


def check(selected, household, scope, pantry, store):
    """Price the combined demand of the selected meals, deducting usable pantry once."""
    if len(selected) > len(scope.meals):
        return "All weekly slots are filled", None
    meals = {}
    units = {}
    for slot, recipe in zip(scope.meals, selected):
        if not planner.eligible(recipe, slot, household, scope):
            return "Over the cooking limit" if recipe.prep_minutes > scope.max_cook_minutes else "Household restriction", None
        for line in recipe.ingredients:
            key = line.ingredient
            if units.setdefault(key, line.unit) != line.unit or (key in pantry and pantry[key].unit != line.unit):
                return "Check units for " + key.replace("_", " "), None
        meals[slot.id] = recipe.id
    partial = scope.model_copy(update={"meals": scope.meals[:len(selected)]})
    plan = planner.build(1, meals, household, partial, selected, pantry)
    if not plan.to_buy:
        return None, 0
    quote, issues = store.quote(plan.to_buy)
    if issues:
        return "Unavailable: " + ", ".join(i.ingredient.replace("_", " ") for i in issues), None
    if guardrails.unsafe_lines(quote, plan, household, partial):
        return "Product label conflicts with household rules", None
    if guardrails.check_cap(quote, scope.cap_cents):
        return "Over the weekly budget", quote.total_cents
    return None, quote.total_cents
