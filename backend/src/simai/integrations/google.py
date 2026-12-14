"""Google OAuth 2.0 (authorization code + PKCE) and the read-only Calendar API.

Only what SimAI needs: the ``openid email calendar.readonly`` scopes, token exchange,
refresh, revocation, the account e-mail, and listing events from the primary calendar.
Endpoints come from settings so tests can point them at a local fake.
Error bodies from Google are never logged or returned: only the OAuth error code.
"""

import base64
import hashlib
import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, cast
from urllib.parse import urlencode

import httpx2

from simai.core.clock import utcnow
from simai.core.config import Settings
from simai.integrations.calendar import CalendarEvent
from simai.integrations.errors import (
    IntegrationUnavailableError,
    ReauthRequiredError,
    TokenRejectedError,
)

logger = logging.getLogger(__name__)

PROVIDER = "google"
CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
SCOPES = ("openid", "email", CALENDAR_SCOPE)
CALLBACK_PATH = "/api/integrations/google/callback"
TIMEOUT_SECONDS = 15.0
# Only these event fields are requested (no descriptions, attendees or links).
EVENT_FIELDS = "items(id,status,summary,location,start,end)"


@dataclass(frozen=True, slots=True)
class GoogleConfig:
    client_id: str
    client_secret: str
    redirect_uri: str
    auth_url: str
    token_url: str
    revoke_url: str
    userinfo_url: str
    calendar_url: str

    @classmethod
    def from_settings(cls, settings: Settings) -> "GoogleConfig | None":
        secret = settings.google_client_secret
        if not settings.google_client_id or secret is None or not secret.get_secret_value():
            return None
        return cls(
            client_id=settings.google_client_id,
            client_secret=secret.get_secret_value(),
            redirect_uri=settings.public_url.rstrip("/") + CALLBACK_PATH,
            auth_url=settings.google_auth_url,
            token_url=settings.google_token_url,
            revoke_url=settings.google_revoke_url,
            userinfo_url=settings.google_userinfo_url,
            calendar_url=settings.google_calendar_url.rstrip("/"),
        )


@dataclass(frozen=True, slots=True)
class TokenSet:
    access_token: str
    expires_at: datetime
    refresh_token: str | None
    scopes: frozenset[str]


RATE_LIMIT_REASONS = frozenset({"rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded"})


def _error_reason(response: httpx2.Response) -> str:
    try:
        errors: Any = response.json()["error"]["errors"]
        return str(errors[0]["reason"])
    except (ValueError, KeyError, IndexError, TypeError):
        return ""


def pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def _parse_time(value: dict[str, Any]) -> tuple[datetime, bool]:
    if "dateTime" in value:
        parsed = datetime.fromisoformat(str(value["dateTime"]).replace("Z", "+00:00"))
        return (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)), False
    day = date.fromisoformat(str(value["date"]))
    return datetime.combine(day, time(0), tzinfo=UTC), True


def parse_events(items: list[Any]) -> list[CalendarEvent]:
    events: list[CalendarEvent] = []
    for raw in items:
        if not isinstance(raw, dict):
            continue
        item = cast(dict[str, Any], raw)
        if item.get("status") == "cancelled":
            continue
        try:
            start, all_day = _parse_time(item["start"])
            end, _ = _parse_time(item["end"])
        except (KeyError, TypeError, ValueError):
            continue
        events.append(
            CalendarEvent(
                id=str(item.get("id", ""))[:200],
                title=str(item.get("summary") or "")[:300],
                start=start,
                end=end,
                location=str(item["location"])[:300] if item.get("location") else None,
                all_day=all_day,
            )
        )
    return events


