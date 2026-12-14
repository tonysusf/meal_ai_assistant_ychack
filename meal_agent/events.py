"""Run events and wait points for an interactive run. Issue #24.

`agent.run_week` takes an optional `Hooks`. The default does nothing and
approves everything, so evals and tests behave exactly as before. `Mailbox`
is the interactive version: it appends one JSON line per step to an events
file and, at the three wait points (pantry question, menu approval, cart
approval), blocks until the UI's reply appears in a replies file.

Files rather than pipes, so the same worker runs unchanged on this computer
and inside a smol machine, where the host reads and writes them with
`machine.read_file` / `machine.write_file`.

A wait that times out is never an approval: the run ends as `needs_choice`.
"""
import json
import os
import time
from pathlib import Path

from pydantic import BaseModel

from meal_agent.models import Authorization, Plan, Question, Quote, Recipe

EVENTS = "events.jsonl"
REPLIES = "replies.jsonl"


class MenuDecision(BaseModel):
    approved: bool
    change: list[str] = []  # meal ids the user wants replaced; replan only these
    replacement: Recipe | None = None  # resolved from a recipe id by the server


class WaitTimeout(Exception):
    """Nobody answered in time. The run stops; nothing is assumed."""


class Hooks:
    """No-op hooks: no events, everything approved. Used by evals and tests."""

    interactive = False

    def emit(self, kind: str, **data) -> None:
        pass

    def approve_menu(self, plan: Plan) -> MenuDecision:
        return MenuDecision(approved=True)

    def approve_cart(self, quote: Quote, auth: Authorization) -> bool:
        return True


class Mailbox(Hooks):
    """Events out, replies in, through two JSON-lines files in `directory`."""

    interactive = True

    def __init__(self, directory: Path, wait_seconds: float = 300, poll_seconds: float = 0.2):
        self.events_path = directory / EVENTS
        self.replies_path = directory / REPLIES
        self.wait_seconds = wait_seconds
        self.poll_seconds = poll_seconds
        self.seq = 0
        directory.mkdir(parents=True, exist_ok=True)
        self.events_path.write_text("", encoding="utf-8")

    def emit(self, kind: str, **data) -> int:
        self.seq += 1
        line = json.dumps({"seq": self.seq, "type": kind, "ts": time.time(), "data": data})
        with self.events_path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
            f.flush()
            os.fsync(f.fileno())
        return self.seq

    def _reply(self, seq: int) -> dict | None:
        try:
            text = self.replies_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        for line in text.splitlines():
            try:
                reply = json.loads(line)
            except ValueError:  # a line still being written; read it next time
                continue
            if isinstance(reply, dict) and reply.get("reply_to") == seq:
                return reply
        return None

    def ask(self, kind: str, **data) -> dict:
        """Emit a waiting event and block until its reply arrives."""
        seq = self.emit(kind, wait=True, **data)
        deadline = time.monotonic() + self.wait_seconds
        while time.monotonic() < deadline:
            reply = self._reply(seq)
            if reply is not None:
                return reply
            time.sleep(self.poll_seconds)
        self.emit("timeout", waiting_for=seq, waiting_type=kind)
        raise WaitTimeout(kind)

    # The three wait points.

    def answer(self, question: Question) -> float | None:
        """Pantry question. A number confirms the quantity; null means "not sure"."""
        reply = self.ask("question", **question.model_dump(), text=question.text)
        quantity = reply.get("quantity")
        if quantity is None:
            return None
        quantity = float(quantity)
        if quantity < 0:
            raise ValueError("quantity cannot be negative")
        return quantity

    def approve_menu(self, plan: Plan) -> MenuDecision:
        try:
            reply = self.ask("menu_approval", version=plan.version, meals=plan.meals)
        except WaitTimeout:
            return MenuDecision(approved=False)
        change = [m for m in reply.get("change") or [] if m in plan.meals]
        decision = MenuDecision(approved=reply.get("approved") is True and not change, change=change,
                                replacement=reply.get("replacement") if len(change) == 1 else None)
        self.emit("menu_decision", **decision.model_dump(exclude_none=True))
        return decision

    def approve_cart(self, quote: Quote, auth: Authorization) -> bool:
        try:
            reply = self.ask("cart_approval", total_cents=quote.total_cents, auth=auth.model_dump())
        except WaitTimeout:
            return False
        # Only an explicit true for exactly this cart counts as approval.
        approved = reply.get("approved") is True and reply.get("cart_hash") == auth.cart_hash
        self.emit("cart_decision", approved=approved, cart_hash=auth.cart_hash)
        return approved
