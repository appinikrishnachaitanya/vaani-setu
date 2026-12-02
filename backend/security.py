"""Optional operator gate so a public vendor portal need not expose dock operations."""

import hashlib
import hmac
import secrets
import time
from collections import defaultdict
from fastapi import APIRouter, Request, Response, HTTPException
from pydantic import BaseModel, Field
from backend.config import settings

router = APIRouter(prefix="/api/auth")
attempts: dict[str, list[float]] = defaultdict(list)


def operator_authenticated(cookie: str) -> bool:
    if not settings.operations_access_key:
        return True
    try:
        expiry, signature = cookie.split(".", 1)
        if int(expiry) <= int(time.time()):
            return False
        expected = hmac.new(
            settings.operations_access_key.encode(), expiry.encode(), hashlib.sha256
        ).hexdigest()
        return secrets.compare_digest(signature, expected)
    except (ValueError, TypeError):
        return False


class OperatorLogin(BaseModel):
    access_key: str = Field(min_length=1, max_length=256)


@router.get("/status")
def status(request: Request) -> dict:
    return {
        "authenticated": operator_authenticated(
            request.cookies.get("operator_session", "")
        ),
        "configured": bool(settings.operations_access_key),
    }


@router.post("/login")
def login(body: OperatorLogin, request: Request, response: Response) -> dict:
    address = request.client.host if request.client else "unknown"
    now = time.time()
    attempts[address] = [t for t in attempts[address] if now - t < 300]
    if len(attempts[address]) >= 8:
        raise HTTPException(429, "Too many attempts; retry in five minutes")
    if not settings.operations_access_key or not secrets.compare_digest(
        body.access_key.encode(), settings.operations_access_key.encode()
    ):
        attempts[address].append(now)
        raise HTTPException(401, "Invalid operations access key")
    expiry = str(int(now) + 8 * 3600)
    signed = hmac.new(
        settings.operations_access_key.encode(), expiry.encode(), hashlib.sha256
    ).hexdigest()
    response.set_cookie(
        "operator_session",
        f"{expiry}.{signed}",
        max_age=8 * 3600,
        httponly=True,
        secure=request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto") == "https",
        samesite="strict",
    )
    attempts.pop(address, None)
    return {"authenticated": True}


@router.post("/logout")
def logout(response: Response) -> dict:
    response.delete_cookie("operator_session")
    return {"authenticated": False}
