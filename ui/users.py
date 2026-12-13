"""Persist verified Google identity data. Session and ID tokens stay out of Postgres."""
import os

import psycopg

from ui.runs import BridgeError


def save_google_user(subject: str, user: dict) -> None:
    url = os.getenv("DATABASE_URL")
    if not url:
        if os.getenv("VERCEL_ENV") == "production":
            raise BridgeError("Sign-in storage is unavailable. Please try again.", 503)
        return  # Local and preview demos can still run offline.

    try:
        with psycopg.connect(url, connect_timeout=8) as conn:
            conn.execute("SET LOCAL statement_timeout = '5s'")
            conn.execute("""
                INSERT INTO public.google_users (google_sub, account_id, name, email)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (google_sub) DO UPDATE SET
                    name = EXCLUDED.name,
                    email = EXCLUDED.email,
                    last_login_at = GREATEST(google_users.last_login_at, EXCLUDED.last_login_at)
            """, (subject, user["account"], user["name"], user["email"] or None))
    except psycopg.Error:
        raise BridgeError("Could not save your sign-in. Please try again.", 503) from None
