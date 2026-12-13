"""Notte browser session shared by the shopping and checkout steps."""
import os
from contextlib import contextmanager

from notte_sdk import NotteClient

from meal_agent.tracing import traced

NOTTE_URL = "https://api.notte.cc"


@contextmanager
def browser(max_minutes: int = 10, viewer: bool = False):
    """Start a Notte session and always close it.

    Set viewer=True (or NOTTE_VIEWER=1) to open Notte's live viewer, which is
    useful for the demo.
    """
    client = NotteClient(api_key=os.environ["NOTTE_API_KEY"], server_url=NOTTE_URL)
    session = client.Session(
        open_viewer=viewer or os.getenv("NOTTE_VIEWER") == "1",
        max_duration_minutes=max_minutes,
    )
    traced("start_browser", "tool", session.start)()
    try:
        yield session
    finally:
        traced("close_browser", "tool", session.stop)()
