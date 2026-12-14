"""Eat tab: what was planned, cooking it, and how it went. Issue #22, feeding #10.

Marking a meal cooked appends one record to the scenario's memory, beside the pantry ledger:

  meals_<scenario>.jsonl    the meal, what it used (ingredient quantities), each person's
                            rating, leftovers, make-again, a note, and how long it really
                            took. The record ID is deterministic: a meal is recorded once.

One thing is read back today: a recipe someone rated "skip" becomes the planner's last
choice (see skips(), applied in meal_agent/interactive.py). Strict restrictions, the
spending cap and checkout approval never change through any of this.

Not done here: taking the used quantities off the pantry ledger. That is #10, and it
needs receipts first, or the pantry only ever shrinks and the next week goes over the cap.
"""
import json
import re
from datetime import UTC, datetime
from pathlib import Path

from meal_agent.models import Household, Recipe, WeekScope

RATINGS = ("loved", "liked", "okay", "skip", "didnt_try")  # "didnt_try" is not a dislike
LEFTOVERS = ("none", "some", "lots")
from ui import book

STEPS = Path(__file__).parent / "cooking.json"


class MealError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def amount(quantity: float, unit: str, ingredient: str) -> str:
    """'1 cup rice', '6 eggs', '2 heads broccoli'."""
    name = ingredient.replace("_", " ")
    number = f"{round(quantity, 2):g}"
    if unit == "each":
        plural = name if name.endswith("s") or quantity == 1 else f"{name}s"
        return f"{number} {plural}"
    return f"{number} {unit if quantity == 1 or unit != 'head' else 'heads'} {name}"


def steps_for(recipe: Recipe, amounts: dict[str, str], book: dict | None = None) -> list[dict]:
    from ui import dinners
    if recipe.id in dinners.records():
        return [{"title": title, "text": text, "minutes": None}
                for title, text in zip(("Prepare", "Cook"), dinners.records()[recipe.id]["steps"])]
    if book and recipe.id in book:  # a recipe added from chat carries its own method
        return book[recipe.id]
    written = json.loads(STEPS.read_text(encoding="utf-8")).get(recipe.id)
    if not written:  # no written method for this recipe: say so rather than invent one
        return [
            {"title": "Get everything out", "text": ", ".join(amounts.values()) + ".", "minutes": None},
            {"title": "Cook", "text": f"This recipe has no written steps yet. It takes about {recipe.prep_minutes} minutes.",
             "minutes": recipe.prep_minutes},
        ]
    fill = lambda text: re.sub(r"\{(\w+)\}", lambda m: amounts.get(m.group(1), m.group(1).replace("_", " ")), text)
    return [{"title": s["title"], "text": fill(s["text"]), "minutes": s.get("minutes")} for s in written]


def names_of(household: Household) -> dict[str, str]:
    """What to call each person: their name once the household has names (#21), else P1, P2."""
    return {p.id: getattr(p, "name", None) or p.id.upper() for p in household.people}


class Kitchen:
    def __init__(self, memory: Path):
        self.memory = memory

    def meals_file(self, scenario: str) -> Path:
        return self.memory / f"meals_{scenario}.jsonl"

    def log(self, scenario: str) -> list[dict]:
        path = self.meals_file(scenario)
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    # -- what a finished run planned --------------------------------------------

    def meals(self, run, household: Household, scope: WeekScope, recipes: list[Recipe]) -> dict:
        done = (run.finished_event() or {}).get("data", {})
        plan = done.get("plan")
        people = names_of(household)
        if not plan:
            return {"run": run.id, "ordered": False, "people": people, "meals": []}
        by_id = {r.id: r for r in recipes}
        cooked = {c["id"]: c for c in self.log(run.args["scenario"])}
        meals = []
        for slot in scope.meals:
            recipe = by_id.get(plan["meals"].get(slot.id, ""))
            if recipe is None:
                continue
            factor = plan["servings"][slot.id] / recipe.servings
            ingredients = [{"ingredient": i.ingredient, "quantity": round(i.quantity * factor, 4), "unit": i.unit}
                           for i in recipe.ingredients]
            amounts = {i["ingredient"]: amount(i["quantity"], i["unit"], i["ingredient"]) for i in ingredients}
            meals.append({
                "meal_id": slot.id, "kind": slot.kind, "eaters": slot.eaters,
                "recipe_id": recipe.id, "name": recipe.name, "prep_minutes": recipe.prep_minutes,
                "servings": plan["servings"][slot.id],
                "ingredients": [i | {"text": amounts[i["ingredient"]]} for i in ingredients],
                "steps": steps_for(recipe, amounts, book.steps(self.memory)),
                "cooked": cooked.get(f"meal:{run.id}:{slot.id}"),
            })
        return {"run": run.id, "ordered": done.get("status") == "ordered", "people": people, "meals": meals}

    # -- marking one cooked ------------------------------------------------------

    def cook(self, run, meal_id: str, body: dict, household: Household, scope: WeekScope,
             recipes: list[Recipe]) -> dict:
        planned = self.meals(run, household, scope, recipes)
        if not planned["ordered"]:
            raise MealError("nothing was ordered in this run, so there is nothing to cook", 409)
        meal = next((m for m in planned["meals"] if m["meal_id"] == meal_id), None)
        if meal is None:
            raise MealError("no such meal in this run", 404)
        if meal["cooked"]:
            raise MealError("this meal is already recorded", 409)

        ratings = body.get("ratings") or {}
        if not isinstance(ratings, dict) or any(p not in meal["eaters"] or r not in RATINGS for p, r in ratings.items()):
            raise MealError(f"ratings must map the people eating this meal to one of {list(RATINGS)}")
        leftovers = body.get("leftovers", "none")
        if leftovers not in LEFTOVERS:
            raise MealError(f"leftovers must be one of {list(LEFTOVERS)}")
        again = body.get("again")
        if again not in (True, False, None):
            raise MealError("again must be true, false or left out")
        note = body.get("note") or ""
        if not isinstance(note, str) or len(note) > 500:
            raise MealError("note must be text of at most 500 characters")
        minutes = body.get("minutes")
        if minutes is not None and (not isinstance(minutes, int) or isinstance(minutes, bool) or not 0 <= minutes <= 600):
            raise MealError("minutes must be a whole number of minutes")

        record = {
            "id": f"meal:{run.id}:{meal_id}", "run_id": run.id, "meal_id": meal_id,
            "recipe_id": meal["recipe_id"], "recipe": meal["name"],
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "used": [{k: i[k] for k in ("ingredient", "quantity", "unit")} for i in meal["ingredients"]],
            "ratings": ratings, "leftovers": leftovers, "again": again, "note": note.strip(),
            "planned_minutes": meal["prep_minutes"], "actual_minutes": minutes,
        }
        self.memory.mkdir(parents=True, exist_ok=True)
        with self.meals_file(run.args["scenario"]).open("a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
        return {"cooked": record}

    # -- what the next plan reads ------------------------------------------------

    def skips(self, scenario: str, names: dict[str, str] | None = None) -> dict[str, str]:
        """Recipes to rank last next time: the latest rating of each, if anyone said skip."""
        latest: dict[str, dict] = {}
        for record in self.log(scenario):
            latest[record["recipe_id"]] = record
        out = {}
        for recipe_id, record in latest.items():
            who = [p for p, r in record["ratings"].items() if r == "skip"]
            if who:
                out[recipe_id] = f"{' and '.join((names or {}).get(p, p.upper()) for p in who)} said skip last time"
        return out

    def forget(self) -> None:
        if self.memory.exists():
            for f in self.memory.glob("meals_*.jsonl"):
                f.unlink()
