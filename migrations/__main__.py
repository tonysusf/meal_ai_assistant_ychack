"""Apply ordered SQL migrations once, under a transaction-scoped PostgreSQL lock."""
import hashlib
import os
from pathlib import Path

import psycopg

DIRECTORY = Path(__file__).parent


def apply(conn, directory=DIRECTORY):
    applied = []
    with conn.transaction():
        conn.execute("SET LOCAL lock_timeout = '30s'")
        conn.execute("SET LOCAL statement_timeout = '60s'")
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('sous_schema_migrations'))")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS public.sous_schema_migrations (
                filename text PRIMARY KEY,
                sha256 text NOT NULL,
                applied_at timestamptz NOT NULL DEFAULT now()
            )
        """)
        history = dict(conn.execute("SELECT filename, sha256 FROM public.sous_schema_migrations"))
        for path in sorted(directory.glob("*.sql")):
            sql = path.read_text(encoding="utf-8")
            digest = hashlib.sha256(sql.encode()).hexdigest()
            if path.name in history:
                if history[path.name] != digest:
                    raise RuntimeError(f"Applied migration changed: {path.name}. Add a new file instead.")
                continue
            conn.execute(sql)
            conn.execute("INSERT INTO public.sous_schema_migrations (filename, sha256) VALUES (%s, %s)",
                         (path.name, digest))
            applied.append(path.name)
    return applied


def main():
    url = os.getenv("DATABASE_URL_UNPOOLED") or os.getenv("DATABASE_URL")
    if not url and os.getenv("VERCEL_ENV") == "preview":
        print("No preview database configured. Skipping migrations.")
        return
    if not os.getenv("DATABASE_URL"):
        raise SystemExit("DATABASE_URL is required for Google sign-in persistence.")
    try:
        with psycopg.connect(url, connect_timeout=10) as conn:
            applied = apply(conn)
    except psycopg.Error as exc:
        # Do not print connection strings or query parameters in build logs.
        raise SystemExit(f"Database migration failed ({type(exc).__name__}, SQLSTATE {exc.sqlstate}).") from None
    print("Applied " + ", ".join(applied) if applied else "Database schema is current.")


if __name__ == "__main__":
    main()
