"""Entry point for one agent run. Runs inside the smol machine, or locally with --local.

Reads {"task": ..., "args": {...}, "env": {...}} as JSON on stdin, writes output
files to ./out and lists them in out/result.json.

With `--request FILE` the request is read from that file instead, and the file is
deleted before the task starts. The UI bridge (#24) uses this to start a run in
the background, where there is no stdin to hold open.
"""
import json
import os
import sys
from pathlib import Path

from meal_agent import evals, interactive, live, smoke
from meal_agent.tracing import session, traced

TASKS = {
    "smoke": lambda args, out: smoke.capture(args["store_url"], out),
    "eval": lambda args, out: evals.run(out),
    # One run driven from the UI: plan -> menu approval -> cart -> approval -> order.
    "interactive": interactive.run,
    # Live store, two steps with the user's approval in between.
    "shop": live.shop,
    "checkout": live.checkout,
}
# Tasks that create their own root spans (one trace per agent run) instead of one per task.
OWN_TRACES = {"eval", "interactive", "shop", "checkout"}


def run(task: str, args: dict, out: Path) -> list[str]:
    out.mkdir(parents=True, exist_ok=True)
    with session():
        task_fn = TASKS[task] if task in OWN_TRACES else traced("meal_agent", "agent", TASKS[task])
        files = task_fn(args, out)
    (out / "result.json").write_text(json.dumps({"task": task, "files": files}), encoding="utf-8")
    return files


if __name__ == "__main__":
    if sys.argv[1:2] == ["--request"]:
        request_file = Path(sys.argv[2])
        request = json.loads(request_file.read_text(encoding="utf-8"))
        request_file.unlink()  # it carries API keys; don't leave it on disk
    else:
        request = json.load(sys.stdin)
    os.environ.update(request["env"])
    run(request["task"], request["args"], Path.cwd() / "out")
