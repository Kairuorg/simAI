"""Setup (first-run), login, logout and current-user endpoints."""

import json
import logging
import uuid
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, EmailStr, Field

from simai.api.deps import (
    DbDep,
    RuntimeDep,
    SessionDep,
    SettingsDep,
    api_error,
    csrf_cookie_name,
    session_cookie_name,
    session_policy,
)
from simai.api.ratelimit import RateLimiter
from simai.audit import service as audit
from simai.auth import service as auth
from simai.auth import tokens
from simai.auth.models import User
from simai.core.config import Settings
from simai.mfa import service as mfa_service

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


class MfaRequiredOut(BaseModel):
    mfa_required: Literal[True] = True
    mfa_token: str
    methods: list[str]


class MfaIn(BaseModel):
    mfa_token: str = Field(min_length=1, max_length=128)
    method: Literal["totp", "recovery"]
    code: str = Field(min_length=1, max_length=32)


class PasskeyOptionsIn(BaseModel):
    # With the token of a password step: offer only that owner's passkeys.
    mfa_token: str | None = Field(default=None, max_length=128)


class PasskeyIn(BaseModel):
    challenge_token: str = Field(min_length=1, max_length=128)
    credential: dict[str, Any]


def _limiter(request: Request) -> RateLimiter:
    return request.app.state.auth_rate_limiter


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _rate_limited() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail={"error": "rate_limited", "message": "Too many attempts, try again later"},
    )


def _check_rate(request: Request, bucket: str) -> None:
    if not _limiter(request).hit(f"{bucket}:{_client_ip(request)}"):
        raise _rate_limited()


def check_account_rate(request: Request, owner_id: uuid.UUID) -> None:
    """Second-factor guesses are limited per account too: whoever reaches this step
    already has the password, and may come from many addresses."""
    if not _limiter(request).hit(f"factor:{owner_id}"):
        raise _rate_limited()


async def record(
    db: DbDep, request: Request, action: str, owner_id: uuid.UUID | None, **details: Any
) -> None:
    """Auth audit events (the auth module may not import audit; the API layer records)."""
    await audit.record(
        db,
        action=action,
        actor="owner" if owner_id else "anonymous",
        owner_id=owner_id,
        details={"ip": _client_ip(request), **details},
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


async def _start_session(
    request: Request, response: Response, db: DbDep, settings: Settings, user: User
) -> None:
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


def _methods(status_: mfa_service.MfaStatus) -> list[str]:
    methods = ["totp"] if status_.totp else []
    if status_.passkeys:
        methods.append("passkey")
    if status_.recovery_codes_left:
        methods.append("recovery")
    return methods


@router.post("/auth/login")
async def login(
    body: LoginIn,
    request: Request,
    response: Response,
    db: DbDep,
    settings: SettingsDep,
    runtime: RuntimeDep,
) -> UserOut | MfaRequiredOut:
    _check_rate(request, "login")
    user = await auth.authenticate(db, body.email, body.password)
    if user is None:
        logger.info("login_failed", extra={"client_ip": _client_ip(request)})
        await record(db, request, "auth.login_failed", None, stage="password")
        await db.commit()
        raise HTTPException(
            status_code=401,
            detail={"error": "invalid_credentials", "message": "Invalid email or password"},
        )
    factors = await runtime.mfa.status(db, user.id)
    if factors.enabled:
        token = await runtime.mfa.new_challenge(
            db, "login", owner_id=user.id, ttl=mfa_service.LOGIN_TTL
        )
        await db.commit()  # also keeps a password rehash
        return MfaRequiredOut(mfa_token=token, methods=_methods(factors))
    await record(db, request, "auth.login_succeeded", user.id, method="password")
    await _start_session(request, response, db, settings, user)
    return UserOut.of(user)


@router.post("/auth/mfa")
async def login_second_factor(
    body: MfaIn,
    request: Request,
    response: Response,
    db: DbDep,
    settings: SettingsDep,
    runtime: RuntimeDep,
) -> UserOut:
    _check_rate(request, "mfa")
    pending = await runtime.mfa.challenge(db, body.mfa_token, "login")
    if pending is None or pending.owner_id is None:
        await db.commit()
        raise api_error(401, "mfa_expired", "Sign in again")
    owner_id = pending.owner_id
    check_account_rate(request, owner_id)
    if body.method == "totp":
        ok = await runtime.mfa.check_totp(db, owner_id, body.code)
    else:
        ok = await runtime.mfa.use_recovery_code(db, owner_id, body.code)
    if not ok:
        await record(db, request, "auth.login_failed", owner_id, stage=body.method)
        await db.commit()
        raise api_error(401, "invalid_code", "The code is not valid")
    runtime.mfa.consume(pending)
    user = await auth.get_user(db, owner_id)
    if user is None:
        raise api_error(401, "mfa_expired", "Sign in again")
    await record(db, request, "auth.login_succeeded", owner_id, method=body.method)
    if body.method == "recovery":
        left = (await runtime.mfa.status(db, owner_id)).recovery_codes_left
        await record(db, request, "auth.recovery_used", owner_id, left=left)
    await _start_session(request, response, db, settings, user)
    _limiter(request).reset(f"mfa:{_client_ip(request)}")
    return UserOut.of(user)


@router.post("/auth/passkey/options")
async def passkey_login_options(
    body: PasskeyOptionsIn, request: Request, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    _check_rate(request, "passkey-options")
    owner_id = None
    if body.mfa_token:
        pending = await runtime.mfa.challenge(db, body.mfa_token, "login")
        if pending is None:
            await db.commit()
            raise api_error(401, "mfa_expired", "Sign in again")
        owner_id = pending.owner_id
    try:
        token, options = await runtime.mfa.authentication_options(
            db, "passkey_login", owner_id=owner_id
        )
    except mfa_service.PasskeyError as exc:
        raise api_error(409, "no_passkey", str(exc)) from exc
    await db.commit()
    return {"challenge_token": token, "options": json.loads(options)}


@router.post("/auth/passkey")
async def passkey_login(
    body: PasskeyIn,
    request: Request,
    response: Response,
    db: DbDep,
    settings: SettingsDep,
    runtime: RuntimeDep,
) -> UserOut:
    _check_rate(request, "passkey")
    try:
        result = await runtime.mfa.verify_passkey(
            db, body.challenge_token, "passkey_login", body.credential
        )
    except mfa_service.PasskeyError as exc:
        await record(db, request, "auth.login_failed", None, stage="passkey")
        await db.commit()  # the challenge stays used
        raise api_error(401, "passkey_failed", str(exc)) from exc
    user = await auth.get_user(db, result.owner_id)
    if user is None:
        raise api_error(401, "passkey_failed", "This passkey is not registered")
    await record(db, request, "auth.login_succeeded", user.id, method="passkey")
    await _start_session(request, response, db, settings, user)
    for bucket in ("passkey", "passkey-options"):
        _limiter(request).reset(f"{bucket}:{_client_ip(request)}")
    return UserOut.of(user)


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    current: SessionDep, request: Request, response: Response, db: DbDep, settings: SettingsDep
) -> None:
    await auth.revoke_session(db, current.session.id)
    await record(db, request, "auth.logout", current.user.id)
    await db.commit()
    _clear_auth_cookies(response, settings)


@router.get("/auth/me")
async def me(current: SessionDep, db: DbDep) -> UserOut:
    await db.commit()  # persists last_seen_at refresh, if any
    return UserOut.of(current.user)
