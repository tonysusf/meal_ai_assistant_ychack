"""Cart-only jobs. Real actions never enter the Vercel demo replay."""

import hashlib
import logging
import os
import secrets
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ui import instacart as ic
from ui.runs import BridgeError

log = logging.getLogger(__name__)


def enabled():
    return bool(
        os.getenv("DATABASE_URL")
        and os.getenv("NOTTE_API_KEY")
        and len(os.getenv("SESSION_SECRET", "").encode()) >= 32
    )


def owner_key(auth):
    return ("user:" if auth.user else "guest:") + auth.account


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


@contextmanager
def database():
    try:
        with psycopg.connect(
            os.environ["DATABASE_URL"],
            connect_timeout=8,
            row_factory=dict_row,
            autocommit=True,
        ) as db:
            yield db
    except psycopg.Error:
        raise BridgeError("Store storage unavailable. Please retry.", 503) from None


def one(db, sql, *args):
    return db.execute(sql, args).fetchone()


def connection(db, owner):
    return one(
        db,
        """SELECT * FROM instacart_connections WHERE owner=%s AND state!='revoked'
                      AND (expires_at IS NULL OR expires_at>now())""",
        owner,
    )


def check(db, owner):
    link = connection(db, owner)
    if not link:
        raise BridgeError("Connect Instacart first.", 409)
    return link


def stop(session):
    if session:
        browser = ic.attach(session)
        if str(getattr(getattr(browser, "response", None), "status", "")).lower() not in (
            "closed",
            "stopped",
            "expired",
        ):
            browser.stop()


def cleanup(db, owner):
    row = one(
        db,
        """UPDATE instacart_connections SET state='revoked' WHERE owner=%s
                     RETURNING profile_id, session_id, session_until""",
        owner,
    )
    if not row:
        return
    db.execute(
        "UPDATE shopping_runs SET state='cancelled',token_hash=NULL WHERE owner=%s",
        (owner,),
    )
    try:
        if row["session_id"] and row["session_until"] > datetime.now(UTC):
            stop(row["session_id"])
        if ic.client().profiles.delete(profile_id=row["profile_id"]):
            db.execute(
                "DELETE FROM instacart_connections WHERE profile_id=%s",
                (row["profile_id"],),
            )
    except Exception as exc:  # noqa: BLE001 - redact SDK errors containing session URLs
        log.warning("Retrying profile cleanup later (%s)", type(exc).__name__)


def recover(db, owner):
    # A previous worker lease is never valid beyond its machine lifetime.
    db.execute(
        """UPDATE shopping_runs SET state='paused',token_hash=NULL,
                message='Worker interrupted. Resume to recheck the cart.'
                WHERE owner=%s AND state IN ('queued','running') AND updated_at<now()-interval '35 minutes'""",
        (owner,),
    )
    db.execute(
        """UPDATE instacart_connections SET session_id=NULL, session_until=NULL,
                state=CASE WHEN state='review' THEN 'connected' ELSE state END
                WHERE owner=%s AND session_until<=now() AND state!='login'""",
        (owner,),
    )


def sweep():
    if not enabled():
        return
    with database() as db:
        rows = db.execute("""SELECT owner FROM instacart_connections WHERE state='revoked'
                          OR expires_at<=now() OR (state='login' AND session_until<=now())
                          ORDER BY updated_at LIMIT 25""").fetchall()
        for row in rows:
            cleanup(db, row["owner"])
        db.execute("""UPDATE instacart_connections SET session_id=NULL,session_until=NULL,
                      state=CASE WHEN state='review' THEN 'connected' ELSE state END
                      WHERE session_until<=now() AND state IN ('review','reconnect')""")
        db.execute("""UPDATE shopping_runs SET state='paused',token_hash=NULL,
                      message='Worker interrupted. Resume to recheck the cart.'
                      WHERE state IN ('queued','running') AND updated_at < now()-interval '35 minutes'""")


def expire_guest(auth):
    if enabled() and not auth.user:
        with database() as db:
            cleanup(db, owner_key(auth))


def record_browser(db, owner, session, state):
    if not one(
        db,
        """UPDATE instacart_connections SET session_id=%s,session_until=now()+interval '15 minutes',
                    state=%s,updated_at=now() WHERE owner=%s AND state!='revoked'
                    AND (expires_at IS NULL OR expires_at>now()) RETURNING owner""",
        session.session_id,
        state,
        owner,
    ):
        session.stop()
        raise BridgeError("Session ended.", 409)


