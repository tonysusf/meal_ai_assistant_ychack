"""Run bridge (#24): agent hooks, mailbox, local and smol transports, HTTP API. All offline."""
import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

import pytest
import smol

import main
from meal_agent import browser as browser_module
from meal_agent import evals, interactive
from meal_agent.agent import run_week
from meal_agent.events import Hooks, Mailbox, MenuDecision, WaitTimeout
from meal_agent.models import Authorization, PantryItem, Quote
from meal_agent.pantry import Ledger
from ui.runs import BridgeError, CloudTransport, Runs
from ui.server import make_server


# ---- agent hooks -------------------------------------------------------------

class Scripted(Hooks):
    """Interactive hooks answered from a script, recording what the agent reported."""

    interactive = True

    def __init__(self, menu=(), cart=True):
        self.menu = list(menu)
        self.cart = cart
        self.seen = []

    def emit(self, kind, **data):
        self.seen.append((kind, data))

    def approve_menu(self, plan):
        return self.menu.pop(0) if self.menu else MenuDecision(approved=True)

    def approve_cart(self, quote, auth):
        return self.cart

    def kinds(self):
        return [k for k, _ in self.seen]


class CountingStore:
    def __init__(self, store):
        self.store, self.name, self.quotes, self.orders = store, store.name, 0, 0

    def quote(self, to_buy):
        self.quotes += 1
        return self.store.quote(to_buy)

    def submit(self, quote, auth):
        self.orders += 1
        return self.store.submit(quote, auth)


def week(hooks, scenario="normal"):
    household, recipes, scope, spec = evals.setup()
    sc = next(s for s in spec["scenarios"] if s["id"] == scenario)
    ledger = Ledger()
    ledger.seed([PantryItem.model_validate(p) for p in sc["pantry"]])
    store = CountingStore(evals.make_store(sc.get("catalog")))
    result = run_week(household, scope, recipes, store, ledger, lambda q: None, hooks=hooks)
    return result, store


def test_default_hooks_change_nothing():
    plain, _ = week(None)
    hooked, _ = week(Hooks())
    assert plain.model_dump() == hooked.model_dump()
    assert plain.status == "ordered"


def test_interactive_run_reports_each_step_and_orders_after_both_approvals():
    hooks = Scripted()
    result, store = week(hooks, "incompatible_substitute")
    assert result.status == "ordered" and store.orders == 1
    kinds = hooks.kinds()
    assert kinds[0] == "plan" and kinds[-1] == "order"
    assert "repair" in kinds and kinds.index("quote") < kinds.index("repair")
    repair = next(d for k, d in hooks.seen if k == "repair")
    assert repair["issue"]["issue_code"] == "unsafe_substitute" and repair["meal_id"] == "dinner-2"


def test_menu_not_approved_never_reaches_the_store():
    result, store = week(Scripted(menu=[MenuDecision(approved=False)]))
    assert result.status == "needs_choice" and result.blocker == "menu not approved"
    assert store.quotes == 0 and store.orders == 0 and result.order is None


def test_menu_change_replans_only_that_meal_then_asks_again():
    hooks = Scripted(menu=[MenuDecision(approved=False, change=["dinner-1"])])
    result, _ = week(hooks)
    assert result.changed_meals == ["dinner-1"]
    plans = [d for k, d in hooks.seen if k == "plan"]
    assert plans[1]["reason"] == "user_change" and plans[1]["changed"] == ["dinner-1"]
    assert plans[1]["plan"]["meals"]["dinner-2"] == plans[0]["plan"]["meals"]["dinner-2"]


def test_cart_not_approved_submits_nothing():
    result, store = week(Scripted(cart=False))
    assert result.status == "needs_choice" and result.blocker == "cart not approved"
    assert store.orders == 0 and result.order is None


# ---- mailbox -------------------------------------------------------------------

def test_mailbox_timeout_is_never_an_approval(tmp_path):
    box = Mailbox(tmp_path, wait_seconds=0.05, poll_seconds=0.01)
    auth = Authorization(store="s", fulfillment="pickup", cart_hash="abc", max_charge_cents=100)
    assert box.approve_cart(Quote(lines=[]), auth) is False
    assert box.approve_menu(SimpleNamespace(version=1, meals={})).approved is False
    with pytest.raises(WaitTimeout):
        box.ask("question")


def test_cart_approval_must_name_the_cart_shown(tmp_path):
    box = Mailbox(tmp_path, wait_seconds=2, poll_seconds=0.01)
    auth = Authorization(store="s", fulfillment="pickup", cart_hash="abc", max_charge_cents=100)
    for seq, cart_hash, expected in ((1, "some-other-cart", False), (3, "abc", True)):
        with box.replies_path.open("a") as f:
            f.write(json.dumps({"reply_to": seq, "approved": True, "cart_hash": cart_hash}) + "\n")
        assert box.approve_cart(Quote(lines=[]), auth) is expected


# ---- runs through the HTTP API ---------------------------------------------------

