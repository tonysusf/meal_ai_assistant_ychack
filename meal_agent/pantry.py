"""Pantry memory: an append-only event ledger. Issues #13 and #10.

Current stock is always computed from events, so nothing is overwritten.
Every event has a deterministic ID; appending an event that already exists is a
no-op, which is how an unchanged rerun avoids duplicating inventory events.
"""
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from meal_agent.models import PantryItem

PLANNING_CUSHION = 0.15  # applied to estimates only, never to confirmed quantities

Kind = Literal["estimate", "confirm", "receipt", "cooked", "discard"]


class PantryEvent(BaseModel):
    id: str
    kind: Kind
    ingredient: str
    quantity: float
    unit: str


class Ledger:
    def __init__(self, path: Path | None = None):
        self.path = path
        self.events: list[PantryEvent] = []
        if path and path.exists():
            self.events = [PantryEvent.model_validate_json(line)
                           for line in path.read_text(encoding="utf-8").splitlines() if line]

    def last_id(self, ingredient: str) -> str:
        return next((e.id for e in reversed(self.events) if e.ingredient == ingredient), "none")

    def append(self, event: PantryEvent) -> bool:
        """Add an event. Returns False (and records nothing) if it is a duplicate."""
        if any(e.id == event.id for e in self.events):
            return False
        self.events.append(event)
        if self.path:
            with self.path.open("a", encoding="utf-8") as f:
                f.write(event.model_dump_json() + "\n")
        return True

    def confirm(self, ingredient: str, quantity: float, unit: str) -> bool:
        # Confirming what is already confirmed is a no-op. The ID includes the previous
        # event, so a re-check after other changes (cooking, discards) is recorded.
        current = self.state().get(ingredient)
        if current and current.confirmed and current.quantity == quantity:
            return False
        eid = f"confirm:{ingredient}:{quantity:g}:after:{self.last_id(ingredient)}"
        return self.append(PantryEvent(id=eid, kind="confirm", ingredient=ingredient,
                                       quantity=quantity, unit=unit))

    def seed(self, items: list[PantryItem]) -> None:
        for item in items:
            self.append(PantryEvent(id=f"seed:{item.ingredient}",
                                    kind="confirm" if item.confirmed else "estimate",
                                    ingredient=item.ingredient, quantity=item.quantity,
                                    unit=item.unit))

    def state(self) -> dict[str, PantryItem]:
        stock: dict[str, PantryItem] = {}
        for e in self.events:
            item = stock.get(e.ingredient)
            if e.kind in ("estimate", "confirm"):
                stock[e.ingredient] = PantryItem(ingredient=e.ingredient, quantity=e.quantity,
                                                 unit=e.unit, confirmed=e.kind == "confirm")
            elif e.kind == "receipt":
                base = item.quantity if item else 0.0
                stock[e.ingredient] = PantryItem(ingredient=e.ingredient, quantity=base + e.quantity,
                                                 unit=e.unit, confirmed=item.confirmed if item else True)
            elif item:  # cooked or discard
                item.quantity = max(0.0, item.quantity - e.quantity)
        return stock


def usable(item: PantryItem | None) -> float:
    if item is None:
        return 0.0
    if item.confirmed:
        return item.quantity
    return round(item.quantity * (1 - PLANNING_CUSHION), 4)
