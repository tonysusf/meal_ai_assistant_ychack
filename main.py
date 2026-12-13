"""Launch an agent run in a smol cloud machine (default) or on this computer."""
import argparse
import json
import os
import sys
from contextlib import redirect_stdout
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from uuid import uuid4

from dotenv import load_dotenv
from rich.console import Console

ROOT = Path(__file__).resolve().parent
GUEST = "/tmp/app"
# Keys forwarded into the guest. SMOL_CLOUD_TOKEN stays on the host.
GUEST_KEYS = (
    "NOTTE_API_KEY", "NOTTE_VIEWER", "NOTTE_PROFILE_ID", "NOTTE_VAULT_ID",
    "TRACEROOT_API_KEY", "TRACEROOT_HOST_URL",
    "OPENAI_API_KEY", "ANTHROPIC_API_KEY",
)
SECRETS = ("NOTTE_API_KEY", "TRACEROOT_API_KEY", "SMOL_CLOUD_TOKEN", "OPENAI_API_KEY", "ANTHROPIC_API_KEY")
log = Console(stderr=True, markup=False, highlight=False)


def sources() -> list[Path]:
    """Files uploaded to the guest: the worker, the package and the locked deps."""
    files = [ROOT / "worker.py", ROOT / "pyproject.toml", ROOT / "uv.lock"]
    package = ROOT / "meal_agent"
    return files + sorted(p for p in package.rglob("*") if p.suffix in (".py", ".json")
                          and "__pycache__" not in p.parts)


def prepare(machine) -> None:
    """Upload the worker and install its locked dependencies in the guest."""
    from smol import ExecOptions

    dirs = sorted({f"{GUEST}/{p.parent.relative_to(ROOT)}" for p in sources()})
    machine.exec(["mkdir", "-p", *dirs], ExecOptions(timeout=30))
    for path in sources():
        machine.write_file(f"{GUEST}/{path.relative_to(ROOT)}", path.read_bytes())
    setup = machine.exec(
        ["uv", "sync", "--locked", "--no-default-groups"],
        ExecOptions(workdir=GUEST, timeout=300),
    )
    if setup.exit_code:
        raise RuntimeError(f"Worker setup failed. {setup.stderr[-800:]}")


def run_cloud(task: str, args: dict, out: Path) -> list[str]:
    from smol import ConnectOptions, ExecOptions, Machine, MachineConfig

    config = MachineConfig(
        image="ghcr.io/astral-sh/uv:python3.12-bookworm-slim",
        command=["sleep", "1800"], network=True, ttl_seconds=1800,
    )
    log.print("Starting smol cloud machine")
    with Machine.create(config, ConnectOptions(target="cloud")) as machine:
        log.print(f"Preparing worker on {machine.id}")
        prepare(machine)

        env = {key: os.environ[key] for key in GUEST_KEYS if os.getenv(key)}
        log.print(f"Running task {task}")
        result = machine.exec(
            [f"{GUEST}/.venv/bin/python", f"{GUEST}/worker.py"],
            ExecOptions(workdir=GUEST, timeout=1500,
                        stdin=json.dumps({"task": task, "args": args, "env": env})),
        )
        if result.exit_code:
            raise RuntimeError(f"Worker failed. {result.stderr[-800:]}")
        files = json.loads(machine.read_file(f"{GUEST}/out/result.json"))["files"]
        for name in files:
            (out / name).write_bytes(machine.read_file(f"{GUEST}/out/{name}"))
        return files


def execute(task: str, args: dict, output: Path, local: bool) -> Path:
    output.mkdir(parents=True, exist_ok=True)
    destination = output / (datetime.now(UTC).strftime("%Y%m%d_%H%M%S_") + uuid4().hex[:8])
    with TemporaryDirectory(dir=output) as tmp:
        directory = Path(tmp)
        if local:
            with redirect_stdout(sys.stderr):
                from worker import run

                log.print(f"Running task {task} locally")
                run(task, args, directory)
            (directory / "result.json").unlink()
        else:
            run_cloud(task, args, directory)
        directory.rename(destination)
    return destination


