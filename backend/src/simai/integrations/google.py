"""Google OAuth 2.0 (authorization code + PKCE), the read-only Calendar API and the
read-only Gmail API.

Only what SimAI needs: ``openid email`` plus one read-only scope per capability the owner
picks (``calendar.readonly``, ``gmail.readonly``), token exchange, refresh, revocation,
the account e-mail, today's events from the primary calendar, and Gmail message
metadata (plus the plain-text body of a message the owner sent, on request).
SimAI never asks for a scope that can send, change or delete mail or events.
Endpoints come from settings so tests can point them at a local fake.
Error bodies from Google are never logged or returned: only the OAuth error code.
"""

import base64
import binascii
import hashlib
import logging
import re
from collections.abc import Iterable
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
    NotConfiguredError,
    ReauthRequiredError,
    TokenRejectedError,
)
from simai.integrations.mail import MailMessage, parse_message

logger = logging.getLogger(__name__)

PROVIDER = "google"
CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
BASE_SCOPES = ("openid", "email")
# Capability → the one read-only scope it needs.
CAPABILITIES = {"calendar": CALENDAR_SCOPE, "gmail": GMAIL_SCOPE}
SCOPES = (*BASE_SCOPES, CALENDAR_SCOPE)  # the default connect (Phase 5 behaviour)
CALLBACK_PATH = "/api/integrations/google/callback"
TIMEOUT_SECONDS = 15.0
# Only these event fields are requested (no descriptions, attendees or links).
EVENT_FIELDS = "items(id,status,summary,location,start,end)"
# Gmail: ids and the headers SimAI needs; never attachments.
MAIL_HEADERS = ("From", "To", "Subject", "Date")
LIST_FIELDS = "messages(id,threadId)"
META_FIELDS = "id,threadId,labelIds,internalDate,snippet,payload/headers"
THREAD_FIELDS = "id,messages(id,threadId,labelIds,internalDate,payload/headers)"
# MIME nesting a body is searched to: mail with attachments and inline images is
# mixed > related > alternative > text/plain, so the plain part sits at depth 3.
MAX_MIME_DEPTH = 5


def _body_fields(depth: int) -> str:
    node = "mimeType,body/data"
    for _ in range(depth):
        node = f"mimeType,body/data,parts({node})"
    return f"id,payload({node})"


BODY_FIELDS = _body_fields(MAX_MIME_DEPTH)
MAX_BODY_CHARS = 4_000
_GMAIL_ID = re.compile(r"^[0-9A-Za-z_-]{1,64}$")


def capability_scopes(capabilities: Iterable[str]) -> list[str]:
    """Scopes for the chosen capabilities (unknown names are ignored)."""
    return [CAPABILITIES[c] for c in dict.fromkeys(capabilities) if c in CAPABILITIES]


def granted_capabilities(scopes: Iterable[str]) -> list[str]:
    granted = set(scopes)
    return [name for name, scope in CAPABILITIES.items() if scope in granted]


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
    gmail_url: str = "https://gmail.googleapis.com/gmail/v1"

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
            gmail_url=settings.google_gmail_url.rstrip("/"),
        )


@dataclass(frozen=True, slots=True)
class TokenSet:
    access_token: str
    expires_at: datetime
    refresh_token: str | None
    scopes: frozenset[str]


