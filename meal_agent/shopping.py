"""Live store driven by a Notte browser. Issues #5 and #7.

Implements the same interface as `store.FixtureStore` (see `store.Store`), so
`agent.run_week` and the evals work unchanged against the real store.
"""
from meal_agent.models import Authorization, IngredientLine, Issue, Order, Quote


class NotteStore:
    def __init__(self, session, store_url: str, name: str):
        self.session = session  # from meal_agent.browser.browser()
        self.store_url = store_url
        self.name = name

    def quote(self, to_buy: list[IngredientLine]) -> tuple[Quote, list[Issue]]:
        """Search the store, add full packages to the cart, read the itemized quote.

        Out of stock -> Issue(OUT_OF_STOCK). Store substitute -> CartLine(substitute=True)
        with its label status and `contains`; the agent decides whether it is safe.
        Fill CartLine.supplies with the ingredient quantity the packages provide.
        """
        raise NotImplementedError("#5")

    def submit(self, quote: Quote, auth: Authorization) -> Order:
        """Recheck the cart and total, then check out. Confirmed only with an order ID.

        On timeout, look for an existing order before retrying.
        """
        raise NotImplementedError("#7")
