"""Real Neon transactions use isolated synthetic owners and a fake store. No purchases."""

import os
import time
from contextlib import nullcontext
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from psycopg.rows import dict_row

from ui import cart_jobs as jobs
from ui import instacart as ic
from ui.runs import BridgeError


def test_require_approved_plan():
    with pytest.raises(BridgeError, match="Approve"):
        jobs.approved(SimpleNamespace(view=lambda: {"events": []}))


def test_no_cross_origin_changes():
    with pytest.raises(BridgeError) as error:
        jobs.handle(None, True, "POST", ["store", "connect"], {}, "https://other.example", "app.example")
    assert error.value.status == 403


def test_private_viewer(monkeypatch):
    monkeypatch.setenv("NOTTE_API_KEY", "private-test-key")
    browser = SimpleNamespace(
        status=lambda: browser, viewer_url="https://console.notte.cc/session?jwt=test"
    )
    assert "interactive=1" in ic.viewer(browser)
    for url in [
        "https://console.notte.cc.evil.example/",
        "https://console.notte.cc/?token=private-test-key",
    ]:
        browser.viewer_url = url
        with pytest.raises(BridgeError):
            ic.viewer(browser)


def test_price_and_product_guard():
    item = {"ingredient": "eggs", "unit": "each"}

    class ProductPage:
        def evaluate_js(self, expr):
            return "www.instacart.com"

        def execute(self, **kw):
            assert kw["type"] == "goto"

        def scrape(self, **kw):
            if kw["response_format"] is ic.SearchResult:
                return ic.SearchResult(url=self.url)
            return self.detail

    page = ProductPage()
    page.url = "https://www.instacart.com/products/1"
    page.detail = ic.Product(quantity=6, cents=400, suitable=True)
    assert ic.product(page, item, [], 6, 400)
    assert not ic.product(page, item, [], 6, 399)
    assert not ic.product(page, item, [], 5, 400)
    page.detail.suitable = False
    assert not ic.product(page, item, ["egg"], 6, 400)
    page.url = "https://other.example/products/1"
    assert not ic.product(page, item, [], 6, 400)


def plan():
    from pathlib import Path
    from tempfile import TemporaryDirectory

    from ui.hosted import DemoRuns

    with TemporaryDirectory() as tmp:
        runs = DemoRuns(Path(tmp), local=True)
        runs.now = time.time_ns()
        run = runs.start({"scenario": "memory_demo"})
        for kind in ("question", "menu_approval"):
            event = run.events[-1]
            assert event["type"] == kind
            run.reply({"reply_to": event["seq"], "approved": True, "quantity": 0.75})
        return runs, run


def test_extract_server_side_menu():
    runs, run = plan()
    cap, rules, needs = jobs.approved(runs.get(run.id))
    assert cap > 0 and "peanut" in rules and needs


@pytest.fixture
def store(monkeypatch):
    if os.getenv("TEST_NEON") != "1":
        pytest.skip("requires a development database")
    assert os.getenv("VERCEL_ENV") != "production"
    monkeypatch.setenv("SESSION_SECRET", "x" * 48)
    monkeypatch.setenv("NOTTE_API_KEY", "mock-key")
    sessions = {}

    def start(profile):
        s = SimpleNamespace(
            session_id=uuid4().hex,
            profile=profile,
            stop=lambda: None,
            evaluate_js=lambda code: "/store/safeway/storefront",
        )
        sessions[s.session_id] = s
        return s

    profiles = SimpleNamespace(
        create=lambda name: SimpleNamespace(profile_id=uuid4().hex), delete=lambda profile_id: True
    )
    monkeypatch.setattr(ic, "client", lambda: SimpleNamespace(profiles=profiles))
    monkeypatch.setattr(ic, "start", start)
    monkeypatch.setattr(ic, "attach", sessions.__getitem__)
    monkeypatch.setattr(ic, "visit", lambda *args: None)
    monkeypatch.setattr(ic, "identity", lambda s, **kwargs: "same-account")
    monkeypatch.setattr(ic, "viewer", lambda s: s.session_id)
    tokens = []
    monkeypatch.setattr(
        jobs,
        "threading",
        SimpleNamespace(
            Thread=lambda **kwargs: SimpleNamespace(start=lambda: tokens.append(kwargs["args"][0]))
        ),
    )
    with (
        psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row) as db,
        db.transaction(force_rollback=True),
    ):
        monkeypatch.setattr(jobs, "database", lambda: nullcontext(db))
        yield db, tokens, sessions


