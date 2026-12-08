import base64
import hashlib
import os
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Annotated
from urllib.parse import urlencode, urlsplit

import httpx
import jwt
from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from psycopg.errors import UniqueViolation
from pydantic import ValidationError

from .schemas import EmailAddress
from .security import (
    ISSUER, SESSION_COOKIE, connect_db, current_user, issue_session, origin, session_from_token, set_cookie, signing_key,
)

router = APIRouter(prefix="/api/v1/auth/google")
STATE_COOKIE = "newsagent_google_state"
STATE_LIFETIME = timedelta(minutes=10)


@dataclass(frozen=True)
class GoogleIdentity:
    subject: str
    email: str
    display_name: str | None
    avatar_url: str | None


def google_config():
    client_id = os.getenv("GOOGLE_CLIENT_ID")
    secret = os.getenv("GOOGLE_CLIENT_SECRET")
    if not client_id or not secret:
        raise HTTPException(503, "Google sign-in is unavailable")
    redirect = f"{origin()}/api/v1/auth/google/callback"
    return client_id, secret, redirect


@lru_cache
def signing_keys():
    return jwt.PyJWKClient("https://www.googleapis.com/oauth2/v3/certs", timeout=10)


def authorization_url(response: Response, link_user=None) -> str:
    client_id, _, redirect = google_config()
    now = datetime.now(timezone.utc)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    data = {"state": secrets.token_urlsafe(32), "nonce": secrets.token_urlsafe(32), "verifier": verifier,
            "iss": ISSUER, "aud": "newsagent-google", "exp": now + STATE_LIFETIME}
    if link_user:
        data["link_user"] = str(link_user)
    with connect_db() as db:
        set_cookie(response, STATE_COOKIE, jwt.encode(data, signing_key(db), algorithm="HS256"), STATE_LIFETIME)
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
        "client_id": client_id, "redirect_uri": redirect, "response_type": "code", "scope": "openid email profile",
        "state": data["state"], "nonce": data["nonce"], "code_challenge": challenge, "code_challenge_method": "S256",
    })


@router.get("")
def start(request: Request):
    response = RedirectResponse("/", status_code=303)
    try:
        response.headers["location"] = authorization_url(response)
    except HTTPException as exc:
        if exc.status_code == 503 and "text/html" in request.headers.get("accept", ""):
            return RedirectResponse("/login?google=unavailable", status_code=303)
        raise
    return response


@router.post("/link")
def start_link(response: Response, user: Annotated[dict, Depends(current_user)]):
    return {"authorization_url": authorization_url(response, user["id"])}


def exchange(code: str, data: dict) -> GoogleIdentity:
    client_id, secret, redirect = google_config()
    try:
        response = httpx.post("https://oauth2.googleapis.com/token", data={
            "grant_type": "authorization_code", "code": code, "client_id": client_id, "client_secret": secret,
            "redirect_uri": redirect, "code_verifier": data["verifier"],
        }, timeout=10)
        response.raise_for_status()
        token = response.json()["id_token"]
        key = signing_keys().get_signing_key_from_jwt(token).key
        claims = jwt.decode(token, key, algorithms=["RS256"], audience=client_id,
                            issuer=["https://accounts.google.com", "accounts.google.com"],
                            options={"require": ["sub", "email", "iat", "exp", "nonce"]})
        if (claims.get("email_verified") is not True or claims["nonce"] != data["nonce"]
                or claims.get("azp", client_id) != client_id):
            raise ValueError("Unverified Google identity")
        name = claims.get("name")
        picture = claims.get("picture")
        avatar_url = None
        if isinstance(picture, str) and len(picture) <= 2048:
            picture_url = urlsplit(picture)
            if picture_url.scheme == "https" and (picture_url.hostname or "").endswith(".googleusercontent.com"):
                avatar_url = picture
        return GoogleIdentity(
            subject=claims["sub"], email=EmailAddress(email=claims["email"]).email.lower(),
            display_name=(name.strip()[:120] or None) if isinstance(name, str) else None,
            avatar_url=avatar_url,
        )
    except (httpx.HTTPError, jwt.PyJWTError, KeyError, TypeError, ValueError, ValidationError) as exc:
        raise HTTPException(401, "Google identity could not be verified") from exc


@router.get("/callback")
def callback(
    code: str | None = None,
    state: str | None = None,
    state_cookie: Annotated[str | None, Cookie(alias=STATE_COOKIE)] = None,
    session_cookie: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
):
    if not code or not state or not state_cookie:
        raise HTTPException(400, "Google sign-in was cancelled or has expired")
    with connect_db() as db:
        try:
            data = jwt.decode(state_cookie, signing_key(db), algorithms=["HS256"], audience="newsagent-google",
                              issuer=ISSUER, options={"require": ["exp", "state", "nonce", "verifier"]})
            if not secrets.compare_digest(state.encode(), data["state"].encode()):
                raise ValueError("Invalid state")
        except (jwt.InvalidTokenError, ValueError) as exc:
            raise HTTPException(400, "Google sign-in has expired. Start again.") from exc

    profile = exchange(code, data)
    subject, email = profile.subject, profile.email
    response = RedirectResponse("/settings" if data.get("link_user") else "/feed", status_code=303)
    try:
        with connect_db() as db:
            if link_user := data.get("link_user"):
                account = session_from_token(db, session_cookie or "")
                if str(account["id"]) != link_user or account["email"] != email:
                    raise HTTPException(403, "Use the Google account matching your verified NewsAgent email")
                user = db.execute("""
                    UPDATE auth.users SET google_subject = %s,
                        display_name = COALESCE(%s, display_name), avatar_url = COALESCE(%s, avatar_url)
                    WHERE id = %s AND (google_subject IS NULL OR google_subject = %s)
                    RETURNING id, username, email
                    """, (subject, profile.display_name, profile.avatar_url, account["id"], subject)).fetchone()
                if user is None:
                    raise HTTPException(409, "This account already has a linked Google identity")
            else:
                user = db.execute("""
                    UPDATE auth.users SET display_name = COALESCE(%s, display_name), avatar_url = COALESCE(%s, avatar_url)
                    WHERE google_subject = %s RETURNING id, username, email
                    """, (profile.display_name, profile.avatar_url, subject)).fetchone()
                if user is None:
                    prefix = re.sub(r"[^a-z0-9_]", "", email.split("@")[0])[:14]
                    username = f"g_{prefix}_{secrets.token_hex(5)}"
                    user = db.execute("""
                        INSERT INTO auth.users (username, email, google_subject, email_verified_at, display_name, avatar_url)
                        VALUES (%s, %s, %s, now(), %s, %s)
                        ON CONFLICT (google_subject) DO UPDATE SET
                            display_name = COALESCE(EXCLUDED.display_name, auth.users.display_name),
                            avatar_url = COALESCE(EXCLUDED.avatar_url, auth.users.avatar_url)
                        RETURNING id, username, email
                        """, (username, email, subject, profile.display_name, profile.avatar_url)).fetchone()
            session = issue_session(db, response, user)
    except UniqueViolation as exc:
        raise HTTPException(409, "Email or Google identity already in use. Sign in to the existing account and link Google.") from exc
    response.delete_cookie(STATE_COOKIE)
    if session.onboarding_required:
        response.headers["location"] = "/onboarding"
    return response
