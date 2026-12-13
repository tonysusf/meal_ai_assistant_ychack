from meal_agent.guardrails import cart_hash, check_cap, may_submit
from meal_agent.models import Authorization, CartLine, IssueCode, LabelStatus, Quote


def quote(price=2850, extra=None):
    lines = [CartLine(ingredient="rice", product="Rice 2lb", package_size="2 lb", quantity=1,
                      price_cents=price, in_stock=True, label_status=LabelStatus.VERIFIED)]
    if extra:
        lines.append(extra)
    return Quote(lines=lines)


def test_over_cap_is_an_issue():
    # A2: at a $30 cap, a $28.50 cart plus a $3.20 pack is blocked.
    pack = CartLine(ingredient="cumin", product="Cumin", package_size="1 oz", quantity=1,
                    price_cents=320, in_stock=True, label_status=LabelStatus.VERIFIED)
    assert check_cap(quote(), 3000) is None
    assert check_cap(quote(extra=pack), 3000).issue_code == IssueCode.OVER_CAP


def test_submit_only_the_authorized_cart():
    q = quote()
    auth = Authorization(store="s", fulfillment="pickup", cart_hash=cart_hash(q), max_charge_cents=3000)
    assert may_submit(q, auth)
    assert not may_submit(quote(price=3100), auth)  # price rose above the cap
    assert not may_submit(quote(extra=q.lines[0].model_copy(update={"product": "Other"})), auth)
