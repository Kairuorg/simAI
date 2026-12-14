"""Integration Manager: connect, refresh, health-check and disconnect OAuth accounts.

- Connecting uses the authorization-code flow with PKCE and a single-use ``state`` that
  is bound to the owner and expires after 10 minutes.
- Tokens live only in the vault (AES-256-GCM); this module stores ids and status.
- A refresh that Google answers with ``invalid_grant`` (expired or revoked grant, e.g.
  the 7-day limit of apps in "Testing") moves the integration to ``needs_reauth`` once
  and calls ``on_needs_reauth`` so the owner is told to reconnect.
- One grant per Google account; the owner picks capabilities (calendar, gmail). Each
  adapter checks its own scope and raises ``CapabilityMissingError`` when it is absent.
- Nothing here logs or returns a token.
"""

import contextlib
import hashlib
import json
import logging
import secrets
import uuid
from collections.abc import Awaitable, Callable, Iterable
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from simai.audit import service as audit
from simai.core.clock import utcnow
from simai.integrations.calendar import CalendarEvent
from simai.integrations.errors import (
    CapabilityMissingError,
    IntegrationUnavailableError,
    NotConfiguredError,
    NotConnectedError,
    OAuthFlowError,
    ReauthRequiredError,
    TokenRejectedError,
)
from simai.integrations.google import (
    CAPABILITIES,
    PROVIDER,
    GoogleClient,
    TokenSet,
    granted_capabilities,
)
from simai.integrations.mail import MailMessage
from simai.integrations.models import Integration, OAuthState
from simai.vault.service import SecretNotFoundError, VaultService

logger = logging.getLogger(__name__)

STATE_TTL = timedelta(minutes=10)
REFRESH_MARGIN = timedelta(seconds=60)
SECRET_KIND = "oauth.google"  # noqa: S105 - a vault kind label, not a secret
HEALTH_BATCH = 20

ReauthHook = Callable[[AsyncSession, Integration], Awaitable[None]]


class Status(StrEnum):
    ACTIVE = "active"
    NEEDS_REAUTH = "needs_reauth"


def _hash(state: str) -> str:
    return hashlib.sha256(state.encode()).hexdigest()


def _dump(tokens: TokenSet, refresh_token: str) -> str:
    return json.dumps(
        {
            "refresh_token": refresh_token,
            "access_token": tokens.access_token,
            "access_expires_at": tokens.expires_at.isoformat(),
        }
    )


