"""Offline deployment checks and opt-in integration tests against development Postgres."""
import os
from contextlib import nullcontext
from uuid import uuid4

import psycopg
import pytest

from migrations import __main__ as migrations
from ui import users


def test_missing_database_only_allowed_on_preview(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL_UNPOOLED", raising=False)
    monkeypatch.setenv("VERCEL_ENV", "preview")
    migrations.main()
    monkeypatch.setenv("VERCEL_ENV", "production")
    with pytest.raises(SystemExit, match="DATABASE_URL"):
        migrations.main()


@pytest.mark.skipif(os.getenv("TEST_NEON") != "1", reason="requires a development database")
def test_migration_and_repeat_sign_in(monkeypatch, tmp_path):
    assert os.getenv("VERCEL_ENV") != "production"
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.transaction(force_rollback=True):
        assert migrations.apply(conn) == []
        broken = tmp_path / "999_test.sql"
        broken.write_text("SELECT 1 / 0;")
        with pytest.raises(psycopg.errors.DivisionByZero):
            migrations.apply(conn, tmp_path)
        assert not conn.execute("SELECT 1 FROM public.sous_schema_migrations WHERE filename = %s",
                                (broken.name,)).fetchone()

        # Keep both application writes in the outer rollback-only transaction.
        monkeypatch.setattr(users.psycopg, "connect", lambda *args, **kwargs: nullcontext(conn))
        subject = "test-" + uuid4().hex
        user = {"account": uuid4().hex, "name": "First", "email": "first@example.org"}
        users.save_google_user(subject, user)
        users.save_google_user(subject, {**user, "name": "Second", "email": "second@example.org"})
        rows = conn.execute("""
            SELECT account_id, name, email, created_at <= last_login_at
            FROM public.google_users WHERE google_sub = %s
        """, (subject,)).fetchall()
        assert rows == [(user["account"], "Second", "second@example.org", True)]


@pytest.mark.skipif(os.getenv("TEST_NEON") != "1", reason="requires a development database")
def test_email_accounts(monkeypatch):
    from ui.passwords import authenticate
    from ui.runs import BridgeError

    assert os.getenv("VERCEL_ENV") != "production"
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn, conn.transaction(force_rollback=True):
        monkeypatch.setattr(psycopg, "connect", lambda *args, **kwargs: nullcontext(conn))
        email = uuid4().hex + "@example.org"
        password = uuid4().hex
        user = authenticate(email.upper(), password, register=True)
        assert user["email"] == email
        digest, = conn.execute("SELECT password_hash FROM public.email_users WHERE email=%s", (email,)).fetchone()
        assert digest.startswith("$argon2id$") and password not in digest
        assert digest not in str(user)
        with pytest.raises(BridgeError) as duplicate:
            authenticate(email, uuid4().hex, register=True)
        assert duplicate.value.status == 409
        assert authenticate(email, password, register=False) == user
        for attempt in [uuid4().hex] * 10 + [password]:
            with pytest.raises(BridgeError) as failure:
                authenticate(email, attempt, register=False)
            assert failure.value.status == 401
        conn.execute("UPDATE public.email_users SET window_start=now()-interval '16 minutes' WHERE email=%s", (email,))
        assert authenticate(email, password, register=False) == user
