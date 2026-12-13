"""Hard limits enforced in code, not left to the model. Issues #6 and #7."""
import hashlib

from meal_agent.models import (
    Authorization, Household, Issue, IssueCode, LabelStatus, Plan, Quote, WeekScope,
)

MAX_REPAIR_ATTEMPTS = 2  # per conflict, then return a clear choice to the user


def cart_hash(quote: Quote) -> str:
    """Stable fingerprint of the cart, so an authorization covers exactly this cart."""
    lines = sorted(f"{l.product}|{l.package_size}|{l.quantity}" for l in quote.lines)
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()[:16]


def check_cap(quote: Quote, cap_cents: int) -> Issue | None:
    """Over-cap is an issue to repair; never drop meals, cut portions or raise the cap."""
    if quote.total_cents > cap_cents:
        return Issue(
            issue_code=IssueCode.OVER_CAP,
            affected_meal_ids=[],
            proposed_fix=f"reduce total by {quote.total_cents - cap_cents} cents",
        )
    return None


def may_submit(quote: Quote, auth: Authorization) -> bool:
    """Submit only the exact authorized cart, at or under the authorized maximum."""
    return cart_hash(quote) == auth.cart_hash and quote.total_cents <= auth.max_charge_cents


def unsafe_lines(quote: Quote, plan: Plan, household: Household, scope: WeekScope) -> list[Issue]:
    """Reject any product whose label conflicts with, or can't verify, an eater's strict restriction.

    Never guess: a missing label is unsafe for anyone with a strict restriction.
    """
    eaters = {slot.id: slot.eaters for slot in scope.meals}
    issues = []
    for line in quote.lines:
        meals = plan.meals_needing(line.ingredient)
        restricted = household.restrictions([p for m in meals for p in eaters[m]])
        if set(line.contains) & restricted or (restricted and line.label_status != LabelStatus.VERIFIED):
            issues.append(Issue(
                issue_code=IssueCode.UNSAFE_SUBSTITUTE, affected_meal_ids=meals,
                ingredient=line.ingredient,
                proposed_fix=f"reject {line.product}; try a verified product or replan",
            ))
    return issues
