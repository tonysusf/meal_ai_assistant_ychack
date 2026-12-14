"""The household's own recipe book: recipes the language model wrote that someone added to the week.

One file, memory/recipes.json: [{"recipe": Recipe fields, "steps": [{title, text, minutes}]}].
A recipe only gets here after ui/llm.clean_recipe has checked and tagged it.
"""
import json
from pathlib import Path

from meal_agent.models import Recipe

FILE = "recipes.json"


def entries(memory: Path) -> list[dict]:
    path = memory / FILE
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def recipes(memory: Path) -> list[Recipe]:
    return [Recipe.model_validate(e["recipe"]) for e in entries(memory)]


def steps(memory: Path) -> dict[str, list[dict]]:
    return {e["recipe"]["id"]: e["steps"] for e in entries(memory)}


def add(memory: Path, recipe: Recipe, steps_: list[dict]) -> None:
    kept = [e for e in entries(memory) if e["recipe"]["id"] != recipe.id][-19:]
    memory.mkdir(parents=True, exist_ok=True)
    (memory / FILE).write_text(json.dumps(kept + [{"recipe": recipe.model_dump(exclude={"penalty"}), "steps": steps_}]) + "\n",
                               encoding="utf-8")


def forget(memory: Path) -> None:
    (memory / FILE).unlink(missing_ok=True)
