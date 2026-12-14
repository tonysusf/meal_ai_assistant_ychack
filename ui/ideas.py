"""Add a meal, and use what we have. Issue #31, level 2, first slice. No LLM.

  find()      a short phrase ("something with the chicken") matched against the recipes
              Sous knows, by name, tag and ingredient. Words it doesn't know match nothing.
  card()      one meal: who can eat it, what the pantry already covers, what to buy, and
              what that costs at the demo store before fees.
  pantry()    every recipe the household can eat, fewest things to buy first.
  Wants       recipes asked for with "Add to the week". The next plan ranks them first
              (meal_agent/interactive.py). A want is dropped once an order includes it.

Asking for a meal never bypasses a strict restriction: a recipe that is not safe for
someone at the table cannot be added.
"""
import json
import re
from pathlib import Path

from meal_agent import planner
from meal_agent.models import Household, IngredientLine, PantryItem, Recipe, WeekScope
from meal_agent.pantry import Ledger, usable
from ui.meals import amount, names_of

FILLER = {"a", "an", "the", "with", "something", "some", "for", "and", "or", "of", "on", "to", "me", "us", "we",
          "make", "want", "have", "like", "please", "dinner", "lunch", "tonight", "meal", "food", "eat"}


def words(text: str) -> set[str]:
    return {w.rstrip("s") or w for w in re.findall(r"[a-z]+", text.lower())} - FILLER


def find(text: str, recipes: list[Recipe]) -> Recipe | None:
    asked = words(text)
    best, best_score = None, 0
    for recipe in recipes:
        name = words(recipe.name)
        other = set().union(*(words(t) for t in recipe.tags), *(words(i.ingredient) for i in recipe.ingredients))
        # Avoid matching an unknown dish on one word in a long library title.
        if recipe.id.startswith("pdr_") and not (asked <= name | other or name <= asked):
            continue
        score = 3 * len(asked & name) + len(asked & (other - name))
        if score > best_score:
            best, best_score = recipe, score
    return best


def pantry_state(memory: Path, scenario: dict) -> dict[str, PantryItem]:
    """What the household has: the remembered ledger if there is one, else the scenario's pantry."""
    remembered = memory / f"pantry_{scenario['id']}.jsonl"
    if remembered.exists():
        return Ledger(remembered).state()
    ledger = Ledger()
    ledger.seed([PantryItem.model_validate(p) for p in scenario["pantry"]])
    return ledger.state()


def card(recipe: Recipe, household: Household, scope: WeekScope, pantry: dict[str, PantryItem], store) -> dict:
    names = names_of(household)
    blocked = {names[p.id]: sorted(set(recipe.contains) & set(p.strict_restrictions))
               for p in household.people if set(recipe.contains) & set(p.strict_restrictions)}
    slot = next((s for s in scope.meals if planner.eligible(recipe, s, household, scope)), None)
    eaters = [p for p in household.people if names[p.id] not in blocked]
    servings = sum(p.portions for p in eaters) or recipe.servings
    factor = servings / recipe.servings
    have, buy = [], []
    for i in recipe.ingredients:
        need = round(i.quantity * factor, 4)
        available = min(need, usable(pantry.get(i.ingredient)))
        for target, qty in ((have, available), (buy, round(need - available, 4))):
            if qty > 0:
                target.append(IngredientLine(ingredient=i.ingredient, quantity=qty, unit=i.unit, meal_ids=[]))
    quote, issues = store.quote(buy) if buy else (None, [])
    return {
        "recipe_id": recipe.id, "name": recipe.name, "kind": recipe.kind, "prep_minutes": recipe.prep_minutes,
        "for": [names[p.id] for p in eaters], "not_for": blocked,
        "too_long": recipe.prep_minutes > scope.max_cook_minutes,
        "can_plan": slot is not None,  # some meal this week could be this recipe, restrictions respected
        "have": [amount(line.quantity, line.unit, line.ingredient) for line in have],
        "to_buy": [amount(line.quantity, line.unit, line.ingredient) for line in buy],
        "estimate_cents": sum(line.price_cents * line.quantity for line in quote.lines) if quote else 0,
        "unavailable": [i.ingredient for i in issues if i.ingredient],
    }


def from_pantry(recipes, household, scope, pantry, store) -> list[dict]:
    cards = [card(r, household, scope, pantry, store) for r in recipes]
    return sorted((c for c in cards if c["can_plan"]), key=lambda c: (len(c["to_buy"]), c["estimate_cents"], c["name"]))


class Wants:
    def __init__(self, memory: Path):
        self.memory = memory

    def _file(self, scenario: str) -> Path:
        return self.memory / f"wants_{scenario}.json"

    def get(self, scenario: str) -> list[str]:
        path = self._file(scenario)
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []

    def add(self, scenario: str, recipe_id: str) -> list[str]:
        wants = [w for w in self.get(scenario) if w != recipe_id] + [recipe_id]
        self.memory.mkdir(parents=True, exist_ok=True)
        self._file(scenario).write_text(json.dumps(wants) + "\n", encoding="utf-8")
        return wants

    def served(self, scenario: str, planned: set[str]) -> None:
        """An order went through: wants it included are done."""
        left = [w for w in self.get(scenario) if w not in planned]
        if left:
            self._file(scenario).write_text(json.dumps(left) + "\n", encoding="utf-8")
        elif self._file(scenario).exists():
            self._file(scenario).unlink()

    def forget(self) -> None:
        if self.memory.exists():
            for f in self.memory.glob("wants_*.json"):
                f.unlink()
