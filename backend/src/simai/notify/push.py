"""Web Push delivery (Phase 6.3, ADR-0016).

* One VAPID key pair per owner, created on first use; the private key is kept only in
  the vault (``webpush.vapid``).
* Subscriptions may point only to allow-listed push services over https
  (``SIMAI_WEBPUSH_ENDPOINT_HOSTS``), so SimAI never posts to an arbitrary URL.
* A push carries the notification id, its title and its in-app link. The body is never
  sent: the browser shows the title and opens SimAI for the rest.
* Delivery is a ``push.deliver`` job enqueued with the notification (same transaction)
  and scheduled for the end of quiet hours. A notification read or deleted before then
  is not pushed. 404/410 from the push service removes the subscription.
"""

import json
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx2
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from simai.core.clock import utcnow
from simai.core.ids import uuid7
from simai.jobs.models import Job
from simai.jobs.worker import RetryLater
from simai.notify import webpush
from simai.notify.models import Notification, PushKey, PushSubscription
from simai.vault.service import VaultService

logger = logging.getLogger(__name__)

SECRET_KIND = "webpush.vapid"  # noqa: S105 - a vault kind label, not a secret
TIMEOUT_SECONDS = 10.0
MAX_SUBSCRIPTIONS = 20
MAX_FAILURES = 10  # consecutive transient failures before a subscription is dropped
MAX_LABEL = 100
GONE = {404, 410}


class PushUnavailableError(RuntimeError):
    """No vault (master key) configured: push keys cannot be stored."""


class EndpointRejectedError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class PushConfig:
    hosts: tuple[str, ...]
    allow_http: bool
    subject: str
    ttl_seconds: int


@dataclass
class SendResult:
    sent: int = 0
    failed: int = 0
    removed: int = 0
    errors: list[str] = field(default_factory=list[str])


def host_allowed(host: str, patterns: tuple[str, ...]) -> bool:
    host = host.lower().rstrip(".")
    for pattern in patterns:
        if pattern.startswith("*."):
            if host.endswith(pattern[1:]) and host != pattern[2:]:
                return True
        elif host == pattern:
            return True
    return False


def payload_for(notification: Notification) -> dict[str, Any]:
    """What leaves the server: id, title and an in-app path. Never the body."""
    link = notification.link if notification.link and notification.link.startswith("/") else None
    if link is not None and link.startswith("//"):
        link = None
    return {
        "id": str(notification.id),
        "title": notification.title,
        "link": link or "/notifications",
    }


