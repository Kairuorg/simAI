"""Setup (first-run), login, logout and current-user endpoints."""

import logging
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, EmailStr, Field

from simai.api.deps import (
    DbDep,
    SessionDep,
    SettingsDep,
    csrf_cookie_name,
    session_cookie_name,
    session_policy,
)
from simai.api.ratelimit import RateLimiter
from simai.auth import service as auth
from simai.auth import tokens
from simai.auth.models import User
from simai.core.config import Settings

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["auth"])


class UserOut(BaseModel):
    id: str
    email: str
    locale: str
    timezone: str

    @classmethod
    def of(cls, user: User) -> "UserOut":
        return cls(id=str(user.id), email=user.email, locale=user.locale, timezone=user.timezone)


class SetupStatusOut(BaseModel):
    setup_required: bool


class SetupIn(BaseModel):
    setup_code: str = Field(min_length=1, max_length=64)
    email: EmailStr
    password: str = Field(min_length=1, max_length=1024)
    locale: Literal["tr", "en"] = "tr"
    timezone: str = Field(default="Europe/Istanbul", max_length=64)


class LoginIn(BaseModel):
    email: str = Field(min_length=1, max_length=320)
    password: str = Field(min_length=1, max_length=1024)


def _limiter(request: Request) -> RateLimiter:
    return request.app.state.auth_rate_limiter


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _check_rate(request: Request, bucket: str) -> None:
    if not _limiter(request).hit(f"{bucket}:{_client_ip(request)}"):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={"error": "rate_limited", "message": "Too many attempts, try again later"},
        )


def _set_auth_cookies(
    response: Response, settings: Settings, creds: auth.SessionCredentials
) -> None:
    max_age = settings.session_absolute_ttl_hours * 3600
    common = {"secure": settings.cookie_secure, "samesite": "lax", "path": "/", "max_age": max_age}
    response.set_cookie(session_cookie_name(settings), creds.session_token, httponly=True, **common)  # pyright: ignore[reportArgumentType]
    # Readable by the SPA so it can echo it in the X-CSRF-Token header.
    response.set_cookie(csrf_cookie_name(settings), creds.csrf_token, httponly=False, **common)  # pyright: ignore[reportArgumentType]


def _clear_auth_cookies(response: Response, settings: Settings) -> None:
    for name in (session_cookie_name(settings), csrf_cookie_name(settings)):
        response.delete_cookie(name, path="/", secure=settings.cookie_secure, samesite="lax")


@router.get("/setup/status")
async def setup_status(db: DbDep) -> SetupStatusOut:
    return SetupStatusOut(setup_required=await auth.setup_required(db))


@router.post("/setup", status_code=status.HTTP_201_CREATED)
async def setup(
    body: SetupIn, request: Request, response: Response, db: DbDep, settings: SettingsDep
) -> UserOut:
    _check_rate(request, "setup")
    try:
        user = await auth.complete_setup(
            db,
            setup_code=body.setup_code,
            email=str(body.email),
            password=body.password,
            locale=body.locale,
            timezone=body.timezone,
        )
    except auth.SetupNotAllowedError as exc:
        raise HTTPException(409, {"error": "setup_completed", "message": str(exc)}) from exc
    except auth.InvalidSetupTokenError as exc:
        raise HTTPException(403, {"error": "invalid_setup_code", "message": str(exc)}) from exc
    except auth.InvalidInputError as exc:
        raise HTTPException(422, {"error": "invalid_input", "message": str(exc)}) from exc
    creds = await auth.create_session(
        db,
        user,
        session_policy(settings),
        ip=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    await db.commit()
    _set_auth_cookies(response, settings, creds)
    return UserOut.of(user)


@router.post("/auth/login")
async def login(
    body: LoginIn, request: Request, response: Response, db: DbDep, settings: SettingsDep
) -> UserOut:
    _check_rate(request, "login")
    user = await auth.authenticate(db, body.email, body.password)
    if user is None:
        logger.info("login_failed", extra={"client_ip": _client_ip(request)})
        raise HTTPException(
            status_code=401,
            detail={"error": "invalid_credentials", "message": "Invalid email or password"},
        )
    # Prevent session fixation: drop any session presented with this request.
    if old := request.cookies.get(session_cookie_name(settings)):
        await auth.revoke_session(db, tokens.digest(old))
    creds = await auth.create_session(
        db,
        user,
        session_policy(settings),
        ip=_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    await db.commit()
    _limiter(request).reset(f"login:{_client_ip(request)}")
    _set_auth_cookies(response, settings, creds)
    logger.info("login_succeeded", extra={"user_id": str(user.id)})
    return UserOut.of(user)


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(current: SessionDep, response: Response, db: DbDep, settings: SettingsDep) -> None:
    await auth.revoke_session(db, current.session.id)
    await db.commit()
    _clear_auth_cookies(response, settings)


@router.get("/auth/me")
async def me(current: SessionDep, db: DbDep) -> UserOut:
    await db.commit()  # persists last_seen_at refresh, if any
    return UserOut.of(current.user)
