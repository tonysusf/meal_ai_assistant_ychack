"""Live store driven by a Notte browser. Issues #5 and #7.

Implements `store.Store`, so `agent.run_week` runs the same loop against a real
site. Notte's `act()` does one browser step per call; `scrape(response_format=...)`
reads the page into our models. Every step is a TraceRoot span.

Safety:
- Login and payment live in a Notte profile / vault set up by the user; they
  never pass through this code or a model prompt.
- `submit()` stops at the review page, re-reads the total, and clicks
  "place order" only if the total is within the authorization.
- After a submit timeout it looks for the order in order history before any retry.
"""
import os
import re
import time

from pydantic import BaseModel

from meal_agent.browser import browser
from meal_agent.models import (
    Authorization, CartLine, IngredientLine, Issue, IssueCode, LabelStatus, Order, Quote,
)
from meal_agent.tracing import traced

MAX_ACT_STEPS = 8
MAX_LABEL_TRIES = 3  # products to check before giving up on an ingredient
WEIGHT_CUSHION = 0.10  # reserve for items sold by weight

# How to turn a package size into the unit our recipes use.
CONVERSIONS = {
    "cup": "1 lb of dry rice or lentils is about 2.25 cups; 10 oz frozen peas is about 2 cups",
    "tbsp": "1 fl oz is 2 tbsp",
    "head": "one crown or bunch of broccoli is 1 head",
    "each": "count the items, e.g. a dozen eggs is 12",
    "lb": "16 oz is 1 lb",
    "oz": "1 lb is 16 oz",
}


class StoreProfile(BaseModel):
    name: str
    search_url: str  # with {query}
    cart_url: str  # page that shows the itemized cart or checkout totals
    orders_url: str
    fulfillment: str = "pickup"
    queries: dict[str, str] = {}  # ingredient -> search phrase
    open_cart: str | None = None  # act() instruction if the cart is a panel, not a page
    add_button: str = "click the Add to cart button"
    # If fees and the total only appear at checkout: how to get there from the open cart.
    to_checkout: str | None = None
    summary_from_text: bool = False  # parse the checkout summary from page text
    tip_cents: int = 0  # our tip policy; counted toward the cap and set at checkout
    reserve_cents: int = 0  # fees the store adds later (bags, tax), counted toward the cap


TARGET = StoreProfile(
    name="target",
    search_url="https://www.target.com/s?searchTerm={query}",
    cart_url="https://www.target.com/cart",
    orders_url="https://www.target.com/orders",
    queries={
        "rice": "jasmine rice 2 lb", "chicken": "boneless skinless chicken thighs",
        "broccoli": "broccoli crown", "eggs": "large eggs 12ct", "peas": "frozen sweet peas",
        "carrots": "carrots 1 lb bag", "lentils": "dry lentils", "onion": "yellow onion",
        "spinach": "baby spinach", "soy_sauce": "soy sauce", "noodles": "rice noodles",
    },
)
INSTACART_SAFEWAY = StoreProfile(
    name="instacart-safeway",
    search_url="https://www.instacart.com/store/safeway/s?k={query}",
    cart_url="https://www.instacart.com/store/safeway/storefront",
    orders_url="https://www.instacart.com/store/account/orders",
    fulfillment="delivery",
    open_cart="open the cart panel so the items and subtotal are visible",
    add_button="click the green 'Add to cart' button",
    to_checkout="click the 'Go to checkout' button at the bottom of the cart panel",
    summary_from_text=True,
    tip_cents=200,
    reserve_cents=100,
    queries={
        "rice": "jasmine rice", "chicken": "boneless skinless chicken thighs",
        "broccoli": "broccoli crowns", "eggs": "large eggs dozen", "peas": "frozen peas",
        "carrots": "carrots 1 lb", "lentils": "dry lentils bag", "onion": "yellow onion",
        "spinach": "baby spinach", "soy_sauce": "soy sauce", "noodles": "rice noodles",
    },
)
PROFILES = {"target": TARGET, "instacart-safeway": INSTACART_SAFEWAY}


# ---- What we read off the page ---------------------------------------------

class Candidate(BaseModel):
    name: str
    url: str | None = None
    price_cents: int | None = None
    package_size: str | None = None
    package_qty: float | None = None  # in the ingredient's unit
    in_stock: bool | None = None
    sold_by_weight: bool = False


