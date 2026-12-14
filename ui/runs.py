"""Host side of the run bridge (#24): start an `interactive` run and talk to it.

A run is the worker process plus its mailbox (see `meal_agent/events.py`):
the worker appends events to `out/events.jsonl` and waits for replies in
`out/replies.jsonl`. `LocalTransport` runs the worker on this computer;
`CloudTransport` runs it in a smol machine and reaches the two files with
`machine.read_file` / `machine.write_file`. Everything above the transport is
the same in both modes.

A reply is accepted only for an event that is waiting for one, and only once.
"""
import json
import os
import subprocess
import sys
import threading
import time
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from ui.meals import Kitchen, names_of
from ui.ideas import Wants
from ui.connect import StoreLink
from ui.household import HouseholdStore
from ui.receipts import Receipts

from meal_agent.events import EVENTS, REPLIES

ROOT = Path(__file__).resolve().parent.parent
RUN_SECONDS = 1800  # same bound as the smol machine's TTL; a live shop plus two approvals fits
KEPT = (EVENTS, "pantry.jsonl", "run.json")  # files kept from each run
FEEDBACK = {"just_right", "too_much", "ran_out"}


class BridgeError(Exception):
    """A request the bridge refuses. `status` is the HTTP status to answer with."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class LocalTransport:
    """The worker as a subprocess on this computer; its mailbox is a folder on disk."""

    poll_seconds = 0.2

    def __init__(self, directory: Path):
        self.out = directory / "out"
        self.directory = directory
        self.process: subprocess.Popen | None = None

    def start(self, request: dict, note) -> None:
        self.out.mkdir(parents=True)
        request_file = self.directory / "request.json"
        request_file.touch(mode=0o600)
        request_file.write_text(json.dumps(request), encoding="utf-8")
        note("Starting the agent on this computer")
        with (self.directory / "worker.log").open("wb") as worker_log:
            self.process = subprocess.Popen(
                [sys.executable, str(ROOT / "worker.py"), "--request", str(request_file)],
                cwd=self.directory, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=worker_log,
                env={k: v for k, v in os.environ.items()
                     if k not in ("SESSION_SECRET", "NOTTE_PROFILE_ID", "NOTTE_VAULT_ID",
                                  "DATABASE_URL", "DATABASE_URL_UNPOOLED")},
            )

    def read_events(self) -> str:
        try:
            return (self.out / EVENTS).read_text(encoding="utf-8")
        except FileNotFoundError:
            return ""

    def write_replies(self, text: str) -> None:
        (self.out / REPLIES).write_text(text, encoding="utf-8")

    def exited(self) -> str | None:
        """None while the worker runs or after a clean exit; else why it died."""
        if self.process is None or self.process.poll() in (None, 0):
            return None
        log = (self.directory / "worker.log").read_text(encoding="utf-8", errors="replace")
        return f"worker exited with code {self.process.returncode}. {log[-600:]}"

    def close(self) -> None:
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(5)
            except subprocess.TimeoutExpired:
                self.process.kill()


class CloudTransport:
    """The worker inside a smol machine. Only the mailbox files cross the boundary."""

    poll_seconds = 1.0

    def __init__(self, directory: Path):
        self.out = directory / "out"
        self.stack = ExitStack()
        self.machine = None

    def start(self, request: dict, note) -> None:
        import main as launcher  # the launcher's upload list and guest layout
        from smol import ConnectOptions, ExecOptions, Machine, MachineConfig

        self.guest = launcher.GUEST
        self.out.mkdir(parents=True)
        config = MachineConfig(
            image="ghcr.io/astral-sh/uv:python3.12-bookworm-slim",
            command=["sleep", str(RUN_SECONDS)], network=True, ttl_seconds=RUN_SECONDS,
        )
        note("Starting a smol machine")
        machine = self.stack.enter_context(Machine.create(config, ConnectOptions(target="cloud")))
        note(f"Installing the agent on {machine.id}")
        launcher.prepare(machine)
        machine.exec(["mkdir", "-p", f"{self.guest}/out"], ExecOptions(timeout=30))
        machine.write_file(f"{self.guest}/out/{EVENTS}", b"")
        machine.write_file(f"{self.guest}/out/{REPLIES}", b"")
        # The request carries the Notte, TraceRoot and LLM keys, never the smol token.
        # The worker deletes the file as soon as it has read it.
        machine.write_file(f"{self.guest}/request.json", json.dumps(request).encode(), 0o600)
        note("Starting the agent in the smol machine")
        started = machine.exec(
            [f"{self.guest}/.venv/bin/python", f"{self.guest}/worker.py",
             "--request", f"{self.guest}/request.json"],
            ExecOptions(workdir=self.guest, timeout=RUN_SECONDS, background=True),
        )
        if started.exit_code:
            raise RuntimeError(f"Worker did not start. {started.stderr[-600:]}")
        self.machine = machine

    def read_events(self) -> str:
        if self.machine is None:
            return ""
        return self.machine.read_file(f"{self.guest}/out/{EVENTS}").decode("utf-8", errors="replace")

    def write_replies(self, text: str) -> None:
        self.machine.write_file(f"{self.guest}/out/{REPLIES}", text.encode())

    def exited(self) -> str | None:
        return None  # a dead worker shows up as no "finished" event before the deadline

    def close(self) -> None:
        """Bring the run's files home, then delete the machine, even on failure."""
        try:
            if self.machine is not None:
                for name in KEPT:
                    try:
                        (self.out / name).write_bytes(self.machine.read_file(f"{self.guest}/out/{name}"))
                    except Exception:  # a run that stopped early has fewer files
                        continue
        finally:
            self.machine = None
            self.stack.close()


