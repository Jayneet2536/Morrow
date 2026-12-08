import logging
import os
import time

from redis import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)
STREAM = "newsagent:generation"


def redis_client():
    url = os.getenv("REDIS_URL")
    return Redis.from_url(url, socket_timeout=7, socket_connect_timeout=2) if url else None


def notify_generation(job_id):
    client = redis_client()
    if client:
        try:
            client.xadd(STREAM, {"job_id": str(job_id)}, maxlen=10000)
        except RedisError:
            logger.warning("Redis notification failed for generation job %s", job_id)
        finally:
            client.close()


def wait_for_generation(client):
    if client:
        try:
            client.xread({STREAM: "$"}, count=1, block=5000)
            return
        except RedisError:
            logger.warning("Redis unavailable, polling generation jobs")
    time.sleep(5)
