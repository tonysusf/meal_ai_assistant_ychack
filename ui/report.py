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


def card(runs, cap_cents: int, fresh: bool = False) -> dict:
    if fresh or "evals" not in _cache:
        _cache["evals"] = run_evals()
    mine = runs.list()
    real = [r for r in mine if r["args"].get("store") == "live" and r.get("order_id")]
    traced = [r for r in mine if r.get("trace_id")]
    tracing_on = tracing.enabled()
    return {
        "evals": _cache["evals"],
        "cap_cents": cap_cents,
        "runs": len(mine),
        "ordered": sum(1 for r in mine if r.get("result") == "ordered"),
        "real_orders": [{"order_id": r["order_id"], "total_cents": r["total_cents"]} for r in real][:3],
        "stack": {
            "mode": "vercel" if runs.hosted else ("local" if runs.local else "smol cloud"),
            "smol": not runs.hosted and not runs.local,
            "notte": not runs.hosted and bool(os.getenv("NOTTE_API_KEY")),
            "store_signed_in": not runs.hosted and bool(runs.link.profile_id()),
            "traceroot": tracing_on,
            "traceroot_url": (os.getenv("TRACEROOT_HOST_URL") or "https://app.traceroot.ai") if tracing_on else None,
            "last_trace": traced[0]["trace_id"] if traced else None,
            "openai": bool(os.getenv("OPENAI_API_KEY")),
        },
    }