class GoogleClient:
    def __init__(self, config: GoogleConfig, client: httpx2.AsyncClient) -> None:
        self.config = config
        self._client = client

    @classmethod
    def create(
        cls, config: GoogleConfig, transport: httpx2.AsyncBaseTransport | None = None
    ) -> "GoogleClient":
        client = httpx2.AsyncClient(
            timeout=httpx2.Timeout(TIMEOUT_SECONDS), transport=transport, follow_redirects=False
        )
        return cls(config, client)

    async def aclose(self) -> None:
        await self._client.aclose()

    def authorize_url(self, state: str, verifier: str) -> str:
        query = {
            "response_type": "code",
            "client_id": self.config.client_id,
            "redirect_uri": self.config.redirect_uri,
            "scope": " ".join(SCOPES),
            "state": state,
            "code_challenge": pkce_challenge(verifier),
            "code_challenge_method": "S256",
            # A refresh token on every consent, so a reconnect always gets a fresh grant.
            "access_type": "offline",
            "prompt": "consent",
        }
        return f"{self.config.auth_url}?{urlencode(query)}"

    async def _token_request(self, form: dict[str, str]) -> TokenSet:
        form = {
            **form,
            "client_id": self.config.client_id,
            "client_secret": self.config.client_secret,
        }
        try:
            response = await self._client.post(self.config.token_url, data=form)
        except httpx2.HTTPError as exc:
            raise IntegrationUnavailableError("token endpoint unreachable") from exc
        try:
            body: dict[str, Any] = response.json()
        except ValueError:
            body = {}
        if response.status_code != 200:
            error = str(body.get("error", "unknown"))[:64]
            logger.warning(
                "google_token_error", extra={"status": response.status_code, "error": error}
            )
            if error == "invalid_grant":
                raise ReauthRequiredError("grant expired or revoked")
            raise IntegrationUnavailableError(f"token endpoint error: {error}")
        access = body.get("access_token")
        if not isinstance(access, str) or not access:
            raise IntegrationUnavailableError("token endpoint returned no access token")
        expires_in = body.get("expires_in")
        seconds = int(expires_in) if isinstance(expires_in, int | float) else 3600
        refresh = body.get("refresh_token")
        return TokenSet(
            access_token=access,
            expires_at=utcnow() + timedelta(seconds=seconds),
            refresh_token=refresh if isinstance(refresh, str) and refresh else None,
            scopes=frozenset(str(body.get("scope", "")).split()),
        )

    async def exchange(self, code: str, verifier: str) -> TokenSet:
        return await self._token_request(
            {
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": self.config.redirect_uri,
            }
        )

    async def refresh(self, refresh_token: str) -> TokenSet:
        return await self._token_request(
            {"grant_type": "refresh_token", "refresh_token": refresh_token}
        )

    async def revoke(self, token: str) -> bool:
        """Best effort: the local grant is deleted whatever Google answers."""
        try:
            response = await self._client.post(self.config.revoke_url, data={"token": token})
        except httpx2.HTTPError:
            return False
        return response.status_code == 200

    async def account_email(self, access_token: str) -> str | None:
        try:
            response = await self._client.get(
                self.config.userinfo_url, headers={"Authorization": f"Bearer {access_token}"}
            )
            data: Any = response.json() if response.status_code == 200 else {}
            email: Any = cast(dict[str, Any], data).get("email") if isinstance(data, dict) else None
        except (httpx2.HTTPError, ValueError, AttributeError):
            return None
        return str(email)[:320] if email else None

    async def list_events(
        self, access_token: str, start: datetime, end: datetime, *, limit: int
    ) -> list[CalendarEvent]:
        params: dict[str, str | int] = {
            "timeMin": start.isoformat(),
            "timeMax": end.isoformat(),
            "singleEvents": "true",
            "orderBy": "startTime",
            "maxResults": max(1, min(limit, 250)),
            "fields": EVENT_FIELDS,
        }
        try:
            response = await self._client.get(
                f"{self.config.calendar_url}/calendars/primary/events",
                params=params,
                headers={"Authorization": f"Bearer {access_token}"},
            )
        except httpx2.HTTPError as exc:
            raise IntegrationUnavailableError("calendar unreachable") from exc
        if response.status_code == 401:
            raise TokenRejectedError("access token rejected")
        if response.status_code == 403:
            if _error_reason(response) in RATE_LIMIT_REASONS:
                raise IntegrationUnavailableError("calendar rate limited")
            # Scope removed in the Google account, or the API is disabled for the client.
            raise ReauthRequiredError("calendar access forbidden")
        if response.status_code != 200:
            raise IntegrationUnavailableError(f"calendar error {response.status_code}")
        try:
            items: Any = response.json().get("items", [])
        except (ValueError, AttributeError) as exc:
            raise IntegrationUnavailableError("calendar returned invalid data") from exc
        return parse_events(items if isinstance(items, list) else [])[:limit]  # pyright: ignore[reportUnknownArgumentType]
