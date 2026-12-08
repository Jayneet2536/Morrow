import os
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Cookie, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pwdlib import PasswordHash

from feed_service.db import database
from feed_service.request_profile import mark, mark_auth_dispatch, measure, record
from shared.internal import protect_browser_request
from .schemas import Session, User

ISSUER = "newsagent"
SESSION_COOKIE = "newsagent_session"
SESSION_TTL = timedelta(hours=1)
password_hash = PasswordHash.recommended()
DUMMY_HASH = password_hash.hash("newsagent unused password hash")
bearer = HTTPBearer(auto_error=False)
connect_db = contextmanager(database)


def origin() -> str:
    return os.getenv("PUBLIC_ORIGIN", "http://localhost:8080").rstrip("/")


def signing_key(db) -> str:
    return os.getenv("AUTH_JWT_SECRET") or db.execute("SELECT secret FROM auth.signing_key").fetchone()["secret"]


def set_cookie(response: Response, name: str, value: str, lifetime: timedelta) -> None:
    response.set_cookie(name, value, max_age=int(lifetime.total_seconds()), httponly=True,
                        secure=origin().startswith("https://"), samesite="lax")


def issue_session(db, response: Response, row: dict) -> Session:
    now = datetime.now(timezone.utc)
    expires = now + SESSION_TTL
    db.execute("DELETE FROM auth.sessions WHERE expires_at <= now()")
    session = db.execute(
        "INSERT INTO auth.sessions (user_id, expires_at) VALUES (%s, %s) RETURNING id",
        (row["id"], expires),
    ).fetchone()
    required = db.execute("SELECT 1 FROM auth.preferences WHERE user_id = %s", (row["id"],)).fetchone() is None
    token = jwt.encode({"sub": str(row["id"]), "sid": str(session["id"]), "iat": now,
                        "exp": expires, "iss": ISSUER, "aud": "newsagent-api"}, signing_key(db), algorithm="HS256")
    set_cookie(response, SESSION_COOKIE, token, SESSION_TTL)
    return Session(access_token=token, user=User(**row), onboarding_required=required)


def session_from_token(db, token: str) -> dict:
    unauthorized = HTTPException(401, "A valid session is required", headers={"WWW-Authenticate": "Bearer"})
    try:
        key = signing_key(db)
        with measure("jwt_ms"):
            claims = jwt.decode(token, key, algorithms=["HS256"], issuer=ISSUER, audience="newsagent-api",
                                options={"require": ["sub", "sid", "iat", "exp"]})
            user_id, session_id = UUID(claims["sub"]), UUID(claims["sid"])
    except (jwt.InvalidTokenError, ValueError, TypeError, AttributeError) as exc:
        raise unauthorized from exc
    row = db.execute("""
        SELECT u.id, u.email, u.username, u.display_name, u.avatar_url,
               u.google_subject IS NOT NULL AS google_linked, s.id AS session_id
        FROM auth.sessions AS s JOIN auth.users AS u ON u.id = s.user_id
        WHERE s.id = %s AND u.id = %s AND s.expires_at > now() AND u.email_verified_at IS NOT NULL
        """, (session_id, user_id)).fetchone()
    if row is None:
        raise unauthorized
    return row


def current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    cookie: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
) -> dict:
    mark_auth_dispatch()
    if not credentials:
        protect_browser_request(request)
    token = credentials.credentials if credentials else cookie
    if not token:
        raise HTTPException(401, "A valid session is required", headers={"WWW-Authenticate": "Bearer"})
    checkout_start = mark()
    with connect_db() as db:
        record("db_checkout_ms", checkout_start)
        return session_from_token(db, token)
