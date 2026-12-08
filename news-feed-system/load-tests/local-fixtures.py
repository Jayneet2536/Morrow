import json
import sys
from uuid import UUID

from fastapi import Response
from redis.exceptions import RedisError

from accounts.security import connect_db, issue_session
from feed_service.posts import article
from feed_service.read_cache import detail_key, feed_key, open_cache, revision_key, summary_key


def seed(db, batch, readers):
    accounts = db.execute("""
        INSERT INTO auth.users (username, email, google_subject, email_verified_at)
        SELECT name, name || '@example.com', name, now()
        FROM (SELECT %s || n AS name FROM generate_series(1, %s) AS n) AS names
        RETURNING *
        """, (batch, readers)).fetchall()
    db.execute("""
        WITH posts AS (
            INSERT INTO feed.news_posts (owner_id, owner_name, headline, body_markdown, published_at)
            SELECT id, username, 'Test briefing ' || n, 'Temporary benchmark data.', now() - n * interval '1 day'
            FROM auth.users CROSS JOIN generate_series(1, 5) AS n
            WHERE starts_with(google_subject, %s)
            RETURNING id, owner_id, published_at
        )
        INSERT INTO feed.feed_deliveries (recipient_id, post_id, published_at)
        SELECT owner_id, id, published_at FROM posts
        """, (batch,))
    return [issue_session(db, Response(), user).access_token for user in accounts]


def fixture_ids(db, batch):
    users = [row["id"] for row in db.execute(
        "SELECT id FROM auth.users WHERE starts_with(google_subject, %s)", (batch,),
    )]
    posts = [row["id"] for row in db.execute(
        "SELECT id FROM feed.news_posts WHERE owner_id = ANY(%s::uuid[])", (users,),
    )]
    return users, posts


def warm(db, batch, readers):
    users, posts = fixture_ids(db, batch)
    if len(users) != readers or len(posts) != readers * 5:
        raise RuntimeError('The benchmark fixture counts are incomplete')
    with open_cache() as cache:
        if cache.client is None:
            raise RuntimeError('Redis is required for a warm-cache benchmark')
        for post in posts:
            cache.store_article(article(db, post))
        cache.warm_feeds(db, users)
        keys = [feed_key(user) for user in users] + [detail_key(post) for post in posts]
        count = sum(cache.client.exists(*keys[i:i + 500]) for i in range(0, len(keys), 500))
        if count != len(keys):
            raise RuntimeError(f'Only {count} of {len(keys)} expected cache keys were warmed')
    print(f'Warmed {len(users)} feeds and {len(posts)} articles in Redis.')


def cleanup(db, batch):
    users, posts = fixture_ids(db, batch)
    db.execute("""
        DELETE FROM feed.news_posts
        WHERE owner_id IN (SELECT id FROM auth.users WHERE starts_with(google_subject, %s))
        """, (batch,))
    db.execute("DELETE FROM auth.users WHERE starts_with(google_subject, %s)", (batch,))
    return [key for user in users for key in (feed_key(user), revision_key(user))] + [
        key for post in posts for key in (summary_key(post), detail_key(post))
    ]


def cleanup_cache(keys):
    try:
        with open_cache() as cache:
            if cache.client is not None:
                for i in range(0, len(keys), 500):
                    cache.client.delete(*keys[i:i + 500])
    except RedisError:
        print('Redis cleanup unavailable. Benchmark cache entries will expire.', file=sys.stderr)


if __name__ == '__main__':
    action, run_id, readers = sys.argv[1:]
    batch = f"k6_{UUID(run_id).hex}_"
    with connect_db() as connection:
        if action == 'seed':
            tokens = seed(connection, batch, int(readers))
        elif action == 'warm':
            warm(connection, batch, int(readers))
        elif action == 'cleanup':
            cache_keys = cleanup(connection, batch)
        else:
            raise ValueError('Expected seed, warm, or cleanup')
    if action == 'seed':
        print(json.dumps(tokens))
    elif action == 'cleanup':
        cleanup_cache(cache_keys)
