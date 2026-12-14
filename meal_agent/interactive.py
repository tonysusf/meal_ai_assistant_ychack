"""The `interactive` task: one weekly run driven from the UI. Issue #24.

Named `interactive`, not `shop`, so the live-store work can use `shop` and
`checkout` for its two-step command-line flow.

Reports every step through a `Mailbox` and waits for the user at the pantry
question, the menu and the cart. Runs against the offline fixture store or a
live store in a Notte browser (same `Store` interface).

A live run follows the two-step flow from `meal_agent/live.py`, inside one
worker: build the real cart and walk checkout to the final page (never placing
it), close the browser, wait for the user's approval, then check out in a fresh
browser session. No browser is held open while a person decides.

args:
  scenario     a scenario id from fixtures/scenarios.json, or "memory_demo" (default)
  store        "fixture" (default) or "live"
  live_store   which live store profile; default "instacart-safeway"
  contingency  false runs the "before" agent (no repair); default true
  pantry       pantry ledger lines from an earlier run, to carry memory forward
  wait_seconds how long each wait point waits before the run stops
"""
import json
import os
from pathlib import Path

from meal_agent import agent, evals, planner
from meal_agent.agent import RunResult, run_week
from meal_agent.events import Mailbox, WaitTimeout
from meal_agent.models import Household, MealSlot, PantryItem, Recipe
from meal_agent.compare import BestPrice
from meal_agent.pantry import Ledger
from meal_agent.store import FixtureStore, Product

PANTRY = "pantry.jsonl"
LIVE_STORE = "instacart-safeway"
WANT_BONUS = 100.0  # a recipe the household asked for outranks likes and pantry use
SKIP_PENALTY = 100.0  # larger than any score a recipe can earn from likes and pantry use


def live_stores() -> list[str]:
    from meal_agent.shopping import PROFILES

    return sorted(PROFILES)


def _viewer_url(session) -> str | None:
    """Notte's live view of the browser, if this session has one."""
    try:
        return session.status().viewer_url
    except Exception:
        return None


def _live(store_name: str, restrictions: set[str], go, box: Mailbox) -> RunResult:
    """Cart and final-page review in one browser; approval; checkout in a second."""
    from meal_agent.shopping import PROFILES, NotteStore

    profile = PROFILES[store_name]

    def stopped(result: RunResult, status: str, blocker: str) -> RunResult:
        result.log.append(f"{status}: {blocker}")
        return result.model_copy(update={"status": status, "blocker": blocker})

    class Lazy:
        """Opens the store's browser at the first quote, so none is open while the menu waits."""

        name, fulfillment, store = profile.name, profile.fulfillment, None

        def quote(self, to_buy):
            if self.store is None:
                self.store = NotteStore(profile, restrictions, viewer=bool(os.getenv("NOTTE_VIEWER"))).__enter__()
                box.emit("browser", step="shop", session_id=self.store.session.session_id,
                         viewer_url=_viewer_url(self.store.session))
            return self.store.quote(to_buy)

    # Step 1. Build the real cart, then walk checkout to the last page and read it back.
    lazy = Lazy()
    try:
        result = go(lazy, submit=False)
        if result.status != "awaiting_approval":
            return result
        review = lazy.store.review(result.quote, result.authorization)
        box.emit("review", **review.model_dump())
    finally:
        if lazy.store is not None:
            lazy.store.__exit__(None, None, None)
    quote, auth = result.quote, result.authorization

    if review.blockers or not review.ready_to_place:
        why = "; ".join(review.blockers) or "the store's final page is not ready to place an order"
        return stopped(result, "blocked", f"final page not ready: {why}")
    if not os.getenv("NOTTE_PROFILE_ID"):
        # Without a signed-in profile the cart does not survive to a second session.
        return stopped(result, "blocked", "no signed-in store profile: cart built and checked, stopped before checkout")

    # The human gate, with no browser open.
    if not box.approve_cart(quote, auth):
        return stopped(result, "needs_choice", "cart not approved")
    result.log.append(f"cart {auth.cart_hash} approved by user, max ${auth.max_charge_cents / 100:.2f}")

    # Step 2. A fresh session: recheck the cart and the final page, then place it once.
    with NotteStore(profile, restrictions, viewer=bool(os.getenv("NOTTE_VIEWER"))) as store:
        box.emit("browser", step="checkout", session_id=store.session.session_id,
                 viewer_url=_viewer_url(store.session))
        order = agent.checkout(store, quote, auth)
    box.emit("order", order=order.model_dump())
    if order.status != "confirmed" or not order.order_id:
        return stopped(result.model_copy(update={"order": order}), "blocked", "order not confirmed")
    result.log.append(f"order {order.order_id} confirmed, ${order.total_cents / 100:.2f}")
    return result.model_copy(update={"status": "ordered", "order": order})


