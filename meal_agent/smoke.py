"""Stack check: open the store in a Notte browser, screenshot it, trace it.

Proves smol + Notte + TraceRoot work end to end before the real agent exists.
"""
import json
from pathlib import Path
from time import monotonic

from meal_agent.browser import browser
from meal_agent.tracing import trace_id, traced


def capture(store_url: str, out: Path) -> list[str]:
    started = monotonic()
    with browser(max_minutes=5) as session:
        traced("open_store", "tool", session.execute)(type="goto", url=store_url)
        page = traced("observe_store", "tool", session.observe)()
        (out / "screenshot.jpg").write_bytes(page.screenshot.bytes())
        meta = {
            "store_url": store_url,
            "url": page.metadata.url,
            "title": page.metadata.title,
            "session_id": session.session_id,
            "trace_id": trace_id(),
        }
    meta["duration_seconds"] = round(monotonic() - started, 3)
    (out / "metadata.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return ["screenshot.jpg", "metadata.json"]
