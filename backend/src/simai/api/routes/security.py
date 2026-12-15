"""Account security: second factors, recovery codes, step-up, password, sessions.

Changing a factor, the password or the approval setting needs a recent sign-in or
step-up (``reauth_window_minutes``). With a second factor set up, only a second factor
counts as step-up; without one, the password does.
"""

import json
import uuid
from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel, Field

from simai.api.deps import DbDep, RuntimeDep, SessionDep, SettingsDep, api_error, session_policy
from simai.api.routes.auth import check_account_rate, record
from simai.auth import service as auth
from simai.auth.service import AuthenticatedSession
from simai.mfa import service as mfa_service
from simai.mfa.service import MfaStatus

router = APIRouter(prefix="/api/security", tags=["security"])


def _window(settings: SettingsDep) -> timedelta:
    return timedelta(minutes=settings.reauth_window_minutes)


async def require_recent(current: SessionDep, settings: SettingsDep) -> AuthenticatedSession:
    if not auth.reauth_recent(current.session, _window(settings)):
        raise api_error(403, "reauth_required", "Confirm it is you first")
    return current


RecentDep = Annotated[AuthenticatedSession, Depends(require_recent)]


def status_out(
    factors: MfaStatus, current: AuthenticatedSession, settings: SettingsDep
) -> dict[str, Any]:
    reauth_until = (
        current.session.reauth_at + _window(settings) if current.session.reauth_at else None
    )
    return {
        "mfa_enabled": factors.enabled,
        "totp": factors.totp,
        "passkeys": [
            {
                "id": str(p.id),
                "name": p.name,
                "created_at": p.created_at.isoformat(),
                "last_used_at": p.last_used_at.isoformat() if p.last_used_at else None,
                "backed_up": p.backed_up,
            }
            for p in factors.passkeys
        ],
        "recovery_codes_left": factors.recovery_codes_left,
        "passkey_for_risky_approvals": factors.passkey_for_risky_approvals,
        "reauth_until": reauth_until.isoformat() if reauth_until else None,
        # On an internet-facing (https) server an account without a second factor is
        # flagged until one is added.
        "recommend_mfa": settings.cookie_secure and not factors.enabled,
    }


@router.get("")
async def get_status(
    current: SessionDep, db: DbDep, runtime: RuntimeDep, settings: SettingsDep
) -> dict[str, Any]:
    factors = await runtime.mfa.status(db, current.user.id)
    await db.commit()
    return status_out(factors, current, settings)


# ----- step-up ---------------------------------------------------------------------


class ReauthIn(BaseModel):
    password: str | None = Field(default=None, max_length=1024)
    code: str | None = Field(default=None, max_length=32)


class PasskeyIn(BaseModel):
    challenge_token: str = Field(min_length=1, max_length=128)
    credential: dict[str, Any]


@router.post("/reauth")
async def reauth(
    body: ReauthIn,
    request: Request,
    current: SessionDep,
    db: DbDep,
    runtime: RuntimeDep,
    settings: SettingsDep,
) -> dict[str, Any]:
    owner_id = current.user.id
    check_account_rate(request, owner_id)
    factors = await runtime.mfa.status(db, owner_id)
    if factors.enabled:
        ok = bool(body.code) and await runtime.mfa.check_totp(db, owner_id, body.code or "")
    else:
        ok = bool(body.password) and auth.check_password(current.user, body.password or "")
    if not ok:
        await record(db, request, "auth.reauth_failed", owner_id)
        await db.commit()
        raise api_error(401, "invalid_code", "That did not match")
    auth.mark_reauth(current.session)
    await record(
        db, request, "auth.reauth", owner_id, method="totp" if factors.enabled else "password"
    )
    await db.commit()
    return status_out(factors, current, settings)


