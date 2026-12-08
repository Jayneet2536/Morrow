import logging
import os
import time
from contextlib import contextmanager
from uuid import UUID

import httpx
from psycopg import Error
from redis.exceptions import RedisError

from feed_service.db import database
from feed_service.posts import article
from feed_service.queue import redis_client
from feed_service.read_cache import open_cache
from shared.fanout_signal import STREAM
from shared.internal import internal_request

logger = logging.getLogger(__name__)
connect_db = contextmanager(database)
BACKFILL_LIMIT = 30


def social(method, path):
    return internal_request(method, os.environ["SOCIAL_SERVICE_URL"], path)


def friends(user_id):
    response = social("GET", f"/internal/users/{user_id}/accepted-friends")
    return {UUID(friend_id) for friend_id in response.json()["friend_ids"]}


def pair_key(first, second):
    return ":".join(sorted((str(first), str(second))))


def lock_pair(db, key):
    db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (key,))


def process_publication():
    with connect_db() as db:
        post = db.execute("""
            SELECT p.id, p.owner_id, p.published_at
            FROM feed.publication_outbox AS event JOIN feed.news_posts AS p ON p.id = event.post_id
            WHERE event.processed_at IS NULL ORDER BY event.created_at, event.post_id
            LIMIT 1 FOR UPDATE OF event SKIP LOCKED
            """).fetchone()
        if not post:
            return None
        candidates = friends(post["owner_id"])
        for key in sorted(pair_key(post["owner_id"], friend) for friend in candidates):
            lock_pair(db, key)
        # A second check under the same locks as relationship backfill/revocation
        # prevents an older publication projection from undoing a newer removal.
        recipients = candidates & friends(post["owner_id"]) if candidates else set()
        if recipients:
            db.execute("""
                INSERT INTO feed.feed_deliveries (recipient_id, post_id, published_at)
                SELECT recipient, %s, %s FROM unnest(%s::uuid[]) AS recipient
                ON CONFLICT DO NOTHING
                """, (post["id"], post["published_at"], list(recipients)))
        db.execute("UPDATE feed.publication_outbox SET processed_at = now() WHERE post_id = %s", (post["id"],))
    return post["id"], recipients | {post["owner_id"]}


def process_relationship(event):
    first, second = UUID(event["first_id"]), UUID(event["second_id"])
    with connect_db() as db:
        lock_pair(db, pair_key(first, second))
        if second in friends(first):
            for recipient, owner in ((first, second), (second, first)):
                db.execute("""
                    INSERT INTO feed.feed_deliveries (recipient_id, post_id, published_at)
                    SELECT %s, id, published_at FROM feed.news_posts WHERE owner_id = %s
                    ORDER BY published_at DESC, id DESC LIMIT %s
                    ON CONFLICT DO NOTHING
                    """, (recipient, owner, BACKFILL_LIMIT))
        else:
            db.execute("""
                DELETE FROM feed.feed_deliveries AS d USING feed.news_posts AS p
                WHERE d.post_id = p.id AND
                      ((d.recipient_id = %(first)s AND p.owner_id = %(second)s)
                       OR (d.recipient_id = %(second)s AND p.owner_id = %(first)s))
                """, {"first": first, "second": second})
    social("DELETE", f"/internal/relationship-events/{UUID(event['id'])}")
    return {first, second}


def refresh_cache(cache, users, post_id=None):
    if cache.client is None:
        return
    cache.invalidate_feeds(users)
    try:
        with connect_db() as db:
            if post_id is not None:
                content = article(db, post_id)
                if content is not None:
                    cache.store_article(content)
            cache.warm_feeds(db, users)
    except (Error, ValueError):
        logger.warning("Feed cache warming failed; readers can reload from PostgreSQL")


def main():
    client = redis_client()
    with open_cache() as cache:
        while True:
            try:
                publication = process_publication()
                if publication is not None:
                    post_id, recipients = publication
                    refresh_cache(cache, recipients, post_id)
                events = social("GET", "/internal/relationship-events").json()
                for event in events:
                    refresh_cache(cache, process_relationship(event))
                if publication is not None or events:
                    continue
            except (Error, httpx.HTTPError, ValueError, KeyError):
                logger.warning("Fanout temporarily unavailable; durable events will be retried")
            if client:
                try:
                    client.xread({STREAM: "$"}, count=1, block=3000)
                    continue
                except RedisError:
                    pass
            time.sleep(3)


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    main()
