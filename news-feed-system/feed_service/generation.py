import logging
from contextlib import contextmanager
from datetime import timedelta
from typing import Literal

import httpx
from psycopg import Error
from pydantic import AwareDatetime, BaseModel, Field, HttpUrl, ValidationError

from accounts.plans import agent_post
from shared.fanout_signal import signal_fanout
from .db import database
from .queue import redis_client, wait_for_generation

logger = logging.getLogger(__name__)
connect_db = contextmanager(database)
MAX_ATTEMPTS = 3


class Source(BaseModel):
    title: str
    url: HttpUrl
    source_type: Literal["article", "youtube"]
    published_at: AwareDatetime | None = None
    publisher: str | None = None
    thumbnail_url: HttpUrl | None = None


class News(BaseModel):
    body_markdown: str = Field(min_length=1)
    sources: list[Source] = Field(min_length=1)


def claim():
    with connect_db() as db:
        db.execute("""
            UPDATE feed.generation_jobs SET status = 'FAILED', finished_at = now(), lease_id = NULL, lease_until = NULL
            WHERE status = 'RUNNING' AND lease_until <= now() AND attempts >= %s
            """, (MAX_ATTEMPTS,))
        return db.execute("""
            WITH available AS (
                SELECT id FROM feed.generation_jobs
                WHERE (status = 'PENDING' AND eligible_at <= now())
                   OR (status = 'RUNNING' AND lease_until <= now() AND attempts < %s)
                ORDER BY eligible_at, id LIMIT 1 FOR UPDATE SKIP LOCKED
            )
            UPDATE feed.generation_jobs AS j SET status = 'RUNNING', attempts = attempts + 1,
                lease_id = gen_random_uuid(), lease_until = now() + interval '35 minutes'
            FROM available WHERE j.id = available.id RETURNING j.*
            """, (MAX_ATTEMPTS,)).fetchone()


def publish(job, news: News):
    with connect_db() as db:
        owned = db.execute("""
            SELECT id FROM feed.generation_jobs WHERE id = %s AND status = 'RUNNING' AND lease_id = %s FOR UPDATE
            """, (job["id"], job["lease_id"])).fetchone()
        if owned is None:
            return
        image = next((source for source in news.sources if source.thumbnail_url), None)
        post = db.execute("""
            INSERT INTO feed.news_posts (id, owner_id, owner_name, headline, body_markdown, image_url, image_attribution)
            VALUES (%s, %s, %s, 'Daily news', %s, %s, %s) RETURNING published_at
            """, (job["id"], job["user_id"], job["owner_name"], news.body_markdown,
                  str(image.thumbnail_url) if image else None, image.publisher if image else None)).fetchone()
        with db.cursor() as cursor:
            cursor.executemany("""
                INSERT INTO feed.news_sources (post_id, position, title, url, source_type, published_at, publisher)
                VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (post_id, url) DO NOTHING
                """, [(job["id"], n, source.title.strip() or str(source.url), str(source.url), source.source_type,
                       source.published_at, source.publisher) for n, source in enumerate(news.sources)])
        db.execute("INSERT INTO feed.feed_deliveries (recipient_id, post_id, published_at) VALUES (%s, %s, %s)",
                   (job["user_id"], job["id"], post["published_at"]))
        db.execute("INSERT INTO feed.publication_outbox (post_id) VALUES (%s)", (job["id"],))
        db.execute("""
            UPDATE feed.generation_jobs SET status = 'COMPLETED', finished_at = now(), published_post_id = id,
                lease_id = NULL, lease_until = NULL WHERE id = %s
            """, (job["id"],))
    signal_fanout()


def failure(job, *, retry):
    retry = retry and job["attempts"] < MAX_ATTEMPTS
    with connect_db() as db:
        db.execute("""
            UPDATE feed.generation_jobs SET status = %s, eligible_at = now() + %s,
                finished_at = CASE WHEN %s THEN NULL ELSE now() END, lease_id = NULL, lease_until = NULL
            WHERE id = %s AND status = 'RUNNING' AND lease_id = %s
            """, ("PENDING" if retry else "FAILED", timedelta(minutes=2 ** job["attempts"]),
                  retry, job["id"], job["lease_id"]))


def retryable(error: httpx.HTTPStatusError) -> bool:
    response = error.response
    if response.status_code != 422:
        return response.status_code >= 500
    try:
        payload = response.json()
    except ValueError:
        return False
    detail = payload.get("detail") if isinstance(payload, dict) else None
    return isinstance(detail, dict) and detail.get("code") == "verification_failed"


def run_job(job):
    try:
        result = agent_post("/internal/generate", {
            "plan": job["plan"], "window_start": job["window_start"].isoformat(), "window_end": job["window_end"].isoformat(),
        }, timeout=1800)
        publish(job, News.model_validate_json(result.content))
    except httpx.HTTPStatusError as exc:
        logger.warning("Generation job %s attempt %s rejected by agent (HTTP %s)",
                       job["id"], job["attempts"], exc.response.status_code)
        failure(job, retry=retryable(exc))
    except (httpx.HTTPError, ValidationError, Error) as exc:
        logger.warning("Generation job %s attempt %s failed (%s)", job["id"], job["attempts"], type(exc).__name__)
        failure(job, retry=True)


def main():
    client = redis_client()
    while True:
        try:
            job = claim()
            if job:
                run_job(job)
                continue
        except Error:
            logger.exception("Generation queue unavailable")
        wait_for_generation(client)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
