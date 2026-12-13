"""Store interface, plus an offline fixture store for evals.

The live Notte store (#5, meal_agent/shopping.py) implements the same
`quote()`, so the agent loop and evals don't care which one they talk to.
"""
import math
from typing import Protocol

from pydantic import BaseModel

from meal_agent.models import (
    Authorization, CartLine, IngredientLine, Issue, IssueCode, LabelStatus, Order, Quote,
)


class Store(Protocol):
    name: str

    def quote(self, to_buy: list[IngredientLine]) -> tuple[Quote, list[Issue]]:
        """Price full packages for each line. Return out-of-stock items as Issues.

        If the store offers a different product, return it with substitute=True and
        its label status; the agent decides whether it is safe.
        """
        ...

    def submit(self, quote: Quote, auth: Authorization) -> Order:
        """Place the order. Return status "confirmed" only with a real order ID.

        The live store (#7) must look for an existing order before retrying a
        timeout, so a retry never buys twice.
        """
        ...


class Product(BaseModel):
    product: str
    package_qty: float  # in the ingredient's unit
    package_size: str
    price_cents: int
    in_stock: bool = True
    label_status: LabelStatus = LabelStatus.VERIFIED
    contains: list[str] = []
    substitute: "Product | None" = None


class FixtureStore:
    """Deterministic store backed by a catalog dict. No network."""

    def __init__(self, name: str, catalog: dict[str, Product], fees_cents: int = 0):
        self.name = name
        self.catalog = catalog
        self.fees_cents = fees_cents

    def quote(self, to_buy: list[IngredientLine]) -> tuple[Quote, list[Issue]]:
        lines, issues = [], []
        for need in to_buy:
            product = self.catalog.get(need.ingredient)
            substitute = False
            if product and not product.in_stock and product.substitute:
                product, substitute = product.substitute, True
            if not product or not product.in_stock:
                issues.append(Issue(issue_code=IssueCode.OUT_OF_STOCK,
                                    affected_meal_ids=need.meal_ids, ingredient=need.ingredient,
                                    proposed_fix="try another product, else replan affected meals"))
                continue
            packs = math.ceil(round(need.quantity / product.package_qty, 6))
            lines.append(CartLine(
                ingredient=need.ingredient, product=product.product,
                package_size=product.package_size, quantity=packs,
                price_cents=product.price_cents, in_stock=True,
                label_status=product.label_status, substitute=substitute,
                contains=product.contains, supplies=packs * product.package_qty,
            ))
        return Quote(lines=lines, fees_cents=self.fees_cents), issues

    def submit(self, quote: Quote, auth: Authorization) -> Order:
        """Simulated checkout: idempotent, the same authorized cart gives the same order ID."""
        return Order(order_id=f"TEST-{auth.cart_hash[:8].upper()}", total_cents=quote.total_cents,
                     status="confirmed")