def release(db, owner, session_id):
    if not session_id:
        return
    row = one(
        db,
        "SELECT session_until FROM instacart_connections WHERE owner=%s AND session_id=%s",
        owner,
        session_id,
    )
    if row and row["session_until"] > datetime.now(UTC):
        stop(session_id)
    db.execute(
        """UPDATE instacart_connections SET session_id=NULL,session_until=NULL
                  WHERE owner=%s AND session_id=%s""",
        (owner, session_id),
    )


def open_browser(db, auth, review=False):
    # Keep one interactive browser per owner, even with simultaneous tabs.
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (owner_key(auth),))
        return _open(db, auth, review)


def _open(db, auth, review):
    owner = owner_key(auth)
    link = connection(db, owner)
    if one(
        db,
        "SELECT id FROM shopping_runs WHERE owner=%s AND state IN ('queued','running')",
        owner,
    ):
        raise BridgeError("Wait for shopping to finish or cancel it.", 409)
    if link and link["session_id"]:
        if link["state"] == "connected":
            raise BridgeError("An earlier shopping browser is closing.", 409)
        if link["session_until"] > datetime.now(UTC):
            current = ic.attach(link["session_id"])
            if str(getattr(getattr(current, "response", None), "status", "active")).lower() not in (
                "closed",
                "stopped",
                "expired",
            ):
                return ic.viewer(current)
    if review and (not link or link["state"] != "connected"):
        raise BridgeError("Reconnect Instacart first.", 409)
    if not link:
        if one(db, "SELECT owner FROM instacart_connections WHERE owner=%s", owner):
            raise BridgeError("Previous profile cleanup is pending.", 409)
        profile = ic.client().profiles.create(name="sous-" + secrets.token_hex(8)).profile_id
        db.execute(
            """INSERT INTO instacart_connections(owner,profile_id,state,expires_at,session_until)
                      VALUES(%s,%s,'login',to_timestamp(%s),now()+interval '15 minutes')""",
            (owner, profile, auth.guest_expires_at),
        )
    else:
        profile = link["profile_id"]
    session = None
    try:
        session = ic.start(profile)
        if review:
            ic.check_owner(session, link["identity_hash"])
            ic.visit(session, ic.STORE.cart_url)
            session.act(ic.STORE.open_cart)
        else:
            ic.visit(session, ic.STORE.orders_url)
        url = ic.viewer(session)
        record_browser(
            db,
            owner,
            session,
            "review" if review else ("reconnect" if link and link["identity_hash"] else "login"),
        )
        return url
    except Exception:
        if session:
            session.stop()
        if not link:
            ic.client().profiles.delete(profile_id=profile)
        raise


def verify(db, owner, link):
    if link["state"] not in ("login", "reconnect") or not link["session_id"]:
        raise BridgeError("Open Instacart sign-in first.", 409)
    try:
        original = ic.identity(ic.attach(link["session_id"]), interactive=True)
    except ic.Reconnect:
        log.info("Instacart verification could not confirm the account in the viewer")
        raise BridgeError(
            "Finish signing in, then open Account settings in Instacart so your email is visible "
            "and tap Done again.",
            409,
        ) from None
    if link["identity_hash"] and link["identity_hash"] != original:
        raise BridgeError("Sign in to the original account or disconnect to switch.", 409)
    release(db, owner, link["session_id"])
    fresh = ic.start(link["profile_id"])
    try:
        try:
            ic.check_owner(fresh, original)
        except ic.Reconnect:
            log.info("Instacart verification could not confirm the saved profile")
            raise BridgeError(
                "Could not confirm the same account in a new browser. Refresh the connection and reconnect.",
                409,
            ) from None
        ic.visit(fresh, ic.STORE.cart_url)
        if not fresh.evaluate_js("location.pathname").startswith("/store/safeway"):
            raise BridgeError(
                "Account verified, but Safeway did not open. Refresh the connection and check your delivery area.",
                409,
            )
    finally:
        fresh.stop()
    if not one(
        db,
        """UPDATE instacart_connections SET state='connected',identity_hash=%s
                      WHERE owner=%s AND profile_id=%s AND state IN ('login','reconnect')
                      AND (expires_at IS NULL OR expires_at>now()) RETURNING owner""",
        original,
        owner,
        link["profile_id"],
    ):
        raise BridgeError("Connection expired.", 409)


