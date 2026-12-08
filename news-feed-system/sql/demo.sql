BEGIN;

INSERT INTO feed.news_posts (id, owner_id, owner_name, headline, body_markdown, published_at)
VALUES (
    '00000000-0000-4000-8000-000000000101',
    '00000000-0000-4000-8000-000000000001',
    'Demo Reader',
    'How PostgreSQL keeps data consistent',
    'PostgreSQL groups related changes into transactions. If an operation fails, the application can roll back its changes together. This keeps a news post and its source links consistent during publishing.',
    '2026-01-01T12:00:00Z'
)
ON CONFLICT DO NOTHING;

INSERT INTO feed.news_sources (post_id, position, title, url, source_type, publisher)
VALUES (
    '00000000-0000-4000-8000-000000000101', 0,
    'Transactions', 'https://www.postgresql.org/docs/current/tutorial-transactions.html', 'article', 'PostgreSQL'
)
ON CONFLICT DO NOTHING;

INSERT INTO feed.feed_deliveries (recipient_id, post_id, published_at)
SELECT owner_id, id, published_at
FROM feed.news_posts WHERE id = '00000000-0000-4000-8000-000000000101'
ON CONFLICT DO NOTHING;

INSERT INTO feed.comments (id, post_id, author_id, author_name, body)
VALUES (
    '00000000-0000-4000-8000-000000000201',
    '00000000-0000-4000-8000-000000000101',
    '00000000-0000-4000-8000-000000000001',
    'Demo Reader', 'The linked guide has a transaction example.'
)
ON CONFLICT DO NOTHING;

COMMIT;
