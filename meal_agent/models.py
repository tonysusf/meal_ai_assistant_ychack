"""Shared data contract between Planning, Shopping and Checkout. Issue #3.

The planner, shopping agent, repair loop and evals all import these, so agree
on changes in #3 before editing. Use synthetic IDs only. Money is integer cents.
Each ingredient uses one unit everywhere (recipes, pantry, catalog); there is
no unit conversion.
"""
from enum import StrEnum

from pydantic import BaseModel


# ---- Household and week (Setup) ------------------------------------------

class Person(BaseModel):
    id: str
    name: str | None = None  # demo display only; meal slots still use id
    portions: float = 1.0
    strict_restrictions: list[str] = []  # hard filter, e.g. "peanut"; never a preference
    likes: list[str] = []  # recipe tags
    dislikes: list[str] = []
    nutrition_goals: list[str] = []  # optional, soft


class MealSlot(BaseModel):
    id: str  # e.g. "dinner-1"
    kind: str  # "dinner", "lunch", "snack"
    eaters: list[str]  # person ids


class WeekScope(BaseModel):
    meals: list[MealSlot]
    max_cook_minutes: int = 60
    cap_cents: int  # one all-in hard cap: items, fees, tax, tip, reserve


class Household(BaseModel):
    id: str
    people: list[Person]

    def person(self, person_id: str) -> Person:
        return next(p for p in self.people if p.id == person_id)

    def restrictions(self, person_ids: list[str]) -> set[str]:
        return {r for pid in person_ids for r in self.person(pid).strict_restrictions}


class PantryItem(BaseModel):
    ingredient: str
    quantity: float
    unit: str
    confirmed: bool  # False = estimate or assumed staple; never treat as confirmed stock
    perishable: bool = False


# ---- Recipes ------------------------------------------------------------

class RecipeIngredient(BaseModel):
    ingredient: str
    quantity: float  # for recipe.servings
    unit: str


class Recipe(BaseModel):
    id: str
    name: str
    kind: str
    servings: float
    prep_minutes: int
    tags: list[str] = []
    contains: list[str] = []  # allergens / restricted items in the recipe
    penalty: float = 0.0  # soft ranking only, set from meal ratings (#22); never a hard filter
    ingredients: list[RecipeIngredient]


# ---- Plan (Planning -> Shopping) -----------------------------------------

class IngredientLine(BaseModel):
    ingredient: str
    quantity: float
    unit: str
    meal_ids: list[str]  # which meals need it, so Shopping can say what an issue affects


class Question(BaseModel):
    ingredient: str
    unit: str
    estimated: float  # what the pantry thinks is there
    needed: float
    meal_ids: list[str]

    @property
    def text(self) -> str:
        return (f"Do you have {self.needed:g} {self.unit} of {self.ingredient}? "
                f"We think about {self.estimated:g}.")


class Plan(BaseModel):
    version: int
    meals: dict[str, str]  # meal id -> recipe id
    servings: dict[str, float]
    ingredients: list[IngredientLine]  # total need
    to_buy: list[IngredientLine]  # need minus usable pantry
    questions: list[Question] = []  # unconfirmed stock the plan depends on

    def meals_needing(self, ingredient: str) -> list[str]:
        return next((l.meal_ids for l in self.ingredients if l.ingredient == ingredient), [])


# ---- Cart (Shopping -> Planning / Checkout) --------------------------------

class LabelStatus(StrEnum):
    VERIFIED = "verified"
    MISSING = "missing"
    CONFLICTING = "conflicting"


class CartLine(BaseModel):
    ingredient: str
    product: str
    package_size: str
    quantity: int  # number of packages
    price_cents: int  # full package price, not the amount used
    in_stock: bool
    label_status: LabelStatus
    by_weight: bool = False
    substitute: bool = False  # store offered a different product than requested
    contains: list[str] = []  # from the product label
    supplies: float = 0  # ingredient quantity the packages provide, in the ingredient's unit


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
    status: str  # "pending", "confirmed" or "failed"
