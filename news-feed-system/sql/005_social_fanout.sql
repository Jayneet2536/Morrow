CREATE INDEX IF NOT EXISTS verified_username_prefix
    ON auth.users (username text_pattern_ops) WHERE email_verified_at IS NOT NULL;

CREATE TABLE IF NOT EXISTS feed.publication_outbox (
    post_id uuid PRIMARY KEY REFERENCES feed.news_posts(id) ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    processed_at timestamptz
);

CREATE INDEX IF NOT EXISTS publication_outbox_pending
    ON feed.publication_outbox (created_at, post_id) WHERE processed_at IS NULL;
