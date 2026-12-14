"""Google and email sign-in for the local server and Vercel."""
import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from http.cookies import SimpleCookie

from cryptography.fernet import Fernet, InvalidToken
from google.auth.exceptions import GoogleAuthError, TransportError
from google.auth.transport.requests import Request
from google.oauth2.id_token import verify_oauth2_token

from ui.passwords import authenticate
from ui.runs import BridgeError
from ui.users import save_google_user

# Web client IDs are public. Other deployments can override this in the environment.
CLIENT_ID = "663218702502-mmael88qbh3alotdvj0j0noclckanqe0.apps.googleusercontent.com"
SESSION = "sous_session"
GUEST = "sous_guest"
# Guest-only local demos must work without a configured login secret.
_GUEST_SECRET = secrets.token_bytes(32)
CHALLENGE = "sous_nonce"
LIFETIME = 8 * 60 * 60
NONCE_TTL = 600


class Auth:
    def __init__(self, cookies, *, secure, isolate_guests=False):
        self.client_id = os.getenv("GOOGLE_CLIENT_ID", CLIENT_ID).strip()
        self.secret = os.getenv("SESSION_SECRET", "").encode()
        self.email_enabled = bool(os.getenv("DATABASE_URL") and len(self.secret) >= 32)
        self.enabled = self.email_enabled or bool(self.client_id and len(self.secret) >= 32)
        self.secure = secure
        self.cookies = SimpleCookie(cookies or "")
        self.headers = []
        self.user = self._read(SESSION, LIFETIME) if self.enabled else None
        self.account = self.user["account"] if self.user else "guest"
        self.isolate_guests = isolate_guests
        self.guest_expires_at = None
        if isolate_guests and not self.user:
            self.account = self._read(GUEST, LIFETIME)
            if not self.account:
                self.account = secrets.token_hex(32)
                self._set(GUEST, self.account, LIFETIME)
                self.guest_expires_at = int(time.time()) + LIFETIME
            else:
                self.guest_expires_at = self.cipher(GUEST).extract_timestamp(
                    self.cookies[GUEST].value.encode()) + LIFETIME

    def _key(self, purpose):
        message = f"sous:v1:{self.client_id}:{purpose}".encode()
        key = _GUEST_SECRET if purpose == GUEST and len(self.secret) < 32 else self.secret
        return hmac.digest(key, message, hashlib.sha256)

    def cipher(self, purpose):
        return Fernet(base64.urlsafe_b64encode(self._key(purpose)))

    def _read(self, name, ttl):
        if name in self.cookies:
            try:
                return json.loads(self.cipher(name).decrypt(self.cookies[name].value.encode(), ttl))
            except InvalidToken:
                pass
        return None

    def _set(self, name, value, ttl):
        token = self.cipher(name).encrypt(json.dumps(value).encode()).decode() if ttl else ""
        flags = "; Secure" if self.secure else ""
        self.headers.append(("Set-Cookie", f"{name}={token}; Path=/api; Max-Age={ttl}; HttpOnly; SameSite=Lax{flags}"))

    def check_account(self, expected):
        # An expired session or an account switch in another tab must not redirect writes.
        if expected is not None and expected != self.account:
            raise BridgeError("Account changed. Reload Sous to continue.", 401)

    def handle(self, method, parts, body, *, origin, host):
        if method == "GET" and parts == ["me"]:
            nonce = None
            if self.enabled and not self.user:
                nonce = self._read(CHALLENGE, NONCE_TTL)
                if not nonce:
                    nonce = secrets.token_urlsafe(32)
                    self._set(CHALLENGE, nonce, NONCE_TTL)
            info = {"user": self.user, "client_id": (self.client_id or None) if self.enabled else None,
                    "email_enabled": self.email_enabled, "nonce": nonce}
            if self.isolate_guests and not self.user:
                info["guest_account"] = self.account
            return info
        if method != "POST" or parts not in (["google"], ["logout"], ["login"], ["register"]):
            raise BridgeError("not found", 404)
        scheme = "https" if self.secure else "http"
        if not host or origin != f"{scheme}://{host}":
            raise BridgeError("Sign in from the Sous app.", 403)
        if parts == ["logout"]:
            if self.isolate_guests:
                self._set(GUEST, None, 0)
            self._set(SESSION, None, 0)
            self._set(CHALLENGE, None, 0)
            return {"ok": True}
        if not self.enabled or (parts == ["google"] and not self.client_id):
            raise BridgeError("Sign-in is not configured.", 503)
        nonce = self._read(CHALLENGE, NONCE_TTL)
        if not nonce or self.user:
            raise BridgeError("Refresh the sign-in page and try again.", 403)
        if parts == ["google"]:
            user = self._google(body.get("credential"), nonce)
        else:
            user = authenticate(body.get("email"), body.get("password"), register=parts == ["register"])
        self._set(CHALLENGE, None, 0)
        if self.isolate_guests:
            self._set(GUEST, None, 0)
        self._set(SESSION, user, LIFETIME)
        return {"user": user}

    def _google(self, token, nonce):
        if not isinstance(token, str) or not token or len(token) > 16384:
            raise BridgeError("Missing or invalid Google credential.")
        try:
            # Verifies Google's certificate, issuer, audience, expiry and issued-at time.
            claims = verify_oauth2_token(token, Request(), self.client_id)
        except TransportError:
            raise BridgeError("Google is unavailable. Please try again.", 503) from None
        except (ValueError, GoogleAuthError, TypeError, KeyError):
            raise BridgeError("Google could not verify this sign-in.", 401) from None
        if claims.get("nonce") != nonce or not claims.get("sub"):
            raise BridgeError("Invalid sign-in challenge.", 401)
        # Keep local data addressable after a session-key rotation.
        account = hashlib.sha256(("google:" + claims["sub"]).encode()).hexdigest()
        user = {"account": account,
                "name": claims.get("name", "")[:100],
                "email": claims.get("email", "")[:254] if claims.get("email_verified") is True else ""}
        save_google_user(claims["sub"], user)
        return user
