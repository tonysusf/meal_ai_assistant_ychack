"""Connect a real store account from the app. Issue #32 (the Connect Instacart screen).

The same steps as `main.py login`, started from the app instead of a terminal: create a
Notte profile, open the store in a Notte browser, and open Notte's live view of it on
this computer. The person signs in there themselves. The password or one-time code goes
from their keyboard into that browser; it never passes through this code, and nothing
here can read it. We only ask the page whether an account is signed in.

Once a sign-in is seen, the profile ID is kept in `<output>/memory/store.json` and used
for live runs (`NOTTE_PROFILE_ID`). That ID is a reference to the saved browser profile,
not a credential for the store.
"""
import json
import os
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

WAIT_SECONDS = 12 * 60
POLL_SECONDS = 15
SETTLE_SECONDS = 20  # let the person finish address and payment edits before the browser closes


class ConnectError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class StoreLink:
    def __init__(self, memory: Path):
        self.path = memory / "store.json"
        self.lock = threading.Lock()
        self.state = {"state": "idle"}
        self.thread: threading.Thread | None = None
        saved = self.saved()
        if saved and not os.getenv("NOTTE_PROFILE_ID"):
            os.environ["NOTTE_PROFILE_ID"] = saved["profile_id"]

    def saved(self) -> dict | None:
        return json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else None

    def view(self) -> dict:
        with self.lock:
            saved = self.saved() or {}
            return self.state | {
                "ready": bool(os.getenv("NOTTE_API_KEY")),
                "signed_in": bool(os.getenv("NOTTE_PROFILE_ID")),
                "store": self.state.get("store") or saved.get("store"),
                "address": self.state.get("address") or saved.get("address"),
                "connected_at": saved.get("at"),
            }

    def _set(self, **changes) -> None:
        with self.lock:
            self.state = self.state | changes

    def start(self, store_name: str) -> dict:
        from meal_agent.shopping import PROFILES

        if store_name not in PROFILES:
            raise ConnectError(f"store must be one of {sorted(PROFILES)}")
        if not os.getenv("NOTTE_API_KEY"):
            raise ConnectError("connecting a store needs NOTTE_API_KEY on the computer running Sous", 409)
        with self.lock:
            if self.state["state"] in ("opening", "waiting"):
                raise ConnectError("a sign-in window is already open", 409)
            self.state = {"state": "opening", "store": store_name}
        self.thread = threading.Thread(target=self._run, args=(store_name,), name="store-connect", daemon=True)
        self.thread.start()
        return self.view()

    def _run(self, store_name: str) -> None:
        try:
            self._sign_in(store_name)
        except Exception as exc:
            self._set(state="failed", error=f"{type(exc).__name__}: {exc}")

    def _sign_in(self, store_name: str) -> None:
        from notte_sdk import NotteClient
        from pydantic import BaseModel

        from meal_agent.browser import NOTTE_URL
        from meal_agent.shopping import PROFILES

        class SignedIn(BaseModel):
            signed_in: bool
            address_or_zip: str | None = None

        profile = PROFILES[store_name]
        client = NotteClient(api_key=os.environ["NOTTE_API_KEY"], server_url=NOTTE_URL)
        created = client.profiles.create(name=f"meal-agent-{store_name}")
        with client.Session(profile={"id": created.profile_id, "persist": True},
                            max_duration_minutes=15, open_viewer=False) as session:
            session.execute(type="goto", url=profile.orders_url)
            session.viewer_cdp()  # Notte's live, interactive view, opened on this computer
            try:
                viewer = session.status().viewer_url
            except Exception:
                viewer = None
            self._set(state="waiting", viewer_url=viewer, session_id=session.session_id)
            deadline = time.monotonic() + WAIT_SECONDS
            while time.monotonic() < deadline:
                time.sleep(POLL_SECONDS)
                if self.state.get("state") != "waiting":  # cancelled from the app
                    return
                try:
                    seen = session.scrape(response_format=SignedIn, instructions=(
                        "Is a user signed in to this store (account menu or name visible, no login "
                        "form or 'Log in' button)? What delivery address or ZIP is shown?"))
                except Exception:
                    continue
                if seen.signed_in:
                    self._set(state="finishing", address=seen.address_or_zip)
                    time.sleep(SETTLE_SECONDS)
                    break
            else:
                self._set(state="failed", error="no sign-in was seen in 12 minutes; nothing was saved")
                return
        saved = {"profile_id": created.profile_id, "store": store_name, "address": self.state.get("address"),
                 "at": datetime.now(UTC).isoformat(timespec="seconds")}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(saved, indent=2) + "\n", encoding="utf-8")
        os.environ["NOTTE_PROFILE_ID"] = created.profile_id
        self._set(state="connected")

    def cancel(self) -> dict:
        with self.lock:
            if self.state["state"] in ("opening", "waiting"):
                self.state = {"state": "idle"}
        return self.view()

    def disconnect(self) -> dict:
        """Stop using the saved profile here. The store account itself is untouched."""
        with self.lock:
            saved = self.saved()
            if saved and os.environ.get("NOTTE_PROFILE_ID") == saved["profile_id"]:
                del os.environ["NOTTE_PROFILE_ID"]
            if self.path.exists():
                self.path.unlink()
            self.state = {"state": "idle"}
        return self.view()
