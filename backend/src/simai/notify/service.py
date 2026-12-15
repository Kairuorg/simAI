"""In-app notifications: deduplication, grouping and quiet hours (ADR-0014).

Delivery rules live here, in code. Quiet hours come from the assistant profile and
are evaluated in the owner's time zone; ``high`` priority is delivered immediately.
"""

import re
import uuid
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from enum import StrEnum
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from simai.auth import service as auth
from simai.core.clock import utcnow
from simai.core.ids import uuid7
from simai.jobs import queue as jobs
from simai.notify.models import Notification, PushSubscription
from simai.profile import service as profiles
from simai.stream import service as stream
from simai.stream.schema_v1 import NotificationCreated, NotificationRead

MAX_TITLE = 200
MAX_BODY = 4000
PUSH_JOB = "push.deliver"
READ_RETENTION = timedelta(days=30)
UNREAD_RETENTION = timedelta(days=90)


class Priority(StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"


@dataclass(frozen=True, slots=True)
class Delivery:
    notification: Notification
    created: bool  # False: merged into an existing one or deduplicated


def _hhmm(value: str) -> time:
    hour, minute = value.split(":")
    return time(int(hour), int(minute))


def quiet_until(
    now: datetime, timezone: str, start: str | None, end: str | None
) -> datetime | None:
    """End of the quiet window containing ``now`` (UTC), or None outside quiet hours."""
    if not start or not end:
        return None
    zone = ZoneInfo(timezone)
    local = now.astimezone(zone)
    s, e, t = _hhmm(start), _hhmm(end), local.time().replace(second=0, microsecond=0)
    today = local.date()
    if s < e:
        if not s <= t < e:
            return None
        end_day = today
    elif t >= s:
        end_day = today + timedelta(days=1)
    elif t < e:
        end_day = today
    else:
        return None
    return datetime.combine(end_day, e, tzinfo=zone).astimezone(now.tzinfo)


async def deliver_after(
    db: AsyncSession, owner_id: uuid.UUID, priority: Priority, now: datetime
) -> datetime:
    if priority == Priority.HIGH:
        return now
    profile = await profiles.get(db, owner_id)
    user = await auth.get_user(db, owner_id)
    if profile is None or user is None:
        return now
    until = quiet_until(now, user.timezone, profile.quiet_hours_start, profile.quiet_hours_end)
    return until or now


_LINK_FORBIDDEN = re.compile(r"[\\\x00-\x1f\x7f]")


def app_link(link: str | None) -> str | None:
    """A notification opens a page of this app only: an absolute path, never another
    origin (``//host``), a scheme (``javascript:``) or control characters. Anything else
    is dropped, so a title or link from untrusted text cannot lead the owner away."""
    if not link or not link.startswith("/") or link.startswith("//"):
        return None
    if _LINK_FORBIDDEN.search(link) or len(link) > 512:
        return None
    return link


async def create(
    db: AsyncSession,
    owner_id: uuid.UUID,
    *,
    kind: str,
    title: str,
    body: str = "",
    priority: Priority = Priority.NORMAL,
    source: dict[str, Any] | None = None,
    link: str | None = None,
    dedupe_key: str | None = None,
    group_key: str | None = None,
    now: datetime | None = None,
) -> Delivery:
    now = now or utcnow()
    title = title.strip()[:MAX_TITLE] or kind
    body = body.strip()[:MAX_BODY]
    link = app_link(link)
    if group_key is not None:
        existing = (
            await db.execute(
                select(Notification)
                .where(
                    Notification.owner_id == owner_id,
                    Notification.group_key == group_key,
                    Notification.read_at.is_(None),
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if existing is not None:
            existing.count += 1
            existing.title, existing.body = title, body
            existing.source = source or {}
            existing.link = link
            existing.updated_at = now
            await db.flush()
            return Delivery(existing, created=False)
    after = await deliver_after(db, owner_id, priority, now)
    notification_id = uuid7()
    stmt = (
        insert(Notification)
        .values(
            id=notification_id,
            owner_id=owner_id,
            kind=kind,
            title=title,
            body=body,
            priority=priority,
            dedupe_key=dedupe_key,
            group_key=group_key,
            count=1,
            source=source or {},
            link=link,
            deliver_after=after,
            created_at=now,
            updated_at=now,
        )
        .on_conflict_do_nothing(constraint="uq_notifications_owner_id_dedupe_key")
        .returning(Notification.id)
    )
    inserted = (await db.execute(stmt)).scalar_one_or_none()
    if inserted is None:
        found = (
            await db.execute(
                select(Notification).where(
                    Notification.owner_id == owner_id, Notification.dedupe_key == dedupe_key
                )
            )
        ).scalar_one()
        return Delivery(found, created=False)
    if priority != Priority.LOW and await _has_push(db, owner_id):
        # Same transaction as the notification; runs when quiet hours end.
        await jobs.enqueue(
            db,
            PUSH_JOB,
            {"notification_id": str(inserted)},
            owner_id=owner_id,
            dedupe_key=f"push:{inserted}",
            run_after=after,
        )
    created = await db.get_one(Notification, inserted)
    await stream.publish(
        db,
        owner_id,
        NotificationCreated(
            notification_id=str(created.id),
            kind=kind[:64],
            priority=Priority(priority).value,
            title=stream.short(title) or kind,
            link=link,
            deliver_after=after,
        ),
    )
    return Delivery(created, created=True)


async def _has_push(db: AsyncSession, owner_id: uuid.UUID) -> bool:
    found = await db.execute(
        select(PushSubscription.id).where(PushSubscription.owner_id == owner_id).limit(1)
    )
    return found.first() is not None


def _delivered(owner_id: uuid.UUID, now: datetime) -> list[Any]:
    return [Notification.owner_id == owner_id, Notification.deliver_after <= now]


async def list_for_owner(
    db: AsyncSession, owner_id: uuid.UUID, *, unread_only: bool = False, limit: int = 50
) -> list[Notification]:
    query = select(Notification).where(*_delivered(owner_id, utcnow()))
    if unread_only:
        query = query.where(Notification.read_at.is_(None))
    query = query.order_by(Notification.deliver_after.desc(), Notification.id.desc()).limit(limit)
    return list((await db.execute(query)).scalars())


async def unread_count(db: AsyncSession, owner_id: uuid.UUID) -> int:
    return (
        await db.execute(
            select(func.count()).where(
                *_delivered(owner_id, utcnow()), Notification.read_at.is_(None)
            )
        )
    ).scalar_one()


async def mark_read(db: AsyncSession, owner_id: uuid.UUID, notification_id: uuid.UUID) -> bool:
    result = await db.execute(
        update(Notification)
        .where(Notification.owner_id == owner_id, Notification.id == notification_id)
        .values(read_at=func.coalesce(Notification.read_at, utcnow()))
        .returning(Notification.id)
    )
    found = result.scalar_one_or_none() is not None
    if found:
        await stream.publish(db, owner_id, NotificationRead(notification_id=str(notification_id)))
    return found


async def mark_all_read(db: AsyncSession, owner_id: uuid.UUID) -> int:
    now = utcnow()
    result = await db.execute(
        update(Notification)
        .where(*_delivered(owner_id, now), Notification.read_at.is_(None))
        .values(read_at=now)
        .returning(Notification.id)
    )
    count = len(result.all())
    if count:
        await stream.publish(db, owner_id, NotificationRead(all=True))
    return count


async def delete_one(db: AsyncSession, owner_id: uuid.UUID, notification_id: uuid.UUID) -> bool:
    result = await db.execute(
        delete(Notification)
        .where(Notification.owner_id == owner_id, Notification.id == notification_id)
        .returning(Notification.id)
    )
    found = result.scalar_one_or_none() is not None
    if found:
        await stream.publish(
            db, owner_id, NotificationRead(notification_id=str(notification_id), deleted=True)
        )
    return found


async def purge(db: AsyncSession) -> int:
    """Retention: read notifications after 30 days, unread after 90."""
    now = utcnow()
    result = await db.execute(
        delete(Notification)
        .where(
            (Notification.read_at < now - READ_RETENTION)
            | (Notification.created_at < now - UNREAD_RETENTION)
        )
        .returning(Notification.id)
    )
    return len(result.all())


def notification_out(n: Notification) -> dict[str, Any]:
    return {
        "id": str(n.id),
        "kind": n.kind,
        "title": n.title,
        "body": n.body,
        "priority": n.priority,
        "count": n.count,
        "source": n.source,
        "link": n.link,
        "read": n.read_at is not None,
        "created_at": n.created_at.isoformat(),
        "delivered_at": n.deliver_after.isoformat(),
    }


async def last_alert_at(db: AsyncSession, owner_id: uuid.UUID, now: datetime) -> datetime | None:
    """When the newest delivered normal/high notification became visible (companion)."""
    found = await db.execute(
        select(func.max(Notification.deliver_after)).where(
            *_delivered(owner_id, now), Notification.priority != Priority.LOW
        )
    )
    return found.scalar_one()
