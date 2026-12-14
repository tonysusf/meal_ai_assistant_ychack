"""Hand a shopping list to Instacart through its official Developer Platform API.

One request with the items; Instacart answers with a link to a shopping-list page on its own
site, where the person picks a store, adds the items to their cart and checks out as
themselves. No browser automation and no sign-in through Sous. It is the dependable
fallback beside the Notte shop (ui/cart_jobs.py), which fills the cart itself.

Needs INSTACART_API_KEY (from Instacart's developer platform). A development key goes with
INSTACART_API_URL=https://connect.dev.instacart.tools; the default is production.
Only the list goes to Instacart: item names and amounts. Nothing about the household.
"""
import json
import math
import os
import urllib.error
import urllib.request

PATH = "/idp/v1/products/products_link"
UNITS = {"cup": "cup", "lb": "pound", "oz": "ounce", "tbsp": "tablespoon", "tsp": "teaspoon",
         "head": "head", "each": "each", "bunch": "bunch", "can": "can", "clove": "each"}
WHOLE = {"each", "head", "bunch", "can"}  # nobody buys 2.25 eggs
_links: dict[str, str] = {}


def enabled() -> bool:
    return bool(os.getenv("INSTACART_API_KEY"))


def line(item: dict) -> dict:
    unit = UNITS.get(str(item.get("unit", "each")).lower(), "each")
    quantity = float(item["quantity"])
    quantity = float(math.ceil(quantity - 1e-9)) if unit in WHOLE else round(quantity, 2)
    return {"name": str(item["ingredient"]).replace("_", " "),
            "line_item_measurements": [{"quantity": max(quantity, 0.01), "unit": unit}]}


def link(title: str, to_buy: list[dict], back: str | None = None) -> str | None:
    """The Instacart page for this list, or None if there is no key, nothing to buy, or the call fails."""
    key = os.getenv("INSTACART_API_KEY")
    if not key or not to_buy:
        return None
    body = {"title": title[:80], "link_type": "shopping_list", "expires_in": 14, "line_items": [line(i) for i in to_buy]}
    if back and back.startswith("https://"):
        body["landing_page_configuration"] = {"partner_linkback_url": back}
    cached = json.dumps(body, sort_keys=True)
    if cached in _links:  # Instacart asks for the link to be reused until the list changes
        return _links[cached]
    base = (os.getenv("INSTACART_API_URL") or "https://connect.instacart.com").rstrip("/")
    request = urllib.request.Request(base + PATH, data=json.dumps(body).encode(), method="POST", headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            url = json.loads(response.read())["products_link_url"]
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(url, str) or not url.startswith("https://"):
        return None
    _links[cached] = url
    return url
