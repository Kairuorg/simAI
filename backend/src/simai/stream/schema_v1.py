"""Companion protocol v1: the wire shapes of the account stream and the snapshot.

The TypeScript types in ``packages/companion-protocol/src/v1.ts`` are generated from
these models (``backend/tools/gen_companion_protocol.py``); a test fails when they are
stale. Removing a field or changing its meaning needs a v2.

Every ``data`` model carries ids and short display fields only: no mail text, memory
content, prompts or tool output.
"""

from datetime import datetime
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict

VERSION = 1

Activity = Literal["thinking", "reading", "writing", "researching", "working"]
ServerState = Literal[
    "waiting_approval",
    "error",
    "paused",
    "notification",
    "success",
    "writing",
    "reading",
    "researching",
    "thinking",
    "working",
    "idle",
]
TaskKind = Literal["chat", "automation", "workflow", "briefing", "followup", "other"]
Resolution = Literal["approved", "rejected", "expired"]


class _Wire(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EventData(_Wire):
    TYPE: ClassVar[str] = ""


class TaskCreated(EventData):
    TYPE: ClassVar[str] = "task.created"
    task_id: str
    kind: TaskKind
    origin: Literal["user", "system"]
    title: str | None = None


class TaskStarted(EventData):
    TYPE: ClassVar[str] = "task.started"
    task_id: str
    kind: TaskKind
    resumed: bool = False


class TaskProgress(EventData):
    TYPE: ClassVar[str] = "task.progress"
    task_id: str
    kind: TaskKind
    activity: Activity


class TaskCompleted(EventData):
    TYPE: ClassVar[str] = "task.completed"
    task_id: str
    kind: TaskKind
    status: Literal["completed"] = "completed"
    title: str | None = None
    link: str | None = None


class TaskFailed(EventData):
    TYPE: ClassVar[str] = "task.failed"
    task_id: str
    kind: TaskKind
    status: Literal["failed", "cancelled", "expired"]
    error_code: str | None = None
    title: str | None = None
    link: str | None = None


class ApprovalRequested(EventData):
    TYPE: ClassVar[str] = "approval.requested"
    approval_id: str | None = None
    workflow_run_id: str | None = None
    task_id: str | None = None
    tool_name: str | None = None
    category: str | None = None
    title: str | None = None
    link: str
    expires_at: datetime | None = None


class ApprovalResolved(EventData):
    TYPE: ClassVar[str] = "approval.resolved"
    approval_id: str | None = None
    workflow_run_id: str | None = None
    task_id: str | None = None
    resolution: Resolution


class NotificationCreated(EventData):
    TYPE: ClassVar[str] = "notification.created"
    notification_id: str
    kind: str
    priority: Literal["low", "normal", "high"]
    title: str
    link: str | None = None
    deliver_after: datetime


class NotificationRead(EventData):
    TYPE: ClassVar[str] = "notification.read"
    notification_id: str | None = None
    all: bool = False
    deleted: bool = False


class ErrorsSeen(EventData):
    TYPE: ClassVar[str] = "errors.seen"
    seen_at: datetime


class StreamResync(EventData):
    TYPE: ClassVar[str] = "stream.resync"
    last_event_id: int


class Presence(_Wire):
    """Server facts behind the character. ``state`` is the server's pick by priority;
    clients re-derive it with their local facts (packages/companion-state)."""

    TYPE: ClassVar[str] = "agent.state_changed"
    state: ServerState
    seq: int
    computed_at: datetime
    task_id: str | None = None
    activity: Activity | None = None
    active: int = 0
    approvals: int = 0
    failed: int = 0
    paused: bool = False
    quiet: bool = False
    notification_until: datetime | None = None
    success_until: datetime | None = None


class Envelope(_Wire):
    """One stream message. ``id`` is the resume position (null for presence)."""

    v: Literal[1] = 1
    id: int | None
    type: str
    occurred_at: datetime
    data: dict[str, Any]


class SnapshotTask(_Wire):
    task_id: str
    kind: TaskKind
    status: str
    activity: Activity | None = None
    started_at: datetime | None = None


class SnapshotApproval(_Wire):
    approval_id: str | None = None
    workflow_run_id: str | None = None
    task_id: str | None = None
    tool_name: str | None = None
    category: str | None = None
    link: str
    expires_at: datetime | None = None


class Snapshot(_Wire):
    v: Literal[1] = 1
    presence: Presence
    tasks: list[SnapshotTask]
    approvals: list[SnapshotApproval]
    unread_notifications: int
    last_event_id: int


EVENT_MODELS: tuple[type[EventData], ...] = (
    TaskCreated,
    TaskStarted,
    TaskProgress,
    TaskCompleted,
    TaskFailed,
    ApprovalRequested,
    ApprovalResolved,
    NotificationCreated,
    NotificationRead,
    ErrorsSeen,
    StreamResync,
)


def task_kind(run_kind: str) -> TaskKind:
    """Map a harness run kind to the protocol's task kind."""
    mapping: dict[str, TaskKind] = {
        "chat": "chat",
        "proactive": "automation",
        "briefing": "briefing",
        "followup": "followup",
        "workflow": "workflow",
    }
    return mapping.get(run_kind, "other")


def task_link(trigger_ref: str) -> str:
    """Web route for a run's origin (``conversation:<id>``, ``workflow:<id>``, ``rule:<id>``)."""
    prefix, _, ref = trigger_ref.partition(":")
    if prefix == "conversation" and ref:
        return f"/chat?c={ref}"
    if prefix == "workflow" and ref:
        return f"/workflows/{ref}"
    if prefix == "rule":
        return "/automations"
    return "/"