@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.delenv("TRACEROOT_API_KEY", raising=False)
    server = make_server("127.0.0.1", 0, tmp_path, local=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"

    client = build_opener(HTTPCookieProcessor())

    def call(method, path, body=None, headers=None):
        data = None if body is None else json.dumps(body).encode()
        request = Request(base + path, data=data, method=method,
                          headers={"Content-Type": "application/json"} | (headers or {}))
        try:
            with client.open(request, timeout=10) as response:
                return response.status, json.loads(response.read())
        except HTTPError as error:
            return error.code, json.loads(error.read())

    yield call
    for runs in server.RequestHandlerClass.account_runs.values():
        runs.shutdown(5)
    server.shutdown()
    server.server_close()


def play(call, run_id, answers, timeout=30):
    """Poll a run to the end, replying to each waiting event with `answers[type](event)`."""
    events, deadline = [], time.monotonic() + timeout
    while time.monotonic() < deadline:
        _, view = call("GET", f"/api/runs/{run_id}?after={len(events)}")
        events += view["events"]
        if view["state"] != "running" and view["state"] != "starting":
            return view, events
        waiting = next((e for e in events if e["seq"] == view["waiting"]), None)
        if waiting and waiting["type"] in answers:
            status, _ = call("POST", f"/api/runs/{run_id}/reply",
                             {"reply_to": waiting["seq"]} | answers[waiting["type"]](waiting))
            assert status == 200
        time.sleep(0.05)
    raise AssertionError(f"run did not finish: {[e['type'] for e in events]}")


APPROVE = {
    "question": lambda e: {"quantity": 0.75},
    "menu_approval": lambda e: {"approved": True},
    "cart_approval": lambda e: {"approved": True, "cart_hash": e["data"]["auth"]["cart_hash"]},
}


def test_full_run_through_the_api_then_memory_stops_the_question(api):
    status, config = api("GET", "/api/config")
    assert status == 200 and config["mode"] == "local"
    assert config["traceroot_url"] is None  # tracing is off without a key; the UI says so
    assert "memory_demo" in [s["id"] for s in config["scenarios"]]
    # Onboarding (#32) walks through the same household the runs plan for.
    assert [p["id"] for p in config["household"]["people"]] == ["p1", "p2"]
    assert config["household"]["people"][1]["strict_restrictions"] == ["peanut"]

    status, run = api("POST", "/api/runs", {"scenario": "memory_demo"})
    assert status == 201
    view, events = play(api, run["id"], APPROVE)
    types = [e["type"] for e in events]
    assert view["state"] == "finished"
    assert types[0] == "started" and types[-1] == "finished"
    # Order of the gates: question, then menu, then quote, then cart, then order.
    for earlier, later in (("question", "menu_approval"), ("menu_approval", "quote"),
                           ("quote", "cart_approval"), ("cart_approval", "order")):
        assert types.index(earlier) < types.index(later)
    done = events[-1]["data"]
    assert done["status"] == "ordered" and done["order"]["order_id"] and done["asked"] == ["rice"]
    assert done["changed_meals"] == ["dinner-2"]

    # Run 2, same household: the confirmation is remembered, so nothing is asked.
    _, run2 = api("POST", "/api/runs", {"scenario": "memory_demo"})
    _, events2 = play(api, run2["id"], APPROVE)
    assert "question" not in [e["type"] for e in events2]
    assert events2[0]["data"]["memory"] is True and events2[-1]["data"]["asked"] == []

    # The run list carries what the UI compares between runs, and feedback is kept with the run.
    _, listing = api("GET", "/api/runs")
    newest, oldest = listing["runs"][0], listing["runs"][1]
    assert (oldest["questions"], newest["questions"]) == (1, 0) and newest["order_id"]
    assert api("POST", f"/api/runs/{run2['id']}/feedback", {"amount": "plenty"})[0] == 400
    status, saved = api("POST", f"/api/runs/{run2['id']}/feedback", {"amount": "too_much", "note": " carrots "})
    assert status == 200 and saved["feedback"] == {"amount": "too_much", "note": "carrots"}
    assert api("GET", "/api/runs")[1]["runs"][0]["feedback"]["amount"] == "too_much"

    # Forgetting brings the question back.
    assert api("POST", "/api/memory/reset", {})[0] == 200
    _, run3 = api("POST", "/api/runs", {"scenario": "memory_demo"})
    _, events3 = play(api, run3["id"], APPROVE)
    assert "question" in [e["type"] for e in events3]

    # Every confirmed order left a receipt (#26): the lines add up to what was charged,
    # under the cap, and nothing about payment is kept.
    status, money = api("GET", "/api/receipts")
    assert status == 200 and len(money["receipts"]) == 3
    assert {r["run_id"] for r in money["receipts"]} == {run["id"], run2["id"], run3["id"]}
    for receipt in money["receipts"]:
        parts = (receipt["items_cents"] + receipt["fees_cents"] + receipt["tax_cents"] + receipt["tip_cents"]
                 + receipt["weight_reserve_cents"])
        assert parts == receipt["total_cents"] <= receipt["approved_max_cents"] <= receipt["cap_cents"]
        assert receipt["order_id"] and receipt["lines"]
        assert not any(word in json.dumps(receipt).lower() for word in ("card", "payment", "password"))
    assert money["spent_cents"] == sum(r["total_cents"] for r in money["receipts"])
    saved = money["time_saved"]
    assert saved["orders"] == 3 and sum(saved["assumed_per_order"].values()) == 75
    assert saved["estimate_minutes"] == round(75 * 3 - saved["minutes_in_app"])


def test_declining_the_cart_orders_nothing(api):
    _, run = api("POST", "/api/runs", {"scenario": "normal"})
    view, events = play(api, run["id"], APPROVE | {"cart_approval": lambda e: {"approved": False}})
    done = events[-1]["data"]
    assert done["status"] == "needs_choice" and done["order"] is None
    assert "order" not in [e["type"] for e in events]


def test_no_reply_stops_the_run_without_an_order(api):
    _, run = api("POST", "/api/runs", {"scenario": "normal", "wait_seconds": 0.3})
    view, events = play(api, run["id"], {})
    assert events[-1]["data"]["status"] == "needs_choice"
    assert "timeout" in [e["type"] for e in events] and "order" not in [e["type"] for e in events]
    assert view["waiting"] is None


def test_api_refuses_bad_requests(api):
    assert api("POST", "/api/runs", {"scenario": "nope"})[0] == 400
    assert api("POST", "/api/runs", {"store": "live"})[0] == 400
    assert api("GET", "/api/runs/unknown")[0] == 404
    assert api("POST", "/api/runs", {}, {"Origin": "https://evil.example"})[0] == 403
    assert api("POST", "/api/runs", {}, {"Content-Type": "text/plain"})[0] == 415

    _, run = api("POST", "/api/runs", {"scenario": "normal"})
    assert api("POST", "/api/runs", {"scenario": "normal"})[0] == 409  # one run at a time
    deadline = time.monotonic() + 10
    while not api("GET", f"/api/runs/{run['id']}")[1]["waiting"]:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    waiting = api("GET", f"/api/runs/{run['id']}")[1]["waiting"]
    assert api("POST", f"/api/runs/{run['id']}/feedback", {"amount": "just_right"})[0] == 409  # not finished
    assert api("POST", f"/api/runs/{run['id']}/reply", {"reply_to": waiting + 1, "approved": True})[0] == 409
    assert api("POST", f"/api/runs/{run['id']}/reply", {"approved": True})[0] == 400
    assert api("POST", f"/api/runs/{run['id']}/reply", {"reply_to": waiting, "approved": True})[0] == 200
    assert api("POST", f"/api/runs/{run['id']}/reply", {"reply_to": waiting, "approved": True})[0] == 409
    assert api("POST", f"/api/runs/{run['id']}/cancel", {})[0] == 200
    assert api("GET", "/../main.py")[0] == 404


def read_events(directory: Path) -> list[dict]:
    path = directory / "events.jsonl"
    events = []
    for line in path.read_text().splitlines() if path.exists() else []:
        try:
            events.append(json.loads(line))
        except ValueError:  # a line still being written
            break
    return events


class FakeNotteStore:
    """Stands in for shopping.NotteStore: the fixture catalog behind the live store's interface."""

    sessions = []          # one entry per browser session opened
    review_ready = True

    def __init__(self, profile, restrictions, viewer=False):
        self.inner = evals.make_store()
        self.name, self.fulfillment = profile.name, profile.fulfillment
        self.submitted = 0

    def __enter__(self):
        self.session = SimpleNamespace(session_id=f"s{len(self.sessions) + 1}",
                                       status=lambda: SimpleNamespace(viewer_url="https://viewer.example/s"))
        FakeNotteStore.sessions.append(self)
        return self

    def __exit__(self, *exc):
        self.closed = True

    def quote(self, to_buy):
        return self.inner.quote(to_buy)

    def review(self, quote, auth):
        from meal_agent.shopping import ReviewSummary

        return ReviewSummary(ready_to_place=self.review_ready, total_cents=quote.total_cents,
                             payment="Visa ending 4417" if self.review_ready else None,
                             blockers=[] if self.review_ready else ["no payment method selected"])

    def submit(self, quote, auth):
        self.submitted += 1
        return self.inner.submit(quote, auth)


def live_run(tmp_path, monkeypatch, replies, ready=True, profile="profile-1"):
    """Run the interactive task against the fake live store, answering waits from `replies`."""
    from meal_agent import shopping

    monkeypatch.setenv("NOTTE_API_KEY", "dummy")
    monkeypatch.delenv("TRACEROOT_API_KEY", raising=False)
    monkeypatch.delenv("NOTTE_VIEWER", raising=False)
    if profile:
        monkeypatch.setenv("NOTTE_PROFILE_ID", profile)
    else:
        monkeypatch.delenv("NOTTE_PROFILE_ID", raising=False)
    monkeypatch.setattr(shopping, "NotteStore", FakeNotteStore)
    FakeNotteStore.sessions, FakeNotteStore.review_ready = [], ready
    worker = threading.Thread(target=lambda: interactive.run(
        {"scenario": "normal", "store": "live", "wait_seconds": 10}, tmp_path))
    worker.start()
    answered, sent, deadline = set(), [], time.monotonic() + 15
    while worker.is_alive() and time.monotonic() < deadline:
        for event in read_events(tmp_path):
            if event["data"].get("wait") and event["seq"] not in answered and event["type"] in replies:
                answered.add(event["seq"])
                sent.append(json.dumps({"reply_to": event["seq"]} | replies[event["type"]](event)))
                (tmp_path / "replies.jsonl").write_text("\n".join(sent) + "\n")
        time.sleep(0.02)
    worker.join(2)
    assert not worker.is_alive()
    return read_events(tmp_path)


def test_live_run_reviews_the_final_page_then_checks_out_in_a_second_session(tmp_path, monkeypatch):
    events = live_run(tmp_path, monkeypatch, APPROVE)
    types = [e["type"] for e in events]
    # Cart and review in the first browser; approval with no browser open; checkout in a second.
    for earlier, later in (("menu_approval", "browser"), ("browser", "quote"), ("quote", "review"),
                           ("review", "cart_approval"), ("cart_decision", "order")):
        assert types.index(earlier) < types.index(later), (earlier, later)
    assert [e["data"]["step"] for e in events if e["type"] == "browser"] == ["shop", "checkout"]
    shop_session, checkout_session = FakeNotteStore.sessions
    assert shop_session.closed and shop_session.submitted == 0   # the first session never orders
    assert checkout_session.closed and checkout_session.submitted == 1
    done = events[-1]["data"]
    assert done["status"] == "ordered" and done["order"]["order_id"]
    assert done["authorization"]["store"] == "instacart-safeway"


def test_live_run_stops_when_the_final_page_is_not_ready(tmp_path, monkeypatch):
    """No payment method on the account (the state of the real demo account today)."""
    events = live_run(tmp_path, monkeypatch, APPROVE, ready=False)
    types = [e["type"] for e in events]
    assert "review" in types and "cart_approval" not in types and "order" not in types
    assert events[-1]["data"]["status"] == "blocked"
    assert "no payment method selected" in events[-1]["data"]["blocker"]
    assert len(FakeNotteStore.sessions) == 1


def test_live_run_without_a_signed_in_profile_never_asks_for_approval(tmp_path, monkeypatch):
    events = live_run(tmp_path, monkeypatch, APPROVE, profile=None)
    assert "cart_approval" not in [e["type"] for e in events]
    assert events[-1]["data"]["status"] == "blocked" and len(FakeNotteStore.sessions) == 1


def test_live_run_opens_no_browser_if_the_menu_is_declined(tmp_path, monkeypatch):
    events = live_run(tmp_path, monkeypatch, {"menu_approval": lambda e: {"approved": False}})
    assert events[-1]["data"]["status"] == "needs_choice" and FakeNotteStore.sessions == []


def test_live_run_declined_cart_opens_no_checkout_session(tmp_path, monkeypatch):
    events = live_run(tmp_path, monkeypatch, APPROVE | {"cart_approval": lambda e: {"approved": False}})
    assert events[-1]["data"]["status"] == "needs_choice" and "order" not in [e["type"] for e in events]
    assert len(FakeNotteStore.sessions) == 1


# ---- smol transport ----------------------------------------------------------------

class FakeMachine:
    """Stands in for a smol machine: guest paths map into a folder, exec runs locally."""

    id = "fake-machine"

    def __init__(self, root: Path):
        self.root, self.deleted, self.background = root, False, []

    def _path(self, guest_path: str) -> Path:
        return self.root / guest_path.lstrip("/")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        for process in self.background:
            process.kill()
        self.deleted = True

    def write_file(self, path, data, mode=None):
        target = self._path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data.encode() if isinstance(data, str) else data)

    def read_file(self, path):
        return self._path(path).read_bytes()

    def exec(self, command, options=None):
        if command[0] == "mkdir":
            for directory in command[2:]:
                self._path(directory).mkdir(parents=True, exist_ok=True)
        elif options is not None and options.background:
            argv = [sys.executable] + [str(self._path(a)) if a.startswith("/tmp/app") else a for a in command[1:]]
            self.background.append(subprocess.Popen(argv, cwd=self._path(options.workdir),
                                                    stdin=subprocess.DEVNULL))
        return SimpleNamespace(exit_code=0, stdout="pid=1", stderr="")


