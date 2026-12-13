# Meal AI Assistant

[![built with traceroot](https://img.shields.io/badge/built%20with-traceroot-0f766e)](https://traceroot.ai)

A household grocery agent that plans meals people will eat, uses food already in
the pantry, and completes one authorized grocery order under a hard budget.

Runs inside a **smol machine**, shops through a **Notte** browser, and every
decision is traced in **TraceRoot**.

Plan and team split: see the pinned tracking issue (#12).

[Demo storefront and checkout evidence](docs/storefront.md) · Eden Foods, verified cart only.

## Setup

Install [uv](https://docs.astral.sh/uv/), then from the repo root:

```sh
uv sync --locked
cp -n .env.example .env   # fill in your keys; .env is gitignored
```

| Variable | Purpose |
| --- | --- |
| `NOTTE_API_KEY` | Required. Notte cloud browser. |
| `SMOL_CLOUD_TOKEN` | Required for cloud mode (the default). Stays on the host. |
| `TRACEROOT_API_KEY` | Optional. Turns on tracing. |
| `TRACEROOT_HOST_URL` | Optional. Defaults to https://app.traceroot.ai. |
| `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` | LLM for planning. |
| `NOTTE_VIEWER` | Set to `1` to open Notte's live browser viewer. |

## Run

Stack check: open a page in Notte, screenshot it, trace it.

```sh
uv run --locked main.py smoke https://example.com           # in a smol cloud machine
uv run --locked main.py --local smoke https://example.com   # worker on your computer
```

Each run writes to a new folder under `outputs/`. Look for the `meal_agent`
trace in TraceRoot; its trace ID is in `metadata.json`.

## Tests

```sh
uv run --locked python -m pytest -q
```

All external services are mocked; no keys needed.

## Layout

```
main.py                launcher: creates the smol machine, uploads the code, downloads results
worker.py              one run; executes inside the smol machine (or locally with --local)
meal_agent/
  models.py            shared data contract: plan, cart quote, Issue, authorization, order (#3)
  planner.py           restriction screening, ranking, plan, replan only affected meals (#4)
  shopping.py          Notte: search store, pick packages, quote the cart (#5)
  guardrails.py        hard cap, cart hash, may_submit, repair-attempt limit (#6, #7)
  browser.py           Notte session that always closes
  tracing.py           TraceRoot spans; inputs and outputs are never captured
  smoke.py             stack-check task
tests/                 offline tests
```

### Adding a task

1. Write the function in `meal_agent/`, taking `(args, out_dir)` and returning the output file names.
2. Register it in `TASKS` in `worker.py`.
3. Add a subcommand for it in `main.py`.

Wrap each meaningful step with `traced("name", "tool", fn)` so it shows up as a span.

### How a cloud run works

`main.py` creates a smol machine, uploads `worker.py`, `meal_agent/`, `pyproject.toml`
and `uv.lock`, installs dependencies, then sends the task and the Notte, TraceRoot and LLM
keys over stdin. The smol token never leaves your computer. Results are downloaded and the
machine is deleted, even on failure; a 15-minute TTL bounds interrupted runs.

## Guardrails (by design)

- Strict dietary restrictions are a hard filter, never a preference.
- One all-in hard cap, checked in code. Over-cap carts are repaired, never submitted; the cap is never raised.
- Only the exact authorized cart (matched by hash) at or under the authorized maximum can be submitted.
- At most two automatic repairs per conflict, then the user chooses.
- An order counts as complete only with a confirmed order ID.
- Traces use synthetic IDs and exclude payment details and personal profile data.
