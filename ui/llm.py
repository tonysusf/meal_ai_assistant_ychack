"""The language model behind the chat box: OpenAI, called from the server.

The key lives only in the server's environment (`OPENAI_API_KEY`); it is never sent to
the browser and never logged. The model is `OPENAI_MODEL` (default below).

The model is asked one narrow thing: what does this message want, and which of the
recipes Sous knows fits it. Its answer is checked here: a recipe it names must be one we
gave it. It never decides what is safe to eat, what fits the budget or what is bought;
restrictions, pantry maths, the cap and approval stay in code.

What is sent to OpenAI: the person's message and the names, kinds and tags of the known
recipes. Nothing about the household, accounts or orders.
"""
import json
import os
import urllib.error
import urllib.request

URL = "https://api.openai.com/v1/chat/completions"
DEFAULT_MODEL = "gpt-6.2-sol"
TIMEOUT = 8  # hosted functions are short-lived; fall back rather than hang
INTENTS = ("plan_week", "add_meal", "use_pantry", "other")

SYSTEM = """You are Sous, a friendly household meal-planning assistant inside a grocery app.
Read the person's message and answer with one JSON object and nothing else:
{"intent": "plan_week" | "add_meal" | "use_pantry" | "other", "recipe_id": string or null, "reply": string}
- plan_week: they want the week's meals planned or the shopping done.
- add_meal: they name a dish, an ingredient or a craving. Set recipe_id to the best match from RECIPES,
  or null if none of them fits. Only ever use an id from RECIPES.
- use_pantry: they want to cook from what they already have.
- other: anything else.
"reply" is one or two short, warm, plain sentences to show them. If nothing in RECIPES fits, say so
and name what you can make. Never promise an order, a price or that something is safe for an allergy:
the app checks those."""


def enabled() -> bool:
    return bool(os.getenv("OPENAI_API_KEY"))


def model() -> str:
    return os.getenv("OPENAI_MODEL") or DEFAULT_MODEL


def understand(text: str, recipes) -> dict | None:
    """What a chat message wants. None when there is no key or the call fails: the caller falls back."""
    key = os.getenv("OPENAI_API_KEY")
    if not key or not text.strip():
        return None
    known = [{"id": r.id, "name": r.name, "kind": r.kind, "tags": r.tags} for r in recipes]
    body = json.dumps({
        "model": model(),
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": SYSTEM + "\nRECIPES: " + json.dumps(known)},
            {"role": "user", "content": text[:500]},
        ],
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
            "reply": reply.strip()[:400] if isinstance(reply, str) else ""}
