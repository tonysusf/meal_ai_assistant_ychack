"""HTTP API for the demo UI, plus the static pages. Issue #24.

    GET  /api/config                 scenarios, mode, cap
    POST /api/runs                   start a run            {scenario, store, contingency, memory}
    GET  /api/runs                   runs started from this server
    GET  /api/runs/<id>?after=<seq>  state, the event being waited on, events after seq
    GET  /api/runs/<id>/swaps        eligible alternatives and whole-menu demo totals  ?meal=dinner-1
    POST /api/runs/<id>/reply        answer the waiting event  {reply_to, ...} or {reply_to, change: [meal], swap_id}
    POST /api/runs/<id>/cancel
    POST /api/runs/<id>/feedback     how the order was  {amount: just_right|too_much|ran_out, note}
    GET  /api/runs/<id>/meals        what the run planned, with cook-along steps
    GET  /api/runs/<id>/instacart-link   the approved menu's list as a page on Instacart (official API)
    GET  /api/runs/<id>/recipe?meal=<slot>[&warm=1]   one planned meal: the recipe and why it was chosen
    POST /api/runs/<id>/meals/<meal>/cooked   cooked and rated  {ratings, leftovers, again, note, minutes}
    POST /api/memory/reset           forget pantry confirmations, cooked meals and ratings
    GET  /api/ideas?q=<phrase>       what a chat message wants (OpenAI when OPENAI_API_KEY is set, else word match)
    GET  /api/ideas/pantry           recipes ranked by how little they need bought
    POST /api/ideas/want             ask for a recipe in the next plan  {scenario, recipe_id}
    GET  /api/household              the household the app plans for (saved, else the demo fixture) and the cap
    POST /api/household              save it  {people: [...], cap_cents, meals_per_week, max_cook_minutes}  or  {reset: true}
    GET  /api/store                  the real store account: idle | opening | waiting | connected | failed
    POST /api/store/connect          start a private store sign-in for the requesting browser
    POST /api/store/cancel, /api/store/disconnect
    GET  /api/receipts               receipts for confirmed orders, total spent, time-saved estimate
    GET  /api/evals                  latest eval results.json, if any
    GET  /api/chatter?items=a,b      what Sous says while she looks for each item (OpenAI, else plain lines)
    GET  /api/recipe-image?name=     a picture of a known recipe (OpenAI), as {image: data URL or null}
    GET  /api/report[?fresh=1]       the report card: stack status, evals run now, this visitor's runs

Replies by event type:
    question       {reply_to, quantity}             quantity null = "not sure"
    menu_approval  {reply_to, approved: true}  or  {reply_to, change: [meal ids]}
    cart_approval  {reply_to, approved: true, cart_hash}   the hash of the cart shown

This server can approve an order, so it listens on 127.0.0.1 unless told
otherwise, takes JSON only, and refuses requests sent from another site.
Google sign-in is optional. The server is still intended for loopback use.
"""
import json
import mimetypes
import os
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from ui.auth import Auth
from ui import cart_jobs
from ui.runs import BridgeError, Runs
from ui.meals import MealError

STATIC = Path(__file__).resolve().parent / "static"
MAX_BODY = 64 * 1024


