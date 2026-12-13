CREATE TABLE public.google_users (
    google_sub text PRIMARY KEY,
    account_id text NOT NULL UNIQUE,
    name text NOT NULL,
    email text,
    created_at timestamptz NOT NULL DEFAULT now(),
    last_login_at timestamptz NOT NULL DEFAULT now()
);
