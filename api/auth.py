from __future__ import annotations
import os
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin
import httpx
from fastapi import HTTPException

@dataclass(frozen=True)
class AuthenticatedActor:
    user_id: str
    username: str
    is_admin: bool = False
    token: str = field(default="", repr=False)

def _auth_url() -> str:
    base = os.getenv("AUTH_API_URL", "https://auth.johnmgrubbs.io")
    path = os.getenv("AUTH_ME_PATH", "/api/v1/auth/me")
    return urljoin(base.rstrip("/") + "/", path.lstrip("/"))

def authenticate_token(token: str) -> AuthenticatedActor:
    try:
        response = httpx.post(_auth_url(), headers={"token": token}, timeout=float(os.getenv("AUTH_TIMEOUT_SECONDS", "5")))
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail="Authentication service unavailable") from exc
    if response.status_code in (401, 403):
        raise HTTPException(status_code=401, detail="Invalid authentication credential")
    if response.status_code >= 400:
        raise HTTPException(status_code=503, detail="Authentication service error")
    try:
        payload: dict[str, Any] = response.json()
    except ValueError as exc:
        raise HTTPException(status_code=503, detail="Authentication service returned invalid data") from exc
    user_id = payload.get("id", payload.get("user_id"))
    username = payload.get("username", payload.get("email"))
    if user_id is None or not username:
        raise HTTPException(status_code=503, detail="Authentication service returned incomplete identity")
    return AuthenticatedActor(str(user_id), str(username), bool(payload.get("is_admin", False)), token)
