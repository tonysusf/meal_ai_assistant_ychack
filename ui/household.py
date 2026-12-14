"""The household the app plans for, and its spending cap. Issue #32, level 2.

Saved in `<output>/memory/household.json` and used by every run: who eats, what each
person must never be served (strict restrictions), likes and dislikes, and the hard cap
per order. Until something is saved, the demo fixture is used.

Pets are kept for the Family screens but are not planned meals. Strict restrictions are
only ever set here, by the person, never inferred.
"""
import json
import re
from pathlib import Path

from meal_agent import evals
from meal_agent.models import Household, WeekScope

MAX_PEOPLE = 8
# The character library in ui/static/characters.js.
CHARACTERS = {"pear", "tomato", "carrot", "blueberry", "lemon", "avocado", "broccoli", "strawberry", "eggplant", "plum",
              "mushroom", "corn", "onion", "dog", "cat", "fish", "bunny"}
CAP_RANGE = (500, 100_000)  # cents


class HouseholdError(Exception):
    pass


def token(text: str) -> str:
    """'Tree nuts ' -> 'tree_nut': the form recipe and label data use."""
    word = re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")
    return word[:-1] if word.endswith("s") and len(word) > 3 and not word.endswith("ss") else word


def tokens(value, limit=10) -> list[str]:
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, list):
        raise HouseholdError("lists must be text separated by commas")
    out = []
    for item in value:
        word = token(item)
        if word and word not in out:
            out.append(word[:40])
    return out[:limit]


def clean(body: dict) -> dict:
    people_in = body.get("people")
    if not isinstance(people_in, list) or not 1 <= len(people_in) <= MAX_PEOPLE:
        raise HouseholdError(f"a household has 1 to {MAX_PEOPLE} people and pets")
    people, used = [], set()
    for n, raw in enumerate(people_in, 1):
        if not isinstance(raw, dict):
            raise HouseholdError("each person must be an object")
        name = str(raw.get("name") or "").strip()[:40]
        if not name:
            raise HouseholdError("everyone needs a name")
        pid = str(raw.get("id") or "")
        if not re.fullmatch(r"[a-z0-9_-]{1,20}", pid) or pid in used:
            pid = next(f"p{i}" for i in range(1, 99) if f"p{i}" not in used and
                       f"p{i}" not in {str(p.get('id')) for p in people_in if isinstance(p, dict)})
        used.add(pid)
        try:
            portions = min(3.0, max(0.25, float(raw.get("portions", 1.0))))
        except (TypeError, ValueError):
            raise HouseholdError("portions must be a number") from None
        person = {
            "id": pid, "name": name, "is_pet": bool(raw.get("is_pet")), "kind": str(raw.get("kind") or "Adult")[:10],
            "portions": portions,
            "strict_restrictions": tokens(raw.get("strict_restrictions", [])),
            "likes": tokens(raw.get("likes", [])), "dislikes": tokens(raw.get("dislikes", [])),
            "nutrition_goals": [str(g).strip()[:60] for g in (raw.get("nutrition_goals") or []) if str(g).strip()][:5]
            if isinstance(raw.get("nutrition_goals", []), list) else [str(raw["nutrition_goals"]).strip()[:60]],
            "about": str(raw.get("about") or "")[:120],
            "produce": raw.get("produce") if raw.get("produce") in CHARACTERS else None,  # None: the app picks by position
            "weekly_staples": tokens(raw.get("weekly_staples", [])),
        }
        people.append(person)
    if not any(not p["is_pet"] for p in people):
        raise HouseholdError("at least one person has to eat")
    cap = body.get("cap_cents")
    if not isinstance(cap, int) or isinstance(cap, bool) or not CAP_RANGE[0] <= cap <= CAP_RANGE[1]:
        raise HouseholdError(f"the cap per order must be between ${CAP_RANGE[0] // 100} and ${CAP_RANGE[1] // 100}")
    household = {"id": "hh-home", "people": people}
    for key in ("dinner_time", "store_brand_ok"):
        if key in body:
            household[key] = body[key] if key == "store_brand_ok" else str(body[key])[:20]
    Household.model_validate(planning_dict(household))  # must be something the planner accepts
    count = body.get("meals_per_week", 2)
    minutes = body.get("max_cook_minutes", 45)
    if type(count) is not int or not 1 <= count <= 7:
        raise HouseholdError("choose 1 to 7 meals per week")
    if type(minutes) is not int or minutes not in (30, 45, 60):
        raise HouseholdError("choose a cooking limit of 30, 45 or 60 minutes")
    return {"household": household, "cap_cents": cap,
            "meals_per_week": count, "max_cook_minutes": minutes}


def planning_dict(household: dict) -> dict:
    """The eaters only, in the shape the planner takes."""
    return {"id": household["id"], "people": [p for p in household["people"] if not p.get("is_pet")]}


def apply(saved: dict | None, household: Household, scope: WeekScope) -> tuple[Household, WeekScope]:
    from meal_agent.interactive import at_home

    return at_home(saved, household, scope) if saved else (household, scope)


class HouseholdStore:
    def __init__(self, memory: Path):
        self.path = memory / "household.json"

    def saved(self) -> dict | None:
        return json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else None

    def view(self) -> dict:
        """What the app shows and edits: the saved household, else the demo fixture."""
        saved = self.saved()
        scope = evals.setup()[2]
        defaults = {"meals_per_week": len(scope.meals), "max_cook_minutes": scope.max_cook_minutes}
        if saved:
            return defaults | saved | {"saved": True}
        return defaults | {"household": evals.load("household.json"), "cap_cents": scope.cap_cents, "saved": False}

    def save(self, body: dict) -> dict:
        data = clean(body)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return data | {"saved": True}

    def reset(self) -> None:
        if self.path.exists():
            self.path.unlink()

    def setup(self):
        """evals.setup(), for this household: (household, recipes, scope, spec)."""
        from ui import book

        household, recipes, scope, spec = evals.setup()
        recipes = recipes + book.recipes(self.path.parent)  # recipes the household added from chat
        household, scope = apply(self.saved(), household, scope)
        from ui import dinners
        return household, recipes + dinners.recipes(household), scope, spec
