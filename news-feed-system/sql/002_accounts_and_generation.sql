BEGIN;
SELECT pg_advisory_xact_lock(940821);
SELECT to_regclass('auth.users') IS NULL AS migrate \gset
\if :migrate
CREATE SCHEMA auth;

CREATE TABLE auth.users (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    username text NOT NULL UNIQUE,
    email text NOT NULL UNIQUE,
    password_hash text,
    email_verified_at timestamptz,
    google_subject text UNIQUE,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (password_hash IS NOT NULL OR google_subject IS NOT NULL)
);

CREATE TABLE auth.signing_key (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    secret text NOT NULL DEFAULT (gen_random_uuid()::text || gen_random_uuid()::text)
);
INSERT INTO auth.signing_key DEFAULT VALUES;

CREATE TABLE auth.email_challenges (
    user_id uuid PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    code_digest text NOT NULL,
    sent_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    attempts integer NOT NULL DEFAULT 0
);

CREATE TABLE auth.sessions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    expires_at timestamptz NOT NULL
);
CREATE INDEX sessions_expiry ON auth.sessions (expires_at);

CREATE TABLE auth.preferences (
    user_id uuid PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
    description text NOT NULL,
    timezone text NOT NULL,
    next_run_at timestamptz NOT NULL,
    version integer NOT NULL DEFAULT 1
);
CREATE INDEX preferences_next_run ON auth.preferences (next_run_at, user_id);

CREATE TABLE auth.plans (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES auth.preferences(user_id) ON DELETE CASCADE,
    plan jsonb NOT NULL,
    effective_at timestamptz NOT NULL
);
CREATE INDEX plans_effective ON auth.plans (user_id, effective_at DESC, id DESC);

CREATE TABLE feed.generation_jobs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL,
    owner_name text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('INITIAL', 'DAILY')),
    local_day date NOT NULL,
    plan jsonb NOT NULL,
    window_start timestamptz NOT NULL,
    window_end timestamptz NOT NULL,
    status text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'RUNNING', 'COMPLETED', 'FAILED')),
    attempts integer NOT NULL DEFAULT 0,
    eligible_at timestamptz NOT NULL DEFAULT now(),
    lease_id uuid,
    lease_until timestamptz,
    published_post_id uuid REFERENCES feed.news_posts(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    UNIQUE (user_id, kind, local_day),
    CHECK (window_start < window_end)
);
CREATE INDEX generation_jobs_pending ON feed.generation_jobs (eligible_at, id) WHERE status = 'PENDING';
CREATE INDEX generation_jobs_running ON feed.generation_jobs (lease_until, id) WHERE status = 'RUNNING';
\endif
COMMIT;
