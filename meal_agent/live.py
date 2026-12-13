"""Live runs against a real store. Two tasks, with the user's approval in between.

shop:     plan -> ask -> build the real cart in Notte -> check -> repair -> STOP.
          Writes live_result.json with the plan, quote and the authorization to approve.
checkout: given the approved quote + authorization, re-verify the store's cart and
          total, then place the order. Needs a logged-in store profile so the cart
          from `shop` is still there.
"""
import json
import os
from pathlib import Path

from meal_agent import agent
from meal_agent.evals import scripted, setup
from meal_agent.models import Authorization, PantryItem, Quote
from meal_agent.pantry import Ledger
from meal_agent.shopping import PROFILES, NotteStore


def shop(args: dict, out: Path) -> list[str]:
    household, recipes, scope, spec = setup()
    scenario = next(s for s in spec["scenarios"] if s["id"] == args.get("scenario", "normal"))
    if args.get("cap_cents"):
        scope = scope.model_copy(update={"cap_cents": args["cap_cents"]})
    ledger = Ledger()
    ledger.seed([PantryItem.model_validate(p) for p in scenario["pantry"]])
    restrictions = household.restrictions([p.id for p in household.people])
    with NotteStore(PROFILES[args.get("store", "instacart-safeway")], restrictions,
                    viewer=bool(os.getenv("NOTTE_VIEWER"))) as store:
        result = agent.run_week(household, scope, recipes, store, ledger,
                                scripted(args.get("answers", {})),
                                label=f"live {store.name}", submit=False)
        review, files = None, ["live_result.json"]
        if args.get("review", True) and result.status == "awaiting_approval":
            # Walk checkout to the final page and read it back. Never places the order.
            review = store.review(result.quote, result.authorization)
            (out / "review.jpg").write_bytes(store.review_screenshot)
            files.append("review.jpg")
        session_id = store.session.session_id
    data = result.model_dump(mode="json") | {
        "notte_session_id": session_id, "cap_cents": scope.cap_cents,
        "review": review.model_dump(mode="json") if review else None,
    }
    (out / "live_result.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return files


def checkout(args: dict, out: Path) -> list[str]:
    if not os.getenv("NOTTE_PROFILE_ID"):
        raise RuntimeError("checkout needs NOTTE_PROFILE_ID (a logged-in store profile)")
    quote = Quote.model_validate(args["quote"])
    auth = Authorization.model_validate(args["authorization"])
    with NotteStore(PROFILES[auth.store], set(args.get("restrictions", []))) as store:
        order = agent.checkout(store, quote, auth)
        session_id = store.session.session_id
    data = order.model_dump(mode="json") | {"notte_session_id": session_id}
    (out / "order.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return ["order.json"]
