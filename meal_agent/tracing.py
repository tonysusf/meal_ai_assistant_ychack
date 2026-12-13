"""TraceRoot helpers. Tracing is on only when TRACEROOT_API_KEY is set.

Inputs and outputs are never captured, so traces hold timing, names and errors
but no profile data or payment details. Put decisions you want judges to see
(rejected substitutes, cart totals, order IDs) in span names, using
synthetic IDs only.
"""
import os
from contextlib import contextmanager

import traceroot


def enabled() -> bool:
    return bool(os.getenv("TRACEROOT_API_KEY"))


def traced(name: str, kind: str, function):
    """Wrap `function` in a span. kind is "agent", "tool", "llm" or "span"."""
    if not enabled():
        return function
    return traceroot.observe(
        name=name, type=kind, capture_input=False, capture_output=False
    )(function)


def trace_id() -> str | None:
    return traceroot.get_current_trace_id() if enabled() else None


@contextmanager
def session():
    """Initialize TraceRoot for one run and flush it at the end."""
    if enabled():
        traceroot.initialize()
    try:
        yield
    finally:
        if enabled():
            traceroot.shutdown()
