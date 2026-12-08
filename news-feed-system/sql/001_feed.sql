BEGIN;

CREATE SCHEMA feed;

CREATE TABLE feed.news_posts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id UUID NOT NULL,
    owner_name TEXT NOT NULL CHECK (btrim(owner_name) <> ''),
    headline TEXT NOT NULL CHECK (btrim(headline) <> ''),
    body_markdown TEXT NOT NULL CHECK (btrim(body_markdown) <> ''),
    image_url TEXT,
    image_attribution TEXT,
    published_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (id, published_at)
);

CREATE INDEX news_posts_owner_order ON feed.news_posts (owner_id, published_at DESC, id DESC);

CREATE TABLE feed.news_sources (
    post_id UUID NOT NULL REFERENCES feed.news_posts (id) ON DELETE CASCADE,
    position INTEGER NOT NULL CHECK (position >= 0),
    title TEXT NOT NULL CHECK (btrim(title) <> ''),
    url TEXT NOT NULL CHECK (url ~* '^https?://[^[:space:]]+$'),
    source_type TEXT NOT NULL CHECK (source_type IN ('article', 'youtube')),
    published_at TIMESTAMPTZ,
    publisher TEXT,
    PRIMARY KEY (post_id, position),
    UNIQUE (post_id, url)
);

CREATE TABLE feed.feed_deliveries (
    recipient_id UUID NOT NULL,
    post_id UUID NOT NULL,
    published_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (recipient_id, post_id),
    FOREIGN KEY (post_id, published_at) REFERENCES feed.news_posts (id, published_at)
        ON UPDATE CASCADE ON DELETE CASCADE
);

CREATE INDEX feed_deliveries_order ON feed.feed_deliveries (recipient_id, published_at DESC, post_id DESC);
CREATE INDEX feed_deliveries_post ON feed.feed_deliveries (post_id, published_at);

CREATE TABLE feed.comments (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    post_id UUID NOT NULL REFERENCES feed.news_posts (id) ON DELETE CASCADE,
    author_id UUID NOT NULL,
    author_name TEXT NOT NULL CHECK (btrim(author_name) <> ''),
    body TEXT NOT NULL CHECK (btrim(body) <> ''),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX comments_post_order ON feed.comments (post_id, created_at DESC, id DESC);

COMMIT;