@router.post("/reauth/passkey/options")
async def reauth_passkey_options(
    current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    try:
        token, options = await runtime.mfa.authentication_options(
            db, "passkey_reauth", owner_id=current.user.id
        )
    except mfa_service.PasskeyError as exc:
        raise api_error(409, "no_passkey", str(exc)) from exc
    await db.commit()
    return {"challenge_token": token, "options": json.loads(options)}


@router.post("/reauth/passkey")
async def reauth_passkey(
    body: PasskeyIn,
    request: Request,
    current: SessionDep,
    db: DbDep,
    runtime: RuntimeDep,
    settings: SettingsDep,
) -> dict[str, Any]:
    check_account_rate(request, current.user.id)
    try:
        result = await runtime.mfa.verify_passkey(
            db, body.challenge_token, "passkey_reauth", body.credential
        )
    except mfa_service.PasskeyError as exc:
        await record(db, request, "auth.reauth_failed", current.user.id)
        await db.commit()
        raise api_error(401, "passkey_failed", str(exc)) from exc
    if result.owner_id != current.user.id:
        raise api_error(401, "passkey_failed", "This passkey is not registered")
    auth.mark_reauth(current.session)
    await record(db, request, "auth.reauth", current.user.id, method="passkey")
    await db.commit()
    return status_out(await runtime.mfa.status(db, current.user.id), current, settings)


# ----- factors ---------------------------------------------------------------------


async def _factor_changed(
    db: DbDep, request: Request, current: AuthenticatedSession, action: str, **details: Any
) -> None:
    """A changed factor signs every other session out."""
    revoked = await auth.revoke_other_sessions(db, current.user.id, keep=current.session.id)
    await record(db, request, action, current.user.id, other_sessions_revoked=revoked, **details)


class CodeIn(BaseModel):
    code: str = Field(min_length=1, max_length=32)


@router.post("/totp/setup")
async def totp_setup(current: RecentDep, db: DbDep, runtime: RuntimeDep) -> dict[str, str]:
    try:
        setup = await runtime.mfa.begin_totp(db, current.user.id, current.user.email)
    except mfa_service.MfaUnavailableError as exc:
        raise api_error(503, "mfa_unavailable", str(exc)) from exc
    except mfa_service.MfaError as exc:
        raise api_error(409, "totp_exists", str(exc)) from exc
    await db.commit()
    return {"secret": setup.secret, "uri": setup.uri, "qr": setup.qr}


@router.post("/totp/confirm")
async def totp_confirm(
    body: CodeIn,
    request: Request,
    current: RecentDep,
    db: DbDep,
    runtime: RuntimeDep,
    settings: SettingsDep,
) -> dict[str, Any]:
    owner_id = current.user.id
    check_account_rate(request, owner_id)
    had_factor = (await runtime.mfa.status(db, owner_id)).enabled
    if not await runtime.mfa.confirm_totp(db, owner_id, body.code):
        await db.commit()
        raise api_error(422, "invalid_code", "The code is not valid; check the device clock")
    codes = None if had_factor else await runtime.mfa.new_recovery_codes(db, owner_id)
    auth.mark_reauth(current.session)
    await _factor_changed(db, request, current, "auth.mfa_enabled", method="totp")
    await db.commit()
    out = status_out(await runtime.mfa.status(db, owner_id), current, settings)
    return {**out, "recovery_codes": codes}


@router.delete("/totp")
async def totp_disable(
    request: Request, current: RecentDep, db: DbDep, runtime: RuntimeDep, settings: SettingsDep
) -> dict[str, Any]:
    if not await runtime.mfa.disable_totp(db, current.user.id):
        raise api_error(404, "not_found", "No authenticator app is set up")
    await _factor_changed(db, request, current, "auth.mfa_disabled", method="totp")
    await db.commit()
    return status_out(await runtime.mfa.status(db, current.user.id), current, settings)


class PasskeyAddIn(PasskeyIn):
    name: str = Field(default="Passkey", max_length=100)


@router.post("/passkeys/options")
async def passkey_options(current: RecentDep, db: DbDep, runtime: RuntimeDep) -> dict[str, Any]:
    token, options = await runtime.mfa.registration_options(db, current.user.id, current.user.email)
    await db.commit()
    return {"challenge_token": token, "options": json.loads(options)}


@router.post("/passkeys", status_code=status.HTTP_201_CREATED)
async def passkey_add(
    body: PasskeyAddIn,
    request: Request,
    current: RecentDep,
    db: DbDep,
    runtime: RuntimeDep,
    settings: SettingsDep,
) -> dict[str, Any]:
    owner_id = current.user.id
    had_factor = (await runtime.mfa.status(db, owner_id)).enabled
    try:
        added = await runtime.mfa.register_passkey(
            db, owner_id, body.challenge_token, body.credential, body.name
        )
    except mfa_service.PasskeyError as exc:
        await db.commit()
        raise api_error(422, "passkey_failed", str(exc)) from exc
    codes = None if had_factor else await runtime.mfa.new_recovery_codes(db, owner_id)
    await _factor_changed(db, request, current, "auth.passkey_added", passkey=str(added.id))
    await db.commit()
    out = status_out(await runtime.mfa.status(db, owner_id), current, settings)
    return {**out, "recovery_codes": codes}


@router.delete("/passkeys/{passkey_id}")
async def passkey_remove(
    passkey_id: uuid.UUID,
    request: Request,
    current: RecentDep,
    db: DbDep,
    runtime: RuntimeDep,
    settings: SettingsDep,
) -> dict[str, Any]:
    if not await runtime.mfa.delete_passkey(db, current.user.id, passkey_id):
        raise api_error(404, "not_found", "Passkey not found")
    await _factor_changed(db, request, current, "auth.passkey_removed", passkey=str(passkey_id))
    await db.commit()
    return status_out(await runtime.mfa.status(db, current.user.id), current, settings)


@router.post("/recovery-codes")
async def recovery_codes(
    request: Request, current: RecentDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, list[str]]:
    if not await runtime.mfa.enabled(db, current.user.id):
        raise api_error(409, "mfa_disabled", "Set up a second factor first")
    codes = await runtime.mfa.new_recovery_codes(db, current.user.id)
    await record(db, request, "auth.recovery_regenerated", current.user.id)
    await db.commit()
    return {"recovery_codes": codes}


class SettingsIn(BaseModel):
    passkey_for_risky_approvals: bool


@router.put("/settings")
async def put_settings(
    body: SettingsIn,
    request: Request,
    current: RecentDep,
    db: DbDep,
    runtime: RuntimeDep,
    settings: SettingsDep,
) -> dict[str, Any]:
    try:
        await runtime.mfa.set_passkey_for_risky_approvals(
            db, current.user.id, body.passkey_for_risky_approvals
        )
    except mfa_service.PasskeyError as exc:
        raise api_error(409, "no_passkey", str(exc)) from exc
    await record(
        db,
        request,
        "auth.settings_changed",
        current.user.id,
        passkey_for_risky_approvals=body.passkey_for_risky_approvals,
    )
    await db.commit()
    return status_out(await runtime.mfa.status(db, current.user.id), current, settings)


# ----- password and sessions -------------------------------------------------------


class PasswordIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=1, max_length=1024)


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(
    body: PasswordIn, request: Request, current: RecentDep, db: DbDep
) -> None:
    check_account_rate(request, current.user.id)
    try:
        await auth.change_password(db, current.user, body.current_password, body.new_password)
    except auth.InvalidInputError as exc:
        await db.commit()
        raise api_error(422, "invalid_input", str(exc)) from exc
    revoked = await auth.revoke_other_sessions(db, current.user.id, keep=current.session.id)
    await record(
        db, request, "auth.password_changed", current.user.id, other_sessions_revoked=revoked
    )
    await db.commit()


