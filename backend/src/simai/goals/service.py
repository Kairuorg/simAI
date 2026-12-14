"""Goals: created and changed by the owner only (no agent tool writes goals)."""

import unicodedata
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from simai.core.clock import utcnow
from simai.goals.models import Goal

MAX_TITLE = 200
MAX_DESCRIPTION = 4000
MAX_GOALS = 500
DUE_SOON = timedelta(hours=24)


class GoalStatus(StrEnum):
    ACTIVE = "active"
    DONE = "done"
    ARCHIVED = "archived"


class GoalError(ValueError):
    pass


class GoalNotFoundError(LookupError):
    pass


def _clean(text: str, limit: int, *, required: bool) -> str:
    value = unicodedata.normalize("NFC", text).strip()
    if required and not value:
        raise GoalError("Title is required")
    if len(value) > limit:
        raise GoalError(f"Text is longer than {limit} characters")
    if any(unicodedata.category(c) in {"Cc", "Cf"} and c not in "\n\t" for c in value):
        raise GoalError("Text contains control characters")
    return value


async def create(
    db: AsyncSession,
    owner_id: uuid.UUID,
    *,
    title: str,
    description: str = "",
    due_at: datetime | None = None,
) -> Goal:
    count = (await db.execute(select(func.count()).where(Goal.owner_id == owner_id))).scalar_one()
    if count >= MAX_GOALS:
        raise GoalError(f"Goal limit reached ({MAX_GOALS})")
    goal = Goal(
        owner_id=owner_id,
        title=_clean(title, MAX_TITLE, required=True),
        description=_clean(description, MAX_DESCRIPTION, required=False),
        status=GoalStatus.ACTIVE,
        due_at=due_at,
        progress=0,
    )
    db.add(goal)
    await db.flush()
    return goal


async def get(db: AsyncSession, owner_id: uuid.UUID, goal_id: uuid.UUID) -> Goal:
    goal = (
        await db.execute(select(Goal).where(Goal.id == goal_id, Goal.owner_id == owner_id))
    ).scalar_one_or_none()
    if goal is None:
        raise GoalNotFoundError(str(goal_id))
    return goal


async def update(
    db: AsyncSession,
    owner_id: uuid.UUID,
    goal_id: uuid.UUID,
    *,
    title: str | None = None,
    description: str | None = None,
    due_at: datetime | None = None,
    clear_due: bool = False,
    progress: int | None = None,
    status: str | None = None,
) -> Goal:
    goal = await get(db, owner_id, goal_id)
    if title is not None:
        goal.title = _clean(title, MAX_TITLE, required=True)
    if description is not None:
        goal.description = _clean(description, MAX_DESCRIPTION, required=False)
    if clear_due:
        goal.due_at = None
    elif due_at is not None:
        goal.due_at = due_at
    if progress is not None:
        if not 0 <= progress <= 100:
            raise GoalError("Progress must be 0-100")
        goal.progress = progress
    if status is not None:
        try:
            goal.status = GoalStatus(status)
        except ValueError as exc:
            raise GoalError("Unknown status") from exc
        goal.completed_at = utcnow() if goal.status == GoalStatus.DONE else None
        if goal.status == GoalStatus.DONE:
            goal.progress = 100
    goal.updated_at = utcnow()
    await db.flush()
    return goal


async def delete(db: AsyncSession, owner_id: uuid.UUID, goal_id: uuid.UUID) -> Goal:
    goal = await get(db, owner_id, goal_id)
    await db.delete(goal)
    await db.flush()
    return goal


async def list_for_owner(
    db: AsyncSession, owner_id: uuid.UUID, *, status: str | None = None
) -> list[Goal]:
    query = select(Goal).where(Goal.owner_id == owner_id)
    if status is not None:
        query = query.where(Goal.status == status)
    query = query.order_by(Goal.status, Goal.due_at.asc().nulls_last(), Goal.created_at.desc())
    return list((await db.execute(query)).scalars())


@dataclass(frozen=True, slots=True)
class DeadlineSignal:
    goal: Goal
    kind: str  # due_soon | overdue


async def deadline_signals(db: AsyncSession, now: datetime) -> list[DeadlineSignal]:
    """Active goals due within a day, or past due. Emitted once each (event dedupe)."""
    rows = (
        await db.execute(
            select(Goal).where(
                Goal.status == GoalStatus.ACTIVE,
                Goal.due_at.is_not(None),
                Goal.due_at <= now + DUE_SOON,
                # Older than a week: stop reminding.
                Goal.due_at > now - timedelta(days=7),
            )
        )
    ).scalars()
    return [
        DeadlineSignal(
            goal, "overdue" if goal.due_at is not None and goal.due_at <= now else "due_soon"
        )
        for goal in rows
    ]


def goal_out(goal: Goal) -> dict[str, Any]:
    return {
        "id": str(goal.id),
        "title": goal.title,
        "description": goal.description,
        "status": goal.status,
        "due_at": goal.due_at.isoformat() if goal.due_at else None,
        "progress": goal.progress,
        "created_at": goal.created_at.isoformat(),
        "updated_at": goal.updated_at.isoformat(),
        "completed_at": goal.completed_at.isoformat() if goal.completed_at else None,
    }
