from meal_agent.models import PantryItem
from meal_agent.pantry import Ledger, PantryEvent, usable


def test_confirmed_quantity_has_no_second_discount(tmp_path):
    ledger = Ledger(tmp_path / "p.jsonl")
    ledger.seed([PantryItem(ingredient="rice", quantity=1, unit="cup", confirmed=False)])
    assert usable(ledger.state()["rice"]) == 0.85
    ledger.confirm("rice", 0.75, "cup")
    assert usable(Ledger(tmp_path / "p.jsonl").state()["rice"]) == 0.75  # persisted


def test_unchanged_rerun_does_not_duplicate_events(tmp_path):
    ledger = Ledger(tmp_path / "p.jsonl")
    item = PantryItem(ingredient="rice", quantity=1, unit="cup", confirmed=False)
    ledger.seed([item])
    assert ledger.confirm("rice", 0.75, "cup")
    again = Ledger(tmp_path / "p.jsonl")
    again.seed([item])
    assert not again.confirm("rice", 0.75, "cup")
    assert len(again.events) == 2


def test_discard_and_receipt_change_stock():
    ledger = Ledger()
    ledger.seed([PantryItem(ingredient="spinach", quantity=5, unit="oz", confirmed=True)])
    ledger.append(PantryEvent(id="d1", kind="discard", ingredient="spinach", quantity=2, unit="oz"))
    ledger.append(PantryEvent(id="r1", kind="receipt", ingredient="spinach", quantity=5, unit="oz"))
    ledger.append(PantryEvent(id="r1", kind="receipt", ingredient="spinach", quantity=5, unit="oz"))
    assert ledger.state()["spinach"].quantity == 8  # repeated receipt counted once