class Candidates(BaseModel):
    items: list[Candidate]


class Label(BaseModel):
    has_ingredient_or_allergen_info: bool
    single_whole_food: bool
    allergens: list[str]  # lower case, e.g. ["soy", "wheat"]
    unclear_for: list[str] = []  # restrictions the label can't confirm either way


class CartView(BaseModel):
    item_count: int
    lines: list[str]
    subtotal_cents: int | None = None
    fees_cents: int | None = None  # delivery, service, small-basket, bag fees together
    tip_cents: int | None = None
    tax_cents: int | None = None
    total_cents: int | None = None


class Badge(BaseModel):
    count: int  # number on the cart button in the header, 0 if none


class Review(BaseModel):
    on_review_page: bool
    total_cents: int | None = None
    fulfillment: str | None = None


class ReviewSummary(BaseModel):
    """Everything the user is agreeing to, read from the store's final checkout page."""
    ready_to_place: bool  # place-order button present and a payment method selected
    address: str | None = None
    delivery: str | None = None
    payment: str | None = None
    fulfillment: str | None = None
    item_count: int | None = None
    items_cents: int | None = None
    fees_cents: int | None = None
    tip_cents: int | None = None
    tax_cents: int | None = None
    total_cents: int | None = None
    blockers: list[str] = []
    url: str | None = None


class Confirmation(BaseModel):
    order_placed: bool
    order_id: str | None = None
    total_cents: int | None = None


# ---- Helpers ----------------------------------------------------------------

def act_until(session, instruction: str, steps: int = MAX_ACT_STEPS) -> str:
    """Repeat one-step act() until Notte says the instruction is done (or stuck)."""
    status = "executed"
    for _ in range(steps):
        status = session.act(instruction, raise_on_failure=False).status
        if status != "executed":
            break
    return status


