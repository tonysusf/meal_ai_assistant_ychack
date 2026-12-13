"""Price comparison across stores: pick the cheapest all-in. Issue #25, first slice.

`BestPrice` is a Store made of stores. Each time the agent asks for a quote it asks every
store, compares the all-in totals (items plus that store's fees, tax, tip and weight
reserve), and hands back one store's quote. The agent loop, the label check, the hard cap
and approval then run on that quote exactly as for a single store, and the order is
submitted to the store named in the authorization.

A store that cannot supply everything, or that offers a substitute, loses to one that can
supply the list as asked, whatever the price: a cheaper cart is no saving if it changes
the meals. Splitting one list across stores is not done here.
"""
from meal_agent.models import Authorization, IngredientLine, Issue, Order, Quote
from meal_agent.store import Store
from meal_agent.tracing import traced


class BestPrice:
    def __init__(self, stores: list[Store], emit=None):
        if not stores:
            raise ValueError("no stores to compare")
        self.stores = stores
        self.emit = emit or (lambda kind, **data: None)
        self.chosen: Store = stores[0]
        self.comparison: dict | None = None

    @property
    def name(self) -> str:
        return self.chosen.name

    @property
    def fulfillment(self) -> str:
        return getattr(self.chosen, "fulfillment", "pickup")

    def quote(self, to_buy: list[IngredientLine]) -> tuple[Quote, list[Issue]]:
        return traced("compare_stores", "tool", self._compare)(to_buy)

    def _compare(self, to_buy: list[IngredientLine]) -> tuple[Quote, list[Issue]]:
        quoted = [(store, *store.quote(to_buy)) for store in self.stores]

        def rank(entry):
            _, quote, issues = entry
            return (len(issues), sum(1 for line in quote.lines if line.substitute), quote.total_cents)

        ranked = sorted(quoted, key=rank)  # stable: ties keep the order the stores were given in
        self.chosen, quote, issues = ranked[0]
        options = [{
            "store": store.name, "total_cents": q.total_cents,
            "items_cents": sum(line.price_cents * line.quantity for line in q.lines),
            "fees_cents": q.fees_cents + q.tax_cents + q.tip_cents + q.weight_reserve_cents,
            "missing": [i.ingredient for i in found if i.ingredient],
            "substitutes": [line.ingredient for line in q.lines if line.substitute],
        } for store, q, found in ranked]
        best, rest = options[0], options[1:]
        complete = [o for o in rest if not o["missing"] and not o["substitutes"]]
        clean = not best["missing"] and not best["substitutes"]
        self.comparison = {
            "chosen": best["store"], "options": options,
            # A saving only means something against another store that could supply the same list.
            "saving_cents": min(o["total_cents"] for o in complete) - best["total_cents"] if clean and complete else None,
            "reason": "cheapest all-in" if clean and (complete or not rest) else
                      "the only store with everything on the list" if clean else "no store has everything on the list",
        }
        self.emit("comparison", **self.comparison)
        return quote, issues

    def submit(self, quote: Quote, auth: Authorization) -> Order:
        store = next((s for s in self.stores if s.name == auth.store), None)
        if store is None:  # never send an approved cart to a store the approval did not name
            return Order(order_id=None, total_cents=quote.total_cents, status="failed")
        return store.submit(quote, auth)