def test_run_inside_a_smol_machine_uses_only_the_mailbox_files(tmp_path, monkeypatch):
    monkeypatch.setenv("SMOL_CLOUD_TOKEN", "host-only")
    monkeypatch.setenv("NOTTE_API_KEY", "dummy")
    monkeypatch.delenv("TRACEROOT_API_KEY", raising=False)
    guest = FakeMachine(tmp_path / "guest")
    with patch.object(smol.Machine, "create", return_value=guest):
        runs = Runs(tmp_path / "host", local=False)
        assert runs.transport is CloudTransport
        run = runs.start({"scenario": "memory_demo"})
        deadline = time.monotonic() + 30
        while run.state in ("starting", "running") and time.monotonic() < deadline:
            waiting = run.view()["waiting"]
            if waiting:
                event = next(e for e in run.events if e["seq"] == waiting)
                run.reply({"reply_to": waiting} | APPROVE[event["type"]](event))
            time.sleep(0.05)
        runs.shutdown(10)
    assert run.state == "finished", run.error
    assert run.finished_event()["data"]["status"] == "ordered"
    # The worker that ran is the uploaded copy, started from a request file it then deleted.
    assert (guest.root / "tmp/app/meal_agent/interactive.py").exists()
    assert not (guest.root / "tmp/app/request.json").exists()
    # The smol token stays on the host; the machine is deleted; results came home.
    assert guest.deleted
    assert (tmp_path / "host" / run.id / "out" / "run.json").exists()
    assert (tmp_path / "host" / "memory" / "pantry_memory_demo.jsonl").exists()
    for path in (guest.root / "tmp/app").rglob("*"):
        if path.is_file() and path.suffix in (".json", ".jsonl"):
            assert "host-only" not in path.read_text(encoding="utf-8", errors="replace")


def test_reply_outside_a_wait_is_refused(tmp_path):
    runs = Runs(tmp_path, local=True)
    with pytest.raises(BridgeError):
        runs.get("missing")
    assert main.GUEST == "/tmp/app"  # FakeMachine maps this prefix


# ---- Eat tab: cooked meals and ratings (#22) -----------------------------------------


def test_cooking_a_meal_is_recorded_once_and_a_skip_changes_the_next_plan(api, tmp_path):
    _, run = api("POST", "/api/runs", {"scenario": "memory_demo"})
    _, events = play(api, run["id"], APPROVE)
    plan = events[-1]["data"]["plan"]

    status, eat = api("GET", f"/api/runs/{run['id']}/meals")
    assert status == 200 and eat["ordered"] is True
    assert [m["meal_id"] for m in eat["meals"]] == ["dinner-1", "dinner-2"]
    first, second = eat["meals"]
    assert first["recipe_id"] == plan["meals"]["dinner-1"] == "chicken_rice_bowl" and first["cooked"] is None
    # Steps carry the scaled quantities, and nothing is left as a {placeholder}.
    assert first["steps"] and not any("{" in s["text"] for m in eat["meals"] for s in m["steps"])
    assert any(i["text"] in " ".join(s["text"] for s in first["steps"]) for i in first["ingredients"])

    cooked = f"/api/runs/{run['id']}/meals/dinner-2/cooked"
    assert api("POST", cooked, {"ratings": {"p1": "delicious"}})[0] == 400
    assert api("POST", cooked, {"ratings": {"stranger": "loved"}})[0] == 400
    assert api("POST", cooked, {"ratings": {}, "leftovers": "tons"})[0] == 400
    assert api("POST", f"/api/runs/{run['id']}/meals/brunch-9/cooked", {})[0] == 404
    status, saved = api("POST", cooked, {"ratings": {"p1": "loved", "p2": "didnt_try"}, "leftovers": "some",
                                          "again": True, "note": " more salt ", "minutes": 41})
    assert status == 200
    record = saved["cooked"]
    assert record["ratings"] == {"p1": "loved", "p2": "didnt_try"} and record["note"] == "more salt"
    assert (record["planned_minutes"], record["actual_minutes"]) == (second["prep_minutes"], 41)
    assert {u["ingredient"] for u in record["used"]} == {i["ingredient"] for i in second["ingredients"]}
    # The same meal cannot be recorded twice.
    assert api("POST", cooked, {"ratings": {}})[0] == 409
    log = next(tmp_path.glob("guests/*/memory/meals_memory_demo.jsonl")).read_text().splitlines()
    assert len(log) == 1 and json.loads(log[0])["id"] == f"meal:{run['id']}:dinner-2"
    assert api("GET", f"/api/runs/{run['id']}/meals")[1]["meals"][1]["cooked"]["leftovers"] == "some"

    # "Didn't try" is not a dislike: the next plan is ranked as before.
    _, run2 = api("POST", "/api/runs", {"scenario": "memory_demo"})
    _, events2 = play(api, run2["id"], APPROVE)
    assert events2[0]["data"]["last_choice"] == []
    assert events2[-1]["data"]["plan"]["meals"]["dinner-1"] == "chicken_rice_bowl"

    # A skip makes that recipe the last choice: the next week is planned without it, and still ordered.
    assert api("POST", f"/api/runs/{run['id']}/meals/dinner-1/cooked", {"ratings": {"p1": "skip", "p2": "liked"}})[0] == 200
    _, run3 = api("POST", "/api/runs", {"scenario": "memory_demo"})
    _, events3 = play(api, run3["id"], APPROVE)
    (last,) = events3[0]["data"]["last_choice"]
    # Named as the Eat tab names them: P1 until the household has names (#21).
    who = api("GET", f"/api/runs/{run['id']}/meals")[1]["people"]["p1"]
    assert (last["recipe_id"], last["reason"]) == ("chicken_rice_bowl", f"{who} said skip last time")
    done = events3[-1]["data"]
    assert done["status"] == "ordered" and "chicken_rice_bowl" not in done["plan"]["meals"].values()

    # Forgetting clears meal memory too.
    assert api("POST", "/api/memory/reset", {})[0] == 200
    _, run4 = api("POST", "/api/runs", {"scenario": "memory_demo"})
    _, events4 = play(api, run4["id"], APPROVE)
    assert events4[0]["data"]["last_choice"] == []
    assert events4[-1]["data"]["plan"]["meals"]["dinner-1"] == "chicken_rice_bowl"