def ranked(candidates: list[Candidate], need: float) -> list[tuple[Candidate, int]]:
    """In-stock options that cover the need with whole packages, cheapest first."""
    options = []
    for c in candidates:
        if c.in_stock is False or not c.url or not c.price_cents or not c.package_qty:
            continue
        packs = max(1, -(-need // c.package_qty))  # ceil
        options.append((int(packs) * c.price_cents, int(packs), c))
    return [(c, packs) for _, packs, c in sorted(options, key=lambda o: (o[0], o[2].name))]


def choose(candidates: list[Candidate], need: float) -> tuple[Candidate, int] | None:
    """Cheapest in-stock option that covers the need with whole packages."""
    options = ranked(candidates, need)
    return options[0] if options else None


MONEY = r"(?:original price \$[\d,.]+, your price )?\$([\d,.]+)"


def cents(value: str) -> int:
    return round(float(value.replace(",", "")) * 100)


def parse_summary(text: str) -> CartView:
    """Read an Instacart-style checkout summary from the page's visible text.

    Uses the "your price" when a sale price is shown. The page subtotal already
    includes delivery, service and priority fees; tip, tax and bag fees may not be
    shown yet, so the caller adds its own tip and reserve.
    """
    summary = text[text.find("Summary"):] if "Summary" in text else text
    items = re.search(r"(\d+) items?\n" + MONEY, summary)
    subtotal = re.search(r"\nSubtotal\n" + MONEY, summary)
    fees = sum(cents(m.group(1)) for m in re.finditer(
        r"\n[^\n]*(?:fee)\n" + MONEY, summary, flags=re.IGNORECASE))
    tax = re.search(r"\n(?:Estimated )?[Tt]ax(?:es)?\n" + MONEY, summary)
    tip = re.search(r"\n[^\n]*[Tt]ip\n" + MONEY, summary)
    total = re.search(r"\nTotal\n" + MONEY, summary)
    return CartView(
        item_count=int(items.group(1)) if items else 0, lines=[],
        subtotal_cents=cents(items.group(2)) if items else None,
        fees_cents=fees,
        tip_cents=cents(tip.group(1)) if tip else None,
        tax_cents=cents(tax.group(1)) if tax else None,
        total_cents=cents(total.group(1)) if total else (cents(subtotal.group(1)) if subtotal else None),
    )


def parse_review(text: str) -> ReviewSummary:
    """Read an Instacart-style final checkout page from its visible text."""
    view = parse_summary(text)
    blockers = []
    address = re.search(r"Deliver to\n(?:Switch to pickup\n)?([^\n]+)", text)
    pickup = re.search(r"Pick ?up (?:at|from)\n?([^\n]+)", text, flags=re.IGNORECASE)
    payment = None
    if re.search(r"Add a payment method", text):
        blockers.append("no payment method on the account")
    else:
        m = re.search(r"Pay with\n(?:Edit\n)?\s*([^\n]+)", text)
        payment = m.group(1).strip() if m else None
    delivery = re.search(r"\n(Delivery|Arrives|Scheduled)[^\n]*\n([^\n]+)", text)
    placeable = bool(re.search(r"\nPlace order", text, flags=re.IGNORECASE))
    if not placeable:
        blockers.append("no place-order button on the page")
    return ReviewSummary(
        ready_to_place=placeable and payment is not None,
        address=(address or pickup).group(1).strip() if (address or pickup) else None,
        delivery=" ".join(delivery.groups()) if delivery else None,
        payment=payment, item_count=view.item_count or None,
        items_cents=view.subtotal_cents, fees_cents=view.fees_cents,
        tip_cents=view.tip_cents, tax_cents=view.tax_cents, total_cents=view.total_cents,
        blockers=blockers,
    )


def absolute(url: str, search_url: str) -> str:
    if url.startswith("http"):
        return url
    root = re.match(r"https?://[^/]+", search_url).group(0)
    return root + ("" if url.startswith("/") else "/") + url


# ---- The store --------------------------------------------------------------

class NotteStore:
    """A real store in a Notte browser. Use as a context manager so the browser closes.

    restrictions: the household's strict restrictions, so label reading can say
    whether each one is confirmed absent, present, or unclear.
    """

    def __init__(self, profile: StoreProfile, restrictions: set[str], viewer: bool = False):
        self.profile = profile
        self.name = profile.name
        self.fulfillment = profile.fulfillment
        self.restrictions = sorted(restrictions)
        self.viewer = viewer
        self._browser = None
        self.session = None

    def __enter__(self):
        options = {}
        if os.getenv("NOTTE_PROFILE_ID"):  # logged-in store account, set up by the user
            options["profile"] = {"id": os.environ["NOTTE_PROFILE_ID"], "persist": True}
        if os.getenv("NOTTE_VAULT_ID"):
            options["vault_id"] = os.environ["NOTTE_VAULT_ID"]
        self._browser = browser(max_minutes=15, viewer=self.viewer, record_session=True, **options)
        self.session = self._browser.__enter__()
        return self

    def __exit__(self, *exc):
        return self._browser.__exit__(*exc)

    # -- quote --

    def quote(self, to_buy: list[IngredientLine]) -> tuple[Quote, list[Issue]]:
        traced("clear_cart", "tool", self.clear_cart)()
        lines, issues = [], []
        for need in to_buy:
            found = traced(f"shop {need.ingredient}", "tool", self.shop_one)(need)
            if isinstance(found, Issue):
                issues.append(found)
            else:
                lines.append(found)
        cart = traced("read_totals", "tool", self.read_totals)()
        if cart.total_cents is None:
            raise RuntimeError("could not read the cart total; stopping rather than guessing")
        items = sum(l.price_cents * l.quantity for l in lines)
        reserve = sum(round(l.price_cents * l.quantity * WEIGHT_CUSHION) for l in lines if l.by_weight)
        reserve += self.profile.reserve_cents
        fees = cart.fees_cents or 0
        shown_tip = cart.tip_cents or 0
        tip = max(shown_tip, self.profile.tip_cents)
        # The store's own total is the truth. Whatever it adds beyond our line prices,
        # fees and tip (tax, a price change) lands in tax_cents, so quote.total_cents
        # is the store total, plus our tip if the store hasn't added one yet, plus reserves.
        tax = cart.total_cents - items - fees - shown_tip
        return Quote(lines=lines, fees_cents=fees, tip_cents=tip, tax_cents=tax,
                     weight_reserve_cents=reserve), issues

    def shop_one(self, need: IngredientLine) -> CartLine | Issue:
        s = self.session
        query = self.profile.queries.get(need.ingredient, need.ingredient.replace("_", " "))
        s.execute(type="goto", url=self.profile.search_url.format(query=query.replace(" ", "+")))
        found = s.scrape(response_format=Candidates, instructions=(
            f"List up to 6 products that are {need.ingredient.replace('_', ' ')} as a raw cooking "
            f"ingredient (not ready meals, snacks or pouches). For each: name, product page URL, "
            f"price in cents, package size as shown, package quantity converted to {need.unit} "
            f"({CONVERSIONS.get(need.unit, '')}), whether it is in stock for {self.profile.fulfillment}, "
            f"and whether it is priced by weight."))
        options = ranked(found.items, need.quantity)
        if not options:
            return Issue(issue_code=IssueCode.OUT_OF_STOCK, affected_meal_ids=need.meal_ids,
                         ingredient=need.ingredient, proposed_fix="no in-stock product found; replan")
        # Try another verified product before giving up on the meal: up to 3, cheapest first.
        # If none verifies, keep the cheapest with its real status; the agent rejects it.
        tried = []
        for product, packs in options[:MAX_LABEL_TRIES]:
            status, label = traced(f"read_label {need.ingredient}", "tool", self.read_label)(product)
            tried.append((product, packs, status, label))
            if status == LabelStatus.VERIFIED or not self.restrictions:
                break
        else:
            product, packs, status, label = tried[0]
            s.execute(type="goto", url=absolute(product.url, self.profile.search_url))
        traced("add_to_cart", "tool", self.add_to_cart)(packs)
        return CartLine(
            ingredient=need.ingredient, product=product.name,
            package_size=product.package_size or "", quantity=packs,
            price_cents=product.price_cents, in_stock=True, label_status=status,
            by_weight=product.sold_by_weight, contains=label.allergens,
            supplies=packs * product.package_qty,
        )

    def read_label(self, product: Candidate) -> tuple[LabelStatus, Label]:
        """Open the product page and decide whether its label settles every restriction."""
        self.session.execute(type="goto", url=absolute(product.url, self.profile.search_url))
        label = self.session.scrape(response_format=Label, instructions=(
            "Read this product's name, ingredients and allergen statements. "
            "has_ingredient_or_allergen_info: does the page show an ingredient list or allergen "
            "statement? single_whole_food: is this a single-ingredient food whose only ingredient "
            "is the food itself, e.g. fresh produce, raw meat, eggs, plain dry rice, lentils or "
            "beans, or plain frozen vegetables with no sauce or seasoning? List the allergens it "
            "contains or may contain, lower case. "
            f"For each of {self.restrictions}: if the product is not a single whole food and the "
            "page does not confirm it is absent or present, list it under unclear_for."))
        # A single whole food (plain rice, an onion, eggs) is its own ingredient list, so it is
        # verified unless it names a restricted item. Anything else needs a label that settles
        # every restriction; otherwise it is "missing" and guardrails.unsafe_lines rejects it
        # for restricted eaters. Cross-contact can't be checked where stores don't show it.
        named = {r for r in self.restrictions if r in product.name.lower()}
        if named or set(label.allergens) & set(self.restrictions):
            return LabelStatus.CONFLICTING, label
        if label.single_whole_food or (label.has_ingredient_or_allergen_info and not label.unclear_for):
            return LabelStatus.VERIFIED, label
        return LabelStatus.MISSING, label

    def cart_count(self) -> int:
        return self.session.scrape(response_format=Badge, instructions=(
            "What number is shown on the cart button in the page header? 0 if none.")).count

    def add_to_cart(self, packs: int) -> None:
        """Click add, then check the cart badge went up. Never assume a click worked."""
        s = self.session
        if packs > 1:
            s.act(f"set the quantity selector to {packs}", raise_on_failure=False)
        before = self.cart_count()
        for _ in range(2):
            s.act(self.profile.add_button, raise_on_failure=False)
            if self.cart_count() > before:
                return
        raise RuntimeError("clicked add to cart but the cart did not change")

    def read_totals(self) -> CartView:
        """Itemized total including fees, tip and tax. Reading checkout does not order."""
        cart = self.read_cart()
        if not self.profile.to_checkout:
            return cart
        act_until(self.session, self.profile.to_checkout, 3)
        if self.profile.summary_from_text:
            for _ in range(5):
                view = parse_summary(str(self.session.evaluate_js("document.body.innerText")))
                if view.total_cents is not None:
                    return view
                time.sleep(2)  # summary still loading
            return view
        return self.session.scrape(response_format=CartView, instructions=(
            "Read this checkout page: number of items, item subtotal, all fees added together "
            "(delivery, service, bag, small basket), tip, estimated tax and the order total, all in "
            "cents. Leave a value empty if not shown."))

    def read_cart(self) -> CartView:
        self.session.execute(type="goto", url=self.profile.cart_url)
        if self.profile.open_cart:
            act_until(self.session, self.profile.open_cart, 3)
        return self.session.scrape(response_format=CartView, instructions=(
            "Read the cart: number of items, each line item with quantity and price, subtotal, "
            "all fees added together (delivery, service, small basket, bag), tip, estimated tax "
            "and total, all money in cents. If no total is shown, use subtotal plus fees, tip and "
            "tax that are shown. Leave a value empty if not shown."))

    def clear_cart(self) -> None:
        for _ in range(3):
            if self.read_cart().item_count == 0:
                return
            act_until(self.session, "remove every item from the cart; stop when the cart is empty", 15)
        if self.read_cart().item_count:
            raise RuntimeError("could not empty the cart")

    # -- submit --

    def review(self, quote: Quote, auth: Authorization) -> "ReviewSummary":
        """Walk checkout to the final page and read what would be bought. Never places it."""
        s = self.session
        traced("go_to_review", "tool", act_until)(
            s, f"go to checkout. Use {auth.fulfillment} and the saved address. Set the tip to exactly "
               f"${quote.tip_cents / 100:.2f}. Set every item's replacement preference to 'Don't "
               "replace' (refund instead), because a shopper's substitute could break a dietary "
               "restriction or the budget. Choose the cheapest delivery time. Continue until the "
               "final page that has the place-order button. Do NOT place the order. Do NOT add, "
               "edit or type any payment details.")
        if self.profile.summary_from_text:
            text = str(s.evaluate_js("document.body.innerText"))
            summary = traced("read_review", "span", parse_review)(text)
        else:
            r = traced("read_review", "tool", s.scrape)(response_format=Review, instructions=(
                "Is this the final order review page with a place-order button? Read the order "
                "total in cents and the fulfillment method."))
            summary = ReviewSummary(ready_to_place=r.on_review_page, total_cents=r.total_cents,
                                    fulfillment=r.fulfillment)
        o = s.observe()
        summary.url = o.metadata.url
        self.review_screenshot = o.screenshot.bytes()
        if summary.total_cents is not None and summary.total_cents > auth.max_charge_cents:
            summary.blockers.append(f"total ${summary.total_cents / 100:.2f} is over the authorized "
                                    f"${auth.max_charge_cents / 100:.2f}")
        return summary

    def submit(self, quote: Quote, auth: Authorization) -> Order:
        s = self.session
        cart = traced("recheck_cart", "tool", self.read_totals)()
        if cart.total_cents is None or cart.total_cents > auth.max_charge_cents:
            return Order(total_cents=cart.total_cents or 0, status="failed")
        review = self.review(quote, auth)
        if not review.ready_to_place or review.total_cents is None or review.blockers:
            return Order(total_cents=review.total_cents or 0, status="failed")  # incl. price moved
        try:
            traced("place_order", "tool", s.act)("click the place order button", raise_on_failure=True)
        except Exception:
            return traced("find_existing_order", "tool", self.find_order)(review.total_cents)
        done = traced("read_confirmation", "tool", s.scrape)(response_format=Confirmation, instructions=(
            "Was the order placed? Read the order number and the total in cents."))
        if not done.order_placed or not done.order_id:
            return traced("find_existing_order", "tool", self.find_order)(review.total_cents)
        return Order(order_id=done.order_id, total_cents=done.total_cents or review.total_cents,
                     status="confirmed")

    def find_order(self, total_cents: int) -> Order:
        """After an unclear submit, look for the order before anyone retries."""
        self.session.execute(type="goto", url=self.profile.orders_url)
        latest = self.session.scrape(response_format=Confirmation, instructions=(
            "Look at the most recent order placed in the last few minutes. If there is one, set "
            "order_placed, its order number and total in cents."))
        if latest.order_placed and latest.order_id and latest.total_cents == total_cents:
            return Order(order_id=latest.order_id, total_cents=total_cents, status="confirmed")
        return Order(total_cents=total_cents, status="pending")
