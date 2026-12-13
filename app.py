"""Vercel WSGI entrypoint for the fixture-only phone demo. The CLI stays in main.py."""
import base64
import json
import mimetypes
import time
import zlib
from http import HTTPStatus
from http.cookies import SimpleCookie
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

from ui.hosted import DemoRuns
from ui.runs import BridgeError
from ui.server import MAX_BODY, STATIC, dispatch

COOKIE = "sous_demo_v1"


def read_actions(environ):
    # This cookie is untrusted input, never an authorization or a store session.
    cookie = SimpleCookie(environ.get("HTTP_COOKIE", ""))
    if COOKIE not in cookie or not cookie[COOKIE].value:
        return []
    raw = base64.urlsafe_b64decode(cookie[COOKIE].value)
    decoder = zlib.decompressobj()
    data = decoder.decompress(raw, MAX_BODY)
    if not decoder.eof:
        raise ValueError
    actions = json.loads(data)
    if not isinstance(actions, list) or len(actions) > 40:
        raise ValueError
    return actions


def api(environ, method, parts, headers):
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
        if parts == ["memory", "reset"]:
            headers.append(("Set-Cookie", f"{COOKIE}=; Path=/api; Max-Age=0; Secure; HttpOnly; SameSite=Lax"))
            return {"ok": True}, 200

    with TemporaryDirectory() as directory:
        output = Path(directory)
        runs = DemoRuns(output, local=True)
        actions = [] if parts in (["config"], ["evals"]) else read_actions(environ)
        for stamp, path, payload in actions:
            runs.now = stamp
            dispatch(runs, output, "POST", path, {}, lambda: payload)
        runs.now = time.time_ns()
        result = dispatch(runs, output, method, parts, parse_qs(environ.get("QUERY_STRING", "")), lambda: body)
        if method == "POST":
            actions.append([runs.now, parts, body])
            data = json.dumps(actions, separators=(",", ":"), allow_nan=False).encode()
            value = base64.urlsafe_b64encode(zlib.compress(data)).decode()
            if len(value) > 3700 or len(data) > MAX_BODY or len(actions) > 40:
                raise BridgeError("Demo history full. Select Forget in Settings to start over.", 413)
            headers.append(("Set-Cookie", f"{COOKIE}={value}; Path=/api; Secure; HttpOnly; SameSite=Lax"))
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
