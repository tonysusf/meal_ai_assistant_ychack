"""Receipts, spending and time saved. Issue #26.

One receipt is saved for every confirmed order placed from the app, in
`<output>/receipts/<run id>.json`: what was bought as quoted and approved, the fees, the
total charged, and the limits it was checked against. Payment details are never stored;
the agent never sees them.

The time-saved figure is an estimate, and says so: the minutes a household would spend
planning, writing the list and shopping, minus the time this run took from start to
order (which includes waiting for the person's answers and approvals).
"""
import json
from datetime import UTC, datetime
from pathlib import Path

# Assumptions behind the time-saved estimate, shown in the app next to the number.
ASSUMED_MINUTES = {"Planning the week's meals": 20, "Writing the shopping list": 10, "A trip to the store": 45}


def receipt_for(run) -> dict | None:
    """The receipt for a finished run, or None if it did not end in a confirmed order."""
    done = (run.finished_event() or {}).get("data", {})
    order, quote = done.get("order") or {}, done.get("quote") or {}
    if done.get("status") != "ordered" or not order.get("order_id") or not quote:
        return None
    started = next((e for e in run.events if e["type"] == "started"), None)
    finished = run.finished_event()
    scope = (started or {}).get("data", {}).get("scope", {})
    lines = [{"ingredient": line["ingredient"], "product": line["product"], "package_size": line["package_size"],
              "quantity": line["quantity"], "price_cents": line["price_cents"],
              "substitute": bool(line.get("substitute"))} for line in quote["lines"]]
    minutes = None
    if started:
        minutes = round((finished["ts"] - started["ts"]) / 60, 1)  # event times are epoch seconds
    return {
        "run_id": run.id, "order_id": order["order_id"], "at": datetime.fromtimestamp(finished["ts"], UTC).isoformat(timespec="seconds"),
        "store": (done.get("authorization") or {}).get("store"), "scenario": run.args.get("scenario"),
        "live": run.args.get("store") == "live",
        "lines": lines,
        "items_cents": sum(line["price_cents"] * line["quantity"] for line in lines),
        "fees_cents": quote.get("fees_cents", 0), "tax_cents": quote.get("tax_cents", 0),
        "tip_cents": quote.get("tip_cents", 0), "weight_reserve_cents": quote.get("weight_reserve_cents", 0),
        "total_cents": order["total_cents"],
        "approved_max_cents": (done.get("authorization") or {}).get("max_charge_cents"),
        "cap_cents": scope.get("cap_cents"),
        "meals": len((done.get("plan") or {}).get("meals", {})),
        "run_minutes": minutes,
    }


class Receipts:
    def __init__(self, output: Path):
        self.directory = output / "receipts"

    def save(self, run) -> dict | None:
        receipt = receipt_for(run)
        if receipt:
            self.directory.mkdir(parents=True, exist_ok=True)
            (self.directory / f"{run.id}.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        return receipt

    def all(self) -> list[dict]:
        if not self.directory.exists():
            return []
        found = [json.loads(p.read_text(encoding="utf-8")) for p in self.directory.glob("*.json")]
        return sorted(found, key=lambda r: r["at"], reverse=True)

    def summary(self) -> dict:
        receipts = self.all()
        per_order = sum(ASSUMED_MINUTES.values())
        spent = sum(r.get("run_minutes") or 0 for r in receipts)
        return {
            "receipts": receipts,
            "spent_cents": sum(r["total_cents"] for r in receipts),
            "time_saved": {
                "estimate_minutes": max(0, round(per_order * len(receipts) - spent)),
                "orders": len(receipts), "assumed_per_order": ASSUMED_MINUTES,
                "minutes_in_app": round(spent, 1),
            },
        }