def latest_evals(output: Path) -> dict | None:
    """The newest results.json written by `main.py eval`."""
    found = sorted(output.glob("*/results.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    return json.loads(found[0].read_text(encoding="utf-8")) if found else None


def ideas_api(runs: Runs, method: str, parts: list[str], query: dict, read_json) -> dict:
    """Add a meal and use what we have (#31): GET /api/ideas?q=, GET /api/ideas/pantry, POST /api/ideas/want."""
    from meal_agent import evals, interactive
    from ui import dinners, ideas

    household, recipes, scope, spec = runs.home.setup()
    body = read_json() if method == "POST" else {}
    scenario_id = (body.get("scenario") if method == "POST" else query.get("scenario", ["memory_demo"])[0]) or "memory_demo"
    try:
        scenario = interactive.scenario(spec, scenario_id)
    except ValueError:
        raise BridgeError("unknown scenario") from None
    pantry = ideas.pantry_state(runs.memory, scenario)
    store = evals.make_store(scenario.get("catalog"))
    wants = runs.wants.get(scenario_id)
    kinds = {slot.kind for slot in scope.meals}
    avoid = {rule for person in household.people for rule in person.strict_restrictions}

    def checked(recipe):
        card = ideas.card(recipe, household, scope, pantry, store)
        if recipe.id in dinners.records():
            selected = [r for r in recipes if r.id in wants and r.id != recipe.id]
            reason, total = dinners.check(selected + [recipe], household, scope, pantry, store)
            card.update(can_plan=reason is None, reason=reason, selected_cents=total,
                        source=dinners.source(recipe.id), added=recipe.id in wants)
        return card

    if method == "GET" and parts == ["library"]:
        return {"recipes": [checked(r) for r in recipes if r.id in dinners.records()],
                "limit": scope.max_cook_minutes, "slots": len(scope.meals), "cap_cents": scope.cap_cents,
                "wants": wants}
    if method == "POST" and parts == ["remove"]:
        rid = body.get("recipe_id")
        if not isinstance(rid, str) or rid not in dinners.records():
            raise BridgeError("no such dinner", 404)
        runs.wants.served(scenario_id, {rid})
        return {"wants": runs.wants.get(scenario_id)}

    def new_card(recipe, steps, *rest):
        """The card for a recipe the model wrote: the usual checks, plus the recipe itself."""
        card = ideas.card(recipe, *rest)
        card.update(generated=True, steps=steps, contains=recipe.contains, servings=recipe.servings,
                    ingredients=[ideas.amount(i.quantity, i.unit, i.ingredient) for i in recipe.ingredients],
                    recipe=recipe.model_dump(exclude={"penalty", "id"}) | {"steps": steps})
        if card["unavailable"]:  # the practice store cannot supply it, so it cannot be planned and bought
            card["can_plan"] = False
        return card

    if method == "GET" and parts == []:
        text = query.get("q", [""])[0][:200]
        # OpenAI reads the message when a key is set on the server; without one, or if the
        # call fails, the word matcher answers. Either way the card (who it is safe for,
        # what to buy) is worked out here, never by the model.
        from ui import llm

        units = {i.ingredient: i.unit for r in recipes for i in r.ingredients}
        read = llm.understand(text, recipes, {
            "kinds": kinds, "max_minutes": scope.max_cook_minutes, "avoid": avoid,
            "pantry": [{"id": i.ingredient, "unit": i.unit} for i in pantry.values() if i.quantity > 0],
            "store": [{"id": k, "unit": units.get(k, "each")} for k in store.catalog]})
        found = written = None
        if read:
            found = next((r for r in recipes if r.id == read["recipe_id"]), None)
            if found is None and read["recipe"]:
                written = llm.clean_recipe(read["recipe"], kinds, avoid)
            if found is None and written is None and read["intent"] == "add_meal":
                found = ideas.find(text, recipes)
        else:
            found = ideas.find(text, recipes)
        match = checked(found) if found else None
        if written:
            match = new_card(*written, household, scope, pantry, store)
        return {"asked": text, "match": match,
                "known": [r.name for r in recipes], "wants": wants,
                "intent": read["intent"] if read else None, "reply": read["reply"] if read else None,
                "llm": llm.model() if read else None}
    if method == "GET" and parts == ["pantry"]:
        available = [c for c in map(checked, recipes) if c["can_plan"]]
        available.sort(key=lambda c: (len(c["to_buy"]), c["estimate_cents"], c["name"]))
        return {"ideas": available, "wants": wants,
                "pantry": [ideas.amount(i.quantity, i.unit, i.ingredient) for i in pantry.values() if i.quantity > 0]}
    if method == "POST" and parts == ["want"]:
        recipe = next((r for r in recipes if r.id == body.get("recipe_id")), None)
        if recipe is None and isinstance(body.get("recipe"), dict):
            # A recipe the model wrote, sent back by the app: check and tag it again, then keep it.
            from ui import book, llm

            written = llm.clean_recipe(body["recipe"], kinds, avoid)
            if written is None:
                raise BridgeError("that recipe could not be read")
            if not new_card(*written, household, scope, pantry, store)["can_plan"]:
                raise BridgeError("that recipe is not safe or not possible for this household, so it cannot be added", 409)
            book.add(runs.memory, *written)
            return {"wants": runs.wants.add(scenario_id, written[0].id), "name": written[0].name}
        if recipe is None:
            raise BridgeError("no such recipe", 404)
        if not checked(recipe)["can_plan"]:
            raise BridgeError("that recipe is not safe or not possible for this household, so it cannot be added", 409)
        return {"wants": runs.wants.add(scenario_id, recipe.id), "name": recipe.name}
    raise BridgeError("not found", 404)


def dispatch(runs: Runs, output: Path, method: str, parts: list[str], query: dict, read_json):
    """Shared by the local HTTP server and the hosted WSGI demo."""
    def response(payload, status=200):
        return payload, status

    if parts[:1] == ["store"]:
        from ui.connect import ConnectError

        if runs.hosted:
            raise BridgeError("connecting a real store is off in the hosted demo; run Sous on your computer", 403)
        try:
            if method == "GET" and parts == ["store"]:
                return response(runs.link.view())
            if method == "POST" and parts == ["store", "connect"]:
                from meal_agent import interactive

                return response(runs.link.start(read_json().get("store") or interactive.LIVE_STORE))
            if method == "POST" and parts == ["store", "cancel"]:
                read_json()
                return response(runs.link.cancel())
            if method == "POST" and parts == ["store", "disconnect"]:
                read_json()
                return response(runs.link.disconnect())
        except ConnectError as exc:
            raise BridgeError(str(exc), exc.status) from None
        raise BridgeError("not found", 404)
    if parts == ["household"]:
        from meal_agent import interactive
        from ui.household import HouseholdError

        if method == "POST":
            body = read_json()
            if body.get("reset") is True:
                runs.home.reset()
            else:
                try:
                    runs.home.save(body)
                except HouseholdError as exc:
                    raise BridgeError(str(exc)) from None
        scenario = query.get("scenario", ["memory_demo"])[0]
        if scenario not in {s["id"] for s in interactive.scenarios()}:
            raise BridgeError("unknown scenario")
        view = runs.home.view()
        history = runs.kitchen.log(scenario)
        labels = {"loved": "Loved", "liked": "Liked", "okay": "Okay", "skip": "Skip"}
        for person in view["household"]["people"]:
            person["learned"] = [
                {"date": meal["at"][:10], "text": f"{meal['recipe']} — {labels[rating]}"}
                for meal in reversed(history)
                if (rating := meal["ratings"].get(person["id"])) in labels
            ][:5]
        return response(view)
    if method == "GET" and parts == ["config"]:
        from meal_agent import evals, interactive

        household, _, scope, _ = runs.home.setup()
        return response({
            "household": household.model_dump(),  # who the demo plans for (onboarding, #32)
            "mode": "vercel" if runs.hosted else ("local" if runs.local else "smol cloud"),
            "scenarios": interactive.scenarios(), "cap_cents": scope.cap_cents,
            "llm": __import__("ui.llm", fromlist=["x"]).enabled(),  # is a model reading the chat box (never the key)
            # Live shopping: which stores, whether Notte is set up, and whether a
            # signed-in store profile exists (needed to check out).
            "instacart": cart_jobs.enabled(),
            "instacart_link": bool(os.getenv("INSTACART_API_KEY")),  # official list hand-off available
            "live": {"stores": [], "ready": False, "signed_in": False} if runs.hosted or cart_jobs.enabled() else {
                "stores": interactive.live_stores(), "ready": bool(os.getenv("NOTTE_API_KEY")),
                "signed_in": bool(runs.link.profile_id())},
            # Where traces can be opened; null when tracing is off.
            "traceroot_url": (os.getenv("TRACEROOT_HOST_URL") or "https://app.traceroot.ai")
            if not runs.hosted and os.getenv("TRACEROOT_API_KEY") else None,
        })
    if parts[:1] == ["ideas"]:
        return response(ideas_api(runs, method, parts[1:], query, read_json))
    if method == "GET" and parts == ["receipts"]:
        return response(runs.receipts.summary())
    if method == "GET" and parts == ["chatter"]:
        from ui import extras

        return response({"items": extras.chatter(query.get("items", [""])[0].split(","))})
    if method == "GET" and parts == ["recipe-image"]:
        from ui import extras

        name = query.get("name", [""])[0]
        if name not in {r.name for r in runs.home.setup()[1]}:  # only dishes Sous knows: no open prompt box
            raise BridgeError("no such recipe", 404)
        return response({"image": extras.picture(name)})
    if method == "GET" and parts == ["report"]:
        from ui import report

        return response(report.card(runs, runs.home.setup()[2].cap_cents, fresh="fresh" in query))
    if method == "GET" and parts == ["evals"]:
        return response({"results": latest_evals(output)})
    if parts == ["runs"]:
        if method == "GET":
            return response({"runs": runs.list()})
        options = read_json()
        previous = None
        if "replace_draft" in options:
            previous = runs.get(str(options["replace_draft"]))
            # Carry forward only the original planning options. Read the household,
            # requests and pantry again, just as for a fresh week.
            options = {k: previous.args[k] for k in ("scenario", "store", "live_store", "contingency")
                       if k in previous.args}
        if cart_jobs.enabled() and options.get("store") == "live":
            raise BridgeError("Use the Instacart cart after approving your menu.", 409)
        if previous is not None:
            runs.run_args(options)  # validate before retiring the draft
            previous.supersede_draft(runs.home.setup()[2])
        return response(runs.start(options).view(), HTTPStatus.CREATED)
    if method == "POST" and parts == ["memory", "reset"]:
        read_json()
        runs.forget()
        return response({"ok": True})
    if len(parts) >= 2 and parts[0] == "runs":
        run = runs.get(parts[1])
        if method == "GET" and len(parts) == 2:
            try:
                after = int(query.get("after", ["0"])[0])
            except ValueError:
                raise BridgeError("after must be a number") from None
            return response(run.view(after))
        if method == "GET" and parts[2:] == ["swaps"]:
            from ui import dinners
            options, _ = dinners.swaps(run, query.get("meal", [""])[0])
            return response(options)
        if method == "POST" and parts[2:] == ["reply"]:
            # Resolve ids here. Never accept a recipe or its restriction tags from the client.
            body = read_json()
            if not isinstance(body, dict):
                raise BridgeError("Expected a reply object.")
            payload = body.copy()
            if "replacement" in payload:
                raise BridgeError("Choose a recipe by id.")
            if "swap_id" in payload:
                from ui import dinners
                change = payload.get("change")
                if not isinstance(change, list) or len(change) != 1 or payload.get("approved"):
                    raise BridgeError("Choose one dinner to swap.")
                options, by_id = dinners.swaps(run, change[0])
                rid = payload.pop("swap_id")
                if not isinstance(rid, str) or rid not in {c["recipe_id"] for c in options["choices"]}:
                    raise BridgeError("That recipe is unavailable for this menu.", 409)
                payload["replacement"] = by_id[rid].model_dump()
            run.reply(payload)
            return response({"ok": True})
        if method == "POST" and parts[2:] == ["feedback"]:
            return response({"feedback": runs.save_feedback(run, read_json())})
        if method == "GET" and parts[2:] == ["instacart-link"]:
            # The approved menu's list, handed to Instacart's own shopping-list page (ui/instacart_link.py).
            from ui import instacart_link

            plans = [e["data"]["plan"] for e in run.events if isinstance(e.get("data"), dict) and e["data"].get("plan")]
            approved = any(e["type"] == "menu_decision" and e["data"].get("approved") for e in run.events)
            if not instacart_link.enabled():
                raise BridgeError("the Instacart list link is not set up on this server", 404)
            if not plans or not approved:
                raise BridgeError("approve a menu first", 409)
            url = instacart_link.link("This week's groceries from Sous", plans[-1]["to_buy"])
            if not url:
                raise BridgeError("Instacart did not return a list link. Try again in a moment.", 502)
            return response({"url": url, "items": len(plans[-1]["to_buy"])})
        if method == "GET" and parts[2:] == ["recipe"]:
            # One planned meal opened up: the recipe and why it was chosen (ui/recipe_view.py).
            from meal_agent import interactive
            from ui import ideas, recipe_view

            _, recipes, _, spec = runs.home.setup()
            pantry = ideas.pantry_state(runs.memory, interactive.scenario(spec, run.args.get("scenario", "memory_demo")))
            found = recipe_view.view(run, query.get("meal", [""])[0], recipes, pantry, runs.memory, "warm" in query)
            if found is None:
                raise BridgeError("no such meal in this run's menu", 404)
            return response(found)
        if len(parts) >= 3 and parts[2] == "meals":
            from meal_agent.models import Household, WeekScope

            # Include recipes saved from Chat, but keep the original eaters and week.
            household, recipes, scope, _ = runs.home.setup()
            started = next((e["data"] for e in run.events if e["type"] == "started"), None)
            if started:
                household = Household.model_validate(started["household"])
                scope = WeekScope.model_validate(started["scope"])
            try:
                if method == "GET" and len(parts) == 3:
                    return response(runs.kitchen.meals(run, household, scope, recipes))
                if method == "POST" and len(parts) == 5 and parts[4] == "cooked":
                    return response(runs.kitchen.cook(run, parts[3], read_json(),
                                                            household, scope, recipes))
            except MealError as exc:
                raise BridgeError(str(exc), exc.status) from None
        if method == "POST" and parts[2:] == ["cancel"]:
            read_json()
            run.cancel()
            return response({"ok": True})
    raise BridgeError("not found", 404)

def make_handler(output: Path, local: bool, transport):
    accounts = {}
    lock = threading.Lock()

    def for_account(auth):
        group = "accounts" if auth.user else "guests"
        directory = output / group / auth.account
        with lock:
            if directory not in accounts:
                accounts[directory] = Runs(directory, local, transport)
            return accounts[directory]

    class Handler(BaseHTTPRequestHandler):
        account_runs = accounts
        server_version = "MealAgentUI"

        def log_message(self, format, *args):  # keep the terminal for the launcher's own lines
            pass

        # -- helpers -----------------------------------------------------------

        def send_json(self, payload, status: int = 200, headers=()) -> None:
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for key, value in headers:
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def read_json(self) -> dict:
            if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                raise BridgeError("send JSON with Content-Type: application/json", 415)
            # A page on another site must not be able to start runs or approve a cart.
            origin = self.headers.get("Origin")
            if origin and urlsplit(origin).netloc != self.headers.get("Host"):
                raise BridgeError("cross-site requests are refused", 403)
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 <= length <= MAX_BODY:
                raise BridgeError("request body too large", 413)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                raise BridgeError("body is not valid JSON") from None
            if not isinstance(body, dict):
                raise BridgeError("body must be a JSON object")
            return body

        def route(self, method: str) -> None:
            url = urlsplit(self.path)
            parts = [p for p in url.path.split("/") if p]
            try:
                if parts[:1] != ["api"]:
                    if method != "GET":
                        raise BridgeError("not found", 404)
                    return self.static(url.path)
                auth = Auth(self.headers.get("Cookie"), secure=False, isolate_guests=True)
                auth.check_account(self.headers.get("X-Sous-Account"))
                if parts[1:2] == ["auth"]:
                    body = self.read_json() if method == "POST" else {}
                    result = auth.handle(method, parts[2:], body, origin=self.headers.get("Origin"),
                                         host=self.headers.get("Host"))
                    if method == "POST":
                        cart_jobs.expire_guest(auth)
                    return self.send_json(result, headers=auth.headers)
                active = for_account(auth)
                if cart_jobs.enabled() and parts[1:2] in (["store"], ["cart-runs"]):
                    body = self.read_json() if method == "POST" else {}
                    result = cart_jobs.handle(auth, False, method, parts[1:], body, self.headers.get("Origin"),
                                              self.headers.get("Host", ""), active)
                    return self.send_json(result, headers=auth.headers)
                self.send_json(*dispatch(active, active.output, method, parts[1:], parse_qs(url.query), self.read_json),
                               headers=auth.headers)
            except BridgeError as exc:
                self.send_json({"error": str(exc)}, exc.status)
            except Exception as exc:  # never drop the connection without an answer
                self.send_json({"error": f"{type(exc).__name__}: {exc}"}, 500)

        def do_GET(self):
            self.route("GET")

        def do_POST(self):
            self.route("POST")

        # -- static pages ------------------------------------------------------

        def static(self, path: str) -> None:
            target = (STATIC / path.lstrip("/")).resolve()
            if target.is_dir():
                target = target / "index.html"
            if STATIC not in target.parents or not target.is_file():
                raise BridgeError("not found", 404)
            body = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", mimetypes.guess_type(target.name)[0] or "application/octet-stream")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

    return Handler


def make_server(host: str, port: int, output: Path, local: bool, transport=None) -> ThreadingHTTPServer:
    output.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer((host, port), make_handler(output, local, transport))
    server.daemon_threads = True
    return server


def serve(host: str, port: int, output: Path, local: bool, say=print) -> None:
    server = make_server(host, port, output, local)
    display_host = "localhost" if host == "127.0.0.1" and Auth("", secure=False).enabled else host
    say(f"Demo UI on http://{display_host}:{server.server_port}  (runs: {'this computer' if local else 'smol cloud'})")
    if host not in ("127.0.0.1", "localhost", "::1"):
        say("Warning: anyone who can reach this address can approve an order.")
    def maintain():
        while not closing.wait(300):
            try:
                cart_jobs.sweep()
            except BridgeError:
                continue

    closing = threading.Event()
    if cart_jobs.enabled():
        threading.Thread(target=maintain, daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        say("Stopping")
    finally:
        closing.set()
        for account in list(server.RequestHandlerClass.account_runs.values()):
            account.shutdown()
        server.server_close()
