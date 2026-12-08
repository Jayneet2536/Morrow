import logging
import os
from contextlib import contextmanager
from datetime import timezone
from functools import wraps
from uuid import UUID, uuid4

from redis import Redis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError, WatchError
from redis.retry import Retry

from .posts import recent_deliveries, summary
from .request_profile import measure
from .schemas import ArticleContent, PostSummary


logger = logging.getLogger(__name__)
FEED_WINDOW = 101
FEED_TTL = 120
CONTENT_TTL = 1800
RECIPIENT_BATCH = 100


def cache_operation(operation):
    @wraps(operation)
    def run(self, *args):
        if self.client is not None:
            try:
                with measure("redis_cache_ms"):
                    return operation(self, *args)
            except WatchError:
                return None
            except (RedisError, ValueError) as exc:
                logger.debug("Cache %s unavailable (%s)", operation.__name__, type(exc).__name__)
        return None
    return run


@contextmanager
def open_cache():
    url = os.getenv("REDIS_URL")
    client = Redis.from_url(url, socket_timeout=0.15, socket_connect_timeout=0.15,
                            retry=Retry(NoBackoff(), 0)) if url else None
    try:
        yield ReadCache(client)
    finally:
        if client is not None:
            client.close()


def feed_key(viewer):
    return f"feed:ids:{viewer}"


def revision_key(viewer):
    return f"feed:revision:{viewer}"


def summary_key(post_id):
    return f"news:summary:{post_id}"


def detail_key(post_id):
    return f"news:detail:{post_id}"


class ReadCache:
    def __init__(self, client):
        self.client = client

    @cache_operation
    def feed(self, viewer):
        members = self.client.zrevrange(feed_key(viewer), 0, FEED_WINDOW - 1)
        if not members:
            return None
        ids = [UUID(member.decode().partition("|")[2]) for member in members]
        payloads = self.client.mget([summary_key(post_id) for post_id in ids])
        if any(payload is None for payload in payloads):
            return None
        cards = [PostSummary.model_validate_json(payload) for payload in payloads]
        return cards if all(card.id == post_id for card, post_id in zip(cards, ids)) else None

    @cache_operation
    def revisions(self, recipients):
        return dict(zip(recipients, self.client.mget([revision_key(user) for user in recipients])))

    @cache_operation
    def invalidate_feeds(self, recipients):
        recipients = list(recipients)
        for offset in range(0, len(recipients), RECIPIENT_BATCH):
            with self.client.pipeline() as pipe:
                for recipient in recipients[offset:offset + RECIPIENT_BATCH]:
                    pipe.set(revision_key(recipient), uuid4().hex, ex=FEED_TTL * 4)
                    pipe.delete(feed_key(recipient), f"social:friends:{recipient}")
                pipe.execute()

    @cache_operation
    def store_summaries(self, cards):
        with self.client.pipeline(transaction=False) as pipe:
            for card in cards:
                pipe.set(summary_key(card.id), card.model_dump_json(), ex=CONTENT_TTL)
            pipe.execute()

    @cache_operation
    def store_feed(self, viewer, revision, cards):
        if not cards:
            return
        members = {
            f"{card.published_at.astimezone(timezone.utc).isoformat(timespec='microseconds')}|{card.id}": 0
            for card in cards
        }
        with self.client.pipeline() as pipe:
            pipe.watch(revision_key(viewer))
            if pipe.get(revision_key(viewer)) != revision:
                return
            pipe.multi()
            pipe.delete(feed_key(viewer))
            pipe.zadd(feed_key(viewer), members)
            pipe.expire(feed_key(viewer), FEED_TTL)
            pipe.execute()

    @cache_operation
    def article(self, post_id):
        payload = self.client.get(detail_key(post_id))
        return ArticleContent.model_validate_json(payload) if payload else None

    @cache_operation
    def store_article(self, content):
        with self.client.pipeline() as pipe:
            pipe.set(detail_key(content.id), content.model_dump_json(), ex=CONTENT_TTL)
            pipe.set(summary_key(content.id), PostSummary.model_validate(content.model_dump()).model_dump_json(),
                     ex=CONTENT_TTL)
            pipe.execute()

    def warm_feeds(self, db, recipients):
        recipients = sorted(recipients)
        for offset in range(0, len(recipients), RECIPIENT_BATCH):
            batch = recipients[offset:offset + RECIPIENT_BATCH]
            revisions = self.revisions(batch)
            if revisions is None:
                return
            cards = {recipient: [] for recipient in batch}
            summaries = {}
            for row in recent_deliveries(db, batch, FEED_WINDOW):
                post_id = row["id"]
                if post_id not in summaries:
                    summaries[post_id] = summary(row)
                cards[row["recipient_id"]].append(summaries[post_id])
            self.store_summaries(summaries.values())
            for recipient, revision in revisions.items():
                self.store_feed(recipient, revision, cards[recipient])
