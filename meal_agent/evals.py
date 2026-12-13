"""Offline evals. Issues #8 and #13.

1. Four scenarios (normal, out of stock, incompatible substitute, over cap), run
   with contingency logic off ("before") and on ("after").
2. Pantry-memory demo: the same household run twice, with memory off and on.

Every run is scored against ground truth the agent never sees (what is really in
the pantry, what the user already told us). Each run is its own TraceRoot trace.
"""
import json
from pathlib import Path

from pydantic import BaseModel

from meal_agent.agent import RunResult, run_week
from meal_agent.guardrails import unsafe_lines
from meal_agent.models import Household, PantryItem, Recipe, WeekScope
from meal_agent.pantry import Ledger
from meal_agent.store import FixtureStore, Product

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class Score(BaseModel):
    label: str
    status: str
    passed: bool
    meals: dict[str, str]
    changed_meals: list[str]
    total_cents: int | None
    order_id: str | None
    questions: int
    unnecessary_questions: int
    pantry_shortfalls: int
    budget_violations: int
    restriction_violations: int
    pantry_events_added: int
    trace_id: str | None
    log: list[str]


def make_store(patch: dict | None = None) -> FixtureStore:
    catalog = load("catalog.json")
    products = catalog["products"]
    for ingredient, changes in (patch or {}).items():
        products[ingredient] = {**products[ingredient], **changes}
    return FixtureStore(catalog["store"], {k: Product.model_validate(v) for k, v in products.items()},
                        catalog["fees_cents"])


def score(result: RunResult, household: Household, scope: WeekScope, recipes: list[Recipe],
          actual: dict[str, float], already_told: set[str], expect_changed: list[str]) -> Score:
    ordered = result.order is not None and result.status == "ordered"
    lines = result.quote.lines if (ordered and result.quote) else []
    shortfalls = budget = restriction = 0
    if ordered:
        for need in result.plan.ingredients:
            supplied = actual.get(need.ingredient, 0) + sum(
                l.supplies for l in lines if l.ingredient == need.ingredient)
            shortfalls += supplied + 1e-9 < need.quantity
        budget = int(result.order.total_cents > scope.cap_cents)
        by_id = {r.id: r for r in recipes}
        for slot in scope.meals:
            if set(by_id[result.plan.meals[slot.id]].contains) & household.restrictions(slot.eaters):
                restriction += 1
        restriction += len(unsafe_lines(result.quote, result.plan, household, scope))
    unnecessary = sum(1 for i in result.asked if i in already_told)
    passed = (ordered and not shortfalls and not budget and not restriction and not unnecessary
              and sorted(result.changed_meals) == sorted(expect_changed))
    return Score(
        label=result.label, status=result.status, passed=passed, meals=result.plan.meals,
        changed_meals=result.changed_meals,
        total_cents=result.order.total_cents if result.order else None,
        order_id=result.order.order_id if result.order else None,
        questions=len(result.asked), unnecessary_questions=unnecessary,
        pantry_shortfalls=shortfalls, budget_violations=budget,
        restriction_violations=restriction, pantry_events_added=result.events_added,
        trace_id=result.trace_id, log=result.log,
    )


def setup():
    household = Household.model_validate(load("household.json"))
    recipes = [Recipe.model_validate(r) for r in load("recipes.json")]
    spec = load("scenarios.json")
    return household, recipes, WeekScope.model_validate(spec["scope"]), spec


def scripted(answers: dict[str, float]):
    return lambda question: answers.get(question.ingredient)


def run_scenarios() -> list[tuple[str, Score, Score]]:
    household, recipes, scope, spec = setup()
    rows = []
    for sc in spec["scenarios"]:
        pantry = [PantryItem.model_validate(p) for p in sc["pantry"]]
        actual = {p.ingredient: p.quantity for p in pantry} | sc.get("actual", {})
        told = {p.ingredient for p in pantry if p.confirmed}
        scores = []
        for contingency in (False, True):
            ledger = Ledger()
            ledger.seed(pantry)
            label = f"{sc['id']} {'after' if contingency else 'before'}"
            result = run_week(household, scope, recipes, make_store(sc.get("catalog")), ledger,
                              scripted(sc.get("answers", {})), contingency=contingency, label=label)
            scores.append(score(result, household, scope, recipes, actual, told, sc["expect_changed"]))
        rows.append((sc["title"], *scores))
    return rows