def at_home(saved: dict, household, scope):
    """Build weekly dinner slots from the household rules, including older saves."""
    home = Household.model_validate({"id": saved["household"]["id"],
                                     "people": [p for p in saved["household"]["people"] if not p.get("is_pet")]})
    eaters = [p.id for p in home.people]
    count = saved.get("meals_per_week", len(scope.meals))
    meals = [MealSlot(id=f"dinner-{i}", kind="dinner", eaters=eaters) for i in range(1, count + 1)]
    return home, scope.model_copy(update={
        "meals": meals, "cap_cents": saved["cap_cents"],
        "max_cook_minutes": saved.get("max_cook_minutes", scope.max_cook_minutes),
    })


def second_store() -> FixtureStore:
    """A second demo store: lower shelf prices, a higher fee."""
    catalog = evals.load("catalog_second.json")
    return FixtureStore(catalog["store"], {k: Product.model_validate(v) for k, v in catalog["products"].items()},
                        catalog["fees_cents"])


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
    if args.get("home"):  # the household set up in the app (#32): its people, rules and cap
        household, scope = at_home(args["home"], household, scope)
    # Recipes the household added from chat (ui/book.py): already checked and allergen-tagged.
    have = {r.id for r in recipes}
    recipes = recipes + [r for r in (Recipe.model_validate(x) for x in args.get("extra_recipes") or []) if r.id not in have]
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

    # Meal memory (#22): a recipe someone said to skip is ranked last. It is still used if
    # nothing else fits the meal, so a skip can never leave a meal unplanned.
    skipped = {k: v for k, v in (args.get("skip_recipes") or {}).items() if any(r.id == k for r in recipes)}
    recipes = [r.model_copy(update={"penalty": SKIP_PENALTY}) if r.id in skipped else r for r in recipes]
    # Asked for from the start screen (#31): ranked first. Still subject to every hard filter.
    wanted = [w for w in args.get("want_recipes") or [] if any(r.id == w for r in recipes) and w not in skipped]
    recipes = [r.model_copy(update={"penalty": -WANT_BONUS}) if r.id in wanted else r for r in recipes]
    names = {r.id: r.name for r in recipes}

    box.emit(
        "started",
        scenario={"id": sc["id"], "title": sc["title"]},
        store="live" if live else args.get("store", "fixture"),
        contingency=bool(args.get("contingency", True)),
        memory=bool(carried),
        wanted=[{"recipe_id": w, "name": names[w]} for w in wanted],
        last_choice=[{"recipe_id": k, "name": names[k], "reason": v} for k, v in skipped.items()],
        household=household.model_dump(),
        scope=scope.model_dump(),
        recipes={r.id: r.model_dump(include={"name", "kind", "prep_minutes", "tags", "contains"})
                 for r in recipes},
        pantry=[item.model_dump() for item in ledger.state().values()],
    )

    def go(store, submit=True):
        return run_week(household, scope, recipes, store, ledger, box.answer,
                        contingency=bool(args.get("contingency", True)),
                        label=f"interactive {sc['id']}", hooks=box, submit=submit)

    if live:
        restrictions = household.restrictions([p.id for p in household.people])
        result = _live(args.get("live_store", LIVE_STORE), restrictions, go, box)
    elif args.get("store") == "compare":
        # Two demo stores (#25). The scenario's catalog changes apply to the first one only,
        # the way one real store runs out of something while another has it.
        result = go(BestPrice([evals.make_store(sc.get("catalog")), second_store()], box.emit))
    else:
        result = go(evals.make_store(sc.get("catalog")))

    summary = result.model_dump() | {"changed_meals": result.changed_meals}
    (out / "run.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    box.emit("finished", **summary, pantry=[item.model_dump() for item in ledger.state().values()])
