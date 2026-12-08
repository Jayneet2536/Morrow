import hashlib
import hmac
import os
import secrets
import smtplib
import ssl
from email.message import EmailMessage
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from psycopg import errors

from .schemas import EmailAddress, Login, Registration, Session, VerifyEmail
from .security import DUMMY_HASH, connect_db, issue_session, password_hash, protect_browser_request, signing_key

router = APIRouter(prefix="/api/v1/auth", dependencies=[Depends(protect_browser_request)])


def digest_code(db, user_id, code: str) -> str:
    return hmac.new(signing_key(db).encode(), f"verify:{user_id}:{code}".encode(), hashlib.sha256).hexdigest()


def new_challenge(db, user_id) -> str | None:
    code = f"{secrets.randbelow(1000000):06d}"
    result = db.execute("""
        INSERT INTO auth.email_challenges (user_id, code_digest, expires_at)
        VALUES (%s, %s, now() + interval '10 minutes')
        ON CONFLICT (user_id) DO UPDATE SET code_digest = EXCLUDED.code_digest,
            expires_at = EXCLUDED.expires_at, sent_at = now(), attempts = 0
        WHERE auth.email_challenges.sent_at <= now() - interval '1 minute'
        """, (user_id, digest_code(db, user_id, code)))
    return code if result.rowcount else None


def send_code(email: str, code: str) -> None:
    message = EmailMessage()
    message["From"] = os.getenv("SMTP_FROM", "newsagent@example.com")
    message["To"] = email
    message["Subject"] = "Verify your NewsAgent email"
    message.set_content(f"Your NewsAgent verification code is {code}. It expires in 10 minutes.")
    try:
        with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.getenv("SMTP_PORT", "1025")), timeout=10) as smtp:
            if os.getenv("SMTP_STARTTLS") == "true":
                smtp.starttls(context=ssl.create_default_context())
            if username := os.getenv("SMTP_USERNAME"):
                smtp.login(username, os.environ["SMTP_PASSWORD"])
            smtp.send_message(message)
    except (smtplib.SMTPException, OSError) as exc:
        raise HTTPException(503, "Verification email could not be sent. Request a new code shortly.") from exc


@router.post("/register", status_code=201)
def register(request: Registration):
    email = request.email.lower()
    hashed = password_hash.hash(request.password.get_secret_value())
    try:
        with connect_db() as db:
            row = db.execute("""
                INSERT INTO auth.users (username, email, password_hash) VALUES (%s, %s, %s) RETURNING id
                """, (request.username.lower(), email, hashed)).fetchone()
            code = new_challenge(db, row["id"])
    except errors.UniqueViolation as exc:
        if exc.diag.constraint_name == "users_username_key":
            raise HTTPException(409, "Username is already taken") from exc
        raise HTTPException(409, "Username or email already registered") from exc
    send_code(email, code)
    return {"verification_required": True}


@router.post("/resend-verification", status_code=202)
def resend(request: EmailAddress):
    email = request.email.lower()
    with connect_db() as db:
        row = db.execute("""
            SELECT id FROM auth.users WHERE email = %s AND email_verified_at IS NULL FOR UPDATE
            """, (email,)).fetchone()
        code = new_challenge(db, row["id"]) if row else None
    if code:
        send_code(email, code)
    return {"accepted": True}


@router.post("/verify-email")
def verify(request: VerifyEmail, response: Response) -> Session:
    with connect_db() as db:
        row = db.execute("""
            SELECT u.id, u.email, u.username, c.code_digest, c.attempts, c.expires_at > now() AS valid
            FROM auth.users u JOIN auth.email_challenges c ON c.user_id = u.id
            WHERE u.email = %s AND u.email_verified_at IS NULL FOR UPDATE OF u, c
            """, (request.email.lower(),)).fetchone()
        if row and row["valid"] and row["attempts"] < 5:
            if hmac.compare_digest(digest_code(db, row["id"], request.code), row["code_digest"]):
                db.execute("UPDATE auth.users SET email_verified_at = now() WHERE id = %s", (row["id"],))
                db.execute("DELETE FROM auth.email_challenges WHERE user_id = %s", (row["id"],))
                return issue_session(db, response, row)
            db.execute("UPDATE auth.email_challenges SET attempts = attempts + 1 WHERE user_id = %s", (row["id"],))
    raise HTTPException(400, "Invalid or expired verification code")


@router.post("/login")
def login(request: Login, response: Response) -> Session:
    identifier = request.identifier.lower()
    column = "email" if "@" in identifier else "username"
    with connect_db() as db:
        row = db.execute(f"SELECT * FROM auth.users WHERE {column} = %s", (identifier,)).fetchone()
        hashed = row["password_hash"] if row else None
        valid, replacement = password_hash.verify_and_update(request.password.get_secret_value(), hashed or DUMMY_HASH)
        if not hashed or not valid:
            raise HTTPException(401, "Invalid credentials")
        if not row["email_verified_at"]:
            raise HTTPException(403, "Verify your email before signing in")
        if replacement:
            db.execute("UPDATE auth.users SET password_hash = %s WHERE id = %s AND password_hash = %s",
                       (replacement, row["id"], hashed))
        return issue_session(db, response, row)