def person(guest=True):
    return SimpleNamespace(
        account=uuid4().hex,
        user=None if guest else {"name": "Demo"},
        guest_expires_at=int(time.time()) + 28800 if guest else None,
    )


def post(auth, path, body=None, runs=None):
    return jobs.route(auth, False, "POST", path.split("/"), body or {}, runs)


def test_neon_isolated_connections_and_expiry(store):
    db, _tokens, sessions = store
    people = [person(), person(), person(False), person(False)]
    for user in people:
        post(user, "store/connect")
        post(user, "store/verify")
    assert len(sessions) == 8 and len({s.profile for s in sessions.values()}) == 4
    assert len({jobs.connection(db, jobs.owner_key(u))["profile_id"] for u in people}) == 4
    db.execute(
        "UPDATE instacart_connections SET expires_at=now()-interval '1 second' WHERE owner=%s",
        (jobs.owner_key(people[0]),),
    )
    assert not jobs.connection(db, jobs.owner_key(people[0]))
    post(people[1], "store/disconnect")
    assert not jobs.connection(db, jobs.owner_key(people[1]))
    assert jobs.connection(db, jobs.owner_key(people[2]))["state"] == "connected"


def test_neon_reconnect_and_reconcile(store, monkeypatch):
    db, tokens, _ = store
    user = person()
    post(user, "store/connect")
    post(user, "store/verify")
    runs, run = plan()
    submit = lambda: post(user, "cart-runs", {"plan_id": run.id}, runs)
    result = submit()
    assert submit()["id"] == result["id"] and len(tokens) == 1
    assert not jobs.tick("wrong-token")
    with pytest.raises(BridgeError):
        jobs.route(person(), False, "GET", ["cart-runs", result["id"]], {})
    rid = result["id"]
    db.execute("UPDATE shopping_run_items SET target=18 WHERE run_id=%s AND position=0", (rid,))
    db.execute("DELETE FROM shopping_run_items WHERE run_id=%s AND position>1", (rid,))
    basket = SimpleNamespace(qty=12)

    def cart(s, item, rules):
        return ic.Snapshot(
            signed_in=True,
            safeway=True,
            subtotal=500,
            equivalent=basket.qty if item["position"] == 0 else None,
        )

    def add(*args):
        basket.qty += 6
        raise ic.Reconnect

    monkeypatch.setattr(ic, "cart", cart)
    monkeypatch.setattr(ic, "product", lambda *args: ("product", SimpleNamespace(cents=200, quantity=6)))
    monkeypatch.setattr(ic, "add_one", add)
    assert not jobs.tick(tokens[0])
    assert jobs.summary(db, jobs.owner_key(user))["state"] == "reconnect"
    post(user, "store/connect")
    post(user, "store/verify")
    assert len(tokens) == 2
    assert jobs.tick(tokens[1])
    assert jobs.tick(tokens[1])
    assert not jobs.tick(tokens[1])
    final = jobs.summary(db, jobs.owner_key(user))
    assert final["state"] == "complete" and basket.qty == 18
    assert [i["state"] for i in final["items"]] == ["done", "review"]
    assert final["items"][0]["initial"] == 12
    assert not jobs.tick(tokens[0])


