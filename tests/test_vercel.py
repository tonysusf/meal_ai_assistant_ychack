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
