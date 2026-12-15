"""Mail integration interface (read-only) and its chat tool.

The Gmail adapter is ``simai.integrations.service.GoogleMail`` (Phase 6). Workflows use
mail only through ``MailProvider``. Every piece of mail text (subjects, senders,
snippets, bodies) is third-party content: the tool output is untrusted and taints the
run, and the tool is a ``sensitive_read`` (it needs approval in a tainted run).
Nothing here can send, change or delete mail.
"""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import getaddresses
from typing import Any, Protocol, cast

from pydantic import Field

from simai.core.classification import DataClass, ToolCategory
from simai.integrations.errors import (
    CapabilityMissingError,
    NotConfiguredError,
    NotConnectedError,
    ReauthRequiredError,
)
from simai.tools.spec import Tool, ToolContext, ToolError, ToolParams

MAX_SEARCH = 10


@dataclass(frozen=True, slots=True)
class MailMessage:
    id: str
    thread_id: str
    sender: str  # e-mail address only, lower case
    recipients: tuple[str, ...]
    subject: str
    sent_at: datetime
    labels: frozenset[str] = field(default_factory=frozenset[str])
    snippet: str | None = None

    @property
    def sent_by_owner(self) -> bool:
        return "SENT" in self.labels

    @property
    def draft(self) -> bool:
        return "DRAFT" in self.labels


def _headers(payload: Any) -> dict[str, str]:
    if not isinstance(payload, dict):
        return {}
    raw: Any = cast(dict[str, Any], payload).get("headers") or []
    out: dict[str, str] = {}
    for item in raw if isinstance(raw, list) else []:  # pyright: ignore[reportUnknownVariableType]
        if isinstance(item, dict):
            header = cast(dict[str, Any], item)
            name, value = header.get("name"), header.get("value")
            if isinstance(name, str) and isinstance(value, str):
                out.setdefault(name.lower(), value)
    return out


def _addresses(value: str) -> tuple[str, ...]:
    return tuple(addr.lower()[:320] for _, addr in getaddresses([value]) if "@" in addr)[:20]


def parse_message(data: dict[str, Any]) -> MailMessage | None:
    """A Gmail API message resource (``format=metadata``) → ``MailMessage``."""
    message_id, thread_id = data.get("id"), data.get("threadId")
    if not isinstance(message_id, str) or not isinstance(thread_id, str):
        return None
    headers = _headers(data.get("payload"))
    try:
        sent_at = datetime.fromtimestamp(int(str(data.get("internalDate"))) / 1000, tz=UTC)
    except (TypeError, ValueError):
        return None
    labels: Any = data.get("labelIds") or []
    snippet = data.get("snippet")
    senders = _addresses(headers.get("from", ""))
    return MailMessage(
        id=message_id[:64],
        thread_id=thread_id[:64],
        sender=senders[0] if senders else "",
        recipients=_addresses(headers.get("to", "")),
        subject=headers.get("subject", "")[:300],
        sent_at=sent_at,
        labels=frozenset(str(x) for x in labels if isinstance(x, str))  # pyright: ignore[reportUnknownVariableType]
        if isinstance(labels, list)
        else frozenset(),
        snippet=snippet[:300] if isinstance(snippet, str) else None,
    )


class MailProvider(Protocol):
    async def search(self, owner_id: uuid.UUID, query: str, *, limit: int) -> list[MailMessage]:
        """Messages matching a Gmail search query, newest first, with snippets."""
        ...

    async def thread(self, owner_id: uuid.UUID, thread_id: str) -> list[MailMessage]:
        """Every message of a thread: headers and labels only."""
        ...

    async def body(self, owner_id: uuid.UUID, message_id: str) -> str:
        """Plain-text body of one message (quoted lines removed, capped)."""
        ...


class MailSearchParams(ToolParams):
    query: str = Field(
        min_length=1,
        max_length=200,
        description="Gmail search query, e.g. 'from:ayse@example.com newer_than:7d'",
    )
    limit: int = Field(default=5, ge=1, le=MAX_SEARCH)


def mail_tools(provider: MailProvider) -> tuple[Tool, ...]:
    async def _search(ctx: ToolContext, params: MailSearchParams) -> dict[str, Any]:
        try:
            messages = await provider.search(ctx.owner_id, params.query, limit=params.limit)
        except (NotConfiguredError, NotConnectedError, CapabilityMissingError) as exc:
            raise ToolError(
                "Gmail is not connected. The user can connect it on the Integrations page."
            ) from exc
        except ReauthRequiredError as exc:
            raise ToolError(
                "Gmail access has expired. The user must reconnect Google on the Integrations page."
            ) from exc
        except Exception as exc:
            raise ToolError("Gmail is not reachable right now") from exc
        return {
            "messages": [
                {
                    "from": m.sender,
                    "to": list(m.recipients[:5]),
                    "subject": m.subject,
                    "date": m.sent_at.isoformat(),
                    "snippet": m.snippet,
                    "sent_by_user": m.sent_by_owner,
                }
                for m in messages[:MAX_SEARCH]
            ]
        }

    return (
        Tool(
            name="mail_search",
            activity="reading",
            description=(
                "Search the user's Gmail (read-only) and return sender, recipients, subject, "
                "date and a short snippet of each message. Cannot send or change mail."
            ),
            params=MailSearchParams,
            handler=_search,
            category=ToolCategory.SENSITIVE_READ,
            data_class_out=DataClass.PERSONAL,
            idempotent=True,
            reversible=True,
            untrusted_output=True,
        ),
    )
