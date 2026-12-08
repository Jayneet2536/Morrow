import os
from secrets import compare_digest
from typing import Annotated

import httpx
from fastapi import Header, HTTPException, Request


def require_internal(authorization: Annotated[str | None, Header()] = None) -> None:
    token = os.getenv("SOCIAL_SERVICE_TOKEN")
    if not token or not compare_digest((authorization or "").encode(), f"Bearer {token}".encode()):
        raise HTTPException(401, "Internal credentials required")


def internal_request(method: str, base_url: str, path: str, **kwargs) -> httpx.Response:
    token = os.environ["SOCIAL_SERVICE_TOKEN"]
    response = httpx.request(method, base_url.rstrip("/") + path, headers={"Authorization": f"Bearer {token}"},
                             timeout=5, trust_env=False, **kwargs)
    response.raise_for_status()
    return response


def protect_browser_request(request: Request) -> None:
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        allowed = os.getenv("PUBLIC_ORIGIN", "http://localhost:8080").rstrip("/")
        if request.headers.get("sec-fetch-site") == "cross-site" or (origin and origin != allowed):
            raise HTTPException(403, "Cross-origin request rejected")