@router.get("/sessions")
async def sessions(current: SessionDep, db: DbDep, settings: SettingsDep) -> list[dict[str, Any]]:
    rows = await auth.list_sessions(db, current.user.id, session_policy(settings))
    await db.commit()
    return [
        {
            "id": auth.session_ref(s.id),
            "current": s.id == current.session.id,
            "created_at": s.created_at.isoformat(),
            "last_seen_at": s.last_seen_at.isoformat(),
            "ip": s.ip,
            "user_agent": s.user_agent,
        }
        for s in rows
    ]


@router.post("/sessions/revoke-others")
async def revoke_others(request: Request, current: SessionDep, db: DbDep) -> dict[str, int]:
    revoked = await auth.revoke_other_sessions(db, current.user.id, keep=current.session.id)
    await record(db, request, "auth.sessions_revoked", current.user.id, count=revoked)
    await db.commit()
    return {"revoked": revoked}


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_one(session_id: str, request: Request, current: SessionDep, db: DbDep) -> None:
    if session_id == auth.session_ref(current.session.id):
        raise api_error(409, "current_session", "Use sign out for this session")
    if not await auth.revoke_session_ref(db, current.user.id, session_id):
        raise api_error(404, "not_found", "Session not found")
    await record(db, request, "auth.sessions_revoked", current.user.id, count=1)
    await db.commit()