def test_hosted_cart_start_not_replayed(monkeypatch):
    import io
    import json
    from http.cookies import SimpleCookie

    from app import api

    monkeypatch.setattr(jobs, "enabled", lambda: True)
    monkeypatch.setenv("SESSION_SECRET", "x" * 48)
    cookies = {}
    starts = []

    def request(path, body=None):
        data = json.dumps(body).encode()
        env = {
            "HTTP_COOKIE": "; ".join(f"{k}={v}" for k, v in cookies.items()),
            "HTTP_ORIGIN": "https://test.example",
            "HTTP_HOST": "test.example",
            "CONTENT_TYPE": "application/json",
            "CONTENT_LENGTH": str(len(data)),
            "wsgi.input": io.BytesIO(data),
        }
        headers = []
        result, _status = api(env, "GET" if body is None else "POST", path.split("/"), headers)
        for _, line in headers:
            for k, v in SimpleCookie(line).items():
                cookies[k] = v.value
        return result

    def route(auth, hosted, method, parts, body, runs):
        assert hosted and auth.guest_expires_at and auth.account != "guest"
        starts.append(jobs.approved(runs.get(body["plan_id"])))
        return {"id": "test"}

    monkeypatch.setattr(jobs, "route", route)
    request("auth/me")
    run = request("runs", {})
    path = "runs/" + run["id"]
    for _ in range(2):
        request(path + "/reply", {"approved": True, "reply_to": run["waiting"], "quantity": 0.75})
        run = request(path)
    before = cookies.copy()
    assert request("cart-runs", {"plan_id": run["id"]}) == {"id": "test"}
    assert cookies == before
    request("config")
    request(path)
    assert len(starts) == 1


def test_full_budget_skips_and_keeps_existing_items(monkeypatch):
    calls = []
    db = SimpleNamespace(execute=lambda sql, args: calls.append(args))
    monkeypatch.setattr(
        ic, "cart", lambda *args: ic.Snapshot(signed_in=True, safeway=True, subtotal=1000, equivalent=3)
    )
    monkeypatch.setattr(ic, "product", lambda *args: pytest.fail("No search when already at cap"))
    jobs.process_item(
        db,
        {"id": "test", "budget": 1000, "restrictions": []},
        {"target": 5, "state": "pending", "position": 0},
        None,
        "token",
    )
    assert calls[-1][:3] == ("review", "Grocery budget reached.", 3)


def test_wrong_account_is_blocked(monkeypatch):
    monkeypatch.setattr(ic, "identity", lambda s: "other")
    with pytest.raises(ic.Reconnect):
        ic.check_owner(None, "original")


def test_account_menu_then_fresh_profile(monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "x" * 48)
    monkeypatch.setattr(ic.time, "sleep", lambda _: None)
    visits = []
    monkeypatch.setattr(ic, "visit", lambda s, url: visits.append(url))
    responses = iter(["/store/account", "opened", "waiting", "person@example.org", "person@example.org"])
    scripts = []

    def evaluate(code):
        scripts.append(code)
        return next(responses)

    browser = SimpleNamespace(evaluate_js=evaluate)
    original = ic.identity(browser, interactive=True)
    assert not visits and "@" not in original
    assert "if (true)" in scripts[1] and "if (false)" in scripts[2]
    ic.check_owner(browser, original)
    assert visits == ["https://www.instacart.com/store/account"]


@pytest.mark.parametrize("result", ["ambiguous", "outside", "login", "waiting"])
def test_unconfirmed_account_keeps_viewer_open(monkeypatch, result):
    monkeypatch.setattr(ic.time, "sleep", lambda _: None)
    browser = SimpleNamespace(
        evaluate_js=lambda code: "/store/account" if code == "location.pathname" else result
    )
    monkeypatch.setattr(ic, "attach", lambda _: browser)
    monkeypatch.setattr(jobs, "release", lambda *args: pytest.fail("viewer closed"))
    with pytest.raises(BridgeError, match="Account settings") as error:
        jobs.verify(None, "test", {"state": "login", "session_id": "test"})
    assert error.value.status == 409


