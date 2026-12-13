"""Shared data contract between Planning, Shopping and Checkout.

Starting point for issue #3. Agree on changes in that issue before editing,
because the planner, shopping agent, repair loop and evals all import these.
Use synthetic IDs only. Money is in integer cents to avoid rounding errors.
"""
from enum import StrEnum

from pydantic import BaseModel, Field


# ---- Household and week (Setup) ------------------------------------------

class Person(BaseModel):
    id: str
    portions: float = 1.0
    strict_restrictions: list[str] = []  # hard rules, e.g. "peanut", "gluten"
    likes: list[str] = []
    dislikes: list[str] = []
    nutrition_goals: list[str] = []  # optional, soft


class PantryItem(BaseModel):
    ingredient: str
    quantity: float
    unit: str
    confirmed: bool  # False = assumed staple; never treat as confirmed stock
    perishable: bool = False


class WeekScope(BaseModel):
    meals: list[str]  # e.g. ["dinner-1", "dinner-2", "lunch-leftovers", "snack", "restock"]
    eaters: dict[str, list[str]]  # meal id -> person ids
    max_cook_minutes: int
    cap_cents: int  # one all-in hard cap: items, fees, tax, tip, reserve


# ---- Plan (Planning -> Shopping) -----------------------------------------

class IngredientLine(BaseModel):
    ingredient: str
    quantity: float
    unit: str
    meal_ids: list[str]  # which meals need it, so Shopping can say what an issue affects


class Plan(BaseModel):
    version: int
    meals: dict[str, str]  # meal id -> recipe id
    servings: dict[str, float]
    ingredients: list[IngredientLine]


# ---- Cart (Shopping -> Planning / Checkout) --------------------------------

class LabelStatus(StrEnum):
    VERIFIED = "verified"
    MISSING = "missing"
    CONFLICTING = "conflicting"


class CartLine(BaseModel):
    ingredient: str
    product: str
    package_size: str
    quantity: int
    price_cents: int  # full package price, not the amount used
    in_stock: bool
    label_status: LabelStatus
    by_weight: bool = False


class Quote(BaseModel):
    lines: list[CartLine]
    fees_cents: int = 0
    tax_cents: int = 0
    tip_cents: int = 0
    weight_reserve_cents: int = 0  # cushion for by-weight items; never raises the cap

    @property
    def total_cents(self) -> int:
        items = sum(line.price_cents * line.quantity for line in self.lines)
        return items + self.fees_cents + self.tax_cents + self.tip_cents + self.weight_reserve_cents


class IssueCode(StrEnum):
    OUT_OF_STOCK = "out_of_stock"
    UNSAFE_SUBSTITUTE = "unsafe_substitute"  # missing or conflicting dietary info
    OVER_CAP = "over_cap"
    UNCONFIRMED_STAPLE = "unconfirmed_staple"
    PRICE_CHANGED = "price_changed"


class Issue(BaseModel):
    issue_code: IssueCode
    affected_meal_ids: list[str]
    ingredient: str | None = None
    proposed_fix: str | None = None


# ---- Authorization and order (Checkout) ------------------------------------

class Authorization(BaseModel):
    store: str
    fulfillment: str  # "pickup" or "delivery"
    cart_hash: str
    allowed_substitutions: list[str] = []
    max_charge_cents: int


class Order(BaseModel):
    order_id: str | None = None  # None means pending, never success
    total_cents: int
    status: str = Field(pattern="^(pending|confirmed|failed)$")