class Run:
    """One interactive run: its events so far, its state, and its replies."""

    def __init__(self, run_id: str, args: dict, transport, on_finish):
        self.id = run_id
        self.args = args
        self.transport = transport
        self.on_finish = on_finish
        self.created = datetime.now(UTC).isoformat(timespec="seconds")
        self.state = "starting"  # starting -> running -> finished | failed | cancelled
        self.note = "Queued"
        self.error: str | None = None
        self.events: list[dict] = []
        self.replies: list[dict] = []
        self.lock = threading.Lock()
        self.deadline = time.monotonic() + RUN_SECONDS
        self.ended = False  # the worker reported "finished"; the run is being wrapped up
        self.feedback: dict | None = None

    # -- driven by the run's own thread -------------------------------------

    def drive(self, request: dict) -> None:
        try:
            self.transport.start(request, self._note)
            with self.lock:
                if self.state == "starting":
                    self.state = "running"
            while self.state == "running" and not self.ended:
                self._collect()
                if self.state != "running" or self.ended:
                    break
                died = self.transport.exited()
                if died:
                    self._collect()  # events written just before it died
                    if self.state == "running" and not self.ended:
                        self._end("failed", died)
                elif time.monotonic() > self.deadline:
                    self._end("failed", f"no result after {RUN_SECONDS} seconds")
                else:
                    time.sleep(self.transport.poll_seconds)
        except Exception as exc:
            self._end("failed", f"{type(exc).__name__}: {exc}")
        finally:
            # Wrap up before the run reports "finished": results home, machine deleted,
            # pantry memory saved. Otherwise the next run could start without the memory.
            try:
                self.transport.close()
                if self.finished_event() is not None:
                    self.on_finish(self)
            except Exception as exc:
                self._end("failed", f"{type(exc).__name__}: {exc}")
            with self.lock:
                if self.state == "running" and self.ended:
                    self.state = "finished"

    def _note(self, text: str) -> None:
        self.note = text

    def _collect(self) -> None:
        lines = self.transport.read_events().splitlines()
        with self.lock:
            for line in lines[len(self.events):]:
                try:
                    event = json.loads(line)
                except ValueError:  # a line still being written
                    break
                self.events.append(event)
                self.note = event["type"]
                if event["type"] == "finished":
                    self.ended = True
                    self.note = "Wrapping up"

    def _end(self, state: str, error: str | None = None) -> None:
        with self.lock:
            if self.state in ("starting", "running"):
                self.state, self.error = state, error

    # -- called from the API ---------------------------------------------------

    def waiting(self) -> dict | None:
        """The event the run is blocked on, if any."""
        answered = {r["reply_to"] for r in self.replies}
        for event in reversed(self.events):
            if event["data"].get("wait"):
                timed_out = any(e["type"] == "timeout" and e["data"].get("waiting_for") == event["seq"]
                                for e in self.events)
                return None if event["seq"] in answered or timed_out else event
        return None

    def finished_event(self) -> dict | None:
        return next((e for e in self.events if e["type"] == "finished"), None)

    def reply(self, payload: dict) -> None:
        if not isinstance(payload, dict) or not isinstance(payload.get("reply_to"), int):
            raise BridgeError("reply_to must be the seq of the event being answered")
        with self.lock:
            if self.state != "running":
                raise BridgeError(f"run is {self.state}; it is not waiting for anything", 409)
            waiting = self.waiting()
            if waiting is None or waiting["seq"] != payload["reply_to"]:
                raise BridgeError("the run is not waiting for a reply to that event", 409)
            self.replies.append(payload)
            self.transport.write_replies("".join(json.dumps(r) + "\n" for r in self.replies))

    def cancel(self) -> None:
        self._end("cancelled", "cancelled from the UI")

    def supersede_draft(self, scope) -> None:
        """Retire only a waiting, unapproved menu whose planning limits changed."""
        with self.lock:
            waiting = self.waiting()
            original = next((e["data"]["scope"] for e in self.events if e["type"] == "started"), None)
            approved = any(e["type"] == "menu_decision" and e["data"].get("approved") for e in self.events)
            if (self.state != "running" or self.ended or approved or not original or not waiting
                    or waiting["type"] not in ("question", "menu_approval")):
                raise BridgeError("The menu is no longer an open draft.", 409)
            if (len(original["meals"]) == len(scope.meals)
                    and original["max_cook_minutes"] == scope.max_cook_minutes
                    and original["cap_cents"] == scope.cap_cents):
                raise BridgeError("The menu already uses the saved limits.", 409)
            self.state, self.note = "cancelled", "Replaced after House rules changed"

    def summary(self) -> dict:
        """What a list of runs needs: how it ended and the numbers the evals score."""
        done = (self.finished_event() or {}).get("data", {})
        order = done.get("order") or {}
        return {
            "id": self.id, "state": self.state, "created": self.created, "args": self.args,
            "result": done.get("status"), "blocker": done.get("blocker"),
            "questions": len(done.get("asked", [])) if done else None,
            "changed_meals": done.get("changed_meals"),
            "total_cents": order.get("total_cents"), "order_id": order.get("order_id"),
            "pantry_events_added": done.get("events_added"),
            "trace_id": done.get("trace_id"), "steps": len(self.events),
            "feedback": self.feedback,
        }

    def view(self, after: int = 0) -> dict:
        with self.lock:
            waiting = self.waiting() if self.state == "running" else None
            return {
                "id": self.id, "state": self.state, "note": self.note, "error": self.error,
                "created": self.created, "args": self.args,
                "waiting": waiting["seq"] if waiting else None,
                "events": [e for e in self.events if e["seq"] > after],
            }