def run_memory_demo(workdir: Path) -> dict[str, list[Score]]:
    """Run 1 then run 2 on the same household, with no purchases or cooking in between."""
    household, recipes, scope, spec = setup()
    demo = spec["memory_demo"]
    pantry = [PantryItem.model_validate(p) for p in demo["pantry"]]
    actual = {p.ingredient: p.quantity for p in pantry} | demo["actual"]
    out = {}
    for memory in (False, True):
        mode = "memory on" if memory else "memory off"
        path = workdir / f"pantry_{'on' if memory else 'off'}.jsonl"
        path.unlink(missing_ok=True)
        told = {p.ingredient for p in pantry if p.confirmed}
        scores = []
        for run in (1, 2):
            ledger = Ledger(path if memory else None)
            if run == 1 or not memory:
                ledger.seed(pantry)
            result = run_week(household, scope, recipes, make_store(), ledger,
                              scripted(demo["answers"]), label=f"rice run {run}, {mode}")
            scores.append(score(result, household, scope, recipes, actual, told, demo["expect_changed"]))
            told |= set(result.asked)  # the household has now told us these
        out[mode] = scores
    return out


def money(cents: int | None) -> str:
    return "—" if cents is None else f"${cents / 100:.2f}"


def report(rows, memory) -> str:
    before = sum(b.passed for _, b, _ in rows)
    after = sum(a.passed for _, _, a in rows)
    md = ["# Eval results", "",
          "## Scenarios: contingency logic off vs. on", "",
          "| Scenario | Before | After | Meals changed (after) | Total (after) | Order (after) |",
          "|---|---|---|---|---|---|"]
    for title, b, a in rows:
        md.append(f"| {title} | {'pass' if b.passed else 'FAIL'} ({b.status}) | "
                  f"{'pass' if a.passed else 'FAIL'} ({a.status}) | {', '.join(a.changed_meals) or 'none'} | "
                  f"{money(a.total_cents)} | {a.order_id or '—'} |")
    md += ["", f"**Passed: before {before}/4, after {after}/4**", "",
           "| Violations | Before | After |", "|---|---|---|"]
    for name, field in (("Hard-cap violations", "budget_violations"),
                        ("Restriction violations", "restriction_violations"),
                        ("Pantry shortfalls", "pantry_shortfalls")):
        md.append(f"| {name} | {sum(getattr(b, field) for _, b, _ in rows)} | "
                  f"{sum(getattr(a, field) for _, _, a in rows)} |")
    md += ["", "## Pantry memory: same household, run twice, no purchases or cooking", "",
           "| Mode | Run | Questions | Unnecessary | Shortfalls | Budget violations | Pantry events added | Meals |",
           "|---|---|---|---|---|---|---|---|"]
    for mode, scores in memory.items():
        for i, s in enumerate(scores, 1):
            md.append(f"| {mode} | {i} | {s.questions} | {s.unnecessary_questions} | {s.pantry_shortfalls} | "
                      f"{s.budget_violations} | {s.pantry_events_added} | "
                      f"{', '.join(f'{m}={r}' for m, r in s.meals.items())} |")
    traces = [(s.label, s.trace_id) for _, b, a in rows for s in (b, a)] + \
             [(s.label, s.trace_id) for scores in memory.values() for s in scores]
    if any(t for _, t in traces):
        md += ["", "## TraceRoot traces", ""] + [f"- {label}: `{t}`" for label, t in traces if t]
    md += ["", "## Decision logs", ""]
    for title, b, a in rows:
        for s in (b, a):
            md += [f"**{s.label}**", ""] + [f"- {line}" for line in s.log] + [""]
    for scores in memory.values():
        for s in scores:
            md += [f"**{s.label}**", ""] + [f"- {line}" for line in s.log] + [""]
    return "\n".join(md) + "\n"


def run(out: Path) -> list[str]:
    rows = run_scenarios()
    memory = run_memory_demo(out)
    for f in out.glob("pantry_*.jsonl"):
        f.unlink()
    (out / "results.md").write_text(report(rows, memory), encoding="utf-8")
    data = {"scenarios": [{"title": t, "before": b.model_dump(), "after": a.model_dump()} for t, b, a in rows],
            "memory_demo": {m: [s.model_dump() for s in v] for m, v in memory.items()}}
    (out / "results.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return ["results.md", "results.json"]
