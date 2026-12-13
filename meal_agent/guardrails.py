"""Hard limits enforced in code, not left to the model. Issues #6 and #7."""
import hashlib

from meal_agent.models import Authorization, Issue, IssueCode, Quote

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
