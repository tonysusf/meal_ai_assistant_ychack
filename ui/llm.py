"""The language model behind the chat box: OpenAI, called from the server.

The key lives only in the server's environment (`OPENAI_API_KEY`); it is never sent to
the browser and never logged. The model is `OPENAI_MODEL` (default below).

The model does the talking and the cooking ideas: it reads the message, answers it, picks
a recipe Sous already knows or writes a new one. It never decides what is safe to eat,
what fits the budget or what is bought. A recipe it writes is checked here
(`clean_recipe`): sizes are bounded, and allergens are worked out again in code from the
ingredient list, on top of whatever the model declared. Restrictions, pantry maths, the
cap and approval stay in code.

What is sent to OpenAI: the person's message; the known recipes; what the store carries;
what is in the pantry; and the list of things nobody at the table can eat. No names,
accounts, addresses or orders.
"""
import json
import os
import re
import urllib.error
import urllib.request

from meal_agent.models import Recipe

URL = "https://api.openai.com/v1/chat/completions"
DEFAULT_MODEL = "gpt-6.2-sol"
TIMEOUT = 25
INTENTS = ("plan_week", "add_meal", "use_pantry", "other")

SYSTEM = """You are Sous, a warm, practical household cook and meal planner inside a grocery app.
Read the person's message and answer with one JSON object and nothing else:
{"intent": "plan_week" | "add_meal" | "use_pantry" | "other",
 "recipe_id": string or null, "recipe": object or null, "reply": string}

- plan_week: they want the whole week's meals planned or the shopping done.
- use_pantry: they want ideas from what they already have, with no specific dish in mind.
- add_meal: they name a dish, an ingredient, a craving or a situation a meal would answer.
  First look at RECIPES. If one truly fits, set recipe_id to its id and recipe to null.
  Otherwise WRITE A NEW RECIPE in "recipe" (recipe_id null):
  {"name": string, "kind": one of KINDS, "servings": 2, "prep_minutes": integer,
   "tags": [main ingredients], "contains": [allergens from: peanut, tree_nut, dairy, gluten, egg, soy, fish, shellfish, sesame],
   "ingredients": [{"ingredient": lowercase_snake_case, "quantity": number, "unit": string}],
   "steps": [{"title": short, "text": one or two sentences, "minutes": integer or null}]}
  Rules for a new recipe: real, home-cookable, at most MAX_MINUTES minutes, 4 to 9 ingredients,
  3 to 6 steps. NEVER use anything in AVOID or anything containing it. Prefer what is in PANTRY
  and what STORE carries; when you use a STORE or PANTRY item, use its exact id and unit.
  Skip salt, pepper, water and cooking oil in the ingredient list.
- other: a question or chat about food, cooking, nutrition or the household's meals. Answer it properly.

"reply" is what the person reads: two to four plain, friendly sentences, like a good cook talking.
Give a real answer or say why this dish fits what they asked. Never promise an order or a price,
and never say something is safe for an allergy: the app checks that itself."""

# Allergens are worked out again in code from the ingredient words, whatever the model declared.
ALLERGENS = {
    "peanut": {"peanut", "peanuts"},
    "tree_nut": {"almond", "almonds", "walnut", "walnuts", "cashew", "cashews", "pecan", "pecans", "pistachio",
                 "pistachios", "hazelnut", "hazelnuts", "pine_nut", "nutella", "marzipan", "pesto"},
    "dairy": {"milk", "butter", "cheese", "cream", "yogurt", "yoghurt", "parmesan", "mozzarella", "cheddar", "feta",
              "ricotta", "ghee", "paneer", "halloumi", "buttermilk"},
    "gluten": {"wheat", "flour", "bread", "pasta", "noodle", "noodles", "spaghetti", "tortilla", "tortillas",
               "breadcrumbs", "couscous", "soy_sauce", "barley", "cracker", "crackers", "bun", "buns", "pita",
               "macaroni", "penne", "orzo", "panko", "seitan", "udon", "ramen"},
    "egg": {"egg", "eggs", "mayonnaise", "mayo"},
    "soy": {"soy", "soy_sauce", "tofu", "edamame", "miso", "tempeh", "soybean", "soybeans"},
    "fish": {"fish", "salmon", "tuna", "cod", "anchovy", "anchovies", "tilapia", "sardine", "sardines", "trout",
             "fish_sauce", "halibut"},
    "shellfish": {"shrimp", "prawn", "prawns", "crab", "lobster", "clam", "clams", "mussel", "mussels", "scallop",
                  "scallops", "oyster", "oysters"},
    "sesame": {"sesame", "tahini", "sesame_oil"},
}
NOT_DAIRY = {"peanut", "almond", "cashew", "nut", "cocoa", "shea", "apple", "sunflower", "coconut", "oat", "soy"}


