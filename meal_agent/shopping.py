"""Plan -> Cart quote in a Notte browser. Issue #5."""
from meal_agent.models import Issue, Plan, Quote


def quote(session, store_url: str, plan: Plan) -> tuple[Quote, list[Issue]]:
    """Search the store, add full packages to the cart, read the itemized quote.

    Return problems as Issue objects (out of stock, missing/conflicting labels)
    instead of guessing.
    """
    raise NotImplementedError("#5")
