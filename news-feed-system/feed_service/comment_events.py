import logging
import os
from time import monotonic
from uuid import UUID

from redis import Redis
from redis.asyncio import Redis as AsyncRedis
from redis.exceptions import RedisError
from starlette.concurrency import run_in_threadpool

from .access import accepted_friends

logger = logging.getLogger(__name__)
HEARTBEAT_SECONDS = 12
STREAM_SECONDS = 60


def _channel(post_id: UUID) -> str:
    return f"newsagent:comments:{post_id}"


def notify_comments(post_id: UUID) -> None:
    url = os.getenv("REDIS_URL")
    if not url:
        return
    try:
        with Redis.from_url(url, socket_timeout=1, socket_connect_timeout=1) as client:
            client.publish(_channel(post_id), "changed")
    except RedisError:
        logger.warning("Comment update signal unavailable")


async def comment_events(post_id: UUID, viewer_id: UUID, owner_id: UUID):
    yield "retry: 2000\n\n"
    url = os.getenv("REDIS_URL")
    if not url:
        return
    try:
        async with AsyncRedis.from_url(url, socket_connect_timeout=2, socket_timeout=15) as client:
            async with client.pubsub() as subscription:
                await subscription.subscribe(_channel(post_id))
                confirmation = await subscription.get_message(timeout=3)
                if not confirmation or confirmation["type"] != "subscribe":
                    return
                # Resync after subscribing so updates during a reconnect are picked up.
                yield "event: ready\ndata: {}\n\n"
                deadline = monotonic() + STREAM_SECONDS
                while (remaining := deadline - monotonic()) > 0:
                    message = await subscription.get_message(timeout=min(HEARTBEAT_SECONDS, remaining))
                    if viewer_id != owner_id and owner_id not in await run_in_threadpool(accepted_friends, viewer_id):
                        yield "event: access-revoked\ndata: {}\n\n"
                        return
                    if message and message["type"] == "message":
                        yield "event: comments-changed\ndata: {}\n\n"
                    else:
                        yield ": keep-alive\n\n"
    except RedisError:
        logger.warning("Comment live updates disconnected")
