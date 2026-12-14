# Meal AI Assistant

[![built with traceroot](https://img.shields.io/badge/built%20with-traceroot-0f766e)](https://traceroot.ai)

A household grocery agent that plans meals people will eat, uses food already in
the pantry, and completes one authorized grocery order under a hard budget.

Runs inside a **smol machine**, shops through a **Notte** browser, and every
decision is traced in **TraceRoot**.

Plan and team split: see the pinned tracking issue (#12).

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
| `OPENAI_API_KEY` | Turns on OpenAI for the chat box (`ui/llm.py`): it answers the message, picks a known recipe or writes a new one (ingredients and steps). Allergens in a written recipe are worked out again in code from the ingredient list. Sent to OpenAI: the message, known recipes, pantry and store item names, and the list of things nobody can eat; no names or accounts. Server-side only; on Vercel set it in Project → Settings → Environment Variables and redeploy. Without it the chat matches words. Safety, budget and approval rules stay in code either way. |
| `INSTACART_API_KEY` | Optional. Turns on "Open my list on Instacart": the approved menu's list is sent to Instacart's Developer Platform API and the person finishes on Instacart's own page (`ui/instacart_link.py`). With a development key also set `INSTACART_API_URL=https://connect.dev.instacart.tools`. |
| `OPENAI_MODEL` | Optional. Which OpenAI model to call (default `gpt-6.2-sol`). |
| `ANTHROPIC_API_KEY` | Not used yet. |
| `NOTTE_VIEWER` | Set to `1` for the CLI viewer. The app shows viewer links only to the originating user. |

## Run

Stack check: open a page in Notte, screenshot it, trace it.

```sh
uv run --locked main.py smoke https://example.com           # in a smol cloud machine
uv run --locked main.py --local smoke https://example.com   # worker on your computer
```

Each run writes to a new folder under `outputs/`. Look for the `meal_agent`
trace in TraceRoot; its trace ID is in `metadata.json`.

Evals: offline, reproducible, no Notte needed. Each agent run is its own TraceRoot trace.

```sh
uv run --locked main.py eval            # in a smol cloud machine
uv run --locked main.py --local eval    # on your computer
```

Writes `results.md` (tables, trace IDs, decision log per run) and `results.json`.

## Demo UI and run bridge

Start an interactive run, watch each step, and approve the menu and the cart (#24):

```sh
uv run --locked main.py --local ui    # runs on your computer, no keys needed with the fixture store
uv run --locked main.py ui            # each run in a smol cloud machine
```

Then open http://127.0.0.1:8000. It is a phone-width app with three tabs (Chat, Eat,
Family) and settings behind the header icon; on a laptop, narrow the window or use
the browser's device toolbar. The server can approve an order, so it listens on
127.0.0.1 only unless you pass `--host`.

**Walking the demo** (about three minutes, all from the app):

1. **Family → Edit household** (or Settings → Household → Edit): add or rename people and
   pets, set what each can't eat (hard rules), likes and dislikes, and the cap per order.
   In **Budget and limits**, choose 1–7 meals per week and up to 30, 45 or 60 minutes
   per meal. The limit includes shorter recipes and recipes exactly at the limit.
   Family → House rules links directly to these settings. Defaults are 2 meals and
   45 minutes. New plans rotate eligible dinners when needed, with no fixed days.
   The order cap still applies. Changing these rules keeps earlier plans intact.
   Each step saves, and the next plan uses it. Ends on the store connection, then Chat.
2. **Chat → Plan the whole week**: answer the rice question, approve the menu, approve the
   cart. The order card shows the total against the cap.
3. **Chat → Start again → Plan the whole week**: no rice question this time. Settings →
   Runs and traces shows the two runs side by side and what was learned.
4. **Eat → Cook** the chicken rice bowl: step through it, then rate it and give one person
   **Skip**.
5. **Chat → Start again → Plan the whole week**: the chat says the chicken rice bowl is now
   the last choice, and the menu no longer has it.
6. **Settings → Demo controls → Situation**: pick "Incompatible substitute", "Out of stock"
   or "Over cap" to show a repair, or switch Repair logic off to show the "before" agent
   being blocked. Before and after evals are on the same screen.

Settings → Demo controls → Forget resets pantry and meal memory between rehearsals.

A run pauses at three points and waits for the user: a pantry question, the menu
(before any shopping) and the cart (before submit). No reply within the wait time ends
the run as `needs_choice`; it is never treated as approval. Cart approval must carry
the hash of the cart that was shown. The code checks (hard cap, labels, cart hash)
run exactly as before; the approvals are extra gates.

| Endpoint | |
| --- | --- |
| `POST /api/runs` | Start a run: `{"scenario": "memory_demo", "store": "fixture"}` |
| `GET /api/runs/<id>?after=<seq>` | State, the event being waited on, and events after `seq` |
| `POST /api/runs/<id>/reply` | Answer the waiting event (see `ui/server.py` for each reply shape) |
| `POST /api/runs/<id>/cancel` | Stop a run |
| `GET /api/runs/<id>/meals` | What an ordered run planned, with scaled quantities and cook-along steps (`ui/cooking.json`) |
| `POST /api/runs/<id>/meals/<meal>/cooked` | Cooked and rated: `{ratings: {person: loved\|liked\|okay\|skip\|didnt_try}, leftovers, again, note, minutes}`. One record per meal in `memory/meals_<scenario>.jsonl`, for #10 |
| `GET /api/household`, `POST /api/household` | The household the app plans for and its cap: people and pets, strict restrictions, likes, dislikes, `cap_cents`, `meals_per_week` (1–7), `max_cook_minutes` (30, 45 or 60). Saved in the user’s `memory/household.json`; every run uses it. `{reset: true}` goes back to the demo fixture |
| `GET /api/store`, `POST /api/store/connect` | Start a private Notte session and choose **Open my private browser** to sign in. The user’s `memory/store.json` holds the profile ID, store, address and connection time. Requires `NOTTE_API_KEY` and a local UI server. |
| `GET /api/ideas?q=`, `GET /api/ideas/pantry`, `POST /api/ideas/want` | Add a meal: the recipe a phrase matches (words against name, tags, ingredients; no LLM), as a card with who can eat it, what the pantry covers, what to buy and a demo-store price. "Add to the week" ranks it first in the next plan. Use what we have: recipes by how little they need bought |
| `GET /api/receipts` | One receipt per confirmed order (lines, fees, total, approved maximum, cap; never payment details), total spent, and a time-saved estimate with its assumptions. Stored in each user’s `receipts/` directory |
| `POST /api/memory/reset` | Forget pantry confirmations, cooked meals and ratings, so the next run starts fresh |
| `GET /api/household?scenario=memory_demo` | Read-only Family profiles, up to five recent ratings per person (excluding “didn’t try”) and the order cap. Open `#/family` and tap a card for `#/family/<id>`. Dinner time and store-brand preferences are display only. |
| `GET /api/config`, `GET /api/evals` | Scenarios, cap, the demo household, live-store status; latest eval `results.json` |

Event types, in order of a normal run: `started`, `plan`, `question` → `answer`,
`menu_approval` → `menu_decision`, `quote`, `repair` (then `plan` and `quote` again),
`cart_approval` → `cart_decision`, `order`, `finished`. One run at a time per user.

Meal ratings feed the next run in one way: a recipe someone rated **skip** gets
`Recipe.penalty` in `meal_agent/interactive.py`, so the planner ranks it last. It is a soft
ranking only: the recipe is still used when nothing else fits, and it never touches strict
restrictions, the cap or approval. `started.last_choice` lists those recipes and why.

**Live store from the app.** In Settings, set Store to "Live: instacart safeway" (needs
`NOTTE_API_KEY`). A live run follows the two-step flow in `meal_agent/live.py` inside one
run: it builds the real cart and walks checkout to the final page without placing
anything, closes the browser, shows the cart and what the store's final page says, and
waits. Only after Approve does it open a fresh browser session and check out. No browser
is open while a person decides, and none is opened at all if the menu is declined. It
stops before asking for approval if the final page isn't ready (for example no payment
method) or this user has not connected a store in the app.
Extra events: `browser` (with the Notte viewer link) and `review`.

**Comparing stores.** In Settings, set Store to "Compare two demo stores". Each quote is
then asked of both demo stores (`meal_agent/compare.py`); the agent gets the cheapest
all-in cart (items plus that store's fees), and the cart card shows each store's total and
what the choice saved. A store that is missing an item or offers a substitute loses to one
that has the list as asked. Label checks, the cap and approval run on the chosen cart as
usual, and the order only goes to the store the approval names. The second store is a
fixture (`fixtures/catalog_second.json`: lower shelf prices, higher fee). Splitting a list
across stores is not built. Extra event: `comparison`.

Pantry confirmations are kept per scenario in each user’s `memory/` directory, so a second run of
the same scenario does not ask again (the #13 demo, driven from the UI).

## Eval results

Four scenarios, run with the contingency logic off ("before") and on ("after"),
against a fixture store. Scored against ground truth the agent never sees.

| Scenario | Before | After | What the agent did (after) |
|---|---|---|---|
| Normal order | pass | pass | ordered, $28.50 |
| Out of stock (broccoli) | fail: shortfall | pass | swapped only dinner-1, $20.30 |
| Incompatible substitute (peas → peanut snack) | fail: restriction violation | pass | rejected it, swapped only dinner-2, $29.80 |
| Over cap ($31.70 vs $30) | fail: blocked | pass | swapped only dinner-2, $29.80 |
| **Passed** | **1/4** | **4/4** | |

Hard-cap violations are 0 in both modes: the cap is enforced in code at submit
even when repair is off. Restriction violations go from 1 to 0, pantry shortfalls from 1 to 0.

**Pantry memory** (same household run twice, no purchases or cooking in between).
The pantry thinks there's 1 cup of rice, but it's an estimate; with the 15% cushion
only 0.85 cup counts, short of the 1 cup two meals need, so the agent asks. The user
confirms ¾ cup. Buying more breaks the cap, so the agent keeps dinner-1 and swaps dinner-2.

| Mode | Run | Questions | Unnecessary | Shortfalls | Budget violations | Pantry events added |
|---|---|---|---|---|---|---|
| memory off | 1 | 1 | 0 | 0 | 0 | 1 |
| memory off | 2 | 1 | **1** | 0 | 0 | 1 |
| memory on | 1 | 1 | 0 | 0 | 0 | 1 |
| memory on | 2 | **0** | 0 | 0 | 0 | **0** |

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
  pantry.py            pantry memory: append-only event ledger, cushion on estimates only (#13)
  agent.py             one run: plan, ask, quote, check, repair, authorize, order (#6)
  store.py             Store interface + offline FixtureStore used by evals
  shopping.py          NotteStore: the live store, same interface (#5, #7)
  guardrails.py        hard cap, label check, cart hash, may_submit, repair-attempt limit (#6, #7)
  evals.py             4 scenarios before/after + pantry-memory demo (#8, #13)
  events.py            run events and the three wait points; file mailbox (#24)
  interactive.py       the `interactive` task: one run driven from the UI (#24)
  fixtures/            household, recipes, catalog, scenarios (synthetic IDs)
  browser.py           Notte session that always closes
  tracing.py           TraceRoot spans; inputs and outputs are never captured
  smoke.py             stack-check task
ui/
  runs.py              host side of the bridge: local and smol transports, replies, pantry memory (#24)
  server.py            HTTP API and static pages, standard library only (#24)
  static/              the app: index.html, style.css, app.js (shell and routing), api.js,
                       and one module per screen in views/. Plain ES modules, no build step (#16)
tests/                 offline tests
```

### Adding a task

1. Write the function in `meal_agent/`, taking `(args, out_dir)` and returning the output file names.
   To run the agent against the live store, pass a `NotteStore` to `agent.run_week` instead of a `FixtureStore`.
2. Register it in `TASKS` in `worker.py`.
3. Add a subcommand for it in `main.py`.

Wrap each meaningful step with `traced("name", "tool", fn)` so it shows up as a span.

### How a cloud run works

`main.py` creates a smol machine, uploads `worker.py`, `meal_agent/` (code and fixtures), `pyproject.toml`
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

### Vercel phone app

Use the **Python** preset and repository root with default build settings.
The WSGI entrypoint is `app:app` in `pyproject.toml`. No API keys are required.
The local CLI and smol launch commands still use `main.py`.

By default the hosted app uses a fixture store. Each request reconstructs the demo in temporary storage
from a browser session cookie containing demo choices, ratings and feedback.
Use sample data only. The cookie is limited to 40 actions or 3.7 KB encoded.
**Settings → Forget** clears hosted demo history.

### Connect Instacart and build a Safeway cart

Set `DATABASE_URL`, `NOTTE_API_KEY` and a stable `SESSION_SECRET` of at least
32 bytes. Locally run `python -m migrations` and `python main.py --local ui`.
Vercel applies migration 003 at build time. Also set `SMOL_CLOUD_TOKEN` on
Vercel for background shopping and `CRON_SECRET` for daily expired profile
cleanup. The worker needs HTTPS access to `/api/cart-worker` on the production
domain or preview deployment. Deployment protection can block preview callbacks.

1. Open **Settings → Manage Instacart → Connect Instacart**. Sign in and
   complete any challenges inside the embedded Notte browser. Tap **Done**
   to verify the same account in a fresh session. Sous stores a keyed account
   fingerprint and profile ID in Neon. The browser profile stays at Notte.
2. Approve a menu in Chat and choose **Build my Safeway cart**. Each approved
   menu starts at most one run. Shopping continues after the tab closes while
   the local server or hosted worker runs. Return to Settings for progress.
3. Reconnect the same account if prompted to resume automatically. Review
   flagged groceries and the actual subtotal in Instacart before checkout.
   The budget includes existing groceries and excludes taxes, fees and tips.
   Product and quantity checks depend on Notte interpreting the storefront.
   Uncertain changes require review. Sous never submits the order.

Signed-in connections persist until disconnected. Guest access expires after
eight hours and cleanup runs periodically. Disconnecting leaves groceries
in Instacart. Use separate databases and secrets for test and production.

### Email, Google and guest access

The public Google Web client ID is in `ui/auth.py`. Override it with
`GOOGLE_CLIENT_ID` to use another client. In [Google Auth Platform](https://console.cloud.google.com/auth/clients),
register `http://localhost`, `http://localhost:8000` and
`https://sousshop.vercel.app` as authorized JavaScript origins for the Web client.
The popup returns an ID token to the page. No Google client secret is needed.

1. Generate a random secret with `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
2. Set `SESSION_SECRET` in your ignored `.env`. Use a separate secret in Vercel
   environment variables. Keep the same secret across instances.
   Missing or short secrets (under 32 bytes) leave the app in guest mode.
3. Run `uv run --locked main.py --local ui` and open http://localhost:8000.
   Choose **Sign in with email**, **Continue with Google** or **Try as guest**. Use **Sign out** in the header or under **Settings → Account**. Guests can return to sign-in from Settings.

Email sign-in requires both a session secret and a migrated Postgres database.
For local development, run the migrations below, then start the app with
`vercel env run -e development -- .venv/bin/python main.py --local ui`.
Use **Create an account** with a 15–128 character password. The app stores
a normalized email, random account ID, Argon2id password hash, timestamps
and failed attempt counters in `public.email_users`. Ten failed sign-ins block
further attempts for the remainder of a 15-minute window.

Email addresses are unverified usernames. Email accounts are independent
of Google accounts with the same address. There is no password recovery or
email verification flow. Both sign-in methods use the same session lifetime.

The backend verifies the Google ID token and browser challenge, then sets an
encrypted HttpOnly session cookie for eight hours. Signing out clears this
browser's session. Guest data stays separate. Keep the local server on loopback.

### Local file-based Notte sessions without Neon

The UI server isolates store connections, viewer links, live runs and local files
for each signed-in account (`outputs/accounts/<id>/`) and guest browser
(`outputs/guests/<id>/`). This applies to local and smol cloud workers.
Each user connects their own store. The UI ignores the CLI profile, vault and
automatic viewer settings. Existing shared data under `outputs/memory/` stays
on disk and is never assigned to a guest.

Guests share an identity across tabs in the same browser profile. API clients
must retain cookies between requests. Clearing cookies, signing in or reaching
the eight-hour limit ends access to the guest profile in that browser. Without
a session secret, restarting the server also resets guest access. Guest output
files remain on disk. Use separate browser profiles for different people on
one machine. Signed-in users get their own saved store back on the next login.

On Vercel, each signed-in account's demo history is encrypted in a separate
browser session cookie. Clearing cookies or changing the secret removes access
to that history. There is no cross-device sync or live ordering on Vercel.

### Neon Postgres and automatic migrations

Each successful Google sign-in upserts one row in `public.google_users` by
Google subject ID. The row also stores the Sous account ID, display name,
verified email (nullable), creation time and most recent sign-in time.
Existing sessions are recorded the next time the user signs in. Guests,
Google tokens, cookies and meal data are excluded. Signing out ends the
session and keeps the account row.

Vercel runs `python -m migrations` during the Python build via `vercel.json`.
Use the Neon integration's pooled `DATABASE_URL` for the app and its matching
direct `DATABASE_URL_UNPOOLED` for migrations. The runner falls back to the
pooled URL when the direct URL is absent. A missing production URL or failed
migration stops the build. A preview without a database skips migrations.
Give previews a separate Neon branch if they need persistence.

Add each change as a new ordered SQL file under `migrations/`, for example
`003_user_preferences.sql`. Never edit an applied migration. The runner
records checksums in `public.sous_schema_migrations`, locks concurrent builds
and commits pending files together. Use transaction-safe SQL and keep changes
compatible with the previously deployed app, which can still be serving traffic.

To migrate and test a linked development database without printing credentials:

```sh
uv sync --locked
vercel env run -e development -- .venv/bin/python -m migrations
vercel env run -e development -- env TEST_NEON=1 .venv/bin/python -m pytest tests/test_migrations.py -q
```

Local runs without a database keep the existing cookie-only login. With a
database configured, a failed write returns HTTP 503 before issuing a session.
