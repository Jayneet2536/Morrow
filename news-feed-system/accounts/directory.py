from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from shared.internal import require_internal
from .schemas import Username
from .security import connect_db

router = APIRouter()
internal = APIRouter(prefix="/internal/users", dependencies=[Depends(require_internal)])


class PublicUser(BaseModel):
    id: UUID
    username: str
    display_name: str | None
    avatar_url: str | None


class UsersLookup(BaseModel):
    ids: list[UUID] = Field(max_length=101)


@router.get("/api/v1/auth/username-availability")
def username_availability(username: Annotated[Username, Query()]):
    with connect_db() as db:
        exists = db.execute("SELECT 1 FROM auth.users WHERE username = %s", (username.lower(),)).fetchone()
    return {"available": exists is None}


@internal.get("/search")
def search_users(
    q: Annotated[str, Query(min_length=2, max_length=30, pattern=r"^[A-Za-z0-9_]+$")],
    exclude: UUID,
) -> list[PublicUser]:
    prefix = q.lower().replace("_", r"\_") + "%"
    with connect_db() as db:
        rows = db.execute("""
            SELECT id, username, display_name, avatar_url FROM auth.users
            WHERE email_verified_at IS NOT NULL AND username LIKE %s AND id <> %s
            ORDER BY username LIMIT 20
            """, (prefix, exclude)).fetchall()
    return [PublicUser(**row) for row in rows]


@internal.post("/profiles")
def lookup_users(request: UsersLookup) -> list[PublicUser]:
    with connect_db() as db:
        rows = db.execute("""
            SELECT id, username, display_name, avatar_url FROM auth.users
            WHERE email_verified_at IS NOT NULL AND id = ANY(%s::uuid[])
            """, (request.ids,)).fetchall()
    return [PublicUser(**row) for row in rows]