class WebPush:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        vault: VaultService | None,
        client: httpx2.AsyncClient,
        config: PushConfig,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._vault = vault
        self._client = client
        self.config = config

    @classmethod
    def create(
        cls,
        sessionmaker: async_sessionmaker[AsyncSession],
        vault: VaultService | None,
        config: PushConfig,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> "WebPush":
        client = httpx2.AsyncClient(
            timeout=httpx2.Timeout(TIMEOUT_SECONDS), transport=transport, follow_redirects=False
        )
        return cls(sessionmaker, vault, client, config)

    @property
    def available(self) -> bool:
        return self._vault is not None

    async def aclose(self) -> None:
        await self._client.aclose()

    # ----- keys ---------------------------------------------------------------------

    def _require_vault(self) -> VaultService:
        if self._vault is None:
            raise PushUnavailableError("web push needs SIMAI_MASTER_KEY_FILE")
        return self._vault

    async def public_key(self, db: AsyncSession, owner_id: uuid.UUID) -> str:
        """The owner's VAPID public key, creating the key pair on first use."""
        vault = self._require_vault()
        row = await db.get(PushKey, owner_id)
        if row is not None:
            return row.public_key
        keys = webpush.generate_vapid()
        secret = await vault.store(
            db,
            owner_id=owner_id,
            kind=SECRET_KIND,
            label="Web Push (VAPID)",
            value=keys.private_raw,
        )
        inserted = (
            await db.execute(
                insert(PushKey)
                .values(
                    owner_id=owner_id,
                    secret_id=secret.id,
                    public_key=keys.public,
                    created_at=utcnow(),
                )
                .on_conflict_do_nothing(index_elements=["owner_id"])
                .returning(PushKey.public_key)
            )
        ).scalar_one_or_none()
        if inserted is not None:
            return inserted
        # Another request created it first: keep theirs, drop ours.
        await vault.delete(db, secret.id, owner_id)
        return (await db.get_one(PushKey, owner_id)).public_key

    async def _signing_key(
        self, db: AsyncSession, owner_id: uuid.UUID
    ) -> ec.EllipticCurvePrivateKey | None:
        vault = self._require_vault()
        row = await db.get(PushKey, owner_id)
        if row is None:
            return None
        return webpush.private_key_from_raw(await vault.reveal(db, row.secret_id, owner_id))

    # ----- subscriptions ------------------------------------------------------------

    def check_endpoint(self, endpoint: str) -> None:
        parts = urlsplit(endpoint)
        schemes = {"https", "http"} if self.config.allow_http else {"https"}
        if parts.scheme not in schemes or not parts.hostname:
            raise EndpointRejectedError("endpoint must be an https URL")
        if parts.username or parts.password:
            raise EndpointRejectedError("endpoint must not contain credentials")
        if not host_allowed(parts.hostname, self.config.hosts):
            raise EndpointRejectedError("push service is not on the allow-list")

    async def subscribe(
        self,
        db: AsyncSession,
        owner_id: uuid.UUID,
        *,
        endpoint: str,
        p256dh: str,
        auth: str,
        label: str,
    ) -> PushSubscription:
        self.check_endpoint(endpoint)
        webpush.load_public_key(p256dh)
        webpush.load_auth_secret(auth)
        count = (
            await db.execute(
                select(func.count()).where(
                    PushSubscription.owner_id == owner_id, PushSubscription.endpoint != endpoint
                )
            )
        ).scalar_one()
        if count >= MAX_SUBSCRIPTIONS:
            raise EndpointRejectedError("too many devices; remove one first")
        now = utcnow()
        values = {"p256dh": p256dh, "auth": auth, "label": label.strip()[:MAX_LABEL] or "Browser"}
        # A browser keeps its endpoint across sign-ins: it belongs to whoever subscribed last.
        stmt = (
            insert(PushSubscription)
            .values(
                id=uuid7(),
                owner_id=owner_id,
                endpoint=endpoint,
                created_at=now,
                failures=0,
                **values,
            )
            .on_conflict_do_update(
                index_elements=["endpoint"],
                set_={"owner_id": owner_id, "failures": 0, **values},
            )
            .returning(PushSubscription.id)
        )
        sub_id = (await db.execute(stmt)).scalar_one()
        return await db.get_one(PushSubscription, sub_id, populate_existing=True)

    async def unsubscribe(
        self,
        db: AsyncSession,
        owner_id: uuid.UUID,
        *,
        endpoint: str | None = None,
        subscription_id: uuid.UUID | None = None,
    ) -> bool:
        query = delete(PushSubscription).where(PushSubscription.owner_id == owner_id)
        if subscription_id is not None:
            query = query.where(PushSubscription.id == subscription_id)
        elif endpoint is not None:
            query = query.where(PushSubscription.endpoint == endpoint)
        else:
            return False
        return (await db.execute(query.returning(PushSubscription.id))).first() is not None

    async def list(self, db: AsyncSession, owner_id: uuid.UUID) -> list[PushSubscription]:
        return list(
            (
                await db.execute(
                    select(PushSubscription)
                    .where(PushSubscription.owner_id == owner_id)
                    .order_by(PushSubscription.created_at)
                )
            ).scalars()
        )

    # ----- delivery -----------------------------------------------------------------

    async def send(
        self,
        owner_id: uuid.UUID,
        payload: dict[str, Any],
        *,
        urgency: str = "normal",
        subscription_id: uuid.UUID | None = None,
    ) -> SendResult:
        """Encrypt and post ``payload`` to the owner's subscriptions (network outside
        any transaction), then record the outcome."""
        async with self._sessionmaker() as db:
            key = await self._signing_key(db, owner_id)
            subs = await self.list(db, owner_id)
        if subscription_id is not None:
            subs = [s for s in subs if s.id == subscription_id]
        result = SendResult()
        if key is None or not subs:
            return result
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        ok: list[uuid.UUID] = []
        gone: list[uuid.UUID] = []
        failed: list[uuid.UUID] = []
        for sub in subs:
            outcome = await self._post(sub, body, key, urgency)
            if outcome == "ok":
                ok.append(sub.id)
            elif outcome == "gone":
                gone.append(sub.id)
            else:
                failed.append(sub.id)
                result.errors.append(outcome)
        async with self._sessionmaker() as db:
            if ok:
                await db.execute(
                    update(PushSubscription)
                    .where(PushSubscription.id.in_(ok))
                    .values(last_success_at=utcnow(), failures=0)
                )
            if failed:
                await db.execute(
                    update(PushSubscription)
                    .where(PushSubscription.id.in_(failed))
                    .values(failures=PushSubscription.failures + 1)
                )
                expired = await db.execute(
                    delete(PushSubscription)
                    .where(
                        PushSubscription.id.in_(failed),
                        PushSubscription.failures >= MAX_FAILURES,
                    )
                    .returning(PushSubscription.id)
                )
                gone.extend(expired.scalars())
            if gone:
                await db.execute(delete(PushSubscription).where(PushSubscription.id.in_(gone)))
            await db.commit()
        result.sent, result.failed, result.removed = len(ok), len(failed), len(set(gone))
        return result

    async def _post(
        self,
        sub: PushSubscription,
        body: bytes,
        key: ec.EllipticCurvePrivateKey,
        urgency: str,
    ) -> str:
        try:
            self.check_endpoint(sub.endpoint)  # the allow-list may have changed since
            encrypted = webpush.encrypt(body, sub.p256dh, sub.auth)
        except (EndpointRejectedError, webpush.WebPushError):
            return "gone"
        headers = {
            "TTL": str(self.config.ttl_seconds),
            "Content-Encoding": "aes128gcm",
            "Content-Type": "application/octet-stream",
            "Urgency": urgency,
            "Authorization": webpush.vapid_authorization(sub.endpoint, key, self.config.subject),
        }
        try:
            response = await self._client.post(sub.endpoint, content=encrypted, headers=headers)
        except httpx2.HTTPError as exc:
            logger.warning("push_failed", extra={"error": type(exc).__name__})
            return "network_error"
        if 200 <= response.status_code < 300:
            return "ok"
        if response.status_code in GONE:
            return "gone"
        logger.warning("push_rejected", extra={"status": response.status_code})
        return f"http_{response.status_code}"

    async def handle_job(self, job: Job) -> None:
        """``push.deliver``: push one notification unless it was read or deleted."""
        notification_id = uuid.UUID(str(job.payload["notification_id"]))
        async with self._sessionmaker() as db:
            notification = await db.get(Notification, notification_id)
            if notification is None or notification.read_at is not None:
                return
            wait = (notification.deliver_after - utcnow()).total_seconds()
            if wait > 0:
                raise RetryLater(wait)  # never push during quiet hours
            payload = payload_for(notification)
            owner_id = notification.owner_id
            urgency = "high" if notification.priority == "high" else "normal"
        if not self.available:
            return
        result = await self.send(owner_id, payload, urgency=urgency)
        logger.info(
            "push_delivered",
            extra={"sent": result.sent, "failed": result.failed, "removed": result.removed},
        )
