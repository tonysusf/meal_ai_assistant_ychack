-- Owner is derived from the Sous session, never supplied by the client.
CREATE TABLE public.instacart_connections (
    owner text PRIMARY KEY,
    profile_id text UNIQUE NOT NULL,
    identity_hash text,
    state text NOT NULL CHECK (state IN ('login','connected','reconnect','review','revoked')),
    session_id text,
    session_until timestamptz,
    expires_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX instacart_expiry ON public.instacart_connections(expires_at);

CREATE TABLE public.shopping_runs (
    id uuid PRIMARY KEY,
    owner text NOT NULL REFERENCES public.instacart_connections(owner) ON DELETE CASCADE,
    request_id text NOT NULL,
    state text NOT NULL CHECK (state IN ('queued','running','reconnect','paused','cancelled','complete')),
    budget integer NOT NULL CHECK (budget > 0),
    restrictions jsonb NOT NULL,
    subtotal integer,
    message text NOT NULL DEFAULT '',
    token_hash text UNIQUE,
    machine_id text,
    job_id text,
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(owner,request_id)
);
CREATE UNIQUE INDEX shopping_one_active ON public.shopping_runs(owner)
    WHERE state IN ('queued','running','reconnect','paused');
CREATE TABLE public.shopping_run_items (
    run_id uuid REFERENCES public.shopping_runs(id) ON DELETE CASCADE,
    position integer NOT NULL,
    ingredient text NOT NULL,
    unit text NOT NULL,
    target double precision NOT NULL CHECK (target > 0),
    initial double precision,
    observed double precision,
    state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','adding','done','review')),
    reason text NOT NULL DEFAULT '',
    PRIMARY KEY (run_id,position)
);
