"""One weekly run: plan -> ask -> quote -> check -> repair -> authorize -> order.

`contingency=False` is the "before" agent used by evals: it takes the store's
cart as-is (drops missing items, accepts substitutes) and never repairs. The
hard cap is still enforced at submit in both modes.

`hooks` (#24) makes a run interactive: it reports each step and adds two human
gates, menu approval before shopping and cart approval before submit. Without
it nothing changes: no events, no waiting. The gates are extra; the code checks
(`check_cap`, `may_submit`) run either way.
"""
from collections import Counter
from typing import Callable

from pydantic import BaseModel

from meal_agent import planner
from meal_agent.events import Hooks
from meal_agent.guardrails import MAX_REPAIR_ATTEMPTS, cart_hash, check_cap, may_submit, unsafe_lines
from meal_agent.models import (
    Authorization, Household, Issue, IssueCode, Order, PantryItem, Plan, Question, Quote,
    Recipe, WeekScope,
)
from meal_agent.pantry import Ledger
from meal_agent.store import Store
from meal_agent.tracing import trace_id, traced

Answer = Callable[[Question], float | None]  # confirmed quantity, or None if unsure
MAX_STEPS = 8  # bound on the whole repair loop


class RunResult(BaseModel):
    label: str
    trace_id: str | None = None
    status: str  # "ordered", "blocked" or "needs_choice"
    blocker: str | None = None
    initial_meals: dict[str, str]
    plan: Plan
    quote: Quote | None = None
    authorization: Authorization | None = None
    order: Order | None = None
    asked: list[str] = []
    events_added: int = 0
    log: list[str] = []

    @property
    def changed_meals(self) -> list[str]:
        return [m for m, r in self.plan.meals.items() if self.initial_meals.get(m) != r]


def run_week(household: Household, scope: WeekScope, recipes: list[Recipe], store: Store,
             ledger: Ledger, answer: Answer, contingency: bool = True,
             label: str = "run", hooks: Hooks | None = None,
             submit: bool = True) -> RunResult:
    """submit=False stops with status "awaiting_approval" and the authorization to show
    the user; call `checkout()` once they approve."""
    def body() -> RunResult:
        return _run(household, scope, recipes, store, ledger, answer, contingency, label,
                    hooks or Hooks(), submit)

    return traced(f"meal_agent {label}", "agent", body)()


