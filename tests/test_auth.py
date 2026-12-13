"""Google is mocked at the signed ID token verification boundary only."""
import io
import json
import threading
from contextlib import nullcontext
from http.cookies import SimpleCookie
from unittest.mock import Mock

import pytest
import requests
from google.auth.exceptions import TransportError

from app import app
from ui import auth
from ui.server import make_server


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("VERCEL_ENV", raising=False)
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test.apps.googleusercontent.com")
    monkeypatch.setenv("SESSION_SECRET", "x" * 48)
    monkeypatch.setenv("NOTTE_PROFILE_ID", "guest-profile")
    monkeypatch.delenv("TRACEROOT_API_KEY", raising=False)
    verifier = Mock()
    monkeypatch.setattr(auth, "verify_oauth2_token", verifier)
    return verifier


@pytest.fixture(params=["vercel", "local"])
def browser(request, tmp_path):
    cookies = {}
    server = None
    origin = "https://demo.test"
    if request.param == "local":
        server = make_server("127.0.0.1", 0, tmp_path, local=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        origin = f"http://127.0.0.1:{server.server_port}"

    def call(path, body=None, status=200, source=origin, account=None):
        method = "POST" if body is not None else "GET"
        cookie = "; ".join(f"{k}={v}" for k, v in cookies.items())
        if server:
            headers = {"Cookie": cookie, "Origin": source}
            if account:
                headers["X-Sous-Account"] = account
            response = requests.request(method, origin + "/api/" + path, json=body, headers=headers, timeout=5)
            assert response.status_code == status, response.text
            result = response.json()
            values = response.raw.headers.getlist("Set-Cookie")
        else:
            data = json.dumps(body).encode()
            env = {"REQUEST_METHOD": method, "PATH_INFO": "/api/" + path, "HTTP_HOST": "demo.test",
                   "HTTP_ORIGIN": source, "HTTP_COOKIE": cookie, "CONTENT_TYPE": "application/json",
                   "CONTENT_LENGTH": str(len(data)), "wsgi.input": io.BytesIO(data),
                   "HTTP_X_SOUS_ACCOUNT": account}
            values = []

            def respond(code, headers):
                assert int(code.split()[0]) == status
                values.extend(v for k, v in headers if k == "Set-Cookie")

            result = json.loads(b"".join(app(env, respond)))
        for value in values:
            assert "HttpOnly" in value and "SameSite=Lax" in value
            assert server or "Secure" in value
            assert "google-token" not in value
            for key, item in SimpleCookie(value).items():
                if item.value:
                    cookies[key] = item.value
                else:
                    cookies.pop(key, None)
        return result

    call.cookies = cookies
    yield call
    if server:
        server.shutdown()
        server.server_close()


def login(browser, verifier, subject):
    challenge = browser("auth/me")
    verifier.return_value = {"nonce": challenge["nonce"], "sub": subject, "email": "someone@example.org",
                             "email_verified": True, "name": "Sam"}
    user = browser("auth/google", {"credential": "google-token"})["user"]
    assert verifier.call_args.args[2] == challenge["client_id"] == "test.apps.googleusercontent.com"
    assert browser("auth/me")["user"] == user
    assert auth.CHALLENGE not in browser.cookies
    return user["account"]


def test_switch_accounts_and_restore_household(browser, configured):
    first = login(browser, configured, "A")
    assert not browser("config")["live"]["signed_in"]
    browser("household", {"people": [{"name": "A"}], "cap_cents": 4200})
    assert browser("household")["cap_cents"] == 4200
    browser("auth/logout", {})
    assert not browser("auth/me")["user"]
    assert browser("household")["cap_cents"] != 4200
    browser("household", {"reset": True}, status=401, account=first)
    assert login(browser, configured, "B") != first
    assert browser("household")["cap_cents"] != 4200
    browser("auth/logout", {})
    assert login(browser, configured, "A") == first
    assert browser("household")["cap_cents"] == 4200


def test_reject_bad_credentials(browser, configured):
    body = {"credential": "google-token"}
    browser("auth/google", body, status=403)  # no challenge
    browser("auth/me")
    browser("auth/google", body, status=403, source="https://another.example")
    configured.assert_not_called()
    configured.return_value = {"nonce": "wrong", "sub": "A"}
    browser("auth/google", body, status=401)
    configured.side_effect = ValueError("private token details")
    assert "private" not in browser("auth/google", body, status=401)["error"]
    configured.side_effect = TransportError("unavailable")
    browser("auth/google", body, status=503)
    assert not browser("auth/me")["user"]


def test_session_tamper_and_expiry(browser, configured, monkeypatch):
    login(browser, configured, "A")
    token = browser.cookies[auth.SESSION]
    browser.cookies[auth.SESSION] = "bad" + token
    assert browser("auth/me")["user"] is None
    browser.cookies[auth.SESSION] = token
    monkeypatch.setattr(auth, "LIFETIME", -1)
    assert browser("auth/me")["user"] is None


def test_no_secret_keeps_guest_access(browser, monkeypatch):
    monkeypatch.delenv("SESSION_SECRET")
    info = browser("auth/me")
    if auth.GUEST in browser.cookies:
        assert info.pop("guest_account") == browser("auth/me")["guest_account"]
    assert info == {"user": None, "client_id": None, "email_enabled": False, "nonce": None}
    browser("auth/google", {}, status=503)
    assert browser("household")["household"]["people"]


def test_signed_google_id_token(browser, monkeypatch):
    """Exercise the actual verifier with an offline issuer key and no Google account."""
    import time
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from google.auth import crypt, jwt
    from google.oauth2.id_token import verify_oauth2_token

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    response = Mock(status=200, data=json.dumps({"test-key": pem.decode()}).encode())
    monkeypatch.setattr(auth, "Request", lambda: Mock(return_value=response))
    monkeypatch.setattr(auth, "verify_oauth2_token", verify_oauth2_token)
    challenge = browser("auth/me")
    now = int(time.time())
    claims = dict(sub="123", iss="https://accounts.google.com", aud=challenge["client_id"],
                  nonce=challenge["nonce"], iat=now, exp=now + 300)
    signer = crypt.RSASigner(key, "test-key")

    def token(**changes):
        return {"credential": jwt.encode(signer, claims | changes).decode()}

    browser("auth/google", token(aud="another-client"), status=401)
    browser("auth/google", token(iss="https://other.test"), status=401)
    browser("auth/google", token(exp=now - 60), status=401)
    assert browser("auth/google", token())["user"]["account"] != "guest"


def test_save_only_verified_google_sign_ins(browser, configured, monkeypatch):
    from ui import users

    monkeypatch.setenv("DATABASE_URL", "postgresql://test.invalid/db")
    connect = Mock()
    connection = Mock()
    connect.return_value = nullcontext(connection)
    monkeypatch.setattr(users.psycopg, "connect", connect)
    browser("auth/me")
    configured.return_value = {"nonce": "wrong", "sub": "A"}
    browser("auth/google", {"credential": "google-token"}, status=401)
    connect.assert_not_called()

    account = login(browser, configured, "A")
    assert connection.execute.call_args.args[1] == ("A", account, "Sam", "someone@example.org")
    browser("auth/logout", {})
    assert connect.call_count == 1
    configured.return_value = {"nonce": browser("auth/me")["nonce"], "sub": "A",
                               "email": "unverified@example.org", "email_verified": False}
    browser("auth/google", {"credential": "google-token"})
    assert connection.execute.call_args.args[1] == ("A", account, "", None)


def test_storage_failure_does_not_issue_session(browser, configured, monkeypatch):
    from ui import users

    monkeypatch.setenv("VERCEL_ENV", "production")
    configured.return_value = {"nonce": browser("auth/me")["nonce"], "sub": "A"}
    body = {"credential": "google-token"}
    browser("auth/google", body, status=503)
    monkeypatch.setenv("DATABASE_URL", "postgresql://test.invalid/db")
    monkeypatch.setattr(users.psycopg, "connect", Mock(side_effect=users.psycopg.Error("private DB error")))
    assert "private" not in browser("auth/google", body, status=503)["error"]
    assert auth.SESSION not in browser.cookies
    assert browser("auth/me")["user"] is None


def test_email_session_without_google(browser, configured, monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "")
    monkeypatch.setenv("DATABASE_URL", "test")
    user = {"email": "test@example.org", "name": "Email account", "account": "a" * 64}
    authenticate = Mock(return_value=user)
    monkeypatch.setattr(auth, "authenticate", authenticate)
    credentials = {"email": user["email"], "password": "a sample password"}
    browser("auth/register", credentials, status=403)
    assert browser("auth/me")["email_enabled"]
    browser("auth/register", credentials, source="https://other.test", status=403)
    authenticate.assert_not_called()
    for action in ("register", "login"):
        browser("auth/me")
        assert browser("auth/" + action, credentials) == {"user": user}
        authenticate.assert_called_with(user["email"], credentials["password"], register=action == "register")
        assert browser("auth/me")["user"] == user
        browser("auth/logout", {})
        assert browser("auth/me")["user"] is None
    configured.assert_not_called()


def test_email_validation(browser, monkeypatch):
    assert not browser("auth/me")["email_enabled"]
    browser("auth/login", {}, status=503)
    monkeypatch.setenv("DATABASE_URL", "test")
    for email, password in [("bad", "a sample password"), ("a@example.org", "short"),
                            ("a@example.org", "x" * 129), ("a@example.org", None)]:
        browser("auth/register", {"email": email, "password": password}, status=400)
    assert auth.SESSION not in browser.cookies