def approved(run):
    plan = None
    for event in run.view()["events"]:
        data = event["data"]
        if event["type"] == "started":
            scope = data["scope"]
            rules = sorted({r for p in data["household"]["people"] for r in p["strict_restrictions"]})
        if event["type"] == "plan":
            plan = data["plan"]
        if event["type"] == "menu_decision" and data["approved"] and plan:
            if not plan["to_buy"]:
                raise BridgeError("This menu has no groceries to buy.")
            return scope["cap_cents"], rules, plan["to_buy"]
    raise BridgeError("Approve the menu first.", 409)


def summary(db, owner, rid=None):
    sql = """SELECT id::text, state, budget, subtotal, message, request_id FROM shopping_runs WHERE owner=%s"""
    run = (
        one(db, sql + " AND id::text=%s", owner, rid)
        if rid
        else one(db, sql + " ORDER BY updated_at DESC LIMIT 1", owner)
    )
    if not run:
        if rid:
            raise BridgeError("No such cart.", 404)
        return None
    run["items"] = db.execute(
        """SELECT ingredient,unit,target,initial,observed,state,reason
                                FROM shopping_run_items WHERE run_id=%s ORDER BY position""",
        (run["id"],),
    ).fetchall()
    return run


def enqueue(db, owner, runs, body):
    key = body.get("plan_id")
    if not isinstance(key, str) or not key or len(key) > 100:
        raise BridgeError("Select an approved menu.")
    with db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (owner,))
        old = one(
            db,
            "SELECT id FROM shopping_runs WHERE owner=%s AND request_id=%s",
            owner,
            key,
        )
        if old:
            return str(old["id"]), False
        link = check(db, owner)
        if link["state"] != "connected" or link["session_id"]:
            raise BridgeError("Finish connecting Instacart first.", 409)
        if one(
            db,
            """SELECT id FROM shopping_runs WHERE owner=%s
                    AND state IN ('queued','running','paused','reconnect')""",
            owner,
        ):
            raise BridgeError("Finish your current cart first.", 409)
        budget, rules, needs = approved(runs.get(key))
        rid = str(uuid4())
        db.execute(
            """INSERT INTO shopping_runs(id,owner,request_id,state,budget,restrictions)
                      VALUES(%s,%s,%s,'queued',%s,%s)""",
            (rid, owner, key, budget, Jsonb(rules)),
        )
        for pos, need in enumerate(needs):
            db.execute(
                """INSERT INTO shopping_run_items(run_id,position,ingredient,unit,target)
                          VALUES(%s,%s,%s,%s,%s)""",
                (rid, pos, need["ingredient"], need["unit"], need["quantity"]),
            )
    return rid, True


def active(db, token):
    return one(
        db,
        """SELECT r.*, c.session_id, c.profile_id, c.identity_hash
                      FROM shopping_runs r JOIN instacart_connections c USING(owner)
                      WHERE token_hash=%s AND r.state IN ('queued','running') AND c.state='connected'
                      AND (expires_at IS NULL OR expires_at>now())""",
        digest(token),
    )


def finish(db, run, state, message):
    try:
        release(db, run["owner"], run["session_id"])
    except Exception as exc:  # noqa: BLE001 - redact SDK errors containing session URLs
        log.warning("Session release failed (%s)", type(exc).__name__)
        state, message = (
            "paused",
            "Browser cleanup pending. Wait for it to close before retrying.",
        )
    db.execute(
        """UPDATE shopping_runs SET state=%s, message=%s, token_hash=NULL, updated_at=now()
                  WHERE id=%s AND token_hash=%s""",
        (state, message, run["id"], run["token_hash"]),
    )


def process_item(db, run, item, s, token):
    def mark(state, reason="", qty=None):
        db.execute(
            """UPDATE shopping_run_items SET state=%s,reason=%s,observed=coalesce(%s,observed),
                      initial=coalesce(initial,%s) WHERE run_id=%s AND position=%s""",
            (state, reason, qty, qty, run["id"], item["position"]),
        )

    def read():
        snap = ic.cart(s, item, run["restrictions"])
        db.execute(
            "UPDATE shopping_runs SET subtotal=%s, updated_at=now() WHERE id=%s",
            (snap.subtotal, run["id"]),
        )
        return snap

    before = read()
    have = before.equivalent
    if have is None:
        return mark("review", "Check existing quantity or dietary match.")
    if have >= item["target"] - 1e-6:
        return mark("done", qty=have)
    if item["state"] == "adding" and have <= item["observed"]:
        return mark(
            "review",
            "Previous change unconfirmed. Check the cart before adding more.",
            have,
        )
    available = run["budget"] - before.subtotal
    if available <= 0:
        return mark("review", "Grocery budget reached.", have)
    try:
        offer = ic.product(s, item, run["restrictions"], item["target"] - have, available)
    except ic.Unreadable:
        return mark("review", "Couldn't read the Safeway listing. Check this item manually.", have)
    if not offer:
        return mark(
            "review",
            "No confirmed match within the remaining budget and quantity.",
            have,
        )
    url, pack = offer
    # Reconcile a second time after searching, before committing a single package.
    now = read()
    if now != before:
        return mark("review", "Cart changed during shopping.", now.equivalent)
    mark("adding", qty=have)
    if not active(db, token):
        return
    if not ic.add_one(s, url, pack.cents, lambda: bool(active(db, token))):
        return mark("review", "Could not verify the price or Add button.", have)
    time.sleep(1)
    after = read()
    qty = after.equivalent
    if qty is None or abs(qty - have - pack.quantity) > 1e-5 or after.subtotal > run["budget"]:
        return mark("review", "Cart changed unexpectedly. Check price and quantity.", qty)
    mark("done" if qty + 1e-6 >= item["target"] else "pending", qty=qty)