def enabled() -> bool:
    return bool(os.getenv("OPENAI_API_KEY"))


def model() -> str:
    return os.getenv("OPENAI_MODEL") or DEFAULT_MODEL


def slug(text) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")[:40]


def allergens_in(names: list[str], also: set[str] = frozenset()) -> set[str]:
    """Allergens found in ingredient ids, plus any of the household's own rules named in them."""
    found = set()
    for name in names:
        words = set(name.split("_"))
        for allergen, keys in ALLERGENS.items():
            if name in keys or words & keys:
                if allergen == "dairy" and words & NOT_DAIRY and not words & (keys - {"butter", "milk", "cream"}):
                    continue  # peanut butter, coconut milk, oat milk
                found.add(allergen)
        for rule in also:  # a written-in rule such as "mango" or "sesame"
            if rule and (rule in name or name in rule or set(rule.split("_")) <= words):
                found.add(rule)
    return found


def clean_recipe(raw, kinds: set[str], restrictions: set[str] = frozenset()):
    """A model-written recipe, bounded and re-tagged. Returns (Recipe, steps) or None if unusable."""
    try:
        name = " ".join(str(raw["name"]).split())[:60]
        ingredients, seen = [], set()
        for line in raw["ingredients"][:12]:
            ingredient, quantity = slug(line["ingredient"]), float(line["quantity"])
            if not ingredient or ingredient in seen or not 0 < quantity <= 50:
                continue
            seen.add(ingredient)
            ingredients.append({"ingredient": ingredient, "quantity": round(quantity, 3),
                                "unit": slug(line.get("unit") or "each").replace("_", " ")[:12] or "each"})
        steps = [{"title": " ".join(str(s["title"]).split())[:50], "text": " ".join(str(s["text"]).split())[:400],
                  "minutes": int(s["minutes"]) if isinstance(s.get("minutes"), (int, float)) and 0 < s["minutes"] <= 240 else None}
                 for s in raw["steps"][:8] if s.get("title") and s.get("text")]
        if not name or not slug(name) or len(ingredients) < 2 or not steps or raw.get("kind") not in kinds:
            return None
        declared = {slug(c) for c in raw.get("contains") or [] if isinstance(c, str)} & set(ALLERGENS)
        contains = sorted(declared | allergens_in([i["ingredient"] for i in ingredients] + [slug(name)], set(restrictions)))
        recipe = Recipe(id=f"new_{slug(name)}", name=name, kind=raw["kind"],
                        servings=min(max(float(raw.get("servings") or 2), 1), 12),
                        prep_minutes=min(max(int(raw.get("prep_minutes") or 30), 5), 240),
                        tags=[slug(t) for t in (raw.get("tags") or [])[:6] if isinstance(t, str) and slug(t)],
                        contains=contains, ingredients=ingredients)
        return recipe, steps
    except (KeyError, TypeError, ValueError):
        return None


def understand(text: str, recipes, context: dict | None = None) -> dict | None:
    """What a chat message wants, and the model's answer. None when there is no key or the call fails."""
    key = os.getenv("OPENAI_API_KEY")
    if not key or not text.strip():
        return None
    context = context or {}
    known = [{"id": r.id, "name": r.name, "kind": r.kind, "tags": r.tags} for r in recipes]
    facts = (f"\nRECIPES: {json.dumps(known)}\nKINDS: {json.dumps(sorted(context.get('kinds') or ['dinner']))}"
             f"\nMAX_MINUTES: {context.get('max_minutes', 45)}\nAVOID: {json.dumps(sorted(context.get('avoid') or []))}"
             f"\nPANTRY: {json.dumps(context.get('pantry') or [])}\nSTORE: {json.dumps(context.get('store') or [])}")
    body = json.dumps({
        "model": model(),
        "response_format": {"type": "json_object"},
        "messages": [{"role": "system", "content": SYSTEM + facts}, {"role": "user", "content": text[:500]}],
    }).encode()
    request = urllib.request.Request(URL, data=body, method="POST", headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            answer = json.loads(json.loads(response.read())["choices"][0]["message"]["content"])
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, IndexError, TypeError):
        return None  # never let the model being down stop the app; the key is not in any message
    if not isinstance(answer, dict) or answer.get("intent") not in INTENTS:
        return None
    recipe_id = answer.get("recipe_id")
    if recipe_id not in {r.id for r in recipes}:
        recipe_id = None  # the model may only pick from what it was given
    reply = answer.get("reply")
    return {"intent": answer["intent"], "recipe_id": recipe_id,
            "recipe": answer.get("recipe") if isinstance(answer.get("recipe"), dict) and not recipe_id else None,
            "reply": reply.strip()[:700] if isinstance(reply, str) else ""}
