"""Entry point for one agent run. Runs inside the smol machine, or locally with --local.

Reads {"task": ..., "args": {...}, "env": {...}} as JSON on stdin, writes output
files to ./out and lists them in out/result.json.
"""
import json
import os
import sys
from pathlib import Path

from meal_agent import evals, live, smoke
from meal_agent.tracing import session, traced

# Add new tasks here, e.g. "shop" for the full plan -> cart -> checkout run.
TASKS = {
    "smoke": lambda args, out: smoke.capture(args["store_url"], out),
    "eval": lambda args, out: evals.run(out),
    "shop": live.shop,
    "checkout": live.checkout,
}
# Tasks that create their own root spans (one trace per agent run) instead of one per task.
OWN_TRACES = {"eval", "shop", "checkout"}


def run(task: str, args: dict, out: Path) -> list[str]:
    out.mkdir(parents=True, exist_ok=True)
    with session():
        task_fn = TASKS[task] if task in OWN_TRACES else traced("meal_agent", "agent", TASKS[task])
        files = task_fn(args, out)
    (out / "result.json").write_text(json.dumps({"task": task, "files": files}), encoding="utf-8")
    return files


if __name__ == "__main__":
    request = json.load(sys.stdin)
    os.environ.update(request["env"])
    run(request["task"], request["args"], Path.cwd() / "out")