def tick(token):
    """One bounded step per call. The detached worker never receives DB or Notte keys."""
    with database() as db:
        run = active(db, token)
        if not run:
            return False
        with database() as guard, guard.transaction():
            if not one(
                guard,
                "SELECT pg_try_advisory_xact_lock(hashtext(%s)) AS ok",
                str(run["id"]),
            )["ok"]:
                return True
            run = active(db, token)
            if not run:
                return False
            try:
                db.execute(
                    "UPDATE shopping_runs SET state='running',updated_at=now() WHERE id=%s AND token_hash=%s",
                    (run["id"], run["token_hash"]),
                )
                item = one(
                    db,
                    """SELECT * FROM shopping_run_items WHERE run_id=%s
                                AND state IN ('pending','adding') ORDER BY position LIMIT 1""",
                    run["id"],
                )
                if not item:
                    finish(db, run, "complete", "Ready for review. No order was placed.")
                    return False
                if run["session_id"]:
                    s = ic.attach(run["session_id"])
                else:
                    s = ic.start(run["profile_id"])
                    run["session_id"] = s.session_id
                    try:
                        ic.check_owner(s, run["identity_hash"])
                    except Exception:
                        s.stop()
                        raise
                    record_browser(db, run["owner"], s, "connected")
                if not active(db, token):
                    release(db, run["owner"], s.session_id)
                    return False
                process_item(db, run, item, s, token)
                return True
            except ic.Reconnect:
                finish(db, run, "reconnect", "Sign in again to resume this cart.")
                db.execute(
                    """UPDATE instacart_connections SET state='reconnect'
                              WHERE owner=%s AND state='connected'""",
                    (run["owner"],),
                )
            except ic.Unreadable:
                log.warning("Shopping paused: Safeway cart or subtotal could not be verified")
                finish(
                    db,
                    run,
                    "paused",
                    "Couldn't verify the Safeway cart and subtotal. Resume to recheck before adding more.",
                )
            except Exception as exc:  # noqa: BLE001 - redact SDK errors containing session URLs
                log.warning("Shopping paused (%s)", type(exc).__name__)
                finish(
                    db,
                    run,
                    "paused",
                    # The error's type name only (never its text, which can hold session URLs), so the
                    # person on the screen can tell a timeout from a quota or a page that would not read.
                    f"Shopping paused ({type(exc).__name__}). Check the store and subtotal before resuming.",
                )
            return False


def local_worker(token):
    while tick(token):
        time.sleep(0.3)


