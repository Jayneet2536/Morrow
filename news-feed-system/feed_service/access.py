import logging
import os
from asyncio import Semaphore
from contextlib import asynccontextmanager
from functools import lru_cache
from http.cookiejar import CookieJar, DefaultCookiePolicy
from secrets import compare_digest
from typing import Annotated
from uuid import UUID

import aiohttp
import httpx
from fastapi import Cookie, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ValidationError
from shared.internal import protect_browser_request

from .request_profile import AUTH_TIMING_HEADER, ENABLED, AuthHttpTrace, auth_trace_config, mark, measure, record

logger = logging.getLogger(__name__)
bearer = HTTPBearer(auto_error=False)
INTERNAL_CONNECTIONS = 40
DEFAULT_AUTH_CONCURRENCY = 16


@lru_cache(maxsize=1)
def _internal_client() -> httpx.Client:
    return httpx.Client(
        timeout=3,
        limits=httpx.Limits(max_connections=INTERNAL_CONNECTIONS, max_keepalive_connections=INTERNAL_CONNECTIONS),
        cookies=CookieJar(policy=DefaultCookiePolicy(allowed_domains=())),
    )


@asynccontextmanager
async def internal_http_lifespan(app):
    auth_concurrency = int(os.getenv("FEED_AUTH_CONCURRENCY", str(DEFAULT_AUTH_CONCURRENCY)))
    if auth_concurrency < 1:
        raise ValueError("FEED_AUTH_CONCURRENCY must be a positive integer")
    try:
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(connect=3, sock_connect=3, sock_read=3),
            connector=aiohttp.TCPConnector(limit=auth_concurrency, keepalive_timeout=5),
            cookie_jar=aiohttp.DummyCookieJar(),
            trace_configs=[auth_trace_config()] if ENABLED else [],
        ) as auth_client:
            app.state.auth_client = auth_client
            app.state.auth_slots = Semaphore(auth_concurrency)
            with _internal_client():
                yield
    finally:
        _internal_client.cache_clear()


class Identity(BaseModel):
    user_id: UUID
    username: str | None = None
    display_name: str | None = None


class FriendList(BaseModel):
    friend_ids: list[UUID]


async def identity(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    session: Annotated[str | None, Cookie(alias="newsagent_session")] = None,
) -> Identity:
    unauthorized = HTTPException(
        status_code=401, detail="Authentication required", headers={"WWW-Authenticate": "Bearer"}
    )
    if credentials is None and session is None:
        raise unauthorized
    if credentials is None:
        protect_browser_request(request)

    demo_token = os.getenv("FEED_DEMO_TOKEN")
    demo_user_id = os.getenv("FEED_DEMO_USER_ID")
    if credentials and demo_token and demo_user_id and compare_digest(credentials.credentials.encode(), demo_token.encode()):
        return Identity(user_id=UUID(demo_user_id))

    session_url = os.getenv("AUTH_SESSION_URL")
    if not session_url:
        raise unauthorized

    try:
        credentials_header = (
            {"Authorization": f"Bearer {credentials.credentials}"} if credentials
            else {"Cookie": f"newsagent_session={session}"}
        )
        slot_start = mark()
        trace = AuthHttpTrace()
        async with request.app.state.auth_slots:
            record("auth_slot_ms", slot_start)
            with measure("auth_service_ms"):
                trace.begin()
                async with request.app.state.auth_client.get(
                    session_url, headers=credentials_header, allow_redirects=False, trace_request_ctx=trace,
                ) as response:
                    trace.event("body_started")
                    content = await response.read()
                    trace.event("body_complete")
                    status = response.status
                    timing = response.headers.get(AUTH_TIMING_HEADER, "")
        trace.finish(timing)
        if status in (401, 403):
            raise unauthorized
        if not 200 <= status < 300:
            raise HTTPException(status_code=503, detail="Authentication unavailable")
        return Identity.model_validate_json(content)
    except (aiohttp.ClientError, TimeoutError, ValidationError) as exc:
        raise HTTPException(status_code=503, detail="Authentication unavailable") from exc


async def current_user(viewer: Annotated[Identity, Depends(identity)]) -> UUID:
    return viewer.user_id


async def comment_user(viewer: Annotated[Identity, Depends(identity)]) -> Identity:
    if not viewer.username:
        raise HTTPException(403, "Sign in with your NewsAgent account to manage comments")
    return viewer


def accepted_friends(user_id: UUID) -> list[UUID]:
    base_url = os.getenv("SOCIAL_SERVICE_URL")
    token = os.getenv("SOCIAL_SERVICE_TOKEN")
    if not base_url or not token:
        return []
    try:
        with measure("social_service_ms"):
            response = _internal_client().get(
                f"{base_url.rstrip('/')}/internal/users/{user_id}/accepted-friends",
                headers={"Authorization": f"Bearer {token}"},
            )
        response.raise_for_status()
        return FriendList.model_validate_json(response.content).friend_ids
    except (httpx.HTTPError, ValidationError) as exc:
        logger.warning("Accepted friendships unavailable (%s)", type(exc).__name__)
        return []


def visible_owner(db, post_id: UUID, viewer_id: UUID) -> UUID:
    row = db.execute("SELECT owner_id FROM feed.news_posts WHERE id = %s", (post_id,)).fetchone()
    if row is None or (row["owner_id"] != viewer_id and row["owner_id"] not in accepted_friends(viewer_id)):
        raise HTTPException(404, "News post not found")
    return row["owner_id"]