class Integrations:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        vault: VaultService | None,
        google: GoogleClient | None,
        *,
        health_interval: timedelta = timedelta(hours=6),
        on_needs_reauth: ReauthHook | None = None,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._vault = vault
        self.google = google
        self.health_interval = health_interval
        self.on_needs_reauth = on_needs_reauth
        self._clock = clock

    def configured(self, provider: str = PROVIDER) -> bool:
        return provider == PROVIDER and self.google is not None and self._vault is not None

    def require(self, provider: str) -> tuple[GoogleClient, VaultService]:
        if provider != PROVIDER or self.google is None or self._vault is None:
            raise NotConfiguredError(provider)
        return self.google, self._vault

    async def aclose(self) -> None:
        if self.google is not None:
            await self.google.aclose()

    # ----- queries -----------------------------------------------------------------

    @staticmethod
    async def list_for_owner(db: AsyncSession, owner_id: uuid.UUID) -> list[Integration]:
        return list(
            (
                await db.execute(
                    select(Integration)
                    .where(Integration.owner_id == owner_id)
                    .order_by(Integration.provider)
                )
            ).scalars()
        )

    @staticmethod
    async def _find(
        db: AsyncSession, owner_id: uuid.UUID, provider: str, *, lock: bool = False
    ) -> Integration | None:
        query = select(Integration).where(
            Integration.owner_id == owner_id, Integration.provider == provider
        )
        if lock:
            query = query.with_for_update()
        return (await db.execute(query)).scalar_one_or_none()

    # ----- connect -----------------------------------------------------------------

    async def start(
        self,
        db: AsyncSession,
        owner_id: uuid.UUID,
        provider: str,
        capabilities: Iterable[str] = ("calendar",),
    ) -> str:
        """Create a pending authorization; returns the provider's consent URL."""
        google, _ = self.require(provider)
        chosen = [c for c in dict.fromkeys(capabilities) if c in CAPABILITIES]
        if not chosen:
            raise OAuthFlowError("scope_missing")
        now = self._clock()
        await db.execute(
            delete(OAuthState).where(OAuthState.owner_id == owner_id, OAuthState.expires_at < now)
        )
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        db.add(
            OAuthState(
                state_hash=_hash(state),
                owner_id=owner_id,
                provider=provider,
                code_verifier=verifier,
                created_at=now,
                expires_at=now + STATE_TTL,
            )
        )
        await audit.record(
            db,
            action="integration.connect_started",
            actor="user",
            owner_id=owner_id,
            target=f"integration:{provider}",
            details={"capabilities": chosen},
        )
        await db.flush()
        return google.authorize_url(state, verifier, chosen)

    async def complete(
        self,
        db: AsyncSession,
        owner_id: uuid.UUID,
        provider: str,
        *,
        state: str | None,
        code: str | None,
        error: str | None,
    ) -> Integration:
        """Finish the browser flow. Raises ``OAuthFlowError`` with a displayable code."""
        google, vault = self.require(provider)
        pending = (
            await db.execute(
                select(OAuthState)
                .where(OAuthState.state_hash == _hash(state or ""))
                .with_for_update()
            )
        ).scalar_one_or_none()
        if pending is not None:
            await db.delete(pending)  # single use, whatever happens next
            await db.flush()
        if (
            pending is None
            or pending.owner_id != owner_id
            or pending.provider != provider
            or pending.expires_at < self._clock()
        ):
            raise OAuthFlowError("state_invalid")
        if error:
            raise OAuthFlowError("denied" if error == "access_denied" else "provider_error")
        if not code:
            raise OAuthFlowError("state_invalid")
        try:
            tokens = await google.exchange(code, pending.code_verifier)
        except (ReauthRequiredError, IntegrationUnavailableError) as exc:
            raise OAuthFlowError("exchange_failed") from exc
        if not granted_capabilities(tokens.scopes):
            # The owner unticked every capability: keep nothing.
            await google.revoke(tokens.refresh_token or tokens.access_token)
            raise OAuthFlowError("scope_missing")
        if tokens.refresh_token is None:
            await google.revoke(tokens.access_token)
            raise OAuthFlowError("no_refresh_token")
        label = await google.account_email(tokens.access_token) or "Google"
        now = self._clock()
        integration = await self._find(db, owner_id, provider, lock=True)
        secret = await vault.store(
            db,
            owner_id=owner_id,
            kind=SECRET_KIND,
            label=f"{provider} oauth",
            value=_dump(tokens, tokens.refresh_token),
        )
        if integration is None:
            integration = Integration(owner_id=owner_id, provider=provider, created_at=now)
            db.add(integration)
        else:
            await self._drop_secret(db, integration)
        integration.account_label = label
        integration.scopes = sorted(tokens.scopes)
        integration.status = Status.ACTIVE
        integration.secret_id = secret.id
        integration.access_expires_at = tokens.expires_at
        integration.last_health_at = now
        integration.last_error = None
        integration.updated_at = now
        await db.flush()
        await audit.record(
            db,
            action="integration.connected",
            actor="user",
            owner_id=owner_id,
            target=f"integration:{integration.id}",
            details={"provider": provider, "scopes": integration.scopes},
        )
        return integration

    # ----- tokens ------------------------------------------------------------------

    async def _tokens(self, db: AsyncSession, integration: Integration) -> dict[str, Any]:
        _, vault = self.require(integration.provider)
        if integration.secret_id is None:
            raise ReauthRequiredError("no stored grant")
        try:
            raw = await vault.reveal(db, integration.secret_id, integration.owner_id)
            data: Any = json.loads(raw)
        except (SecretNotFoundError, ValueError) as exc:
            raise ReauthRequiredError("stored grant unreadable") from exc
        if not isinstance(data, dict) or not data.get("refresh_token"):  # pyright: ignore[reportUnknownMemberType]
            raise ReauthRequiredError("stored grant unreadable")
        return data  # pyright: ignore[reportUnknownVariableType]

    async def access_token(
        self,
        owner_id: uuid.UUID,
        provider: str = PROVIDER,
        *,
        capability: str | None = None,
        force_refresh: bool = False,
    ) -> str:
        """A valid access token, refreshed when needed. Uses its own transaction.

        With ``capability`` the grant must include that capability's scope, otherwise
        ``CapabilityMissingError`` (the owner can add it by connecting again).
        """
        google, vault = self.require(provider)
        async with self._sessionmaker() as db:
            # The row lock serialises refreshes of the same grant across workers.
            integration = await self._find(db, owner_id, provider, lock=True)
            if integration is None:
                raise NotConnectedError(provider)
            if integration.status != Status.ACTIVE:
                raise ReauthRequiredError(provider)
            if capability is not None and CAPABILITIES[capability] not in integration.scopes:
                raise CapabilityMissingError(capability)
            try:
                stored = await self._tokens(db, integration)
            except ReauthRequiredError:
                await self._needs_reauth(db, integration, "grant_unreadable")
                await db.commit()
                raise
            now = self._clock()
            expires = integration.access_expires_at
            if (
                not force_refresh
                and stored.get("access_token")
                and expires is not None
                and expires - REFRESH_MARGIN > now
            ):
                return str(stored["access_token"])
            try:
                fresh = await google.refresh(str(stored["refresh_token"]))
                if fresh.scopes and not granted_capabilities(fresh.scopes):
                    raise ReauthRequiredError("all capabilities withdrawn")
            except ReauthRequiredError:
                await self._needs_reauth(db, integration, "invalid_grant")
                await db.commit()
                raise
            except IntegrationUnavailableError as exc:
                integration.last_error = str(exc)[:200]
                await db.commit()
                raise
            refresh_token = fresh.refresh_token or str(stored["refresh_token"])
            if integration.secret_id is None:  # pragma: no cover - checked by _tokens
                raise ReauthRequiredError(provider)
            await vault.replace(db, integration.secret_id, owner_id, _dump(fresh, refresh_token))
            if fresh.scopes:
                integration.scopes = sorted(fresh.scopes)
            integration.access_expires_at = fresh.expires_at
            integration.last_health_at = now
            integration.last_error = None
            await db.commit()
            if capability is not None and CAPABILITIES[capability] not in integration.scopes:
                raise CapabilityMissingError(capability)
            return fresh.access_token

    async def require_reauth(self, owner_id: uuid.UUID, provider: str, reason: str) -> None:
        """The provider API refused access (e.g. scope withdrawn): ask the owner to reconnect."""
        async with self._sessionmaker() as db:
            integration = await self._find(db, owner_id, provider, lock=True)
            if integration is not None:
                await self._needs_reauth(db, integration, reason)
                await db.commit()

    async def _needs_reauth(self, db: AsyncSession, integration: Integration, reason: str) -> None:
        if integration.status == Status.NEEDS_REAUTH:
            return
        integration.status = Status.NEEDS_REAUTH
        integration.last_error = reason
        integration.access_expires_at = None
        await audit.record(
            db,
            action="integration.needs_reauth",
            actor="system",
            owner_id=integration.owner_id,
            target=f"integration:{integration.id}",
            details={"provider": integration.provider, "reason": reason},
        )
        if self.on_needs_reauth is not None:
            await self.on_needs_reauth(db, integration)

    # ----- health ------------------------------------------------------------------

    async def check(self, owner_id: uuid.UUID, provider: str = PROVIDER) -> None:
        """Force a refresh: proves the grant still works. Errors propagate."""
        await self.access_token(owner_id, provider, force_refresh=True)

    async def health_check(self) -> int:
        """Refresh grants not checked within ``health_interval`` (maintenance task)."""
        if not self.configured():
            return 0
        cutoff = self._clock() - self.health_interval
        async with self._sessionmaker() as db:
            due = list(
                (
                    await db.execute(
                        select(Integration.owner_id, Integration.provider)
                        .where(
                            Integration.status == Status.ACTIVE,
                            (Integration.last_health_at.is_(None))
                            | (Integration.last_health_at < cutoff),
                        )
                        .limit(HEALTH_BATCH)
                    )
                ).all()
            )
        checked = 0
        for owner_id, provider in due:
            try:
                await self.check(owner_id, provider)
            except (ReauthRequiredError, IntegrationUnavailableError, NotConnectedError):
                logger.info("integration_health_failed", extra={"provider": provider})
            checked += 1
        return checked

    # ----- disconnect --------------------------------------------------------------

    async def _drop_secret(self, db: AsyncSession, integration: Integration) -> str | None:
        """Delete the stored grant; returns the refresh token (for revocation) if readable."""
        if integration.secret_id is None or self._vault is None:
            return None
        token: str | None = None
        try:
            token = str((await self._tokens(db, integration))["refresh_token"])
        except ReauthRequiredError:
            token = None
        with contextlib.suppress(SecretNotFoundError):
            await self._vault.delete(db, integration.secret_id, integration.owner_id)
        integration.secret_id = None
        return token

    async def disconnect(
        self, db: AsyncSession, owner_id: uuid.UUID, integration_id: uuid.UUID
    ) -> bool:
        """Revoke at the provider (best effort), delete the grant and the integration."""
        integration = (
            await db.execute(
                select(Integration)
                .where(Integration.id == integration_id, Integration.owner_id == owner_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if integration is None:
            return False
        token = await self._drop_secret(db, integration)
        revoked = False
        if token is not None and self.google is not None:
            revoked = await self.google.revoke(token)
        await db.delete(integration)
        await db.flush()
        await audit.record(
            db,
            action="integration.disconnected",
            actor="user",
            owner_id=owner_id,
            target=f"integration:{integration_id}",
            details={"provider": integration.provider, "revoked_at_provider": revoked},
        )
        return True

    @staticmethod
    async def purge_states(db: AsyncSession) -> int:
        result = await db.execute(
            delete(OAuthState)
            .where(OAuthState.expires_at < utcnow())
            .returning(OAuthState.owner_id)
        )
        return len(result.all())


def integration_out(integration: Integration) -> dict[str, Any]:
    return {
        "id": str(integration.id),
        "provider": integration.provider,
        "account_label": integration.account_label,
        "scopes": integration.scopes,
        "capabilities": granted_capabilities(integration.scopes),
        "status": integration.status,
        "last_health_at": (
            integration.last_health_at.isoformat() if integration.last_health_at else None
        ),
        "last_error": integration.last_error,
        "created_at": integration.created_at.isoformat(),
    }


class GoogleCalendar:
    """``CalendarProvider`` backed by the owner's connected Google account (read-only)."""

    def __init__(self, integrations: Integrations) -> None:
        self._integrations = integrations

    async def list_events(
        self, owner_id: uuid.UUID, start: datetime, end: datetime, *, limit: int
    ) -> list[CalendarEvent]:
        google, _ = self._integrations.require(PROVIDER)
        return await _with_token(
            self._integrations,
            owner_id,
            "calendar",
            lambda token: google.list_events(token, start, end, limit=limit),
        )


async def _with_token[T](
    integrations: Integrations,
    owner_id: uuid.UUID,
    capability: str,
    call: Callable[[str], Awaitable[T]],
) -> T:
    """Call a Google API with a valid token: one forced refresh on 401, then reconnect."""
    token = await integrations.access_token(owner_id, capability=capability)
    try:
        try:
            return await call(token)
        except TokenRejectedError:
            token = await integrations.access_token(
                owner_id, capability=capability, force_refresh=True
            )
            return await call(token)
    except (TokenRejectedError, ReauthRequiredError) as exc:
        await integrations.require_reauth(owner_id, PROVIDER, f"{capability}_forbidden")
        raise ReauthRequiredError(PROVIDER) from exc


class GoogleMail:
    """``MailProvider`` backed by the owner's Gmail (``gmail.readonly``)."""

    def __init__(self, integrations: Integrations) -> None:
        self._integrations = integrations

    async def search(self, owner_id: uuid.UUID, query: str, *, limit: int) -> list[MailMessage]:
        google, _ = self._integrations.require(PROVIDER)

        async def call(token: str) -> list[MailMessage]:
            ids = await google.gmail_ids(token, query, limit=limit)
            found = [await google.gmail_message(token, message_id) for message_id in ids]
            return [m for m in found if m is not None]

        return await _with_token(self._integrations, owner_id, "gmail", call)

    async def thread(self, owner_id: uuid.UUID, thread_id: str) -> list[MailMessage]:
        google, _ = self._integrations.require(PROVIDER)
        return await _with_token(
            self._integrations, owner_id, "gmail", lambda t: google.gmail_thread(t, thread_id)
        )

    async def body(self, owner_id: uuid.UUID, message_id: str) -> str:
        google, _ = self._integrations.require(PROVIDER)
        return await _with_token(
            self._integrations, owner_id, "gmail", lambda t: google.gmail_body(t, message_id)
        )