def launch(db, owner, rid, hosted):
    token = secrets.token_urlsafe(32)
    if not one(
        db,
        """UPDATE shopping_runs SET state='queued',token_hash=%s,message='',updated_at=now()
                    WHERE id=%s AND owner=%s AND token_hash IS NULL AND state IN ('queued','paused','reconnect')
                    RETURNING id""",
        digest(token),
        rid,
        owner,
    ):
        return
    if not hosted:
        threading.Thread(target=local_worker, args=(token,), daemon=True).start()
        return
    machine = None
    try:
        from smol import ConnectOptions, Machine, MachineConfig

        host = (
            os.environ["VERCEL_PROJECT_PRODUCTION_URL"]
            if os.getenv("VERCEL_ENV") == "production"
            else os.environ["VERCEL_URL"]
        )
        machine = Machine.create(
            MachineConfig(
                image="ghcr.io/astral-sh/uv:python3.12-bookworm-slim",
                command=["sh", "-c", "while [ ! -f /tmp/cart-done ]; do sleep 2; done"],
                network=True,
                ttl_seconds=1800,
            ),
            ConnectOptions(target="cloud"),
        )
        machine.write_file("/tmp/cart.py", Path(__file__).with_name("cart_worker.py").read_bytes())
        job = machine.start_job(
            ["python", "/tmp/cart.py"],
            timeout=1700,
            env={"ENDPOINT": f"https://{host}/api/cart-worker", "RUN_TOKEN": token},
        )
        db.execute(
            "UPDATE shopping_runs SET machine_id=%s,job_id=%s WHERE id=%s",
            (machine.id, job.id, rid),
        )
    except Exception as exc:  # noqa: BLE001 - redact SDK errors containing session URLs
        log.warning("Worker launch failed (%s)", type(exc).__name__)
        db.execute(
            """UPDATE shopping_runs SET state='paused',token_hash=NULL,message='Could not start cloud worker.'
                      WHERE id=%s AND token_hash=%s""",
            (rid, digest(token)),
        )
        if machine:
            machine.delete()
        raise BridgeError("Could not start cloud shopping. Retry from your cart.", 503) from None


def route(auth, hosted, method, parts, body, runs=None):
    owner = owner_key(auth)
    with database() as db:
        link = connection(db, owner)
        if method == "GET":
            if parts == ["store"]:
                if link:
                    recover(db, owner)
                    link = connection(db, owner)
                return {
                    "state": link["state"] if link else "idle",
                    "signed_in": bool(link and link["identity_hash"] and link["state"] == "connected"),
                    "run": summary(db, owner) if link else None,
                }
            if parts[0] == "cart-runs" and len(parts) == 2 and link:
                return summary(db, owner, parts[1])
        if method != "POST":
            raise BridgeError("Not found", 404)
        if parts == ["store", "disconnect"]:
            cleanup(db, owner)
            return {"ok": True}
        if parts in (["store", "connect"], ["store", "review"]):
            return {"viewer": open_browser(db, auth, parts[-1] == "review")}
        link = check(db, owner)
        if parts == ["store", "cancel"]:
            if link["state"] == "login":
                cleanup(db, owner)
            elif link["state"] in ("reconnect", "review"):
                release(db, owner, link["session_id"])
                db.execute(
                    "UPDATE instacart_connections SET state='connected' WHERE owner=%s AND state='review'",
                    (owner,),
                )
            return {"ok": True}
        if parts == ["store", "verify"]:
            with database() as guard, guard.transaction():
                guard.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (owner,))
                verify(db, owner, check(db, owner))
            run = summary(db, owner)
            if run and run["state"] == "reconnect":
                launch(db, owner, run["id"], hosted)
            return {"ok": True}
        if parts == ["cart-runs"]:
            rid, new = enqueue(db, owner, runs, body)
            if new:
                launch(db, owner, rid, hosted)
            return summary(db, owner, rid)
        if len(parts) == 3 and parts[0] == "cart-runs":
            run = summary(db, owner, parts[1])
            if parts[2] == "cancel":
                if (
                    one(
                        db,
                        """UPDATE shopping_runs SET state='cancelled',token_hash=NULL,updated_at=now()
                             WHERE id=%s AND state NOT IN ('complete','cancelled') RETURNING id""",
                        run["id"],
                    )
                    and link["state"] == "connected"
                ):
                    release(db, owner, link["session_id"])
                return {"ok": True}
            if parts[2] == "resume" and run["state"] == "paused" and link["state"] == "connected":
                launch(db, owner, run["id"], hosted)
                return {"ok": True}
        raise BridgeError("Not found", 404)


def handle(auth, hosted, method, parts, body, origin, host, runs=None):
    if method == "POST" and origin != ("https://" if hosted else "http://") + host:
        raise BridgeError("Open Sous to manage your cart.", 403)
    try:
        return route(auth, hosted, method, parts, body, runs)
    except BridgeError:
        raise
    except ic.Reconnect:
        if parts == ["store", "review"]:
            with database() as db:
                db.execute(
                    "UPDATE instacart_connections SET state='reconnect' WHERE owner=%s AND state='connected'",
                    (owner_key(auth),),
                )
        raise BridgeError(
            "Confirm you are signed into the same Instacart account and try again.", 409
        ) from None
    except Exception as exc:  # noqa: BLE001 - redact SDK errors containing session URLs
        log.warning("Store unavailable (%s)", type(exc).__name__)
        raise BridgeError("Instacart is unavailable. Please retry.", 503) from None
