"""The `interactive` task: one weekly run driven from the UI. Issue #24.

Named `interactive`, not `shop`, so the live-store work can use `shop` and
`checkout` for its two-step command-line flow.

Reports every step through a `Mailbox` and waits for the user at the pantry
question, the menu and the cart. Runs against the offline fixture store, or
the live Notte store once #5 and #7 land (same `Store` interface).

args:
  scenario     a scenario id from fixtures/scenarios.json, or "memory_demo" (default)
  store        "fixture" (default) or "live"
  store_url    required for "live"
  contingency  false runs the "before" agent (no repair); default true
  pantry       pantry ledger lines from an earlier run, to carry memory forward
  wait_seconds how long each wait point waits before the run stops
"""
import json
from pathlib import Path

from meal_agent import evals
from meal_agent.agent import run_week
from meal_agent.events import Mailbox, WaitTimeout
from meal_agent.models import PantryItem
from meal_agent.pantry import Ledger

PANTRY = "pantry.jsonl"


def scenario(spec: dict, scenario_id: str) -> dict:
    if scenario_id == "memory_demo":
        return {"id": "memory_demo", **spec["memory_demo"]}
    found = next((s for s in spec["scenarios"] if s["id"] == scenario_id), None)
    if found is None:
        raise ValueError(f"unknown scenario {scenario_id!r}")
    return found


def scenarios() -> list[dict]:
    """What the UI can offer: id and title of each runnable scenario."""
    spec = evals.load("scenarios.json")
    return ([{"id": "memory_demo", "title": spec["memory_demo"]["title"]}]
            + [{"id": s["id"], "title": s["title"]} for s in spec["scenarios"]])


def run(args: dict, out: Path) -> list[str]:
    box = Mailbox(out, wait_seconds=float(args.get("wait_seconds", 300)))
    try:
        _run(args, out, box)
    except WaitTimeout as exc:
        box.emit("finished", status="needs_choice", blocker=f"no reply to {exc}: run stopped, nothing ordered")
    except Exception as exc:  # the UI must always see how a run ended
        box.emit("finished", status="failed", blocker=f"{type(exc).__name__}: {exc}")
        raise
    return [name for name in (box.events_path.name, PANTRY, "run.json") if (out / name).exists()]


def _run(args: dict, out: Path, box: Mailbox) -> None:
    household, recipes, scope, spec = evals.setup()
    sc = scenario(spec, args.get("scenario", "memory_demo"))
    live = args.get("store", "fixture") == "live"

    # Pantry memory: carry the ledger from the last run if the host sent one, else start
    # from the scenario's pantry.
    ledger_path = out / PANTRY
    carried = [line for line in args.get("pantry") or [] if line.strip()]
    ledger_path.write_text("".join(line.rstrip("\n") + "\n" for line in carried), encoding="utf-8")
    ledger = Ledger(ledger_path)
    if not carried:
        ledger.seed([PantryItem.model_validate(p) for p in sc["pantry"]])

    box.emit(
        "started",
        scenario={"id": sc["id"], "title": sc["title"]},
        store="live" if live else "fixture",
        contingency=bool(args.get("contingency", True)),
        memory=bool(carried),
        household=household.model_dump(),
        scope=scope.model_dump(),
        recipes={r.id: r.model_dump(include={"name", "kind", "prep_minutes", "tags", "contains"})
                 for r in recipes},
        pantry=[item.model_dump() for item in ledger.state().values()],
    )

    def go(store):
        return run_week(household, scope, recipes, store, ledger, box.answer,
                        contingency=bool(args.get("contingency", True)),
                        label=f"interactive {sc['id']}", hooks=box)

    if live:
        from meal_agent.browser import browser
        from meal_agent.shopping import NotteStore

        try:
            with browser() as session:
                result = go(NotteStore(session, args["store_url"], args.get("store_name", "live store")))
        except NotImplementedError as exc:
            box.emit("finished", status="blocked",
                     blocker=f"the live store is not built yet (issue {exc}); run with the fixture store")
            return
    else:
        result = go(evals.make_store(sc.get("catalog")))

    summary = result.model_dump() | {"changed_meals": result.changed_meals}
    (out / "run.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    box.emit("finished", **summary, pantry=[item.model_dump() for item in ledger.state().values()])