class Runs:
    """All runs started from this UI server, and the pantry memory carried between them."""

    hosted = False

    def __init__(self, output: Path, local: bool, transport=None):
        self.output = output
        self.local = local
        self.transport = transport or (LocalTransport if local else CloudTransport)
        self.runs: dict[str, Run] = {}
        self.threads: list[threading.Thread] = []
        self.lock = threading.Lock()
        self.memory = output / "memory"
        self.kitchen = Kitchen(self.memory)  # cooked meals and ratings (#22)
        self.receipts = Receipts(output)  # one per confirmed order (#26)
        self.wants = Wants(self.memory)  # recipes asked for with "Add to the week" (#31)
        self.home = HouseholdStore(self.memory)  # who we plan for, and the cap (#32)
        self.link = StoreLink(self.memory)  # a real store account, connected from the app (#32)

    def _memory_file(self, scenario: str) -> Path:
        return self.memory / f"pantry_{scenario}.jsonl"

    def run_args(self, body: dict) -> dict:
        from meal_agent import interactive

        known = {s["id"] for s in interactive.scenarios()}
        scenario = body.get("scenario", "memory_demo")
        store = body.get("store", "fixture")
        if scenario not in known:
            raise BridgeError(f"unknown scenario; choose one of {sorted(known)}")
        if store not in ("fixture", "compare", "live"):
            raise BridgeError('store must be "fixture", "compare" or "live"')
        live_store = body.get("live_store", interactive.LIVE_STORE)
        if store == "live" and live_store not in interactive.live_stores():
            raise BridgeError(f"live_store must be one of {interactive.live_stores()}")
        if store == "live" and not os.getenv("NOTTE_API_KEY"):
            raise BridgeError("the live store needs NOTTE_API_KEY; use the demo store or add the key")
        args = {"scenario": scenario, "store": store,
                "contingency": body.get("contingency", True) is not False,
                "wait_seconds": min(float(body.get("wait_seconds", 300)), 600)}
        if store == "live":
            args["live_store"] = live_store
        saved = self.home.saved()
        if saved:  # the household set up in the app, and its cap
            args["home"] = saved
        # Pantry memory: what the household told us in earlier runs of this scenario.
        memory = self._memory_file(scenario)
        if body.get("memory", True) is not False and memory.exists():
            args["pantry"] = memory.read_text(encoding="utf-8").splitlines()
        # Meal memory: a recipe someone said to skip becomes the planner's last choice.
        if body.get("memory", True) is not False:
            skips = self.kitchen.skips(scenario, names_of(self.home.setup()[0]))
            if skips:
                args["skip_recipes"] = skips
            wants = self.wants.get(scenario)
            if wants:
                args["want_recipes"] = wants
        from ui import book

        added = book.recipes(self.memory)
        # Only explicitly requested library meals enter a run. Keep benchmark menus unchanged.
        if any(w.startswith("pdr_") for w in args.get("want_recipes", [])):
            from ui import dinners
            added.extend(r for r in dinners.recipes(self.home.setup()[0]) if r.id in args["want_recipes"])
        if added:
            args["extra_recipes"] = [r.model_dump(exclude={"penalty"}) for r in added]

        return args

    def start(self, body: dict) -> Run:
        args = self.run_args(body)
        with self.lock:
            if any(r.state in ("starting", "running") for r in self.runs.values()):
                raise BridgeError("a run is already in progress; finish or cancel it first", 409)
            run_id = datetime.now(UTC).strftime("%Y%m%d_%H%M%S_") + uuid4().hex[:8]
            directory = self.output / run_id
            directory.mkdir(parents=True)
            run = Run(run_id, {k: v for k, v in args.items() if k != "pantry"} | {"memory": "pantry" in args},
                      self.transport(directory), self._finished)
            self.runs[run_id] = run
        import main as launcher

        env = {} if self.local else {k: os.environ[k] for k in launcher.GUEST_KEYS if os.getenv(k)}
        env["NOTTE_PROFILE_ID"] = self.link.profile_id() or ""
        # The UI exposes the viewer only in the owner's event stream.
        env["NOTTE_VAULT_ID"] = ""
        env["NOTTE_VIEWER"] = ""
        request = {"task": "interactive", "args": args, "env": env}
        thread = threading.Thread(target=run.drive, args=(request,), name=f"run-{run_id}", daemon=True)
        self.threads.append(thread)
        thread.start()
        return run

    def _finished(self, run: Run) -> None:
        """Keep what the household confirmed, so the next run does not ask again."""
        self.receipts.save(run)
        done = (run.finished_event() or {}).get("data", {})
        if done.get("status") == "ordered":
            self.wants.served(run.args["scenario"], set(done["plan"]["meals"].values()))
        ledger = self.output / run.id / "out" / "pantry.jsonl"
        if ledger.exists():
            self.memory.mkdir(parents=True, exist_ok=True)
            self._memory_file(run.args["scenario"]).write_bytes(ledger.read_bytes())

    def get(self, run_id: str) -> Run:
        run = self.runs.get(run_id)
        if run is None:
            raise BridgeError("no such run", 404)
        return run

    def list(self) -> list[dict]:
        return [r.summary() for r in sorted(self.runs.values(), key=lambda r: r.id, reverse=True)]

    def save_feedback(self, run: Run, body: dict) -> dict:
        """Order-level feedback on quantity (#19). Stored with the run for #10 to read."""
        amount = body.get("amount")
        if amount not in FEEDBACK:
            raise BridgeError(f"amount must be one of {sorted(FEEDBACK)}")
        note = body.get("note") or ""
        if not isinstance(note, str) or len(note) > 500:
            raise BridgeError("note must be text of at most 500 characters")
        if run.finished_event() is None:
            raise BridgeError("feedback is for a run that has finished", 409)
        run.feedback = {"amount": amount, "note": note.strip()}
        target = self.output / run.id / "out"
        target.mkdir(parents=True, exist_ok=True)
        (target / "feedback.json").write_text(json.dumps(run.feedback) + "\n", encoding="utf-8")
        return run.feedback

    def shutdown(self, timeout: float = 30) -> None:
        """Cancel anything still running and wait for its machine to be deleted."""
        for run in self.runs.values():
            run.cancel()
        for thread in self.threads:
            thread.join(timeout)

    def forget(self) -> None:
        """Clear pantry memory, so the next run starts from the scenario's pantry."""
        if self.memory.exists():
            for f in self.memory.glob("pantry_*.jsonl"):
                f.unlink()
        self.kitchen.forget()
        self.wants.forget()
        from ui import book

        book.forget(self.memory)
