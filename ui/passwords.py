"""Email credentials have their own account IDs, independent of Google claims."""
import os
import secrets

import psycopg
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from email_validator import EmailNotValidError, validate_email

from ui.runs import BridgeError

HASHER = PasswordHasher(memory_cost=19456, time_cost=2, parallelism=1)


def authenticate(email, password, *, register):
    url = os.getenv("DATABASE_URL")
    if not url:
        raise BridgeError("Email sign-in is unavailable.", 503)
    try:
        if not isinstance(email, str) or len(email) > 320:
            raise ValueError
        email = validate_email(email.strip(), check_deliverability=False,
                               allow_smtputf8=False).ascii_email.lower()
    except (EmailNotValidError, ValueError):
        raise BridgeError("Enter a valid email address.") from None
    if not isinstance(password, str) or not 15 <= len(password) <= 128:
        raise BridgeError("Use a password between 15 and 128 characters.")
    try:
        password.encode()
    except UnicodeEncodeError:
        raise BridgeError("Invalid password characters.") from None

    try:
        with psycopg.connect(url, connect_timeout=8) as conn:
            conn.execute("SET LOCAL statement_timeout = '5s'")
            if register:
                row = conn.execute("""
                    INSERT INTO public.email_users (email, account_id, password_hash)
                    VALUES (%s, %s, %s) ON CONFLICT (email) DO NOTHING
                    RETURNING account_id
                """, (email, secrets.token_hex(32), HASHER.hash(password))).fetchone()
                if not row:
                    raise BridgeError("Could not create an account. Try signing in.", 409)
                account = row[0]
            else:
                account = _login(conn, email, password)
    except psycopg.Error:
        raise BridgeError("Email sign-in is unavailable. Please try again.", 503) from None

    # Raise after commit so failed attempts survive across serverless invocations.
    if not account:
        raise BridgeError("Incorrect email or password. After repeated attempts, wait 15 minutes.", 401)
    return {"account": account, "email": email, "name": "Email account"}


def _login(conn, email, password):
    # Serialize attempts for one account, including concurrent requests.
    row = conn.execute("""
        SELECT account_id, password_hash, failures, window_start <= now() - interval '15 minutes'
        FROM public.email_users WHERE email = %s FOR UPDATE
    """, (email,)).fetchone()
    if not row or (row[2] >= 10 and not row[3]):
        HASHER.hash(password)  # Match verification cost without checking a locked password.
        return None
    account, digest, failures, expired = row
    try:
        HASHER.verify(digest, password)
    except VerifyMismatchError:
        conn.execute("""
            UPDATE public.email_users SET failures = %s,
                window_start = CASE WHEN %s THEN now() ELSE window_start END
            WHERE email = %s
        """, (1 if expired else failures + 1, expired or failures == 0, email))
        return None
    conn.execute("""
        UPDATE public.email_users SET failures = 0, last_login_at = now() WHERE email = %s
    """, (email,))
    return account
