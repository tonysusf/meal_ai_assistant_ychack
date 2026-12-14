"""Standalone Smol job. Each authenticated POST advances one step of its own run."""

import json
import os
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen


def main():
    request = Request(
        os.environ["ENDPOINT"],
        data=b"{}",
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + os.environ["RUN_TOKEN"],
        },
    )
    failures = 0
    while True:
        try:
            with urlopen(request, timeout=150) as response:
                if not json.load(response)["more"]:
                    return
            failures = 0
        except (URLError, TimeoutError, ValueError):
            failures += 1
            if failures >= 4:
                raise
        time.sleep(2**failures)


if __name__ == "__main__":
    try:
        main()
    finally:
        Path("/tmp/cart-done").touch()
