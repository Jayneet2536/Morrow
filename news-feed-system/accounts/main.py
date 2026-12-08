import logging
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx
from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg import OperationalError
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ValidationError

from feed_service.db import database_lifespan
from feed_service.queue import notify_generation
from feed_service.request_profile import ENABLED, profile_auth_response
from .directory import internal as internal_directory, router as directory_router
from .email_auth import router as email_router
from .google_auth import router as google_router
from .plans import DEFAULT_TIMEZONE, enqueue, following_midnight, make_plan, preferences
from .schemas import OnboardingResult, PreferenceInput, Preferences, SessionDetails, SessionIdentity
from .security import SESSION_COOKIE, connect_db, current_user

logger = logging.getLogger(__name__)
app = FastAPI(title="NewsAgent accounts", docs_url=None, openapi_url="/api/v1/accounts/openapi.json",
              redoc_url=None, lifespan=database_lifespan)
app.include_router(email_router)
app.include_router(google_router)
app.include_router(directory_router)
app.include_router(internal_directory)
if ENABLED:
    app.middleware("http")(profile_auth_response)
User = Annotated[dict, Depends(current_user)]


@app.middleware("http")
async def private_responses(request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.exception_handler(OperationalError)
def database_unavailable(_request, exc):
    logger.warning("Accounts database unavailable (%s)", type(exc).__name__)
    return JSONResponse(status_code=503, content={"detail": "Accounts database unavailable"})


@app.exception_handler(RequestValidationError)
async def invalid_request(_request, exc):
    errors = [{"loc": error["loc"], "msg": error["msg"], "type": error["type"]} for error in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": errors})


@app.get("/health")
def health():
    with connect_db() as db:
        db.execute("SELECT 1 FROM auth.signing_key")
    return {"status": "ok"}


@app.get("/internal/auth/session", include_in_schema=False)
def session_identity(user: User) -> SessionIdentity:
    return SessionIdentity(user_id=user["id"], username=user["username"], display_name=user["display_name"])


@app.get("/api/v1/auth/session")
def session(user: User) -> SessionDetails:
    with connect_db() as db:
        state = db.execute("""
            SELECT EXISTS (SELECT 1 FROM auth.preferences WHERE user_id = %(user_id)s) AS onboarded,
                (SELECT id FROM feed.generation_jobs WHERE user_id = %(user_id)s AND kind = 'INITIAL'
                    ORDER BY local_day DESC LIMIT 1) AS first_generation_job_id
            """, {"user_id": user["id"]}).fetchone()
    return SessionDetails(
        user_id=user["id"], username=user["username"], email=user["email"],
        display_name=user["display_name"], avatar_url=user["avatar_url"],
        google_linked=user["google_linked"], onboarding_required=not state["onboarded"],
        first_generation_job_id=state["first_generation_job_id"],
    )


@app.post("/api/v1/auth/logout", status_code=204)
def logout(user: User, response: Response):
    with connect_db() as db:
        db.execute("DELETE FROM auth.sessions WHERE id = %s", (user["session_id"],))
    response.delete_cookie(SESSION_COOKIE)


def request_plan(description: str) -> dict:
    try:
        return make_plan(description)
    except (httpx.HTTPError, ValidationError) as exc:
        logger.warning("Planning unavailable (%s)", type(exc).__name__)
        raise HTTPException(503, "Planning is temporarily unavailable. Try again shortly.") from exc


@app.post("/api/v1/onboarding", status_code=202)
def onboard(request: PreferenceInput, user: User) -> OnboardingResult:
    if request.description is None:
        raise HTTPException(422, "Describe the news you want to follow")
    user_id = user["id"]
    with connect_db() as db:
        if preferences(db, user_id):
            raise HTTPException(409, "Onboarding is already complete")
    plan = request_plan(request.description)
    zone = ZoneInfo(request.timezone or DEFAULT_TIMEZONE)
    with connect_db() as db:
        now = datetime.now(timezone.utc)
        next_run = following_midnight(now, zone)
        inserted = db.execute("""
            INSERT INTO auth.preferences (user_id, description, timezone, next_run_at)
            VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING user_id
            """, (user_id, request.description, zone.key, next_run)).fetchone()
        if inserted is None:
            raise HTTPException(409, "Onboarding is already complete")
        db.execute("INSERT INTO auth.plans (user_id, plan, effective_at) VALUES (%s, %s, %s)",
                   (user_id, Jsonb(plan), now))
        job_id = enqueue(db, user_id=user_id, owner_name=user["username"], kind="INITIAL",
                         day=now.astimezone(zone).date(), plan=plan, start=now - timedelta(hours=24), end=now)
        result = preferences(db, user_id)
    notify_generation(job_id)
    return OnboardingResult(**result, job_id=job_id)


@app.get("/api/v1/preferences")
def get_preferences(user: User) -> Preferences:
    with connect_db() as db:
        row = preferences(db, user["id"])
    if not row:
        raise HTTPException(404, "Complete onboarding to set up your feed")
    return Preferences(**row)


@app.patch("/api/v1/preferences")
def update_preferences(request: PreferenceInput, user: User) -> Preferences:
    user_id = user["id"]
    with connect_db() as db:
        original = preferences(db, user_id)
    if original is None:
        raise HTTPException(404, "Complete onboarding to set up your feed")
    description = request.description or original["description"]
    zone = ZoneInfo(request.timezone or original["timezone"])
    description_changed = description != original["description"]
    zone_changed = zone.key != original["timezone"]
    if not description_changed and not zone_changed:
        return Preferences(**original)
    planned = request_plan(description) if description_changed else None
    with connect_db() as db:
        locked = db.execute("""
            SELECT version, next_run_at FROM auth.preferences WHERE user_id = %s FOR UPDATE
            """, (user_id,)).fetchone()
        if locked["version"] != original["version"]:
            raise HTTPException(409, "Preferences changed during this request. Reload and try again.")
        now = datetime.now(timezone.utc)
        midnight = following_midnight(now, zone)
        if planned is not None:
            db.execute("DELETE FROM auth.plans WHERE user_id = %s AND effective_at > %s", (user_id, now))
            db.execute("INSERT INTO auth.plans (user_id, plan, effective_at) VALUES (%s, %s, %s)",
                       (user_id, Jsonb(planned), midnight))
        elif zone_changed:
            db.execute("UPDATE auth.plans SET effective_at = %s WHERE user_id = %s AND effective_at > %s",
                       (midnight, user_id, now))
        db.execute("""
            UPDATE auth.preferences SET description = %s, timezone = %s, next_run_at = %s, version = version + 1
            WHERE user_id = %s
            """, (description, zone.key, midnight if zone_changed else locked["next_run_at"], user_id))
        return Preferences(**preferences(db, user_id))


class GenerationStatus(BaseModel):
    id: UUID
    status: Literal["PENDING", "RUNNING", "COMPLETED", "FAILED"]
    published_post_id: UUID | None


@app.get("/api/v1/generation/{job_id}")
def generation_status(job_id: UUID, user: User) -> GenerationStatus:
    with connect_db() as db:
        row = db.execute("""
            SELECT id, status, published_post_id FROM feed.generation_jobs WHERE id = %s AND user_id = %s
            """, (job_id, user["id"])).fetchone()
    if row is None:
        raise HTTPException(404, "Generation job not found")
    return GenerationStatus(**row)
