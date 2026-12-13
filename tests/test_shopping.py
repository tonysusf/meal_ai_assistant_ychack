"""NotteStore against a fake Notte session: no network, no money."""
from types import SimpleNamespace

import pytest

from meal_agent import shopping
from meal_agent.guardrails import cart_hash
from meal_agent.models import Authorization, IngredientLine, IssueCode, LabelStatus
from meal_agent.shopping import (
    TARGET, Badge, Candidate, Candidates, CartView, Confirmation, Label, NotteStore, Review, choose,
)


class FakeSession:
    """Answers scrape() by response_format; records every act()."""

    def __init__(self, pages):
        self.pages = pages  # response_format -> list of answers, consumed in order
        self.acts, self.urls = [], []
        self.session_id = "fake"

    def execute(self, type, url):
        self.urls.append(url)

    def scrape(self, response_format, instructions):
        if response_format is Badge:  # each add really lands in the cart
            self.badge = getattr(self, "badge", 0) + 1
            return Badge(count=self.badge)
        queue = self.pages[response_format]
        return queue.pop(0) if len(queue) > 1 else queue[0]

    def observe(self):
        return SimpleNamespace(metadata=SimpleNamespace(url="https://store/checkout"),
                               screenshot=SimpleNamespace(bytes=lambda: b"jpg"))

    def act(self, instruction, raise_on_failure=None):
        self.acts.append(instruction)
        return SimpleNamespace(status="done")


def store(pages):
    s = NotteStore(TARGET, {"peanut"})
    s.session = FakeSession(pages)
    return s


RICE = IngredientLine(ingredient="rice", quantity=1.0, unit="cup", meal_ids=["dinner-1", "dinner-2"])
SAFE = Label(has_ingredient_or_allergen_info=True, single_whole_food=True, allergens=[])


def test_choose_cheapest_covering_whole_packages():
    small = Candidate(name="Rice 8oz", url="/a", price_cents=150, package_qty=0.5, in_stock=True)
    big = Candidate(name="Rice 2lb", url="/b", price_cents=379, package_qty=4.5, in_stock=True)
    gone = Candidate(name="Rice 1lb", url="/c", price_cents=100, package_qty=2.25, in_stock=False)
    assert choose([small, big, gone], 1.0) == (small, 2)   # 2 x $1.50 beats 1 x $3.79
    assert choose([gone], 1.0) is None


def test_quote_builds_cart_and_uses_store_total():
    s = store({
        CartView: [CartView(item_count=0, lines=[]),  # clear_cart check
                   CartView(item_count=1, lines=["rice"], subtotal_cents=379, total_cents=410)],
        Candidates: [Candidates(items=[Candidate(name="G&G Jasmine Rice", url="/p/rice",
                                                 price_cents=379, package_size="32oz",
                                                 package_qty=4.5, in_stock=True)])],
        Label: [SAFE],
    })
    quote, issues = s.quote([RICE])
    assert issues == []
    line, = quote.lines
    assert (line.product, line.quantity, line.label_status) == ("G&G Jasmine Rice", 1, LabelStatus.VERIFIED)
    assert quote.total_cents == 410  # store total, tax included
    assert s.session.urls[1] == "https://www.target.com/s?searchTerm=jasmine+rice+2+lb"
    assert "https://www.target.com/p/rice" in s.session.urls


def test_nothing_in_stock_is_an_issue_not_a_guess():
    s = store({CartView: [CartView(item_count=0, lines=[], total_cents=0)],
               Candidates: [Candidates(items=[])], Label: [SAFE]})
    quote, issues = s.quote([RICE])
    assert quote.lines == [] and issues[0].issue_code == IssueCode.OUT_OF_STOCK
    assert issues[0].affected_meal_ids == ["dinner-1", "dinner-2"]


def test_unclear_label_is_not_verified():
    unclear = Label(has_ingredient_or_allergen_info=False, single_whole_food=False,
                    allergens=[], unclear_for=["peanut"])
    s = store({CartView: [CartView(item_count=0, lines=[], total_cents=500)],
               Candidates: [Candidates(items=[Candidate(name="Mix", url="/m", price_cents=500,
                                                        package_qty=2, in_stock=True)])],
               Label: [unclear]})
    quote, _ = s.quote([RICE])
    assert quote.lines[0].label_status == LabelStatus.MISSING


def auth_for(quote, max_cents):
    return Authorization(store="target", fulfillment="pickup", cart_hash=cart_hash(quote),
                         max_charge_cents=max_cents)


@pytest.fixture
def quoted():
    s = store({CartView: [CartView(item_count=0, lines=[]),
                          CartView(item_count=1, lines=["rice"], total_cents=410)],
               Candidates: [Candidates(items=[Candidate(name="Rice", url="/r", price_cents=379,
                                                        package_qty=4.5, in_stock=True)])],
               Label: [SAFE]})
    quote, _ = s.quote([RICE])
    return s, quote