def test_an_unsure_cart_read_asks_the_account_page_before_sending_anyone_to_sign_in(monkeypatch):
    monkeypatch.setattr(ic, "visit", lambda s, url: None)
    unsure = ic.Snapshot(signed_in=False, safeway=True, subtotal=0, equivalent=0)
    session = SimpleNamespace(act=lambda *a, **k: None, scrape=lambda **k: unsure)
    item = {"ingredient": "broccoli", "unit": "head"}

    # Signed in after all (the account page shows the email): the shop carries on.
    monkeypatch.setattr(ic, "identity", lambda s: "owner")
    assert ic.cart(session, item, []) == unsure

    # Really signed out: the account page says so, and only then is a new sign-in asked for.
    def signed_out(s):
        raise ic.Reconnect

    monkeypatch.setattr(ic, "identity", signed_out)
    with pytest.raises(ic.Reconnect):
        ic.cart(session, item, [])


def test_transient_cart_read_reopens_drawer(monkeypatch, caplog):
    monkeypatch.setattr(ic.time, "sleep", lambda _: None)
    opened = []
    monkeypatch.setattr(ic, "_open_cart", lambda s: opened.append(s))
    snapshot = ic.Snapshot(signed_in=True, safeway=True, subtotal=200, equivalent=1)

    def scrape(**kwargs):
        if len(opened) == 1:
            raise ic.ScrapeFailedError("sensitive error details")
        return snapshot

    session = SimpleNamespace(scrape=scrape, evaluate_js=lambda code: "/store/safeway")
    assert ic.cart(session, {"ingredient": "eggs", "unit": "each"}, []) == snapshot
    assert len(opened) == 2
    assert "stage=cart" in caplog.text and "sensitive error details" not in caplog.text


@pytest.mark.parametrize("stage", ["search", "product"])
def test_unreadable_listing_skips_only_one_item(monkeypatch, stage):
    monkeypatch.setattr(ic.time, "sleep", lambda _: None)
    monkeypatch.setattr(ic, "visit_product", lambda *args: None)
    monkeypatch.setattr(
        ic, "cart", lambda *args: ic.Snapshot(signed_in=True, safeway=True, subtotal=0, equivalent=0)
    )
    attempts = []
    writes = []

    def scrape(**kwargs):
        if stage == "product" and kwargs["response_format"] is ic.SearchResult:
            return ic.SearchResult(url="/products/123")
        attempts.append(kwargs["only_main_content"])
        raise ic.ScrapeFailedError("empty response")

    session = SimpleNamespace(scrape=scrape, evaluate_js=lambda code: "/store/safeway")
    db = SimpleNamespace(execute=lambda sql, args: writes.append(args))
    jobs.process_item(
        db,
        {"id": "test", "budget": 3000, "restrictions": []},
        {"target": 1, "ingredient": "broccoli", "unit": "head", "state": "pending", "position": 0},
        session,
        "token",
    )
    assert attempts == [False, True]
    assert writes[-1][0] == "review"


def test_neon_unreadable_after_add_resumes_without_second_click(store, monkeypatch):
    db, tokens, _ = store
    user = person()
    post(user, "store/connect")
    post(user, "store/verify")
    runs, run = plan()
    rid = post(user, "cart-runs", {"plan_id": run.id}, runs)["id"]
    db.execute("UPDATE shopping_run_items SET target=1 WHERE run_id=%s AND position=0", (rid,))
    clicks = []
    reads = iter([0, 0, None, 1])

    def read(*args):
        have = next(reads)
        if have is None:
            raise ic.Unreadable("cart")
        return ic.Snapshot(signed_in=True, safeway=True, subtotal=100 * have, equivalent=have)

    monkeypatch.setattr(ic, "cart", read)
    monkeypatch.setattr(ic, "product", lambda *args: ("url", SimpleNamespace(cents=100, quantity=1)))
    monkeypatch.setattr(ic, "add_one", lambda *args: clicks.append(1) or True)
    assert not jobs.tick(tokens[0])
    paused = jobs.summary(db, jobs.owner_key(user))
    assert paused["state"] == "paused" and paused["items"][0]["state"] == "adding"
    post(user, f"cart-runs/{rid}/resume")
    assert jobs.tick(tokens[1])
    assert jobs.summary(db, jobs.owner_key(user))["items"][0]["state"] == "done"
    assert clicks == [1]
