"""Durable job queue on PostgreSQL (ADR-0003).

* ``enqueue`` runs inside the caller's transaction (transactional outbox): the job
  exists exactly when the change that caused it is committed.
* ``claim`` uses ``FOR UPDATE SKIP LOCKED`` and a lease. A worker that dies stops
  renewing its lease; the job is then claimed again (at-least-once delivery), so
  handlers must be idempotent or detect a resumed job.
* ``dedupe_key`` makes enqueueing idempotent.
"""

import uuid
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any

from sqlalchemy import and_, delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from simai.core.clock import utcnow
from simai.core.ids import uuid7
from simai.jobs.models import Job

CHANNEL = "simai_jobs"
MAX_ERROR_CHARS = 500


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    DEAD = "dead"


async def enqueue(
    db: AsyncSession,
    kind: str,
    payload: dict[str, Any],
    *,
    owner_id: uuid.UUID | None = None,
    dedupe_key: str | None = None,
    run_after: datetime | None = None,
    max_attempts: int = 5,
) -> uuid.UUID | None:
    """Add a job in the current transaction. Returns None if ``dedupe_key`` already exists."""
    now = utcnow()
    stmt = (
        insert(Job)
        .values(
            id=uuid7(),
            kind=kind,
            payload=payload,
            owner_id=owner_id,
            dedupe_key=dedupe_key,
            status=JobStatus.QUEUED,
            attempts=0,
            max_attempts=max_attempts,
            run_after=run_after or now,
            created_at=now,
            updated_at=now,
        )
        .on_conflict_do_nothing(index_elements=["dedupe_key"])
        .returning(Job.id)
    )
    job_id = (await db.execute(stmt)).scalar_one_or_none()
    if job_id is not None:
        # Delivered on commit only, like the row itself.
        await db.execute(
            text("SELECT pg_notify(:channel, :kind)"), {"channel": CHANNEL, "kind": kind}
        )
    return job_id


async def claim(db: AsyncSession, worker_id: str, kinds: list[str], lease: timedelta) -> Job | None:
    """Take the next due job (or one whose lease expired). The caller commits."""
    now = utcnow()
    while True:
        job = (
            await db.execute(
                select(Job)
                .where(
                    Job.kind.in_(kinds),
                    or_(
                        and_(Job.status == JobStatus.QUEUED, Job.run_after <= now),
                        and_(Job.status == JobStatus.RUNNING, Job.lease_until < now),
                    ),
                )
                .order_by(Job.run_after, Job.created_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
        ).scalar_one_or_none()
        if job is None:
            return None
        if job.attempts >= job.max_attempts:
            # Claimed and lost again and again (e.g. it crashes the worker): give up.
            job.status = JobStatus.DEAD
            job.finished_at = now
            job.lease_until = None
            job.last_error = job.last_error or "lease expired too many times"
            await db.flush()
            continue
        job.status = JobStatus.RUNNING
        job.attempts += 1
        job.lease_until = now + lease
        job.locked_by = worker_id
        await db.flush()
        return job


async def heartbeat(db: AsyncSession, job_id: uuid.UUID, worker_id: str, lease: timedelta) -> bool:
    """Extend the lease. False if the job is no longer ours."""
    result = await db.execute(
        update(Job)
        .where(Job.id == job_id, Job.locked_by == worker_id, Job.status == JobStatus.RUNNING)
        .values(lease_until=utcnow() + lease)
        .returning(Job.id)
    )
    return result.scalar_one_or_none() is not None


async def complete(db: AsyncSession, job_id: uuid.UUID, worker_id: str) -> None:
    await db.execute(
        update(Job)
        .where(Job.id == job_id, Job.locked_by == worker_id)
        .values(status=JobStatus.DONE, finished_at=utcnow(), lease_until=None)
    )


async def fail(
    db: AsyncSession, job_id: uuid.UUID, worker_id: str, error: str, *, base_delay: float = 2.0
) -> str:
    """Record a failure: retry with exponential backoff, or give up. Returns the new status."""
    job = (
        await db.execute(
            select(Job).where(Job.id == job_id, Job.locked_by == worker_id).with_for_update()
        )
    ).scalar_one_or_none()
    if job is None:
        return "lost"
    now = utcnow()
    job.last_error = error[:MAX_ERROR_CHARS]
    job.lease_until = None
    if job.attempts >= job.max_attempts:
        job.status = JobStatus.DEAD
        job.finished_at = now
    else:
        job.status = JobStatus.QUEUED
        job.run_after = now + timedelta(seconds=base_delay * 2 ** (job.attempts - 1))
    await db.flush()
    return job.status


async def release(db: AsyncSession, job_id: uuid.UUID, worker_id: str, delay: float) -> None:
    """Hand a job back without counting the attempt (e.g. its resource is busy)."""
    await db.execute(
        update(Job)
        .where(Job.id == job_id, Job.locked_by == worker_id)
        .values(
            status=JobStatus.QUEUED,
            attempts=Job.attempts - 1,
            lease_until=None,
            run_after=utcnow() + timedelta(seconds=delay),
        )
    )


async def has_active(db: AsyncSession, kind: str, key: str, value: str) -> bool:
    """Is a queued or running ``kind`` job with ``payload[key] == value`` present?"""
    found = await db.execute(
        select(Job.id)
        .where(
            Job.kind == kind,
            Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]),
            Job.payload[key].astext == value,
        )
        .limit(1)
    )
    return found.scalar_one_or_none() is not None


async def pending_count(db: AsyncSession, *, within: timedelta = timedelta(0)) -> int:
    """Jobs running or due within ``within`` (used to wait for an idle queue)."""
    horizon = utcnow() + within
    return (
        await db.execute(
            select(func.count()).where(
                or_(
                    Job.status == JobStatus.RUNNING,
                    and_(Job.status == JobStatus.QUEUED, Job.run_after <= horizon),
                )
            )
        )
    ).scalar_one()


async def purge(db: AsyncSession, older_than: timedelta) -> int:
    """Delete finished jobs older than ``older_than``."""
    result = await db.execute(
        delete(Job)
        .where(
            Job.status.in_([JobStatus.DONE, JobStatus.DEAD]),
            Job.finished_at < utcnow() - older_than,
        )
        .returning(Job.id)
    )
    return len(result.all())
