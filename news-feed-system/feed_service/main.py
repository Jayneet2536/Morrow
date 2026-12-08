import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated
from uuid import UUID

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from .access import accepted_friends, current_user, internal_http_lifespan, visible_owner
from .comments import comment_page, router as comments_router
from .db import database_lifespan, request_database
from .pagination import Cursor, next_cursor, parse_cursor
from .posts import PAGE_FIELDS, article, recent_deliveries, summary
from .read_cache import FEED_WINDOW, open_cache
from .request_profile import ENABLED, log_request_profile
from .schemas import FeedCard, FeedPage, NewsDetail

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app):
    with open_cache() as cache:
        app.state.read_cache = cache
        async with database_lifespan(app), internal_http_lifespan(app):
            yield


app = FastAPI(title="NewsAgent Feed Service", lifespan=lifespan)
app.mount("/assets", StaticFiles(directory=Path(__file__).parent / "assets"), name="assets")
app.include_router(comments_router)
if ENABLED:
    app.middleware("http")(log_request_profile)

Viewer = Annotated[UUID, Depends(current_user)]
Database = Annotated[psycopg.Connection, Depends(request_database)]
feed_database = asynccontextmanager(request_database)


def feed_page(cards, viewer_id, limit):
    rows = [card.model_dump() for card in cards]
    return FeedPage(
        items=[FeedCard(**row, is_owner=row["owner_id"] == viewer_id) for row in rows[:limit]],
        next_cursor=next_cursor(rows, limit, "published_at"),
    )


def visible_cards(cards, allowed):
    return [card for card in cards if card.owner_id in allowed]


@app.exception_handler(psycopg.OperationalError)
def database_unavailable(_request, exc: psycopg.OperationalError) -> JSONResponse:
    logger.warning("Feed database unavailable (%s)", type(exc).__name__)
    return JSONResponse(status_code=503, content={"detail": "Feed database unavailable"})


@app.middleware("http")
async def prevent_private_response_caching(request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/api/v1/"):
        response.headers["Cache-Control"] = "private, no-store"
    return response


@app.get("/health/ready", include_in_schema=False)
def readiness(db: Database) -> Response:
    db.execute("SELECT 1 FROM feed.news_posts LIMIT 1")
    return Response(status_code=204)


@app.get("/api/v1/feed")
async def get_feed(
    request: Request,
    viewer_id: Viewer,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Cursor = None,
) -> FeedPage:
    before, before_id = parse_cursor(cursor)
    cache = request.app.state.read_cache
    allowed = {viewer_id, *(await run_in_threadpool(accepted_friends, viewer_id))}
    cached = await run_in_threadpool(cache.feed, viewer_id) if cursor is None else None
    if cached is not None:
        visible = visible_cards(cached, allowed)
        if len(cached) < FEED_WINDOW or len(visible) > limit:
            return feed_page(visible, viewer_id, limit)

    revisions = await run_in_threadpool(cache.revisions, [viewer_id]) if cursor is None and cached is None else None
    async with feed_database(request) as db:
        snapshot = await run_in_threadpool(load_snapshot, db, viewer_id) if revisions is not None else None
        cards = visible_cards(snapshot, allowed) if snapshot is not None else []
        if snapshot is None or (len(snapshot) == FEED_WINDOW and len(cards) <= limit):
            cards = await run_in_threadpool(query_feed, db, viewer_id, allowed, before, before_id, limit)
    if snapshot:
        await run_in_threadpool(cache.store_summaries, snapshot)
        await run_in_threadpool(cache.store_feed, viewer_id, revisions[viewer_id], snapshot)
    return feed_page(cards, viewer_id, limit)


def load_snapshot(db, viewer_id):
    rows = recent_deliveries(db, [viewer_id], FEED_WINDOW)
    return [summary(row) for row in rows]


def query_feed(db, viewer_id, allowed, before, before_id, limit):
    rows = db.execute(
        f"""
        SELECT {PAGE_FIELDS}
        FROM feed.feed_deliveries AS d
        JOIN feed.news_posts AS p ON p.id = d.post_id
        WHERE d.recipient_id = %s AND p.owner_id = ANY(%s::uuid[])
            AND (%s::timestamptz IS NULL OR (d.published_at, d.post_id) < (%s, %s))
        ORDER BY d.published_at DESC, d.post_id DESC
        LIMIT %s
        """,
        (viewer_id, list(allowed), before, before, before_id, limit + 1),
    ).fetchall()
    return [summary(row) for row in rows]


@app.get("/api/v1/news/{post_id}")
def get_news(
    request: Request, post_id: UUID, viewer_id: Viewer, db: Database, comments_cursor: Cursor = None,
) -> NewsDetail:
    owner_id = visible_owner(db, post_id, viewer_id)
    cache = request.app.state.read_cache
    content = cache.article(post_id)
    if content is None or content.id != post_id or content.owner_id != owner_id:
        content = article(db, post_id)
        if content is None or content.owner_id != owner_id:
            raise HTTPException(status_code=404, detail="News post not found")
        cache.store_article(content)
    comments = comment_page(db, post_id, None, comments_cursor)
    return NewsDetail(
        **content.model_dump(), is_owner=owner_id == viewer_id,
        comments=comments.items,
        next_comments_cursor=comments.next_cursor,
    )