def test_a_run_that_ordered_nothing_has_nothing_to_cook(api):
    _, run = api("POST", "/api/runs", {"scenario": "memory_demo"})
    declined = APPROVE | {"cart_approval": lambda e: {"approved": False}}
    play(api, run["id"], declined)
    status, eat = api("GET", f"/api/runs/{run['id']}/meals")
    assert status == 200 and eat["ordered"] is False
    assert api("POST", f"/api/runs/{run['id']}/meals/dinner-1/cooked", {"ratings": {}})[0] == 409
    # No order, no receipt.
    assert api("GET", "/api/receipts")[1]["receipts"] == []


def test_a_skipped_recipe_is_still_used_when_nothing_else_fits(tmp_path):
    from ui.meals import Kitchen

    kitchen = Kitchen(tmp_path)
    everything = ("chicken_rice_bowl", "veggie_fried_rice", "lentil_soup")
    for recipe in everything:
        with kitchen.meals_file("normal").open("a") as f:
            f.write(json.dumps({"id": f"meal:r:{recipe}", "recipe_id": recipe, "ratings": {"p1": "skip"}}) + "\n")
    skips = kitchen.skips("normal")
    assert set(skips) == set(everything)
    out = tmp_path / "out"
    out.mkdir()
    interactive.run({"scenario": "normal", "skip_recipes": skips | {"gone_recipe": "x"}, "wait_seconds": 0.2}, out)
    events = read_events(out)
    assert {x["recipe_id"] for x in events[0]["data"]["last_choice"]} == set(everything)
    # Every safe recipe was skipped, yet both dinners are still planned (and never the peanut one).
    planned = next(e for e in events if e["type"] == "plan")["data"]["plan"]["meals"]
    assert len(planned) == 2 and set(planned.values()) <= set(everything)


# ---- price comparison from the app (#25) ----------------------------------------------


def test_comparing_stores_shows_each_total_and_orders_from_the_cheapest(api):
    assert api("POST", "/api/runs", {"scenario": "normal", "store": "corner shop"})[0] == 400
    _, run = api("POST", "/api/runs", {"scenario": "normal", "store": "compare"})
    view, events = play(api, run["id"], APPROVE)
    types = [e["type"] for e in events]
    assert view["state"] == "finished" and types.index("comparison") < types.index("quote") < types.index("cart_approval")
    compared = next(e for e in events if e["type"] == "comparison")["data"]
    assert [o["store"] for o in compared["options"]] == ["fixture-grocer", "corner-market"]
    cheapest, other = compared["options"]
    assert cheapest["total_cents"] < other["total_cents"] and other["items_cents"] < cheapest["items_cents"]
    assert compared["saving_cents"] == other["total_cents"] - cheapest["total_cents"] > 0
    done = events[-1]["data"]
    assert done["status"] == "ordered" and done["authorization"]["store"] == "fixture-grocer"
    assert done["order"]["total_cents"] == cheapest["total_cents"]

    # Out of stock at the first store: the second has everything, so nothing is replanned.
    _, run2 = api("POST", "/api/runs", {"scenario": "out_of_stock", "store": "compare"})
    _, events2 = play(api, run2["id"], APPROVE)
    done2 = events2[-1]["data"]
    compared2 = next(e for e in events2 if e["type"] == "comparison")["data"]
    assert compared2["reason"] == "the only store with everything on the list" and compared2["saving_cents"] is None
    assert (done2["status"], done2["authorization"]["store"], done2["changed_meals"]) == ("ordered", "corner-market", [])


# ---- the household and cap set up in the app (#32) --------------------------------------


def test_a_saved_household_and_cap_are_what_the_next_run_plans_for(api):
    _, view = api("GET", "/api/household")
    assert view["saved"] is False and [p["name"] for p in view["household"]["people"]] == ["Sam", "Jo"]
    people = view["household"]["people"] + [
        {"name": "Ada", "kind": "Kid", "portions": 0.5, "strict_restrictions": "Tree nuts, dairy", "likes": "Rice"},
        {"name": "Biscuit", "is_pet": True, "kind": "Dog"},
    ]
    assert api("POST", "/api/household", {"people": people, "cap_cents": 100})[0] == 400       # cap too low
    assert api("POST", "/api/household", {"people": [{"name": " "}], "cap_cents": 5000})[0] == 400  # no name
    assert api("POST", "/api/household", {"people": [{"name": "Rex", "is_pet": True}], "cap_cents": 5000})[0] == 400
    status, saved = api("POST", "/api/household", {"people": people, "cap_cents": 6000})
    assert status == 200 and saved["saved"] is True and saved["cap_cents"] == 6000
    ada = saved["household"]["people"][2]
    assert (ada["id"], ada["strict_restrictions"], ada["likes"], ada["portions"]) == ("p3", ["tree_nut", "dairy"], ["rice"], 0.5)
    # Jo's peanut rule came through the edit untouched.
    assert saved["household"]["people"][1]["strict_restrictions"] == ["peanut"]

    _, config = api("GET", "/api/config")
    assert config["cap_cents"] == 6000 and [p["id"] for p in config["household"]["people"]] == ["p1", "p2", "p3"]

    _, run = api("POST", "/api/runs", {"scenario": "normal"})
    _, events = play(api, run["id"], APPROVE)
    started, done = events[0]["data"], events[-1]["data"]
    assert started["scope"]["cap_cents"] == 6000
    assert [p["name"] for p in started["household"]["people"]] == ["Sam", "Jo", "Ada"]  # the dog is not planned for
    assert all(m["eaters"] == ["p1", "p2", "p3"] for m in started["scope"]["meals"])
    assert set(done["plan"]["servings"].values()) == {2.5}
    assert "peanut_noodles" not in done["plan"]["meals"].values()
    assert done["status"] == "ordered" and done["authorization"]["max_charge_cents"] <= 6000
    _, eat = api("GET", f"/api/runs/{run['id']}/meals")
    assert eat["people"] == {"p1": "Sam", "p2": "Jo", "p3": "Ada"}

    # Back to the demo household.
    status, view = api("POST", "/api/household", {"reset": True})
    assert status == 200 and view["saved"] is False and api("GET", "/api/config")[1]["cap_cents"] == 3000


