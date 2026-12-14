"""One planned meal, opened up: the recipe itself, and a note on why Sous chose it.

The facts behind the note are worked out here (who likes what is in it, whose rules it
respects, what the pantry already covers, how long it takes). OpenAI, when a key is set,
only turns those facts into warm, personal sentences. People are sent as p1, p2…; their
names are put back in here, so no name leaves the server. With no key, or if the call
fails, a note written from the same facts is shown instead.
"""
import json
import os
import urllib.error
import urllib.request

from meal_agent.models import Household, Recipe, WeekScope
from meal_agent.pantry import usable
from ui import book, llm
from ui.meals import amount, steps_for

WRITER = """You are Sous, a warm household cook writing a short note to a family about one meal on this week's menu.
You get FACTS as JSON. Write 3 to 5 friendly, kind, personal sentences saying why this meal was chosen and how it
works for everyone at the table. Speak to the family ("you"), mention each eater by their token exactly as given
(like {p1}), and use only what FACTS says: what each person likes that is in it, the rules it respects, what is
already in the pantry, how long it takes. Never claim a health benefit, never promise a price, and never state that
something is safe beyond the listed rules it avoids. No lists, no headings, no emoji. Answer with JSON: {"note": string}."""


def words(token: str) -> str:
    return token.replace("_", " ")


def listed(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def facts(recipe: Recipe, slot, household: Household, scope: WeekScope, pantry: dict, run_started: dict) -> dict:
    tags = set(recipe.tags) | {i.ingredient for i in recipe.ingredients}
    people = []
    for person in household.people:
        if person.id not in slot.eaters:
            continue
        people.append({
            "token": "{" + person.id + "}",
            "likes_in_it": sorted(words(t) for t in set(person.likes) & tags),
            "dislikes_in_it": sorted(words(t) for t in set(person.dislikes) & tags),
            "rules_respected": sorted(words(r) for r in person.strict_restrictions if r not in recipe.contains),
        })
    return {
        "meal": recipe.name, "minutes": recipe.prep_minutes, "limit_minutes": scope.max_cook_minutes,
        "people": people,
        "already_in_pantry": sorted(words(i.ingredient) for i in recipe.ingredients if usable(pantry.get(i.ingredient)) > 0),
        "asked_for_by_the_family": any(w["recipe_id"] == recipe.id for w in run_started.get("wanted") or []),
        "written_new_for_them": recipe.id.startswith("new_"),
    }


def plain_note(f: dict, names: dict[str, str]) -> str:
    """The note without a language model: the same facts, said kindly."""
    name = lambda person: names.get(person["token"].strip("{}"), "everyone")
    out = [f"I picked {f['meal']} because it fits your table this week."]
    if f["asked_for_by_the_family"]:
        out = [f"You asked for {f['meal']}, so it went straight to the top of the list."]
    for person in f["people"]:
        if person["likes_in_it"]:
            out.append(f"{name(person)} likes {listed(person['likes_in_it'])}, and that is right there in the bowl.")
    careful = [f"no {listed(p['rules_respected'])} for {name(p)}" for p in f["people"] if p["rules_respected"]]
    if careful:
        out.append(f"I kept to the rules that matter: {listed(careful)}.")
    if f["already_in_pantry"]:
        out.append(f"You already have {listed(f['already_in_pantry'])} at home, so there is less to buy.")
    out.append(f"It takes about {f['minutes']} minutes, inside the {f['limit_minutes']} you gave me.")
    return " ".join(out)


def warm_note(f: dict, names: dict[str, str]) -> str | None:
    """OpenAI's wording of the same facts, with names put back in here. None on any failure."""
    key = os.getenv("OPENAI_API_KEY")
    if not key:
        return None
    body = json.dumps({"model": llm.model(), "response_format": {"type": "json_object"}, "messages": [
        {"role": "system", "content": WRITER}, {"role": "user", "content": "FACTS: " + json.dumps(f)}]}).encode()
    request = urllib.request.Request(llm.URL, data=body, method="POST", headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=llm.TIMEOUT) as response:
            note = json.loads(json.loads(response.read())["choices"][0]["message"]["content"])["note"]
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, IndexError, TypeError):
        return None
    if not isinstance(note, str) or not note.strip():
        return None
    for person_id, name in names.items():
        note = note.replace("{" + person_id + "}", name)
    return None if "{" in note else " ".join(note.split())[:900]  # a token it invented: use the plain note


def view(run, meal_id: str, recipes: list[Recipe], pantry: dict, memory, warm: bool) -> dict | None:
    started = next((e["data"] for e in run.events if e["type"] == "started"), None)
    plans = [e["data"]["plan"] for e in run.events if isinstance(e.get("data"), dict) and e["data"].get("plan")]
    if not started or not plans:
        return None
    plan = plans[-1]
    household, scope = Household.model_validate(started["household"]), WeekScope.model_validate(started["scope"])
    slot = next((s for s in scope.meals if s.id == meal_id), None)
    recipe = next((r for r in recipes if r.id == plan["meals"].get(meal_id)), None)
    if slot is None or recipe is None:
        return None
    names = {p.id: p.name or p.id.upper() for p in household.people}
    factor = plan["servings"][meal_id] / recipe.servings
    amounts = {i.ingredient: amount(round(i.quantity * factor, 4), i.unit, i.ingredient) for i in recipe.ingredients}
    f = facts(recipe, slot, household, scope, pantry, started)
    note = (warm_note(f, names) if warm else None)
    return {
        "meal_id": meal_id, "recipe_id": recipe.id, "name": recipe.name, "prep_minutes": recipe.prep_minutes,
        "servings": plan["servings"][meal_id], "for": [names[p] for p in slot.eaters if p in names],
        "ingredients": list(amounts.values()), "contains": recipe.contains,
        "steps": steps_for(recipe, amounts, book.steps(memory)),
        "why": note or plain_note(f, names), "written_by": llm.model() if note else None,
    }
