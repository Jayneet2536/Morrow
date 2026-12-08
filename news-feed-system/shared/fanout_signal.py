import logging
import os

from redis import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)
STREAM = "newsagent:fanout"


def signal_fanout():
    url = os.getenv("REDIS_URL")
    if not url:
        return
    try:
        with Redis.from_url(url, socket_timeout=1, socket_connect_timeout=1) as redis:
            redis.xadd(STREAM, {"event": "ready"}, maxlen=10000)
    except RedisError:
        logger.warning("Fanout signal unavailable; durable events will be polled")