# ---- connecting a real store from the app (#32) -----------------------------------------


class FakeNotteSession:
    session_id = "sess-1"
    seen = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        FakeNotteSession.closed = True

    def execute(self, **step):
        FakeNotteSession.went_to = step["url"]

    def debug_info(self):
        return SimpleNamespace(debug_url=f"https://private.example/{self.session_id}")

    def status(self):
        return SimpleNamespace(viewer_url="https://viewer.example/sess-1")

    def scrape(self, response_format, instructions):
        FakeNotteSession.seen += 1
        return response_format(signed_in=FakeNotteSession.seen >= 2, address_or_zip="94103")


class FakeNotteClient:
    def __init__(self, **kwargs):
        self.profiles = SimpleNamespace(create=lambda name: SimpleNamespace(profile_id="prof-123"))

    def Session(self, **options):
        FakeNotteSession.options = options
        return FakeNotteSession()


def test_store_sign_in_from_the_app_saves_only_a_profile_reference(api, tmp_path, monkeypatch):
    import notte_sdk

    from ui import connect

    monkeypatch.delenv("NOTTE_API_KEY", raising=False)
    monkeypatch.delenv("NOTTE_PROFILE_ID", raising=False)
    assert api("GET", "/api/store")[1] | {} == {"state": "idle", "ready": False, "signed_in": False, "store": None,
                                                "address": None, "connected_at": None}
    assert api("POST", "/api/store/connect", {})[0] == 409  # no Notte key: says so, opens nothing

    monkeypatch.setenv("NOTTE_API_KEY", "test-key")
    monkeypatch.setattr(notte_sdk, "NotteClient", FakeNotteClient)
    monkeypatch.setattr(connect, "POLL_SECONDS", 0.05)
    monkeypatch.setattr(connect, "SETTLE_SECONDS", 0.05)
    FakeNotteSession.seen = 0
    assert api("POST", "/api/store/connect", {"store": "corner shop"})[0] == 400
    status, link = api("POST", "/api/store/connect", {"store": "instacart-safeway"})
    assert status == 200 and link["state"] in ("opening", "waiting")
    deadline = time.monotonic() + 10
    while api("GET", "/api/store")[1]["state"] != "connected" and time.monotonic() < deadline:
        time.sleep(0.05)
    _, link = api("GET", "/api/store")
    assert (link["state"], link["signed_in"], link["address"], link["store"]) == ("connected", True, "94103", "instacart-safeway")
    assert FakeNotteSession.closed and "viewer_url" not in link
    assert FakeNotteSession.went_to.startswith("https://www.instacart.com/")
    assert FakeNotteSession.options["profile"] == {"id": "prof-123", "persist": True}
    store_path, = tmp_path.glob("guests/*/memory/store.json")
    saved = json.loads(store_path.read_text())
    assert set(saved) == {"profile_id", "store", "address", "at"} and saved["profile_id"] == "prof-123"
    assert api("GET", "/api/config")[1]["live"]["signed_in"] is True

    _, link = api("POST", "/api/store/disconnect", {})
    assert link["signed_in"] is False and not store_path.exists()


# ---- add a meal, use what we have (#31 level 2) ------------------------------------------


def test_asking_for_a_meal_puts_it_first_in_the_next_plan_but_never_past_a_strict_rule(api):
    _, found = api("GET", "/api/ideas?q=something+with+lentils&scenario=normal")
    card = found["match"]
    assert card["recipe_id"] == "lentil_soup" and card["can_plan"] and card["for"] == ["Sam", "Jo"]
    assert card["to_buy"] and card["estimate_cents"] > 0 and not card["not_for"]
    assert api("GET", "/api/ideas?q=tacos+friday&scenario=normal")[1]["match"] is None  # unknown dish: says so

    # The peanut dish is shown honestly and cannot be added: Jo can't have it.
    _, peanut = api("GET", "/api/ideas?q=peanut+noodles&scenario=normal")
    assert peanut["match"]["not_for"] == {"Jo": ["peanut"]} and peanut["match"]["can_plan"] is False
    assert api("POST", "/api/ideas/want", {"scenario": "normal", "recipe_id": "peanut_noodles"})[0] == 409
    assert api("POST", "/api/ideas/want", {"scenario": "normal", "recipe_id": "moon_cheese"})[0] == 404

    # Without the ask, the normal week has no lentil soup. With it, it does, and it still orders.
    _, before = api("POST", "/api/runs", {"scenario": "normal"})
    _, events = play(api, before["id"], APPROVE)
    assert "lentil_soup" not in events[-1]["data"]["plan"]["meals"].values()
    assert api("POST", "/api/ideas/want", {"scenario": "normal", "recipe_id": "lentil_soup"})[1]["wants"] == ["lentil_soup"]
    _, run = api("POST", "/api/runs", {"scenario": "normal"})
    _, events = play(api, run["id"], APPROVE)
    assert [w["recipe_id"] for w in events[0]["data"]["wanted"]] == ["lentil_soup"]
    done = events[-1]["data"]
    assert done["status"] == "ordered" and "lentil_soup" in done["plan"]["meals"].values()
    # Served: the ask is not repeated next week.
    assert api("GET", "/api/ideas?q=lentil&scenario=normal")[1]["wants"] == []

    # Use what we have: every plannable recipe, fewest things to buy first.
    _, pantry = api("GET", "/api/ideas/pantry?scenario=normal")
    counts = [len(i["to_buy"]) for i in pantry["ideas"]]
    assert counts == sorted(counts) and "peanut_noodles" not in [i["recipe_id"] for i in pantry["ideas"]]


# ---- one Notte browser profile, and so one browser session, per signed-in user -----------


class HeldTransport:
    """Records the request a run would send to its worker, and holds the run open."""
    poll_seconds = 0.02
    seen: list = []

    def __init__(self, directory):
        self.stop = False

    def start(self, request, note):
        self.request = request
        HeldTransport.seen.append(request)

    def read_events(self):
        return ""

    def write_replies(self, text):
        pass

    def exited(self):
        return "stopped" if self.stop else None

    def close(self):
        pass


def test_each_signed_in_user_shops_in_their_own_notte_profile_at_the_same_time(tmp_path, monkeypatch):
    monkeypatch.setenv("NOTTE_API_KEY", "test-key")
    monkeypatch.setenv("NOTTE_PROFILE_ID", "host-profile")
    monkeypatch.setenv("NOTTE_VAULT_ID", "host-vault")
    HeldTransport.seen = []
    users = {}
    for name in ("ana", "ben", "cy"):
        users[name] = Runs(tmp_path / "accounts" / name, local=True, transport=HeldTransport)
    for name in ("ana", "ben"):  # cy never connected a store
        link = users[name].link
        link.path.parent.mkdir(parents=True)
        link.path.write_text(json.dumps({"profile_id": f"profile-{name}", "store": "instacart-safeway", "address": None, "at": "now"}))

    live = {"scenario": "normal", "store": "live", "live_store": "instacart-safeway"}
    started = {name: runs.start(live) for name, runs in users.items()}  # three people, all at once: nobody is refused
    deadline = time.monotonic() + 5
    while len(HeldTransport.seen) < 3 and time.monotonic() < deadline:
        time.sleep(0.02)
    sent = [request["env"] for request in HeldTransport.seen]
    assert sorted(env["NOTTE_PROFILE_ID"] for env in sent) == ["", "profile-ana", "profile-ben"]
    # Nobody rides on the host's signed-in store account or its vault, and nobody on a neighbour's.
    assert all(env["NOTTE_VAULT_ID"] == "" and env["NOTTE_PROFILE_ID"] != "host-profile" for env in sent)
    # One run at a time is per person, not for the whole app.
    with pytest.raises(BridgeError):
        users["ana"].start(live)
    for runs in users.values():
        for run in runs.runs.values():
            run.transport.stop = True
        runs.shutdown(2)
    assert all(run.id for run in started.values())