def test_price_rise_at_review_stops_before_placing(quoted):
    s, quote = quoted
    s.session.pages[CartView] = [CartView(item_count=1, lines=["rice"], total_cents=410)]
    s.session.pages[Review] = [Review(on_review_page=True, total_cents=3150)]
    order = s.submit(quote, auth_for(quote, 3000))
    assert order.status == "failed" and order.order_id is None
    assert not any("place order" in a for a in s.session.acts)


def test_places_order_only_within_authorization(quoted):
    s, quote = quoted
    s.session.pages[CartView] = [CartView(item_count=1, lines=["rice"], total_cents=410)]
    s.session.pages[Review] = [Review(on_review_page=True, total_cents=410)]
    s.session.pages[Confirmation] = [Confirmation(order_placed=True, order_id="912345", total_cents=410)]
    order = s.submit(quote, auth_for(quote, 3000))
    assert (order.status, order.order_id) == ("confirmed", "912345")
    assert s.session.acts[-1] == "click the place order button"


def test_unclear_submit_looks_for_existing_order(quoted):
    s, quote = quoted
    s.session.pages[CartView] = [CartView(item_count=1, lines=["rice"], total_cents=410)]
    s.session.pages[Review] = [Review(on_review_page=True, total_cents=410)]
    s.session.pages[Confirmation] = [Confirmation(order_placed=False),
                                     Confirmation(order_placed=True, order_id="912345", total_cents=410)]
    order = s.submit(quote, auth_for(quote, 3000))
    assert order.order_id == "912345"
    assert s.session.urls[-1] == TARGET.orders_url


def test_add_that_does_not_land_is_an_error():
    s = store({})
    s.session.scrape = lambda response_format, instructions: Badge(count=1)
    with pytest.raises(RuntimeError, match="cart did not change"):
        s.add_to_cart(1)


INSTACART_TEXT = """Checkout
Pay with
Add a payment method
Summary
4 items
original price $18.95, your price $16.53
$18.95
$16.53
$0 standard delivery or pickup fee
original price $7.99, your price $0.00
$7.99
$0.00
Service fee
$2.99
Priority fee
$0.00
Subtotal
original price $29.93, your price $19.52
$29.93
$19.52
Offers and promo codes
"""


def test_parse_instacart_summary_uses_sale_prices():
    view = shopping.parse_summary(INSTACART_TEXT)
    assert (view.item_count, view.subtotal_cents, view.fees_cents, view.total_cents) == (4, 1653, 299, 1952)
    assert view.tip_cents is None and view.tax_cents is None


def test_restriction_in_name_or_allergens_conflicts_even_for_whole_foods():
    s = store({CartView: [CartView(item_count=0, lines=[], total_cents=600)],
               Candidates: [Candidates(items=[Candidate(name="Roasted Peanuts", url="/p", price_cents=600,
                                                        package_qty=2, in_stock=True)])],
               Label: [Label(has_ingredient_or_allergen_info=False, single_whole_food=True, allergens=[])]})
    quote, _ = s.quote([RICE])
    assert quote.lines[0].label_status == LabelStatus.CONFLICTING


def test_review_without_payment_is_not_ready():
    view = shopping.parse_review("Checkout\nDeliver to\nSwitch to pickup\n12 6th Street, San Francisco, CA 94103\n"
                                 + INSTACART_TEXT + "Continue\n")
    assert view.address == "12 6th Street, San Francisco, CA 94103"
    assert not view.ready_to_place and "no payment method on the account" in view.blockers
    assert view.total_cents == 1952


def test_review_ready_with_payment_and_place_button():
    text = ("Checkout\nDeliver to\n12 6th Street\nPay with\nEdit\nVisa ending in 4242\n"
            + INSTACART_TEXT.replace("Pay with\nAdd a payment method\n", "") + "Tip\n$2.00\nTotal\n$21.52\nPlace order\n")
    view = shopping.parse_review(text)
    assert view.ready_to_place and view.payment == "Visa ending in 4242"
    assert (view.tip_cents, view.total_cents, view.blockers) == (200, 2152, [])


def test_tries_next_product_when_first_label_is_unclear():
    unclear = Label(has_ingredient_or_allergen_info=False, single_whole_food=False, allergens=[],
                    unclear_for=["peanut"])
    s = store({CartView: [CartView(item_count=0, lines=[], total_cents=700)],
               Candidates: [Candidates(items=[
                   Candidate(name="Canned Lentils 15oz", url="/canned", price_cents=299, package_qty=2, in_stock=True),
                   Candidate(name="Dry Lentils 16oz", url="/dry", price_cents=349, package_qty=2.25, in_stock=True)])],
               Label: [unclear, SAFE]})
    quote, issues = s.quote([RICE])
    assert quote.lines[0].product == "Dry Lentils 16oz" and quote.lines[0].label_status == LabelStatus.VERIFIED
