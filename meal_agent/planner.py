"""Setup -> Plan, and targeted replanning. Issue #4.

Deterministic on purpose: same inputs, same plan, so evals are reproducible.
An LLM can later propose recipes, but eligibility, scaling and pantry math stay here.
"""
from collections import Counter, defaultdict

from meal_agent.models import (
    Household, IngredientLine, MealSlot, PantryItem, Plan, Question, Recipe, WeekScope,
)
from meal_agent.pantry import usable


class NoEligibleRecipe(Exception):
    """No recipe left for a meal slot. Surface to the user; never relax a restriction."""


def eligible(recipe: Recipe, slot: MealSlot, household: Household, scope: WeekScope) -> bool:
    """Hard filters only: kind, cooking time, and every eater's strict restrictions."""
    return (recipe.kind == slot.kind
            and 0 <= recipe.prep_minutes <= scope.max_cook_minutes
            and not set(recipe.contains) & household.restrictions(slot.eaters))


def score(recipe: Recipe, slot: MealSlot, household: Household,
          pantry: dict[str, PantryItem]) -> float:
    """Soft ranking: likes, dislikes, pantry use. Ties break on recipe id."""
    tags = set(recipe.tags)
    s = 0.0
    for pid in slot.eaters:
        person = household.person(pid)
        s += 2 * len(tags & set(person.likes)) - 3 * len(tags & set(person.dislikes))
    s += 0.5 * sum(1 for i in recipe.ingredients if usable(pantry.get(i.ingredient)) > 0)
    return s - recipe.penalty


def servings(slot: MealSlot, household: Household) -> float:
    return sum(household.person(pid).portions for pid in slot.eaters)


def choose(slot: MealSlot, household: Household, scope: WeekScope, recipes: list[Recipe],
           pantry: dict[str, PantryItem], taken: Counter[str], excluded: set[str]) -> Recipe:
    allowed = [r for r in recipes if eligible(r, slot, household, scope)]
    # Rotate through safe recipes when the week is longer than the menu.
    repeat = sum(m.kind == slot.kind for m in scope.meals) > len(allowed)
    candidates = [r for r in allowed if r.id not in excluded
                  and (repeat or slot.kind == "snack" or not taken[r.id])]
    if not candidates:
        raise NoEligibleRecipe(slot.id)
    return min(candidates, key=lambda r: (0 if slot.kind == "snack" else taken[r.id],
                                          -score(r, slot, household, pantry), r.id))


def build(version: int, meals: dict[str, str], household: Household, scope: WeekScope,
          recipes: list[Recipe], pantry: dict[str, PantryItem]) -> Plan:
    """Scale recipes, combine demand, subtract usable pantry, list questions."""
    by_id = {r.id: r for r in recipes}
    need: dict[str, float] = defaultdict(float)
    unit: dict[str, str] = {}
    who: dict[str, list[str]] = defaultdict(list)
    serv = {}
    for slot in scope.meals:
        recipe = by_id[meals[slot.id]]
        serv[slot.id] = servings(slot, household)
        factor = serv[slot.id] / recipe.servings
        for ing in recipe.ingredients:
            need[ing.ingredient] += ing.quantity * factor
            unit[ing.ingredient] = ing.unit
            who[ing.ingredient].append(slot.id)

    ingredients, to_buy, questions = [], [], []
    for name in sorted(need):
        qty = round(need[name], 4)
        ingredients.append(IngredientLine(ingredient=name, quantity=qty, unit=unit[name],
                                          meal_ids=who[name]))
        item = pantry.get(name)
        have = usable(item)
        if have < qty:
            to_buy.append(IngredientLine(ingredient=name, quantity=round(qty - have, 4),
                                         unit=unit[name], meal_ids=who[name]))
            # The plan leans on stock we only estimated: ask once.
            if item and not item.confirmed and item.quantity > 0:
                questions.append(Question(ingredient=name, unit=unit[name],
                                          estimated=item.quantity, needed=qty,
                                          meal_ids=who[name]))
    return Plan(version=version, meals=meals, servings=serv, ingredients=ingredients,
                to_buy=to_buy, questions=questions)


def plan(household: Household, scope: WeekScope, recipes: list[Recipe],
         pantry: dict[str, PantryItem], excluded: dict[str, set[str]] | None = None) -> Plan:
    excluded = excluded or {}
    meals: dict[str, str] = {}
    for slot in scope.meals:
        meals[slot.id] = choose(slot, household, scope, recipes, pantry,
                                Counter(meals.values()), excluded.get(slot.id, set())).id
    return build(1, meals, household, scope, recipes, pantry)


def replan(current: Plan, meal_ids: list[str], household: Household, scope: WeekScope,
           recipes: list[Recipe], pantry: dict[str, PantryItem],
           excluded: dict[str, set[str]]) -> Plan:
    """Replace only `meal_ids`; every other meal stays fixed. Bumps the version.

    `excluded` maps meal id -> recipe ids already rejected for it; the current
    recipe of each replaced meal is added to it.
    """
    meals = dict(current.meals)
    for mid in meal_ids:
        excluded.setdefault(mid, set()).add(meals[mid])
    for slot in scope.meals:
        if slot.id in meal_ids:
            others = Counter(r for m, r in meals.items() if m != slot.id)
            meals[slot.id] = choose(slot, household, scope, recipes, pantry,
                                    others, excluded[slot.id]).id
    return build(current.version + 1, meals, household, scope, recipes, pantry)


def refresh(current: Plan, household: Household, scope: WeekScope, recipes: list[Recipe],
            pantry: dict[str, PantryItem]) -> Plan:
    """Same meals, recomputed against updated pantry (e.g. after a confirmation)."""
    return build(current.version + 1, current.meals, household, scope, recipes, pantry)
