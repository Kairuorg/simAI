"""Presence: what the server is really doing, from database facts only.

See docs/companion/state-machine.md. The facts are read through other modules' public
functions; ``pick_state`` applies the server half of the priority table. Clients re-derive
the displayed state with their local facts (connection, greeting, sleep), using the same
order (packages/companion-state).
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from simai.auth import service as auth
from simai.harness import queries as runs
from simai.harness.models import Run
from simai.harness.state import RunStatus
from simai.integrations.service import Integrations
from simai.notify import service as notify
from simai.policy import approvals
from simai.profile import service as profiles
from simai.stream import service as stream
from simai.stream.schema_v1 import (
    Activity,
    ErrorsSeen,
    Presence,
    ServerState,
    Snapshot,
    SnapshotApproval,
    SnapshotTask,
    task_kind,
    task_link,
)
from simai.workflows.engine import WorkflowEngine

ERROR_WINDOW = timedelta(minutes=30)
NOTIFICATION_SECONDS = timedelta(seconds=8)
SUCCESS_SECONDS = timedelta(seconds=4)
# Runs whose completion the owner sees as "done" (workflow model steps are not).
VISIBLE_RUN_KINDS = ["chat", "proactive"]


@dataclass(frozen=True, slots=True)
class Facts:
    approvals: int = 0
    failed: int = 0
    paused: bool = False
    notification_until: datetime | None = None
    success_until: datetime | None = None
    task_id: str | None = None
    activity: Activity | None = None
    active: int = 0
    quiet: bool = False


def pick_state(facts: Facts, now: datetime) -> ServerState:
    """Server-side priority (state-machine.md §3, rows 3-8 and 11)."""
    if facts.approvals:
        return "waiting_approval"
    if facts.failed:
        return "error"
    if facts.paused:
        return "paused"
    if facts.notification_until is not None and now < facts.notification_until:
        return "notification"
    if facts.success_until is not None and now < facts.success_until:
        return "success"
    if facts.activity is not None:
        return facts.activity
    return "idle"


def _future(moment: datetime | None, span: timedelta, now: datetime) -> datetime | None:
    if moment is None or moment + span <= now:
        return None
    return moment + span


def _most_important(active: list[Run]) -> Run | None:
    """User-initiated (chat) before automation; within those the most recent."""
    doing = [r for r in active if r.status in (RunStatus.QUEUED, RunStatus.EXECUTING)]
    if not doing:
        return None
    return sorted(doing, key=lambda r: (r.kind == "chat", r.created_at), reverse=True)[0]


async def _quiet(db: AsyncSession, owner_id: uuid.UUID, now: datetime) -> bool:
    profile = await profiles.get(db, owner_id)
    user = await auth.get_user(db, owner_id)
    if profile is None or user is None:
        return False
    until = notify.quiet_until(
        now, user.timezone, profile.quiet_hours_start, profile.quiet_hours_end
    )
    return until is not None


async def _failed(db: AsyncSession, owner_id: uuid.UUID, now: datetime) -> int:
    profile = await profiles.get(db, owner_id)
    since = now - ERROR_WINDOW
    if profile is not None and profile.companion_errors_seen_at is not None:
        since = max(since, profile.companion_errors_seen_at)
    reauth = [
        i
        for i in await Integrations.list_for_owner(db, owner_id)
        if i.status == "needs_reauth" and i.updated_at > since
    ]
    return (
        await runs.failed_since(db, owner_id, since)
        + await WorkflowEngine.failed_since(db, owner_id, since)
        + len(reauth)
    )


async def facts(
    db: AsyncSession, owner_id: uuid.UUID, now: datetime, *, emergency_stop: bool
) -> Facts:
    active = await runs.active_runs(db, owner_id)
    running_workflows = await WorkflowEngine.running(db, owner_id)
    pending = await approvals.pending(db, owner_id, now)
    reviews = await WorkflowEngine.waiting(db, owner_id)
    top = _most_important(active)
    activity: Activity | None = None
    task_id: str | None = None
    if top is not None:
        task_id = str(top.id)
        progress = await stream.latest_progress(db, owner_id, [task_id])
        activity = _activity(progress.get(task_id))
    elif running_workflows:
        task_id, activity = str(running_workflows[0].id), "working"
    success = max(
        (
            t
            for t in (
                await runs.last_completed_at(db, owner_id, VISIBLE_RUN_KINDS),
                await WorkflowEngine.last_completed_at(db, owner_id),
            )
            if t is not None
        ),
        default=None,
    )
    return Facts(
        approvals=len(pending) + len(reviews),
        failed=await _failed(db, owner_id, now),
        paused=emergency_stop,
        notification_until=_future(
            await notify.last_alert_at(db, owner_id, now), NOTIFICATION_SECONDS, now
        ),
        success_until=_future(success, SUCCESS_SECONDS, now),
        task_id=task_id,
        activity=activity,
        active=sum(1 for r in active if r.status != RunStatus.AWAITING_APPROVAL)
        + len(running_workflows),
        quiet=await _quiet(db, owner_id, now),
    )


def _activity(value: str | None) -> Activity:
    known: dict[str, Activity] = {
        "thinking": "thinking",
        "reading": "reading",
        "writing": "writing",
        "researching": "researching",
    }
    return known.get(value or "", "working")


def to_presence(f: Facts, now: datetime, seq: int) -> Presence:
    return Presence(
        state=pick_state(f, now),
        seq=seq,
        computed_at=now,
        task_id=f.task_id,
        activity=f.activity,
        active=f.active,
        approvals=f.approvals,
        failed=f.failed,
        paused=f.paused,
        quiet=f.quiet,
        notification_until=f.notification_until,
        success_until=f.success_until,
    )


async def presence(
    db: AsyncSession, owner_id: uuid.UUID, now: datetime, *, seq: int, emergency_stop: bool
) -> Presence:
    return to_presence(await facts(db, owner_id, now, emergency_stop=emergency_stop), now, seq)


async def snapshot(
    db: AsyncSession, owner_id: uuid.UUID, now: datetime, *, emergency_stop: bool
) -> Snapshot:
    """Everything a client needs after connecting or a ``stream.resync``."""
    last_event_id = await stream.latest_id(db, owner_id)  # read first: presence is never older
    current = await presence(db, owner_id, now, seq=last_event_id, emergency_stop=emergency_stop)
    active = await runs.active_runs(db, owner_id)
    progress = await stream.latest_progress(db, owner_id, [str(r.id) for r in active])
    tasks = [
        SnapshotTask(
            task_id=str(r.id),
            kind=task_kind(r.kind),
            status=r.status,
            activity=_activity(progress.get(str(r.id)))
            if r.status == RunStatus.EXECUTING
            else None,
            started_at=r.started_at,
        )
        for r in active
    ] + [
        SnapshotTask(
            task_id=str(w.id),
            kind="workflow",
            status=w.status,
            activity="working",
            started_at=w.created_at,
        )
        for w in await WorkflowEngine.running(db, owner_id)
    ]
    links = {str(r.id): task_link(r.trigger_ref) for r in active}
    pending = [
        SnapshotApproval(
            approval_id=str(a.id),
            task_id=str(a.run_id),
            tool_name=a.tool_name,
            category=a.category,
            link=links.get(str(a.run_id), "/"),
            expires_at=a.expires_at,
        )
        for a in await approvals.pending(db, owner_id, now)
    ] + [
        SnapshotApproval(
            workflow_run_id=str(w.id), link=f"/workflows/{w.id}", expires_at=w.expires_at
        )
        for w in await WorkflowEngine.waiting(db, owner_id)
    ]
    return Snapshot(
        presence=current,
        tasks=tasks,
        approvals=pending,
        unread_notifications=await notify.unread_count(db, owner_id),
        last_event_id=last_event_id,
    )


async def mark_errors_seen(db: AsyncSession, owner_id: uuid.UUID, now: datetime) -> None:
    """Clear the "error" state on every device (the failures stay in the activity log)."""
    await profiles.mark_errors_seen(db, owner_id, now)
    await stream.publish(db, owner_id, ErrorsSeen(seen_at=now))