@pytest.mark.parametrize("local", [True, False])
def test_private_notte_sessions_across_guests_and_accounts(tmp_path, monkeypatch, local):
    """Run the HTTP bridge with real cookies, controlled Notte sessions and held workers."""
    import itertools

    import notte_sdk
    import requests

    from ui import auth, connect

    monkeypatch.setenv("NOTTE_API_KEY", "test-key")
    monkeypatch.setenv("NOTTE_PROFILE_ID", "host-profile")
    monkeypatch.setenv("NOTTE_VAULT_ID", "host-vault")
    monkeypatch.setenv("NOTTE_VIEWER", "1")
    monkeypatch.setenv("SESSION_SECRET", "x" * 48)
    monkeypatch.delenv("DATABASE_URL", raising=False)  # Legacy local store without Neon
    monkeypatch.setattr(auth, "authenticate", lambda email, *a, **kw: {"account": "a" * 64, "email": email})
    monkeypatch.setattr(auth, "save_google_user", lambda *args: None)
    monkeypatch.setattr(connect, "POLL_SECONDS", 0.02)
    monkeypatch.setattr(connect, "SETTLE_SECONDS", 0)
    ids = itertools.count()
    connected = threading.Event()

    class Session(FakeNotteSession):
        def scrape(self, response_format, instructions):
            return response_format(signed_in=connected.is_set(), address_or_zip=self.session_id)

    class Client:
        def __init__(self, **kwargs):
            self.profiles = SimpleNamespace(create=lambda name: SimpleNamespace(profile_id=f"profile-{next(ids)}"))

        def Session(self, profile, open_viewer, **kwargs):
            assert profile["persist"] and not open_viewer
            session = Session()
            session.session_id = profile["id"]
            return session

    monkeypatch.setattr(notte_sdk, "NotteClient", Client)
    HeldTransport.seen = []
    server = make_server("127.0.0.1", 0, tmp_path, local=local, transport=HeldTransport)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{server.server_port}"
    base = origin + "/api/"
    users = [requests.Session() for _ in range(4)]

    def wait_for_state(user, state):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            link = user.get(base + "store", timeout=3).json()
            if link["state"] == state:
                return link
            time.sleep(0.02)
        pytest.fail(f"expected {state}, got {link}")

    try:
        for user in users:
            user.headers["Origin"] = origin
        guest, other, google, email = users
        initial = [user.get(base + "auth/me").json() for user in users]
        assert len({item["guest_account"] for item in initial}) == 4
        monkeypatch.setattr(auth, "verify_oauth2_token", lambda *args: {"sub": "123", "nonce": initial[2]["nonce"]})
        assert google.post(base + "auth/google", json={"credential": "test"}).ok
        assert email.post(base + "auth/login", json={"email": "demo@example.org"}).ok
        for user in users:
            assert not user.get(base + "config").json()["live"]["signed_in"]
            assert user.post(base + "store/connect", json={}).ok
        links = [wait_for_state(user, "waiting") for user in users]
        assert len({link["viewer_url"] for link in links}) == 4
        for user, link in zip(users, links):
            assert user.get(base + "store").json()["viewer_url"] == link["viewer_url"]
        assert other.post(base + "store/cancel", json={}, headers={
            "X-Sous-Account": initial[0]["guest_account"]}).status_code == 401
        connected.set()
        profiles_by_run = {}
        for user, link in zip(users, links):
            assert wait_for_state(user, "connected")["address"] == link["session_id"]
            response = user.post(base + "runs", json={"store": "live"})
            assert response.status_code == 201
            run_id = response.json()["id"]
            profiles_by_run[run_id] = link["session_id"]
            assert all(peer.get(base + "runs/" + run_id).status_code == 404 for peer in users if peer != user)
        deadline = time.monotonic() + 5
        while len(HeldTransport.seen) < 4 and time.monotonic() < deadline:
            time.sleep(0.02)
        envs = [request["env"] for request in HeldTransport.seen]
        assert sorted(env["NOTTE_PROFILE_ID"] for env in envs) == sorted(link["session_id"] for link in links)
        assert all(not env["NOTTE_VAULT_ID"] and not env["NOTTE_VIEWER"] for env in envs)
        for runs in server.RequestHandlerClass.account_runs.values():
            run, = runs.runs.values()
            assert run.transport.request["env"]["NOTTE_PROFILE_ID"] == profiles_by_run[run.id]
        assert guest.post(base + "store/disconnect", json={}).ok
        assert not guest.get(base + "store").json()["signed_in"]
        assert other.get(base + "store").json()["signed_in"]
        assert email.post(base + "auth/logout", json={}).ok
        assert not email.get(base + "store").json()["signed_in"]
        assert email.get(base + "auth/me").json()["guest_account"] != initial[3]["guest_account"]
        other.cookies.clear()
        other.cookies.set(auth.GUEST, initial[0]["guest_account"])
        assert not other.get(base + "store").json()["signed_in"]
        assert other.get(base + "runs").json()["runs"] == []
    finally:
        server.shutdown()
        for runs in server.RequestHandlerClass.account_runs.values():
            runs.link.cancel()
            for run in runs.runs.values():
                run.transport.stop = True
            runs.shutdown(2)
        server.server_close()
        for user in users:
            user.close()


# ---- OpenAI behind the chat box (ui/llm.py) ----------------------------------------------


class FakeOpenAI:
    """Stands in for api.openai.com: records the request, answers with the given content."""

    def __init__(self, content):
        self.content, self.requests = content, []

    def __call__(self, request, timeout=None):
        import io

        self.requests.append(request)
        if isinstance(self.content, Exception):
            raise self.content
        return io.BytesIO(json.dumps({"choices": [{"message": {"content": self.content}}]}).encode())


def test_without_a_key_the_chat_box_matches_words_and_calls_nobody(api, monkeypatch):
    from ui import llm

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    fake = FakeOpenAI("{}")
    monkeypatch.setattr(llm.urllib.request, "urlopen", fake)
    _, found = api("GET", "/api/ideas?q=something+with+lentils&scenario=normal")
    assert found["match"]["recipe_id"] == "lentil_soup" and found["llm"] is None and found["intent"] is None
    assert fake.requests == [] and api("GET", "/api/config")[1]["llm"] is False


def test_with_a_key_openai_reads_the_message_but_the_rules_stay_in_code(api, monkeypatch):
    from ui import llm

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-real")
    monkeypatch.setenv("OPENAI_MODEL", "test-model")
    fake = FakeOpenAI(json.dumps({"intent": "add_meal", "recipe_id": "lentil_soup", "reply": "Soup weather! Here is what it takes."}))
    monkeypatch.setattr(llm.urllib.request, "urlopen", fake)

    # No word in the message matches a recipe: the model made the link, the card is ours.
    status, found = api("GET", "/api/ideas?q=it+is+freezing+I+want+something+cosy&scenario=normal")
    assert status == 200 and found["match"]["recipe_id"] == "lentil_soup"
    assert found["reply"].startswith("Soup weather") and found["llm"] == "test-model" and found["intent"] == "add_meal"
    assert "sk-test-not-real" not in json.dumps(found)  # the key never reaches the browser
    assert "sk-test-not-real" not in json.dumps(api("GET", "/api/config")[1]) and api("GET", "/api/config")[1]["llm"] is True

    sent = fake.requests[0]
    assert sent.full_url == llm.URL and sent.get_header("Authorization") == "Bearer sk-test-not-real"
    body = json.loads(sent.data)
    assert body["model"] == "test-model" and "cosy" in body["messages"][1]["content"]
    assert "Sam" not in sent.data.decode() and "Jo" not in json.dumps(body["messages"][0])  # no household sent

    # The model picking a recipe does not make it safe: the card still refuses it for Jo.
    fake.content = json.dumps({"intent": "add_meal", "recipe_id": "peanut_noodles", "reply": "Noodles it is."})
    _, peanut = api("GET", "/api/ideas?q=noodles&scenario=normal")
    assert peanut["match"]["can_plan"] is False and "Jo" in peanut["match"]["not_for"]
    assert api("POST", "/api/ideas/want", {"scenario": "normal", "recipe_id": "peanut_noodles"})[0] == 409

    # A recipe the model made up is dropped; intents pass through.
    fake.content = json.dumps({"intent": "add_meal", "recipe_id": "moon_cheese", "reply": "I can't make that yet."})
    assert api("GET", "/api/ideas?q=moon+cheese&scenario=normal")[1]["match"] is None
    fake.content = json.dumps({"intent": "plan_week", "recipe_id": None, "reply": "On it."})
    assert api("GET", "/api/ideas?q=sort+out+food+for+us&scenario=normal")[1]["intent"] == "plan_week"


