"""Price comparison across stores (#25, first slice): cheapest single store, all in."""
from meal_agent import evals, interactive
from meal_agent.compare import BestPrice
from meal_agent.models import Authorization, IngredientLine
from meal_agent.store import FixtureStore, Product


def store(name, prices, fee, **extra):
    catalog = {k: Product(product=f"{name} {k}", package_qty=1, package_size="1", price_cents=v, **extra.get(k, {}))
               for k, v in prices.items()}
    return FixtureStore(name, catalog, fee)


def need(*names):
    return [IngredientLine(ingredient=n, quantity=1, unit="each", meal_ids=["dinner-1"]) for n in names]


def test_the_fee_decides_when_shelf_prices_are_lower_elsewhere():
    seen = []
    a = store("a", {"eggs": 400, "rice": 300}, fee=500)
    b = store("b", {"eggs": 350, "rice": 280}, fee=900)  # cheaper on items, dearer all in
    best = BestPrice([b, a], lambda kind, **data: seen.append((kind, data)))
    quote, issues = best.quote(need("eggs", "rice"))
    assert (best.name, quote.total_cents, issues) == ("a", 1200, [])
    (kind, data), = seen
    assert kind == "comparison" and data["chosen"] == "a" and data["saving_cents"] == 330
    assert [(o["store"], o["total_cents"], o["items_cents"], o["fees_cents"]) for o in data["options"]] == [
        ("a", 1200, 700, 500), ("b", 1530, 630, 900)]


def test_a_store_missing_an_item_or_substituting_loses_to_a_dearer_one_that_has_it():
    a = store("a", {"eggs": 100, "rice": 100}, fee=0, rice={"in_stock": False})
    b = store("b", {"eggs": 900, "rice": 900}, fee=900)
    best = BestPrice([a, b])
    quote, issues = best.quote(need("eggs", "rice"))
    assert best.name == "b" and not issues
    assert best.comparison["reason"] == "the only store with everything on the list"
    assert best.comparison["saving_cents"] is None  # nothing comparable to save against
    assert best.comparison["options"][1]["missing"] == ["rice"]

    swap = Product(product="other rice", package_qty=1, package_size="1", price_cents=50)
    c = store("c", {"eggs": 100, "rice": 100}, fee=0, rice={"in_stock": False, "substitute": swap})
    picked = BestPrice([c, b])
    picked.quote(need("eggs", "rice"))
    assert picked.name == "b"


def test_the_order_goes_only_to_the_store_the_approval_names():
    a, b = store("a", {"eggs": 400}, fee=0), store("b", {"eggs": 500}, fee=0)
    best = BestPrice([a, b])
    quote, _ = best.quote(need("eggs"))
    auth = Authorization(store="a", fulfillment="pickup", cart_hash="abc12345", max_charge_cents=1000)
    assert best.submit(quote, auth).status == "confirmed"
    elsewhere = auth.model_copy(update={"store": "somewhere-else"})
    refused = best.submit(quote, elsewhere)
    assert refused.status == "failed" and refused.order_id is None


def test_second_demo_store_is_cheaper_on_the_shelf_and_dearer_on_the_fee():
    first, second = evals.make_store(), interactive.second_store()
    assert second.name != first.name and second.fees_cents > first.fees_cents
    assert set(second.catalog) == set(first.catalog)
    assert all(second.catalog[k].price_cents < first.catalog[k].price_cents for k in first.catalog)