def show_cart(result: dict) -> None:
    quote = result.get("quote") or {}
    for line in result["log"]:
        log.print(f"  {line}")
    log.print("")
    log.print(f"Meals: " + ", ".join(f"{m}={r}" for m, r in result["plan"]["meals"].items()))
    for l in quote.get("lines", []):
        log.print(f"  {l['quantity']} x {l['product']} ({l['package_size']})  "
                  f"${l['price_cents'] * l['quantity'] / 100:.2f}  [{l['label_status']}]")
    total = sum(l["price_cents"] * l["quantity"] for l in quote.get("lines", [])) + sum(
        quote.get(k, 0) for k in ("fees_cents", "tax_cents", "tip_cents", "weight_reserve_cents"))
    if quote:
        log.print(f"  Total with fees, tax and reserve: ${total / 100:.2f}  "
                  f"(cap ${result['cap_cents'] / 100:.2f})")
    review = result.get("review")
    if review:
        money = lambda c: "—" if c is None else f"${c / 100:.2f}"
        log.print("")
        log.print("=== You are about to buy (read from the store's final checkout page) ===")
        log.print(f"  Store:     {result['authorization']['store']} ({result['authorization']['fulfillment']})")
        log.print(f"  Address:   {review.get('address') or '—'}")
        log.print(f"  Delivery:  {review.get('delivery') or '—'}")
        log.print(f"  Payment:   {review.get('payment') or '—'}")
        log.print(f"  Items ({review.get('item_count') or '?'}): {money(review.get('items_cents'))}   "
                  f"fees {money(review.get('fees_cents'))}   tip {money(review.get('tip_cents'))}   "
                  f"tax {money(review.get('tax_cents'))}")
        log.print(f"  Store total now: {money(review.get('total_cents'))}   "
                  f"hard cap: ${result['cap_cents'] / 100:.2f}")
        log.print(f"  Place-order button reached: {'yes' if review.get('ready_to_place') else 'no'}")
        for b in review.get("blockers") or []:
            log.print(f"  BLOCKER: {b}")


def approve_and_checkout(directory: Path, ns) -> Path:
    """Show the cart, ask for explicit approval, then run checkout as a separate task."""
    result = json.loads((directory / "live_result.json").read_text(encoding="utf-8"))
    show_cart(result)
    if result["status"] != "awaiting_approval":
        log.print(f"Stopped: {result['status']} {result.get('blocker') or ''}")
        return directory
    auth = result["authorization"]
    review = result.get("review")
    if review and not review.get("ready_to_place"):
        log.print("Stopped at the review page: not ready to place (see blockers). Nothing was ordered.")
        return directory
    if ns.quote_only or not os.getenv("NOTTE_PROFILE_ID"):
        log.print("Cart built; stopping before checkout (quote only, or no logged-in profile).")
        return directory
    log.print("")
    log.print(f"Authorize an order at {auth['store']} ({auth['fulfillment']}) for at most "
              f"${auth['max_charge_cents'] / 100:.2f}, cart {auth['cart_hash']}?")
    typed = input(f"Type the cart code {auth['cart_hash'][:6]} to approve, anything else to cancel: ")
    if typed.strip() != auth["cart_hash"][:6]:
        log.print("Not approved. Nothing was ordered.")
        return directory
    args = {"quote": result["quote"], "authorization": auth}
    return execute("checkout", args, ns.output, ns.local)


def login(store_name: str) -> int:
    """Create a Notte profile and let the user sign in to the store themselves.

    Opens Notte's live, interactive browser view on this computer. The password or
    one-time code goes from the user's keyboard into the remote browser; it never
    passes through this code. Polls until the store shows a signed-in account.
    """
    import time

    from notte_sdk import NotteClient
    from pydantic import BaseModel

    from meal_agent.browser import NOTTE_URL
    from meal_agent.shopping import PROFILES

    class SignedIn(BaseModel):
        signed_in: bool
        address_or_zip: str | None = None

    profile = PROFILES[store_name]
    client = NotteClient(api_key=os.environ["NOTTE_API_KEY"], server_url=NOTTE_URL)
    created = client.profiles.create(name=f"meal-agent-{store_name}")
    log.print(f"Created Notte profile {created.profile_id}")
    with client.Session(profile={"id": created.profile_id, "persist": True},
                        max_duration_minutes=15, open_viewer=False) as session:
        session.execute(type="goto", url=profile.orders_url)
        session.viewer_cdp()
        log.print(f"Live browser opened (Notte session {session.session_id}).")
        log.print("Sign in there, set your delivery address, and save a payment method")
        log.print("(ideally a virtual card with a hard limit). Waiting up to 12 minutes...")
        deadline = time.monotonic() + 12 * 60
        while time.monotonic() < deadline:
            time.sleep(15)
            try:
                state = session.scrape(response_format=SignedIn, instructions=(
                    "Is a user signed in to this store (account menu or name visible, no login "
                    "form or 'Log in' button)? What delivery address or ZIP is shown?"))
            except Exception:
                continue
            if state.signed_in:
                log.print(f"Signed in. Delivery location: {state.address_or_zip or 'unknown'}")
                time.sleep(20)  # let the user finish address/payment edits
                break
        else:
            log.print("Did not detect a sign-in; the profile was not confirmed.")
            return 1
    log.print("Saved. Add this line to .env:")
    log.print(f"NOTTE_PROFILE_ID={created.profile_id}")
    return 0


