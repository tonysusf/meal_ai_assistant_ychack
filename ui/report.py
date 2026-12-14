"""The report card beside the app: where Sous stands on each judging criterion, from facts.

Nothing here is a self-awarded score. Every line is read from this server as it is running:
which parts of the stack are switched on, the evals run right now against the practice store,
and the runs this visitor has made. A line that is not true on this deployment says so.
"""
import os
import tempfile
import time
from pathlib import Path

from meal_agent import evals, tracing

_cache: dict = {}


def run_evals() -> dict:
    """Run the offline evals now, each agent run as its own TraceRoot trace when tracing is on."""
    started = time.time()
    try:
        with tracing.session(), tempfile.TemporaryDirectory() as work:
            rows, memory = evals.run_scenarios(), evals.run_memory_demo(Path(work))
    except Exception as exc:  # the card must not take the app down with it
        return {"error": f"{type(exc).__name__}: {exc}"[:200], "at": started}
    after = [a for _, _, a in rows]
    everyone = [s for _, b, a in rows for s in (b, a)] + [s for scores in memory.values() for s in scores]
    return {
        "at": started, "seconds": round(time.time() - started, 2),
        "scenarios": [{"name": name, "before": b.passed, "after": a.passed, "before_status": b.status,
                       "trace_id": a.trace_id} for name, b, a in rows],
        "before_passed": sum(b.passed for _, b, _ in rows), "after_passed": sum(a.passed for a in after),
        "total": len(rows),
        "repeat_questions": {mode: scores[1].unnecessary_questions for mode, scores in memory.items()},
        "cap_violations": sum(s.budget_violations for s in everyone),
        "restriction_before": sum(b.restriction_violations for _, b, _ in rows),
        "restriction_after": sum(a.restriction_violations for a in after),
        "agent_runs": len(everyone),
        "trace_ids": [s.trace_id for s in everyone if s.trace_id],
    }


def shopping() -> dict | None:
    """Real Instacart shopping on this server (ui/cart_jobs.py), as counts only: no owners, no carts.

    The hosted site builds a real cart through a Notte browser, driven by a job in a smol cloud
    machine, and stops at a cart to review. None when that is not set up here.
    """
    from ui import cart_jobs

    if not cart_jobs.enabled():
        return None
    out = {"cloud_worker": bool(os.getenv("SMOL_CLOUD_TOKEN")), "jobs": None}
    try:
        with cart_jobs.database() as db:
            row = cart_jobs.one(db, """SELECT count(*) AS jobs,
                count(*) FILTER (WHERE state='complete') AS complete,
                count(machine_id) AS machines,
                (SELECT machine_id FROM shopping_runs WHERE machine_id IS NOT NULL ORDER BY updated_at DESC LIMIT 1) AS last_machine,
                (SELECT count(*) FROM instacart_connections WHERE state IN ('connected','review')) AS connected
                FROM shopping_runs""")
        out.update(jobs=row["jobs"], complete=row["complete"], machines=row["machines"],
                   last_machine=row["last_machine"], connected=row["connected"])
    except Exception:  # the counts are a nicety; the card still says what is switched on
        pass
    return out


def card(runs, cap_cents: int, fresh: bool = False) -> dict:
    if fresh or "evals" not in _cache:
        _cache["evals"] = run_evals()
    mine = runs.list()
    real = [r for r in mine if r["args"].get("store") == "live" and r.get("order_id")]
    traced = [r for r in mine if r.get("trace_id")]
    tracing_on = tracing.enabled()
    shop = shopping() if runs.hosted else None
    return {
        "shopping": shop,
        "evals": _cache["evals"],
        "cap_cents": cap_cents,
        "runs": len(mine),
        "ordered": sum(1 for r in mine if r.get("result") == "ordered"),
        "real_orders": [{"order_id": r["order_id"], "total_cents": r["total_cents"]} for r in real][:3],
        "stack": {
            "mode": "vercel" if runs.hosted else ("local" if runs.local else "smol cloud"),
            # Hosted: Instacart shopping jobs run in a smol cloud machine and drive a Notte browser.
            # From the laptop: every run is in a smol machine unless started with --local.
            "smol": bool(shop and shop["cloud_worker"]) if runs.hosted else not runs.local,
            "notte": bool(shop) if runs.hosted else bool(os.getenv("NOTTE_API_KEY")),
            "store_signed_in": not runs.hosted and bool(runs.link.profile_id()),
            "traceroot": tracing_on,
            "traceroot_url": (os.getenv("TRACEROOT_HOST_URL") or "https://app.traceroot.ai") if tracing_on else None,
            "last_trace": traced[0]["trace_id"] if traced else None,
            "openai": bool(os.getenv("OPENAI_API_KEY")),
        },
    }