def test_if_openai_fails_or_talks_nonsense_the_chat_box_still_answers(api, monkeypatch):
    import urllib.error

    from ui import llm

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-real")
    for broken in (urllib.error.URLError("down"), TimeoutError(), "not json", json.dumps({"intent": "buy_everything"}), json.dumps([1])):
        monkeypatch.setattr(llm.urllib.request, "urlopen", FakeOpenAI(broken))
        status, found = api("GET", "/api/ideas?q=something+with+lentils&scenario=normal")
        assert status == 200 and found["match"]["recipe_id"] == "lentil_soup" and found["llm"] is None


# ---- report card beside the app (ui/report.py) -------------------------------------------


def test_the_report_card_states_only_what_is_true_on_this_server(api, monkeypatch):
    for key in ("TRACEROOT_API_KEY", "NOTTE_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    status, card = api("GET", "/api/report?fresh=1")
    assert status == 200
    evals_ = card["evals"]
    assert (evals_["before_passed"], evals_["after_passed"], evals_["total"]) == (1, 4, 4)
    assert evals_["repeat_questions"] == {"memory off": 1, "memory on": 0}
    assert evals_["cap_violations"] == 0 and (evals_["restriction_before"], evals_["restriction_after"]) == (1, 0)
    assert evals_["trace_ids"] == []  # no key, so no trace is claimed
    stack = card["stack"]
    assert stack["traceroot"] is False and stack["traceroot_url"] is None and stack["notte"] is False
    assert stack["openai"] is False and card["real_orders"] == []  # nothing real is claimed either
    assert card["cap_cents"] == api("GET", "/api/config")[1]["cap_cents"]


def test_openai_can_write_a_new_recipe_and_the_code_still_decides_what_is_safe(api, monkeypatch):
    from ui import llm

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-real")
    steps = [{"title": "Scramble", "text": "Scramble the eggs and set aside.", "minutes": 3},
             {"title": "Fry", "text": "Fry the rice with the peas, then fold the eggs back in.", "minutes": 8}]

    def written(name, ingredients, contains=()):
        return json.dumps({"intent": "add_meal", "recipe_id": None, "reply": "Here is one I wrote for you.", "recipe": {
            "name": name, "kind": "dinner", "servings": 2, "prep_minutes": 20, "tags": ["rice"], "contains": list(contains),
            "ingredients": [{"ingredient": i, "quantity": q, "unit": u} for i, q, u in ingredients], "steps": steps}})

    fake = FakeOpenAI(written("Egg fried rice", [("rice", 0.5, "cup"), ("eggs", 2, "each"), ("peas", 1, "cup"), ("soy_sauce", 1, "tbsp")]))
    monkeypatch.setattr(llm.urllib.request, "urlopen", fake)
    _, found = api("GET", "/api/ideas?q=quick+fried+rice+with+egg&scenario=normal")
    card = found["match"]
    assert card["generated"] is True and card["recipe_id"] == "new_egg_fried_rice" and card["can_plan"] is True
    assert len(card["steps"]) == 2 and "2 eggs" in card["ingredients"]
    assert {"egg", "soy", "gluten"} <= set(card["contains"])  # the model declared none; the code found them
    system = json.loads(fake.requests[0].data)["messages"][0]["content"]
    assert '"peanut"' in system.split("AVOID:")[1].split("\n")[0]  # the rule is sent, the person's name is not
    assert "Jo" not in system and "Sam" not in system

    # Adding it keeps the recipe, puts it first in line, and the next plan uses it.
    status, added = api("POST", "/api/ideas/want", {"scenario": "normal", "recipe_id": card["recipe_id"], "recipe": card["recipe"]})
    assert status == 200 and added["wants"] == ["new_egg_fried_rice"] and added["name"] == "Egg fried rice"
    _, run = api("POST", "/api/runs", {"scenario": "normal"})
    for _ in range(200):
        _, view = api("GET", f"/api/runs/{run['id']}")
        started = next((e for e in view["events"] if e["type"] == "started"), None)
        if started:
            break
        time.sleep(0.05)
    assert [w["recipe_id"] for w in started["data"]["wanted"]] == ["new_egg_fried_rice"]
    api("POST", f"/api/runs/{run['id']}/cancel", {})

    # Peanuts the model did not declare are still caught, and the recipe is refused for Jo.
    fake.content = written("Satay rice", [("rice", 0.5, "cup"), ("chicken", 1, "lb"), ("crushed_peanuts", 0.25, "cup")])
    _, satay = api("GET", "/api/ideas?q=satay&scenario=normal")
    assert "peanut" in satay["match"]["contains"] and "Jo" in satay["match"]["not_for"]
    assert api("POST", "/api/ideas/want", {"scenario": "normal", "recipe": satay["match"]["recipe"]})[0] == 409

    # Something the practice store does not carry can be cooked from, not shopped.
    fake.content = written("Chicken tacos", [("chicken", 1, "lb"), ("corn_tortillas", 6, "each"), ("onion", 1, "each")])
    _, tacos = api("GET", "/api/ideas?q=tacos&scenario=normal")
    assert tacos["match"]["generated"] and tacos["match"]["can_plan"] is False and "corn_tortillas" in tacos["match"]["unavailable"]

    # A malformed recipe is dropped rather than shown.
    fake.content = json.dumps({"intent": "add_meal", "recipe_id": None, "reply": "Hmm.", "recipe": {"name": "Soup", "ingredients": "water"}})
    assert api("GET", "/api/ideas?q=moon+cheese&scenario=normal")[1]["match"] is None


def test_a_planned_meal_opens_to_its_recipe_and_a_note_on_why_it_was_chosen(api, monkeypatch):
    from ui import llm

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    _, run = api("POST", "/api/runs", {"scenario": "normal"})
    for _ in range(300):
        _, view = api("GET", f"/api/runs/{run['id']}")
        waiting = next((e for e in view["events"] if e["seq"] == view["waiting"]), None)
        if waiting and waiting["type"] == "menu_approval":
            break
        if waiting:
            api("POST", f"/api/runs/{run['id']}/reply", {"reply_to": waiting["seq"], "quantity": 1})
        time.sleep(0.05)
    plan = [e["data"]["plan"] for e in view["events"] if e["type"] == "plan"][-1]
    meal = next(iter(plan["meals"]))

    status, recipe = api("GET", f"/api/runs/{run['id']}/recipe?meal={meal}")
    assert status == 200 and recipe["recipe_id"] == plan["meals"][meal]
    assert recipe["ingredients"] and recipe["steps"] and recipe["written_by"] is None
    assert "Jo" in recipe["why"] and "peanut" in recipe["why"] and "minutes" in recipe["why"]  # from facts, by name

    # With a key, OpenAI words it. People go out as tokens and their names come back in here.
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-real")
    fake = FakeOpenAI(json.dumps({"note": "{p1} gets the rice they love and {p2} can relax: no peanuts anywhere."}))
    monkeypatch.setattr(llm.urllib.request, "urlopen", fake)
    _, warm = api("GET", f"/api/runs/{run['id']}/recipe?meal={meal}&warm=1")
    assert warm["why"] == "Sam gets the rice they love and Jo can relax: no peanuts anywhere." and warm["written_by"]
    sent = fake.requests[0].data.decode()
    assert "{p1}" in sent and "Sam" not in sent and "Jo" not in json.loads(sent)["messages"][1]["content"]

    # If the model fails, or invents a person, the plain note stands.
    for broken in (TimeoutError(), json.dumps({"note": "{p9} will love it."}), "nonsense"):
        monkeypatch.setattr(llm.urllib.request, "urlopen", FakeOpenAI(broken))
        _, kept = api("GET", f"/api/runs/{run['id']}/recipe?meal={meal}&warm=1")
        assert kept["written_by"] is None and "Jo" in kept["why"]
    assert api("GET", f"/api/runs/{run['id']}/recipe?meal=brunch-9")[0] == 404
    api("POST", f"/api/runs/{run['id']}/cancel", {})


def test_the_hosted_report_card_counts_smol_and_notte_when_real_shopping_is_set_up(tmp_path, monkeypatch):
    from ui import report
    from ui.hosted import DemoRuns

    runs = DemoRuns(tmp_path, local=True)
    for key in ("DATABASE_URL", "NOTTE_API_KEY", "SMOL_CLOUD_TOKEN", "TRACEROOT_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    off = report.card(runs, 3000)
    assert off["shopping"] is None and off["stack"]["smol"] is False and off["stack"]["notte"] is False

    # Real shopping set up: jobs run in a smol cloud machine and drive a Notte browser.
    monkeypatch.setattr(report, "shopping", lambda: {"cloud_worker": True, "jobs": 3, "complete": 2, "machines": 3,
                                                     "last_machine": "m-abc123", "connected": 1})
    on = report.card(runs, 3000)
    assert on["stack"]["smol"] is True and on["stack"]["notte"] is True and on["shopping"]["complete"] == 2
    assert set(on["shopping"]) == {"cloud_worker", "jobs", "complete", "machines", "last_machine", "connected"}  # counts only
    # Without the smol token the worker cannot launch, so smol is not claimed.
    monkeypatch.setattr(report, "shopping", lambda: {"cloud_worker": False, "jobs": 0})
    assert report.card(runs, 3000)["stack"]["smol"] is False


def test_sous_chats_while_she_shops_and_draws_known_recipes_only(api, monkeypatch):
    from ui import extras, llm

    extras._chatter.clear(), extras._pictures.clear()
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    _, plain = api("GET", "/api/chatter?items=broccoli,soy_sauce")
    assert plain["items"]["soy_sauce"] == {"line": "Finding soy sauce for you.", "topic": None, "more": None}
    assert api("GET", "/api/recipe-image?name=Chicken+rice+bowl")[1] == {"image": None}  # no key, no picture

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-real")
    fake = FakeOpenAI(json.dumps({"items": {"broccoli": {"line": "Finding some broccoli, lovely and green and full of vitamin C.",
                                                           "topic": "vitamin C", "more": "Vitamin C is a vitamin found in many vegetables."}}}))
    monkeypatch.setattr(extras.urllib.request, "urlopen", fake)
    _, warm = api("GET", "/api/chatter?items=broccoli,lentils")
    assert warm["items"]["broccoli"]["topic"] == "vitamin C" and warm["items"]["lentils"]["line"] == "Finding lentils for you."
    assert "Sam" not in fake.requests[0].data.decode() and len(fake.requests) == 1

    class Picture:
        def __call__(self, request, timeout=None):
            import io

            self.sent = json.loads(request.data)
            return io.BytesIO(json.dumps({"data": [{"b64_json": "QUJD"}]}).encode())

    drawn = Picture()
    monkeypatch.setattr(extras.urllib.request, "urlopen", drawn)
    _, pic = api("GET", "/api/recipe-image?name=Chicken+rice+bowl")
    assert pic["image"] == "data:image/jpeg;base64,QUJD" and "Chicken rice bowl" in drawn.sent["prompt"]
    assert api("GET", "/api/recipe-image?name=anything+I+type")[0] == 404  # not an open prompt box
    extras._chatter.clear(), extras._pictures.clear()


def test_the_approved_list_can_be_handed_to_instacarts_own_page(api, monkeypatch):
    from ui import instacart_link

    instacart_link._links.clear()
    monkeypatch.delenv("INSTACART_API_KEY", raising=False)
    assert api("GET", "/api/config")[1]["instacart_link"] is False
    _, run = api("POST", "/api/runs", {"scenario": "normal"})
    for _ in range(300):
        _, view = api("GET", f"/api/runs/{run['id']}")
        waiting = next((e for e in view["events"] if e["seq"] == view["waiting"]), None)
        if waiting and waiting["type"] == "menu_approval":
            break
        if waiting:
            api("POST", f"/api/runs/{run['id']}/reply", {"reply_to": waiting["seq"], "quantity": 1})
        time.sleep(0.05)
    assert api("GET", f"/api/runs/{run['id']}/instacart-link")[0] == 404  # no key: not offered

    sent = []

    def instacart(request, timeout=None):
        import io

        sent.append(request)
        return io.BytesIO(json.dumps({"products_link_url": "https://www.instacart.com/store/shopping_lists/abc"}).encode())

    monkeypatch.setenv("INSTACART_API_KEY", "ic-test-not-real")
    monkeypatch.setattr(instacart_link.urllib.request, "urlopen", instacart)
    assert api("GET", "/api/config")[1]["instacart_link"] is True
    assert api("GET", f"/api/runs/{run['id']}/instacart-link")[0] == 409 and not sent  # menu not approved yet

    api("POST", f"/api/runs/{run['id']}/reply", {"reply_to": waiting["seq"], "approved": True})
    for _ in range(100):
        _, view = api("GET", f"/api/runs/{run['id']}")
        if any(e["type"] == "menu_decision" for e in view["events"]):
            break
        time.sleep(0.05)
    status, handed = api("GET", f"/api/runs/{run['id']}/instacart-link")
    assert status == 200 and handed["url"].startswith("https://www.instacart.com/") and handed["items"] >= 1
    request = sent[0]
    assert request.full_url == "https://connect.instacart.com/idp/v1/products/products_link"
    assert request.get_header("Authorization") == "Bearer ic-test-not-real"
    body = json.loads(request.data)
    assert body["link_type"] == "shopping_list" and len(body["line_items"]) == handed["items"]
    assert "Sam" not in request.data.decode() and "Jo" not in json.dumps(body["line_items"])  # only the list goes
    for item in body["line_items"]:
        measure = item["line_item_measurements"][0]
        assert "_" not in item["name"] and measure["quantity"] > 0
        if measure["unit"] in instacart_link.WHOLE:
            assert measure["quantity"] == int(measure["quantity"])  # whole things are rounded up
    api("GET", f"/api/runs/{run['id']}/instacart-link")
    assert len(sent) == 1  # the same list reuses its link
    assert "ic-test-not-real" not in json.dumps(handed)
    api("POST", f"/api/runs/{run['id']}/cancel", {})
    instacart_link._links.clear()


def test_instacart_list_lines_use_units_instacart_knows():
    from ui import instacart_link

    assert instacart_link.line({"ingredient": "soy_sauce", "quantity": 1.5, "unit": "tbsp"}) == {
        "name": "soy sauce", "line_item_measurements": [{"quantity": 1.5, "unit": "tablespoon"}]}
    assert instacart_link.line({"ingredient": "eggs", "quantity": 2.25, "unit": "each"})["line_item_measurements"] == [
        {"quantity": 3.0, "unit": "each"}]
    assert instacart_link.line({"ingredient": "chicken", "quantity": 0.75, "unit": "lb"})["line_item_measurements"][0]["unit"] == "pound"