def http_url(value: str) -> str:
    parsed = urlsplit(value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None:
        raise argparse.ArgumentTypeError("Provide an HTTP(S) URL without embedded credentials")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", action="store_true", help="Skip smol. Still uses a live Notte browser.")
    parser.add_argument("--output", type=Path, default=Path("outputs"), help="Parent directory for runs")
    tasks = parser.add_subparsers(dest="task", required=True)
    smoke = tasks.add_parser("smoke", help="Open the store in Notte and screenshot it")
    smoke.add_argument("store_url", type=http_url)
    tasks.add_parser("eval", help="Offline evals: 4 scenarios before/after, plus the pantry-memory demo")
    login_cmd = tasks.add_parser("login", help="Sign in to the store once, in a saved Notte profile")
    login_cmd.add_argument("--store", default="instacart-safeway")
    shop = tasks.add_parser("shop", help="Live: build the real cart, ask for approval, then check out")
    shop.add_argument("--store", default="instacart-safeway")
    shop.add_argument("--scenario", default="normal", help="pantry from fixtures/scenarios.json")
    shop.add_argument("--cap", type=float, help="hard cap in dollars (default from fixtures)")
    shop.add_argument("--quote-only", action="store_true",
                      help="stop after showing the final review page; never ask to place the order")
    shop.add_argument("--no-review", action="store_true", help="skip walking checkout to the review page")
    shop.add_argument("--answer", action="append", default=[], metavar="INGREDIENT=QTY",
                      help="answer to a pantry question, e.g. rice=0.75")
    ui = tasks.add_parser("ui", help="Demo UI and run bridge: start runs, watch steps, approve menu and cart")
    ui.add_argument("--host", default="127.0.0.1", help="Address to listen on. It can approve orders: keep it local")
    ui.add_argument("--port", type=int, default=8000)
    ns = parser.parse_args()

    load_dotenv(ROOT / ".env")
    required = ["NOTTE_API_KEY"] if ns.task in ("smoke", "shop", "login") else []
    if ns.task == "login":
        ns.local = True
    if not ns.local:
        required.append("SMOL_CLOUD_TOKEN")
    missing = [name for name in required if not os.getenv(name)]
    if missing:
        parser.error("Missing " + ", ".join(missing) + ". Set environment variables or use .env")
    if not os.getenv("TRACEROOT_API_KEY"):
        log.print("TraceRoot disabled (no API key)")

    if ns.task == "login":
        return login(ns.store)
    if ns.task == "ui":
        from ui.server import serve

        serve(ns.host, ns.port, ns.output, ns.local, log.print)
        return 0

    args = {"store_url": ns.store_url} if ns.task == "smoke" else {}
    if ns.task == "shop":
        args = {"store": ns.store, "scenario": ns.scenario, "review": not ns.no_review,
                "answers": {k: float(v) for k, v in (a.split("=", 1) for a in ns.answer)}}
        if ns.cap:
            args["cap_cents"] = round(ns.cap * 100)
    try:
        directory = execute(ns.task, args, ns.output, ns.local)
        if ns.task == "shop":
            directory = approve_and_checkout(directory, ns)
    except Exception as exc:
        message = str(exc)
        for name in SECRETS:
            if os.getenv(name):
                message = message.replace(os.environ[name], "[redacted]")
        log.print(f"{type(exc).__name__}: {message}")
        return 1
    log.print(f"Saved files in {directory.resolve()}")
    if (directory / "order.json").exists():
        order = json.loads((directory / "order.json").read_text(encoding="utf-8"))
        log.print(f"Order: {order['status']} {order.get('order_id') or ''} ${order['total_cents'] / 100:.2f}")
    if (directory / "results.md").exists():
        sys.stdout.write((directory / "results.md").read_text(encoding="utf-8").split("## Decision logs")[0])
    return 0


if __name__ == "__main__":
    sys.exit(main())
