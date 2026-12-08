import os
from asyncio import Semaphore
from collections.abc import Iterator
from contextlib import asynccontextmanager, contextmanager
from typing import Any

import psycopg
from fastapi import Request
from fastapi.concurrency import contextmanager_in_threadpool
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from starlette.concurrency import run_in_threadpool

from .request_profile import ENABLED, ProfiledCursor, mark, profile_event_loop, record


POOL_SIZE = 24
_pool: ConnectionPool | None = None


@asynccontextmanager
async def database_lifespan(app):
    global _pool
    connection_options = {"connect_timeout": 5, "row_factory": dict_row}
    if ENABLED:
        connection_options["cursor_factory"] = ProfiledCursor
    pool = ConnectionPool(
        os.getenv("DATABASE_URL", ""),
        kwargs=connection_options,
        min_size=1,
        max_size=POOL_SIZE,
        timeout=3,
        open=False,
    )
    await run_in_threadpool(pool.open)
    _pool = pool
    app.state.database_slots = Semaphore(POOL_SIZE)
    try:
        async with profile_event_loop():
            yield
    finally:
        _pool = None
        await run_in_threadpool(pool.close)


def database() -> Iterator[psycopg.Connection[dict[str, Any]]]:
    pool = _pool
    connection_context = pool.connection() if pool is not None else psycopg.connect(
        os.getenv("DATABASE_URL", ""), connect_timeout=5, row_factory=dict_row,
    )
    with connection_context as connection:
        yield connection


async def request_database(request: Request):
    # Wait for a connection slot without occupying a request worker thread.
    slot_start = mark()
    async with request.app.state.database_slots:
        record("db_slot_ms", slot_start)
        checkout_start = mark()
        async with contextmanager_in_threadpool(contextmanager(database)()) as connection:
            record("db_checkout_ms", checkout_start)
            yield connection
