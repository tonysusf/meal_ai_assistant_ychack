"""Vercel WSGI entrypoint for the phone app. The CLI stays in main.py."""
import base64
import json
import os
import hmac
import mimetypes
import time
import zlib
from http import HTTPStatus
from http.cookies import SimpleCookie
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

from cryptography.fernet import InvalidToken

from ui.auth import Auth
from ui import cart_jobs
from ui.hosted import DemoRuns
from ui.runs import BridgeError
from ui.server import MAX_BODY, STATIC, dispatch

COOKIE = "sous_demo_v1"


def read_actions(environ, name, cipher):
    # This cookie is untrusted input, never an authorization or a store session.
    cookie = SimpleCookie(environ.get("HTTP_COOKIE", ""))
    if name not in cookie or not cookie[name].value:
        return []
    value = cookie[name].value
    try:
        raw = cipher.decrypt(value.encode()) if cipher else base64.urlsafe_b64decode(value)
    except InvalidToken:
        return []
    decoder = zlib.decompressobj()
    data = decoder.decompress(raw, MAX_BODY)
    if not decoder.eof:
        raise ValueError
    actions = json.loads(data)
    if not isinstance(actions, list) or len(actions) > 40:
        raise ValueError
    return actions


def api(environ, method, parts, headers):
    if parts == ["cart-cleanup"]:
        secret = os.getenv("CRON_SECRET")
        if method != "GET" or not secret or not hmac.compare_digest(
                environ.get("HTTP_AUTHORIZATION", ""), "Bearer " + secret):
            raise BridgeError("Forbidden", 403)
        cart_jobs.sweep()
        return {"ok": True}, 200
    if parts == ["cart-worker"]:
        bearer = environ.get("HTTP_AUTHORIZATION", "")
        if method != "POST" or not bearer.startswith("Bearer ") or not cart_jobs.enabled():
            raise BridgeError("Forbidden", 403)
        return {"more": cart_jobs.tick(bearer[7:])}, 200
    live = cart_jobs.enabled()
    auth = Auth(environ.get("HTTP_COOKIE"), secure=True, isolate_guests=live)
    auth.check_account(environ.get("HTTP_X_SOUS_ACCOUNT"))
    body = {}
    if method == "POST":
        origin = environ.get("HTTP_ORIGIN")
        if origin and urlsplit(origin).netloc != environ.get("HTTP_HOST"):
            raise BridgeError("cross-site requests are refused", 403)
        if environ.get("CONTENT_TYPE", "").split(";")[0] != "application/json":
            raise BridgeError("expected JSON", 415)
        size = int(environ.get("CONTENT_LENGTH") or 0)
        if not 0 <= size <= MAX_BODY:
            raise BridgeError("invalid request size", 413)
        body = json.loads(environ["wsgi.input"].read(size) or b"{}")
        if not isinstance(body, dict):
            raise BridgeError("expected a JSON object")
    # Auth requests must never be saved in (or replayed from) the demo history.
    if parts[:1] == ["auth"]:
        result = auth.handle(method, parts[1:], body, origin=environ.get("HTTP_ORIGIN"),
                             host=environ.get("HTTP_HOST"))
        if live and method == "POST":
            cart_jobs.expire_guest(auth)
        headers.extend(auth.headers)
        return result, 200

    headers.extend(auth.headers)
    def shopping(runs=None):
        return cart_jobs.handle(auth, True, method, parts, body, environ.get("HTTP_ORIGIN"),
                                environ.get("HTTP_HOST", ""), runs), 200

    if live and parts[:1] in (["store"], ["cart-runs"]) and parts != ["cart-runs"]:
        return shopping()

    name = COOKIE + "_" + auth.account[:24] if auth.user or live else COOKIE
    cipher = auth.cipher("history:" + auth.account) if auth.user or live else None
    if method == "POST" and parts == ["memory", "reset"]:
        headers.append(("Set-Cookie", f"{name}=; Path=/api; Max-Age=0; Secure; HttpOnly; SameSite=Lax"))
        return {"ok": True}, 200

    with TemporaryDirectory() as directory:
        output = Path(directory)
        runs = DemoRuns(output, local=True)
        actions = [] if parts == ["evals"] else read_actions(environ, name, cipher)
        for stamp, path, payload in actions:
            runs.now = stamp
            dispatch(runs, output, "POST", path, {}, lambda: payload)
        runs.now = time.time_ns()
        if live and parts == ["cart-runs"]:
            return shopping(runs)
        result = dispatch(runs, output, method, parts, parse_qs(environ.get("QUERY_STRING", "")), lambda: body)
        if method == "POST":
            actions.append([runs.now, parts, body])
            data = json.dumps(actions, separators=(",", ":"), allow_nan=False).encode()
            compressed = zlib.compress(data)
            value = (cipher.encrypt(compressed) if cipher else base64.urlsafe_b64encode(compressed)).decode()
            if len(value) > 3700 or len(data) > MAX_BODY or len(actions) > 40:
                raise BridgeError("Demo history full. Select Forget in Settings to start over.", 413)
            headers.append(("Set-Cookie", f"{name}={value}; Path=/api; Secure; HttpOnly; SameSite=Lax"))
        return result


def app(environ, start_response):
    headers = [("Cache-Control", "private, no-store")]
    method = environ["REQUEST_METHOD"]
    path = environ["PATH_INFO"]
    parts = [part for part in path.split("/") if part]
    kind = "application/json"
    try:
        if method not in ("GET", "POST", "HEAD"):
            raise BridgeError("method not allowed", 405)
        if parts[:1] == ["api"]:
            payload, status = api(environ, "GET" if method == "HEAD" else method, parts[1:], headers)
            data = json.dumps(payload, allow_nan=False).encode()
        else:
            target = (STATIC / (path.lstrip("/") or "index.html")).resolve()
            if method == "POST" or STATIC not in target.parents or not target.is_file():
                raise BridgeError("not found", 404)
            kind = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            data, status = target.read_bytes(), 200
    except BridgeError as exc:
        data, status = json.dumps({"error": str(exc)}).encode(), exc.status
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, zlib.error, RecursionError):
        data, status = b'{"error":"Invalid demo request or history. Select Forget in Settings."}', 400
    headers.extend([("Content-Type", kind), ("Content-Length", str(len(data)))])
    start_response(f"{status} {HTTPStatus(status).phrase}", headers)
    return [b"" if method == "HEAD" else data]
