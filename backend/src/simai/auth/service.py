"""Authentication use cases. The API layer calls only this module's public functions."""

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from simai.auth import passwords, tokens
from simai.auth.models import SetupToken, User, UserSession
from simai.core.clock import utcnow

logger = logging.getLogger(__name__)

SUPPORTED_LOCALES = frozenset({"tr", "en"})
_LAST_SEEN_RESOLUTION = timedelta(seconds=60)


class AuthError(Exception):
    """Base class; messages are safe to show to the user."""


class SetupNotAllowedError(AuthError):
    pass


class InvalidSetupTokenError(AuthError):
    pass


class InvalidInputError(AuthError):
    pass


@dataclass(frozen=True, slots=True)
class SessionCredentials:
    session_token: str
    csrf_token: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class AuthenticatedSession:
    user: User
    session: UserSession


@dataclass(frozen=True, slots=True)
class SessionPolicy:
    idle_ttl: timedelta
    absolute_ttl: timedelta


async def user_count(db: AsyncSession) -> int:
    return (await db.execute(select(func.count()).select_from(User))).scalar_one()


async def setup_required(db: AsyncSession) -> bool:
    return await user_count(db) == 0


async def issue_setup_token(db: AsyncSession, ttl: timedelta) -> str | None:
    """Create a fresh one-time setup code if no account exists yet.

    Previous unused codes are invalidated. Returns the plaintext code (to be shown
    to the operator once, e.g. in the server log) or None when setup is complete.
    """
    if not await setup_required(db):
        return None
    now = utcnow()
    await db.execute(update(SetupToken).where(SetupToken.used_at.is_(None)).values(expires_at=now))
    code = tokens.new_setup_code()
    db.add(
        SetupToken(
            token_digest=tokens.digest(tokens.normalize_setup_code(code)),
            expires_at=now + ttl,
        )
    )
    await db.flush()
    return code


def _validate_profile(email: str, locale: str, timezone: str) -> str:
    email = email.strip().lower()
    if "@" not in email or len(email) > 320:
        raise InvalidInputError("Invalid email address")
    if locale not in SUPPORTED_LOCALES:
        raise InvalidInputError("Unsupported locale")
    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise InvalidInputError("Unknown timezone") from exc
    return email


async def complete_setup(
    db: AsyncSession,
    *,
    setup_code: str,
    email: str,
    password: str,
    locale: str,
    timezone: str,
) -> User:
    """Create the single owner account using a valid one-time setup code."""
    email = _validate_profile(email, locale, timezone)
    try:
        passwords.validate_password(password)
    except passwords.PasswordPolicyError as exc:
        raise InvalidInputError(str(exc)) from exc

    digest = tokens.digest(tokens.normalize_setup_code(setup_code))
    # Row lock serializes concurrent setup attempts using the same code.
    token = (
        await db.execute(
            select(SetupToken).where(SetupToken.token_digest == digest).with_for_update()
        )
    ).scalar_one_or_none()
    now = utcnow()
    if token is None or token.used_at is not None or token.expires_at <= now:
        raise InvalidSetupTokenError("Invalid or expired setup code")
    if not await setup_required(db):
        raise SetupNotAllowedError("Setup has already been completed")

    token.used_at = now
    user = User(
        email=email,
        password_hash=passwords.hash_password(password),
        locale=locale,
        timezone=timezone,
    )
    db.add(user)
    await db.flush()
    logger.info("owner_account_created", extra={"user_id": str(user.id)})
    return user


async def authenticate(db: AsyncSession, email: str, password: str) -> User | None:
    user = (
        await db.execute(select(User).where(User.email == email.strip().lower()))
    ).scalar_one_or_none()
    if not passwords.verify_password(user.password_hash if user else None, password) or not user:
        return None
    if passwords.needs_rehash(user.password_hash):
        user.password_hash = passwords.hash_password(password)
    return user


async def create_session(
    db: AsyncSession,
    user: User,
    policy: SessionPolicy,
    *,
    ip: str | None,
    user_agent: str | None,
) -> SessionCredentials:
    session_token = tokens.new_token()
    csrf_token = tokens.new_token()
    now = utcnow()
    expires_at = now + policy.absolute_ttl
    db.add(
        UserSession(
            id=tokens.digest(session_token),
            user_id=user.id,
            csrf_digest=tokens.digest(csrf_token),
            created_at=now,
            last_seen_at=now,
            expires_at=expires_at,
            ip=ip,
            user_agent=(user_agent or "")[:256] or None,
        )
    )
    await db.flush()
    return SessionCredentials(session_token, csrf_token, expires_at)


async def resolve_session(
    db: AsyncSession, session_token: str, policy: SessionPolicy
) -> AuthenticatedSession | None:
    row = (
        await db.execute(
            select(UserSession, User)
            .join(User, User.id == UserSession.user_id)
            .where(UserSession.id == tokens.digest(session_token))
        )
    ).one_or_none()
    if row is None:
        return None
    session, user = row
    now = utcnow()
    if (
        session.revoked_at is not None
        or session.expires_at <= now
        or session.last_seen_at + policy.idle_ttl <= now
    ):
        return None
    if now - session.last_seen_at >= _LAST_SEEN_RESOLUTION:
        session.last_seen_at = now
    return AuthenticatedSession(user=user, session=session)


async def session_active(db: AsyncSession, session_id: str, policy: SessionPolicy) -> bool:
    """Whether a session is still valid, without extending it (long-lived streams)."""
    session = await db.get(UserSession, session_id, populate_existing=True)
    now = utcnow()
    return (
        session is not None
        and session.revoked_at is None
        and session.expires_at > now
        and session.last_seen_at + policy.idle_ttl > now
    )


def csrf_valid(session: UserSession, csrf_token: str | None) -> bool:
    if not csrf_token:
        return False
    return tokens.digests_equal(session.csrf_digest, tokens.digest(csrf_token))


async def revoke_session(db: AsyncSession, session_id: str) -> None:
    await db.execute(
        update(UserSession)
        .where(UserSession.id == session_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )


async def revoke_all_sessions(db: AsyncSession, user_id: uuid.UUID) -> None:
    await db.execute(
        update(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )


async def get_user(db: AsyncSession, user_id: uuid.UUID) -> User | None:
    return await db.get(User, user_id)


async def owner_ids(db: AsyncSession) -> list[uuid.UUID]:
    return list((await db.execute(select(User.id))).scalars())
