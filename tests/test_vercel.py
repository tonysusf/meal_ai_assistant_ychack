"""Exercise the WSGI app with a fresh request environment each time."""
import io
import json

import pytest

from app import app


@pytest.fixture
def request_app(monkeypatch):
    monkeypatch.delenv("TRACEROOT_API_KEY", raising=False)
    cookie = ""

    def call(url, body=None, status=200, fresh=False, origin="https://demo.test"):
        nonlocal cookie
        path, _, query = url.partition("?")
        data = json.dumps(body).encode() if body is not None else b""
        env = {"REQUEST_METHOD": "GET" if body is None else "POST", "PATH_INFO": path,
               "QUERY_STRING": query, "wsgi.input": io.BytesIO(data),
               "CONTENT_TYPE": "application/json", "CONTENT_LENGTH": str(len(data)),
               "HTTP_HOST": "demo.test", "HTTP_ORIGIN": origin, "HTTP_COOKIE": "" if fresh else cookie}

        def respond(code, headers):
            nonlocal cookie
            assert int(code.split()[0]) == status
            if "Set-Cookie" in dict(headers):
                cookie = dict(headers)["Set-Cookie"].split(";")[0]

        result = b"".join(app(env, respond))
        return json.loads(result) if path.startswith("/api/") else result
    return call


def test_hosted_routes(request_app, monkeypatch):
    monkeypatch.setenv("NOTTE_API_KEY", "dummy")
    assert b"/app.js" in request_app("/")
    assert b"import" in request_app("/app.js")
    request_app("/../main.py", status=404)
    config = request_app("/api/config")
    assert config["mode"] == "vercel" and not config["live"]["ready"]
    assert request_app("/api/household")["household"]["people"]
    request_app("/api/runs", {"store": "live"}, status=403)
    request_app("/api/runs", {}, status=403, origin="https://other.test")


def test_hosted_demo_survives_new_instances(request_app):
    run = request_app("/api/runs", {}, status=201)
    path = "/api/runs/" + run["id"]
    request_app(path, fresh=True, status=404)
    for kind in ("question", "menu_approval", "cart_approval"):
        event = run["events"][-1]
        assert event["type"] == kind
        reply = {"reply_to": run["waiting"], "approved": True, "quantity": 0.75}
        if kind == "cart_approval":
            reply["cart_hash"] = event["data"]["auth"]["cart_hash"]
        request_app(path + "/reply", reply)
        request_app(path + "/reply", reply, status=409)
        run = request_app(path + "?after=" + str(event["seq"]))
    assert run["state"] == "finished"
    assert run["events"][-1]["data"]["order"]["order_id"].startswith("TEST-")
    assert request_app(path + "/meals")["ordered"]
    again = request_app("/api/runs", {}, status=201)
    assert again["events"][-1]["type"] == "menu_approval"
    request_app("/api/memory/reset", {})
    assert request_app("/api/runs") == {"runs": []}


@pytest.mark.parametrize("minutes", [30, 45, 60])
@pytest.mark.parametrize("count", range(1, 8))
def test_weekly_rules_reach_every_menu(request_app, count, minutes):
    home = request_app("/api/household")
    assert (home["meals_per_week"], home["max_cook_minutes"]) == (2, 45)
    rules = {"meals_per_week": count, "max_cook_minutes": minutes}
    request_app("/api/household", {"people": home["household"]["people"], "cap_cents": 20000, **rules})
    saved = request_app("/api/household")
    assert rules.items() <= saved.items()
    run = request_app("/api/runs", {"scenario": "normal"}, status=201)
    started = run["events"][0]["data"]
    assert started["scope"]["max_cook_minutes"] == minutes
    plan = next(e["data"]["plan"] for e in run["events"] if e["type"] == "plan")
    assert list(plan["meals"]) == [f"dinner-{i}" for i in range(1, count + 1)]
    recipes = list(plan["meals"].values())
    assert "peanut_noodles" not in recipes
    assert all(started["recipes"][r]["prep_minutes"] <= minutes for r in recipes)
    assert len(set(recipes)) == min(count, 2 if minutes == 30 else 3)
    assert max(recipes.count(r) for r in recipes) - min(recipes.count(r) for r in recipes) <= 1


def test_weekly_rule_validation_and_inclusive_limits(request_app):
    from meal_agent import evals, planner

    home = {"people": [{"name": "Sam"}], "cap_cents": 3000}
    for field, values in [("meals_per_week", [0, 8, 1.5, True, "2"]),
                          ("max_cook_minutes", [0, 35, 61, 45.0, None])]:
        for value in values:
            request_app("/api/household", {**home, field: value}, status=400)
    saved = request_app("/api/household", home)
    assert (saved["meals_per_week"], saved["max_cook_minutes"]) == (2, 45)
    household, recipes, scope, _ = evals.setup()
    for limit in (30, 45, 60):
        scope.max_cook_minutes = limit
        for duration in (0, 15, 30, 31, 45, 46, 60, 61):
            recipe = recipes[0].model_copy(update={"prep_minutes": duration})
            assert planner.eligible(recipe, scope.meals[0], household, scope) == (duration <= limit)


