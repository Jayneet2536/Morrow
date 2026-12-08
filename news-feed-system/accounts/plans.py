import os
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

DEFAULT_TIMEZONE = "Asia/Kolkata"


class SavedPlan(BaseModel):
    interests: list[str]
    web_queries: list[str] = Field(min_length=1)
    youtube_queries: list[str] = Field(min_length=1)


def agent_post(path: str, payload: dict, *, timeout: int) -> httpx.Response:
    token = os.getenv("AGENT_INTERNAL_TOKEN")
    response = httpx.post(
        os.environ["AGENT_SERVICE_URL"] + path, json=payload, timeout=timeout,
        headers={"Authorization": f"Bearer {token}"} if token else {},
        trust_env=False,
    )
    response.raise_for_status()
    return response


def make_plan(description: str) -> dict:
    response = agent_post("/internal/plan", {"description": description}, timeout=180)
    return SavedPlan.model_validate_json(response.content).model_dump()


def midnight(day, zone: ZoneInfo) -> datetime:
    return datetime.combine(day, time.min, zone).astimezone(timezone.utc)


def following_midnight(now: datetime, zone: ZoneInfo) -> datetime:
    return midnight(now.astimezone(zone).date() + timedelta(days=1), zone)


def enqueue(db, *, user_id, owner_name, kind, day, plan, start, end):
    row = db.execute("""
        INSERT INTO feed.generation_jobs
            (user_id, owner_name, kind, local_day, plan, window_start, window_end)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (user_id, kind, local_day) DO NOTHING RETURNING id
        """, (user_id, owner_name, kind, day, Jsonb(plan), start, end)).fetchone()
    return row["id"] if row else None


def preferences(db, user_id):
    return db.execute("""
        SELECT p.description, p.timezone, p.next_run_at, p.version,
               (SELECT max(effective_at) FROM auth.plans
                WHERE user_id = p.user_id AND effective_at > now()) AS pending_plan_at
        FROM auth.preferences p WHERE p.user_id = %s
        """, (user_id,)).fetchone()