def _run(household, scope, recipes, store, ledger, answer, contingency, label, hooks,
         submit) -> RunResult:
    log: list[str] = []
    events_before = len(ledger.events)
    overrides: dict[str, PantryItem] = {}  # this run only, e.g. "unsure" answers
    pantry: dict[str, PantryItem] = ledger.state()
    plan: Plan = traced("plan", "span", planner.plan)(household, scope, recipes, pantry)
    initial = dict(plan.meals)
    log.append(f"plan v{plan.version}: " + ", ".join(f"{m}={r}" for m, r in plan.meals.items()))
    hooks.emit("plan", plan=plan.model_dump(), reason="initial", changed=[])
    excluded: dict[str, set[str]] = {}
    attempts: Counter = Counter()
    asked: list[str] = []
    menu_approved = not hooks.interactive

    def result(status, quote=None, order=None, blocker=None, auth=None) -> RunResult:
        return RunResult(label=label, trace_id=trace_id(), status=status, blocker=blocker,
                         initial_meals=initial, plan=plan, quote=quote, authorization=auth,
                         order=order, asked=asked,
                         events_added=len(ledger.events) - events_before, log=log)

    for _ in range(MAX_STEPS):
        while True:
            # 1. Ask once about any estimated stock the plan depends on.
            while plan.questions:
                q = plan.questions[0]
                qty = traced(f"ask_user {q.ingredient}", "tool", answer)(q)
                asked.append(q.ingredient)
                if qty is None:  # can't confirm: price it in for this run, remember nothing
                    overrides[q.ingredient] = PantryItem(ingredient=q.ingredient, quantity=0,
                                                         unit=q.unit, confirmed=True)
                    log.append(f"asked {q.ingredient}: unsure, pricing it in")
                else:
                    traced(f"pantry_update {q.ingredient}", "tool", ledger.confirm)(q.ingredient, qty, q.unit)
                    log.append(f"asked {q.ingredient}: confirmed {qty:g} {q.unit}")
                hooks.emit("answer", ingredient=q.ingredient, quantity=qty, unit=q.unit)
                pantry = {**ledger.state(), **overrides}
                plan = planner.refresh(plan, household, scope, recipes, pantry)
                hooks.emit("plan", plan=plan.model_dump(), reason="pantry", changed=[])

            # 1b. Interactive runs: the household approves the menu before any shopping.
            if menu_approved:
                break
            decision = traced("await_menu_approval", "tool", hooks.approve_menu)(plan)
            if decision.change:
                before = dict(plan.meals)
                try:
                    if decision.replacement:
                        mid = decision.change[0]
                        slot = next(s for s in scope.meals if s.id == mid)
                        chosen = decision.replacement
                        if len(decision.change) != 1 or not planner.eligible(chosen, slot, household, scope):
                            raise planner.NoEligibleRecipe(mid)
                        # Keep the chosen recipe available for pantry refreshes and cart repairs.
                        recipes = [r for r in recipes if r.id != chosen.id] + [chosen]
                        excluded.setdefault(mid, set()).add(before[mid])
                        excluded[mid].discard(chosen.id)
                        plan = planner.build(plan.version + 1, before | {mid: chosen.id},
                                             household, scope, recipes, pantry)
                    else:
                        plan = traced(f"replan {','.join(decision.change)}", "span", planner.replan)(
                            plan, decision.change, household, scope, recipes, pantry, excluded)
                except planner.NoEligibleRecipe as exc:
                    for mid in decision.change:  # nothing changed, so nothing was rejected
                        excluded.get(mid, set()).discard(before[mid])
                    log.append(f"user asked to change {decision.change}: no other eligible recipe for {exc}")
                    hooks.emit("menu_change_failed", meal_ids=decision.change, no_recipe_for=str(exc))
                    continue
                changed = [m for m in plan.meals if plan.meals[m] != before[m]]
                log.append("user changed " + ", ".join(f"{m}: {before[m]} -> {plan.meals[m]}" for m in changed)
                           + f" (plan v{plan.version})")
                hooks.emit("plan", plan=plan.model_dump(), reason="user_change", changed=changed)
                continue
            if not decision.approved:
                log.append("menu not approved: nothing quoted, nothing ordered")
                return result("needs_choice", blocker="menu not approved")
            log.append(f"menu approved by user (plan v{plan.version})")
            menu_approved = True
            break

        # 2. Quote and check.
        quote, issues = traced("quote_cart", "tool", store.quote)(plan.to_buy)
        issues += traced("check_labels", "span", unsafe_lines)(quote, plan, household, scope)
        cap = traced("check_cap", "span", check_cap)(quote, scope.cap_cents)
        log.append(f"quote ${quote.total_cents / 100:.2f} (cap ${scope.cap_cents / 100:.2f}), "
                   f"issues: {[f'{i.issue_code}:{i.ingredient}' for i in issues] or 'none'}"
                   + (" + over cap" if cap else ""))
        hooks.emit("quote", quote=quote.model_dump(), total_cents=quote.total_cents,
                   cap_cents=scope.cap_cents, issues=[i.model_dump() for i in issues],
                   over_cap=cap is not None)
        if not issues and not cap:
            break
        if not contingency:
            log.append("no contingency logic: taking the store's cart as-is")
            break

        # 3. Repair one conflict, changing only the affected meal.
        issue: Issue = issues[0] if issues else cap
        key = (issue.issue_code, issue.ingredient)
        attempts[key] += 1
        if attempts[key] > MAX_REPAIR_ATTEMPTS:
            return result("needs_choice", quote, blocker=f"{issue.issue_code} {issue.ingredient}: "
                          f"{MAX_REPAIR_ATTEMPTS} repairs tried, user must choose")
        candidates = issue.affected_meal_ids or [m.id for m in scope.meals]
        target = [m.id for m in scope.meals if m.id in candidates][-1]  # latest affected meal
        old = plan.meals[target]
        try:
            plan = traced(f"replan {target}", "span", planner.replan)(
                plan, [target], household, scope, recipes, pantry, excluded)
        except planner.NoEligibleRecipe:
            return result("needs_choice", quote, blocker=f"no eligible recipe left for {target}")
        log.append(f"{issue.issue_code}{' ' + issue.ingredient if issue.ingredient else ''}: rejected {old} for {target}, "
                   f"now {plan.meals[target]} (plan v{plan.version})")
        hooks.emit("repair", issue=issue.model_dump(), meal_id=target, rejected=old,
                   chosen=plan.meals[target], attempt=attempts[key])
        hooks.emit("plan", plan=plan.model_dump(), reason="repair", changed=[target])
    else:
        return result("needs_choice", quote, blocker="repair loop did not converge")

    # 4. Authorize exactly this cart and submit only if it passes the hard checks.
    auth = Authorization(store=store.name, fulfillment=getattr(store, "fulfillment", "pickup"),
                         cart_hash=cart_hash(quote),
                         max_charge_cents=scope.cap_cents)
    if not traced("check_authorization", "span", may_submit)(quote, auth):
        log.append(f"blocked: ${quote.total_cents / 100:.2f} exceeds authorized "
                   f"${auth.max_charge_cents / 100:.2f}")
        return result("blocked", quote, blocker="over the hard cap")
    if not submit:
        log.append(f"awaiting approval: {store.name} {auth.fulfillment}, "
                   f"max ${auth.max_charge_cents / 100:.2f}, cart {auth.cart_hash}")
        return result("awaiting_approval", quote, auth=auth)
    if hooks.interactive:
        # 4b. Human gate: the user approves exactly this cart. The code checks above still decide.
        if not traced("await_cart_approval", "tool", hooks.approve_cart)(quote, auth):
            log.append("cart not approved: nothing submitted")
            return result("needs_choice", quote, blocker="cart not approved")
        log.append(f"cart {auth.cart_hash} approved by user, max ${auth.max_charge_cents / 100:.2f}")
        if not may_submit(quote, auth):  # same cart, rechecked after the wait
            return result("blocked", quote, blocker="cart changed after approval")
    order = traced("submit_order", "tool", store.submit)(quote, auth)
    hooks.emit("order", order=order.model_dump())
    if order.status != "confirmed" or not order.order_id:
        return result("blocked", quote, order, blocker="order not confirmed")
    log.append(f"order {order.order_id} confirmed, ${order.total_cents / 100:.2f}")
    return result("ordered", quote, order, auth=auth)


def checkout(store: Store, quote: Quote, auth: Authorization) -> Order:
    """Second half of an approved run: re-verify, then submit. Never retries blindly."""
    def body() -> Order:
        if not may_submit(quote, auth):
            return Order(total_cents=quote.total_cents, status="failed")
        return traced("submit_order", "tool", store.submit)(quote, auth)

    return traced(f"meal_agent checkout {store.name}", "agent", body)()
