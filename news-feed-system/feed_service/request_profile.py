import logging
import os
from asyncio import CancelledError, create_task, get_running_loop, sleep
from contextlib import asynccontextmanager, contextmanager, suppress
from contextvars import ContextVar
from math import isfinite
from time import perf_counter, time_ns

import psycopg
from aiohttp import TraceConfig


ENABLED = os.getenv("FEED_PROFILE_REQUESTS") == "1"
logger = logging.getLogger("uvicorn.error")
_timings: ContextVar[dict[str, float] | None] = ContextVar("feed_request_timings", default=None)
_auth_started: ContextVar[float | None] = ContextVar("auth_request_started", default=None)
AUTH_TIMING_HEADER = "X-NewsAgent-Auth-Timing"
AUTH_PHASES = {"total_ms", "dispatch_ms", "db_checkout_ms", "sql_ms", "jwt_ms"}


def mark() -> float | None:
    return perf_counter() if _timings.get() is not None else None


def record(name: str, start: float | None) -> None:
    timings = _timings.get()
    if start is not None and timings is not None:
        timings[name] = timings.get(name, 0.0) + (perf_counter() - start) * 1000


@contextmanager
def measure(name: str):
    start = mark()
    try:
        yield
    finally:
        record(name, start)


class ProfiledCursor(psycopg.Cursor):
    def execute(self, *args, **kwargs):
        with measure("sql_ms"):
            return super().execute(*args, **kwargs)


def mark_auth_dispatch() -> None:
    record("dispatch_ms", _auth_started.get())


@asynccontextmanager
async def profile_event_loop():
    if not ENABLED:
        yield
        return

    async def sample():
        loop = get_running_loop()
        interval = 0.05
        while True:
            deadline = loop.time() + interval
            await sleep(interval)
            lag_ms = (loop.time() - deadline) * 1000
            if lag_ms >= 25:
                logger.info("LOOP_PROFILE lag_ms=%.2f", lag_ms)

    task = create_task(sample())
    try:
        yield
    finally:
        task.cancel()
        with suppress(CancelledError):
            await task


class AuthHttpTrace:
    def __init__(self):
        self.timings = _timings.get()
        self.events: dict[str, int] = {}
        self.started: int | None = None

    def begin(self):
        if self.timings is not None:
            self.started = time_ns()

    def event(self, name: str):
        if self.timings is not None:
            self.events[name] = time_ns()

    def _duration(self, name: str, start: int | None, end: int | None):
        if self.timings is not None and start is not None and end is not None and end >= start:
            self.timings[name] = (end - start) / 1_000_000

    def finish(self, header: str):
        if self.timings is None:
            return
        finished = time_ns()
        first_io = self.events.get("connect_started", self.events.get("send_complete"))
        dispatched = self.events.get("client_dispatch")
        self._duration("auth_http_client_prepare_ms", self.started, dispatched)
        self._duration("auth_http_before_io_ms", dispatched, first_io)
        self._duration("auth_http_after_io_ms", self.events.get("body_complete"), finished)
        for phase in ("connect", "queued", "body"):
            self._duration(f"auth_http_{phase}_ms", self.events.get(f"{phase}_started"),
                           self.events.get(f"{phase}_complete"))
        self._duration("auth_http_headers_ms", self.events.get("send_complete"), self.events.get("headers_complete"))

        upstream_times = {}
        for field in header.split(","):
            name, _, value = field.partition("=")
            if name in {"entered_ns", "headers_ready_ns"} and value.isascii() and value.isdecimal() and len(value) <= 20:
                upstream_times[name] = int(value)
            elif name in AUTH_PHASES:
                try:
                    duration = float(value)
                except ValueError:
                    continue
                if isfinite(duration) and duration >= 0:
                    self.timings[f"auth_upstream_{name}"] = duration

        self._duration("auth_before_handler_ms", self.events.get("send_complete"), upstream_times.get("entered_ns"))
        self._duration("auth_after_handler_ms", upstream_times.get("headers_ready_ns"),
                       self.events.get("headers_complete"))


def auth_trace_config() -> TraceConfig:
    config = TraceConfig()

    def capture(event):
        async def callback(_session, context, _params):
            trace = context.trace_request_ctx
            if trace is not None:
                trace.event(event)
        return callback

    config.on_request_start.append(capture("client_dispatch"))
    config.on_connection_queued_start.append(capture("queued_started"))
    config.on_connection_queued_end.append(capture("queued_complete"))
    config.on_connection_create_start.append(capture("connect_started"))
    config.on_connection_create_end.append(capture("connect_complete"))
    config.on_request_headers_sent.append(capture("send_complete"))
    config.on_request_end.append(capture("headers_complete"))
    return config


async def profile_auth_response(request, call_next):
    if request.url.path != "/internal/auth/session":
        return await call_next(request)

    entered = time_ns()
    timings: dict[str, float] = {}
    timing_token = _timings.set(timings)
    started_token = _auth_started.set(perf_counter())
    try:
        response = await call_next(request)
        record("total_ms", _auth_started.get())
        fields = [f"{name}={duration:.2f}" for name, duration in timings.items()]
        fields.extend((f"entered_ns={entered}", f"headers_ready_ns={time_ns()}"))
        response.headers[AUTH_TIMING_HEADER] = ",".join(fields)
        return response
    finally:
        _auth_started.reset(started_token)
        _timings.reset(timing_token)


async def log_request_profile(request, call_next):
    path = request.url.path
    if path == "/api/v1/feed":
        route = "feed"
    elif path.startswith("/api/v1/news/") and path.count("/") == 4:
        route = "article"
    else:
        return await call_next(request)

    timings: dict[str, float] = {}
    token = _timings.set(timings)
    start = perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        total = (perf_counter() - start) * 1000
        fields = " ".join(f"{name}={duration:.2f}" for name, duration in timings.items())
        logger.info("FEED_PROFILE route=%s status=%d total_ms=%.2f %s", route, status, total, fields)
        _timings.reset(token)
