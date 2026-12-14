"""Reviewed Public Domain Recipes adaptations, keyed by their permanent source slug."""
import json
from functools import cache

from meal_agent import evals, guardrails, interactive, planner
from meal_agent.models import Household, PantryItem, Recipe, WeekScope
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


def swaps(run, meal_id):
    """Check each replacement in the context of the current menu and pantry answers."""
    from ui.runs import BridgeError

    view = run.view()
    pending = next((e for e in view["events"] if e["seq"] == view["waiting"]), None)
    if not pending or pending["type"] != "menu_approval":
        raise BridgeError("This menu is no longer waiting for changes.", 409)
    meals = pending["data"]["meals"]
    if not isinstance(meal_id, str) or meal_id not in meals:
        raise BridgeError("Unknown dinner.", 404)
    started = next(e["data"] for e in view["events"] if e["type"] == "started")
    household = Household.model_validate(started["household"])
    scope = WeekScope.model_validate(started["scope"])
    pantry = {item["ingredient"]: PantryItem.model_validate(item) for item in started["pantry"]}
    for event in view["events"]:
        if event["type"] == "answer":
            data = event["data"]
            key = data["ingredient"]
            pantry[key] = PantryItem(ingredient=key, quantity=data["quantity"] or 0,
                                     unit=data["unit"], confirmed=True)

    _, base, _, spec = evals.setup()
    scenario = interactive.scenario(spec, run.args["scenario"])
    store = evals.make_store(scenario.get("catalog"))
    added = [Recipe.model_validate(r) for r in run.args.get("extra_recipes", [])]
    by_id = {r.id: r for r in base + added + recipes(household)}
    choices = []
    for recipe in by_id.values():
        if recipe.id == meals[meal_id]:
            continue
        menu = [recipe if s.id == meal_id else by_id[meals[s.id]] for s in scope.meals]
        reason, total = check(menu, household, scope, pantry, store)
        # A household may need multiple swaps to bring the draft under budget.
        # Only pricing overruns return a total. Missing products or restrictions never do.
        if total is not None:
            choices.append({"recipe_id": recipe.id, "name": recipe.name, "minutes": recipe.prep_minutes,
                            "total_cents": total, "over_cap": bool(reason), "on_menu": recipe.id in meals.values(),
                            "source": source(recipe.id) if recipe.id in records() else None})
    choices.sort(key=lambda c: (c["over_cap"], c["on_menu"], c["total_cents"], c["name"]))
    return {"choices": choices, "cap_cents": scope.cap_cents, "waiting": view["waiting"],
            "current": by_id[meals[meal_id]].name}, by_id