Params = list[tuple[str, str | int | float | bool | None]]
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

    def authorize_url(
        self, state: str, verifier: str, capabilities: Iterable[str] = ("calendar",)
    ) -> str:
        scopes = [*BASE_SCOPES, *capability_scopes(capabilities)]
        query = {
            "response_type": "code",
            "client_id": self.config.client_id,
            "redirect_uri": self.config.redirect_uri,
            "scope": " ".join(scopes),
            # Adding a capability keeps the ones already granted (one grant per account).
            "include_granted_scopes": "true",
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

    async def _get(self, url: str, access_token: str, params: Params, what: str) -> dict[str, Any]:
        """GET a Google API resource; maps errors the same way for every API."""
        try:
            response = await self._client.get(
                url, params=params, headers={"Authorization": f"Bearer {access_token}"}
            )
        except httpx2.HTTPError as exc:
            raise IntegrationUnavailableError(f"{what} unreachable") from exc
        if response.status_code == 401:
            raise TokenRejectedError("access token rejected")
        if response.status_code == 403:
            reason = _error_reason(response)
            if reason in RATE_LIMIT_REASONS:
                raise IntegrationUnavailableError(f"{what} rate limited")
            if reason == "accessNotConfigured":
                # The API is not enabled in the owner's Google Cloud project.
                raise NotConfiguredError(f"{what} API is not enabled for this OAuth client")
            # Scope removed in the Google account.
            raise ReauthRequiredError(f"{what} access forbidden")
        if response.status_code == 404:
            raise IntegrationUnavailableError(f"{what} not found")
        if response.status_code != 200:
            raise IntegrationUnavailableError(f"{what} error {response.status_code}")
        try:
            data: Any = response.json()
        except ValueError as exc:
            raise IntegrationUnavailableError(f"{what} returned invalid data") from exc
        if not isinstance(data, dict):
            raise IntegrationUnavailableError(f"{what} returned invalid data")
        return cast(dict[str, Any], data)

    async def list_events(
        self, access_token: str, start: datetime, end: datetime, *, limit: int
    ) -> list[CalendarEvent]:
        params: Params = [
            ("timeMin", start.isoformat()),
            ("timeMax", end.isoformat()),
            ("singleEvents", "true"),
            ("orderBy", "startTime"),
            ("maxResults", str(max(1, min(limit, 250)))),
            ("fields", EVENT_FIELDS),
        ]
        data = await self._get(
            f"{self.config.calendar_url}/calendars/primary/events", access_token, params, "calendar"
        )
        items: Any = data.get("items", [])
        return parse_events(items if isinstance(items, list) else [])[:limit]  # pyright: ignore[reportUnknownArgumentType]

    # ----- Gmail (read-only) -------------------------------------------------------------

    def _gmail(self, path: str) -> str:
        return f"{self.config.gmail_url}/users/me/{path}"

    async def gmail_ids(self, access_token: str, query: str, *, limit: int) -> list[str]:
        """Ids of messages matching a Gmail search query, newest first (one page)."""
        params: Params = [
            ("q", query),
            ("maxResults", str(max(1, min(limit, 100)))),
            ("fields", LIST_FIELDS),
        ]
        data = await self._gmail_call("messages", access_token, params)
        messages: Any = data.get("messages", [])
        ids = [
            str(cast(dict[str, Any], m).get("id"))
            for m in (messages if isinstance(messages, list) else [])  # pyright: ignore[reportUnknownVariableType]
            if isinstance(m, dict)
        ]
        return [i for i in ids if _GMAIL_ID.match(i)][:limit]

    async def gmail_message(self, access_token: str, message_id: str) -> MailMessage | None:
        """Headers, labels and Gmail's snippet of one message (no body)."""
        if not _GMAIL_ID.match(message_id):
            return None
        params: Params = [("format", "metadata"), ("fields", META_FIELDS)]
        params += [("metadataHeaders", h) for h in MAIL_HEADERS]
        data = await self._gmail_call(f"messages/{message_id}", access_token, params)
        return parse_message(data)

    async def gmail_thread(self, access_token: str, thread_id: str) -> list[MailMessage]:
        """Headers and labels of every message in a thread (no bodies, no snippets)."""
        if not _GMAIL_ID.match(thread_id):
            return []
        params: Params = [("format", "metadata"), ("fields", THREAD_FIELDS)]
        params += [("metadataHeaders", h) for h in MAIL_HEADERS]
        data = await self._gmail_call(f"threads/{thread_id}", access_token, params)
        raw: Any = data.get("messages", [])
        parsed = [
            parse_message(cast(dict[str, Any], m))
            for m in (raw if isinstance(raw, list) else [])  # pyright: ignore[reportUnknownVariableType]
            if isinstance(m, dict)
        ]
        return [m for m in parsed if m is not None]

    async def gmail_body(self, access_token: str, message_id: str) -> str:
        """The plain-text body of one message, quoted lines removed, capped."""
        if not _GMAIL_ID.match(message_id):
            return ""
        data = await self._gmail_call(
            f"messages/{message_id}", access_token, [("format", "full"), ("fields", BODY_FIELDS)]
        )
        return plain_text(data.get("payload"))

    async def _gmail_call(self, path: str, access_token: str, params: Params) -> dict[str, Any]:
        return await self._get(self._gmail(path), access_token, params, "gmail")


def _decode(data: Any) -> str:
    if not isinstance(data, str) or not data:
        return ""
    try:
        raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    except (binascii.Error, ValueError):
        return ""
    return raw.decode("utf-8", errors="replace")


def _find_plain(part: Any, depth: int = 0) -> str:
    if not isinstance(part, dict) or depth > MAX_MIME_DEPTH:
        return ""
    node = cast(dict[str, Any], part)
    if node.get("mimeType") == "text/plain":
        body: Any = node.get("body") or {}
        return _decode(cast(dict[str, Any], body).get("data") if isinstance(body, dict) else None)
    parts: Any = node.get("parts") or []
    for child in parts if isinstance(parts, list) else []:  # pyright: ignore[reportUnknownVariableType]
        text = _find_plain(child, depth + 1)
        if text:
            return text
    return ""


# Where a reply client starts quoting the previous message (English, Turkish, Outlook).
_QUOTE_HEADER = re.compile(
    r"^\s*(?:On .{0,200} wrote:|.{0,200} tarihinde .{0,200} yazd\u0131:|-{2,}\s*Original Message"
    r"\s*-{2,}|-{2,}\s*Özgün İleti\s*-{2,}|(?:From|Kimden):\s.+)\s*$",
    re.IGNORECASE,
)


def plain_text(payload: Any) -> str:
    """text/plain only (HTML is never parsed), capped. Everything from the first quote
    header on, and every ``>`` line, is dropped: only the sender's own words remain."""
    text = _find_plain(payload)
    lines: list[str] = []
    for line in text.replace("\r\n", "\n").split("\n"):
        if _QUOTE_HEADER.match(line):
            break
        if not line.lstrip().startswith(">"):
            lines.append(line)
    return "\n".join(lines).strip()[:MAX_BODY_CHARS]