def test_changing_week_length_keeps_previous_meals(request_app):
    home = {"people": [{"name": "Jo", "strict_restrictions": ["peanut"]}],
            "cap_cents": 20000, "max_cook_minutes": 30}
    request_app("/api/household", {**home, "meals_per_week": 7})
    run = request_app("/api/runs", {"scenario": "normal"}, status=201)
    path = "/api/runs/" + run["id"]
    for kind in ("menu_approval", "cart_approval"):
        event = run["events"][-1]
        assert event["type"] == kind
        reply = {"reply_to": run["waiting"], "approved": True}
        if kind == "cart_approval":
            reply["cart_hash"] = event["data"]["auth"]["cart_hash"]
        request_app(path + "/reply", reply)
        run = request_app(path)
    request_app("/api/household", {**home, "meals_per_week": 1})
    assert len(request_app(path + "/meals")["meals"]) == 7
    request_app(path + "/meals/dinner-7/cooked", {"ratings": {"p1": "liked"}})
    next_run = request_app("/api/runs", {"scenario": "normal"}, status=201)
    assert len(next_run["events"][0]["data"]["scope"]["meals"]) == 1


@pytest.mark.parametrize("scenario", ["normal", "memory_demo"])
def test_rebuild_waiting_draft_after_changing_two_meals_to_four(request_app, scenario):
    home = {"people": [{"name": "Jo"}], "cap_cents": 20000, "max_cook_minutes": 45}
    request_app("/api/household", {**home, "meals_per_week": 2})
    old = request_app("/api/runs", {"scenario": scenario}, status=201)
    assert len(old["events"][0]["data"]["scope"]["meals"]) == 2
    change = {"replace_draft": old["id"]}
    request_app("/api/runs", change, status=409)  # no change to limits
    request_app("/api/household", {**home, "meals_per_week": 4})
    new = request_app("/api/runs", change, status=201)
    assert new["args"]["scenario"] == scenario
    assert len(new["events"][0]["data"]["scope"]["meals"]) == 4
    plan = next(e["data"]["plan"] for e in new["events"] if e["type"] == "plan")
    assert len(plan["meals"]) == 4
    assert request_app("/api/runs/" + old["id"])["state"] == "cancelled"
    assert request_app("/api/runs/" + new["id"])["state"] == "running"
    request_app("/api/runs", change, status=409)


def test_rebuild_draft_cannot_replace_an_approved_menu(request_app):
    home = {"people": [{"name": "Jo"}], "cap_cents": 20000}
    request_app("/api/household", {**home, "meals_per_week": 2})
    old = request_app("/api/runs", {"scenario": "normal"}, status=201)
    path = "/api/runs/" + old["id"]
    request_app(path + "/reply", {"reply_to": old["waiting"], "approved": True})
    request_app("/api/household", {**home, "meals_per_week": 4})
    request_app("/api/runs", {"replace_draft": old["id"]}, status=409)
    assert request_app(path)["events"][-1]["type"] == "cart_approval"


def test_pick_a_library_swap_and_keep_the_other_three_dinners(request_app):
    home = {"people": [{"name": "Jo", "strict_restrictions": ["peanut"]}],
            "cap_cents": 20000, "meals_per_week": 4, "max_cook_minutes": 30}
    request_app("/api/household", home)
    run = request_app("/api/runs", {"scenario": "normal"}, status=201)
    path = "/api/runs/" + run["id"]
    menu = run["events"][-1]
    assert menu["type"] == "menu_approval"
    old = menu["data"]["meals"]
    assert len(old) == 4
    choices = request_app(path + "/swaps?meal=dinner-4")
    options = {item["recipe_id"]: item for item in choices["choices"]}
    assert "pdr_chicken-satay" not in options and "pdr_autumn-soup" not in options
    assert old["dinner-4"] not in options
    assert all(o["minutes"] <= 30 for o in options.values())
    chosen = "pdr_aglio-e-olio"
    assert options[chosen]["source"].endswith("/aglio-e-olio/")
    payload = {"reply_to": choices["waiting"], "change": ["dinner-4"], "swap_id": chosen}
    request_app(path + "/reply", {**payload, "swap_id": "pdr_chicken-satay"}, status=409)
    request_app(path + "/reply", {**payload, "swap_id": "pdr_autumn-soup"}, status=409)
    request_app(path + "/reply", {**payload, "replacement": {}}, status=400)
    request_app(path + "/reply", payload)
    request_app(path + "/reply", payload, status=409)
    updated = request_app(path)
    assert updated["events"][-1]["type"] == "menu_approval"
    assert updated["events"][-1]["data"]["meals"] == old | {"dinner-4": chosen}
    recipe = request_app(path + "/recipe?meal=dinner-4")
    assert recipe["recipe_id"] == chosen and recipe["steps"]
    request_app(path + "/reply", {"reply_to": updated["waiting"], "approved": True})
    cart = request_app(path)["events"][-1]
    assert cart["type"] == "cart_approval"
    assert cart["data"]["total_cents"] == options[chosen]["total_cents"]
    request_app(path + "/swaps?meal=dinner-4", status=409)


def test_swap_estimates_use_pantry_answers_and_mark_over_budget(request_app):
    home = {"people": [{"name": "Sam"}, {"name": "Jo"}], "cap_cents": 500, "meals_per_week": 2}
    request_app("/api/household", home)
    run = request_app("/api/runs", {}, status=201)
    path = "/api/runs/" + run["id"]
    request_app(path + "/reply", {"reply_to": run["waiting"], "quantity": 1})
    choices = request_app(path + "/swaps?meal=dinner-1")
    assert len(choices["choices"]) >= 30
    assert all(item["over_cap"] for item in choices["choices"])
    request_app(path + "/swaps?meal=dinner-5", status=404)
