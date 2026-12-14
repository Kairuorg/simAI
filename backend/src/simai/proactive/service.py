"""Automation and rule management for the API (validation lives here, in code)."""

import re
import uuid
from datetime import datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from simai.core.clock import utcnow
from simai.core.cron import Cron, CronError, zone_info
from simai.proactive.models import Event, Rule, RuleFiring, Schedule
from simai.proactive.rules import EVENT_TYPE_PATTERN, MAX_CONDITIONS, Condition, parse_action

MAX_RULES = 200
MAX_NAME = 120
MAX_COOLDOWN_SECONDS = 7 * 24 * 3600
MAX_PER_DAY = 100
SCHEDULE_FIRED = "simai.schedule.fired"

GOAL_REMINDER = {
    "tr": {"name": "Hedef hatırlatması: {title}", "title": "Hedef: {{title}}"},
    "en": {"name": "Goal reminder: {title}", "title": "Goal: {{title}}"},
}


class AutomationError(ValueError):
    pass


class AutomationNotFoundError(LookupError):
    pass


def _name(value: str) -> str:
    name = value.strip()
    if not 1 <= len(name) <= MAX_NAME:
        raise AutomationError(f"Name must be 1-{MAX_NAME} characters")
    return name


def _action(data: dict[str, Any]) -> dict[str, Any]:
    try:
        return parse_action(data).model_dump(mode="json")
    except ValidationError as exc:
        raise AutomationError("Invalid action") from exc


def _conditions(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len(items) > MAX_CONDITIONS:
        raise AutomationError(f"At most {MAX_CONDITIONS} conditions")
    try:
        return [Condition.model_validate(c).model_dump(mode="json") for c in items]
    except ValidationError as exc:
        raise AutomationError("Invalid condition") from exc


def _limits(cooldown_seconds: int, max_per_day: int) -> None:
    if not 0 <= cooldown_seconds <= MAX_COOLDOWN_SECONDS:
        raise AutomationError("Cooldown must be between 0 seconds and 7 days")
    if not 1 <= max_per_day <= MAX_PER_DAY:
        raise AutomationError(f"Daily limit must be 1-{MAX_PER_DAY}")


def next_run(cron: str, timezone: str, after: datetime | None = None) -> datetime | None:
    try:
        zone_info(timezone)
        return Cron.parse(cron).next_after(after or utcnow(), timezone)
    except CronError as exc:
        raise AutomationError(str(exc)) from exc


async def _check_capacity(db: AsyncSession, owner_id: uuid.UUID) -> None:
    count = (await db.execute(select(func.count()).where(Rule.owner_id == owner_id))).scalar_one()
    if count >= MAX_RULES:
        raise AutomationError(f"Automation limit reached ({MAX_RULES})")


async def create(
    db: AsyncSession,
    owner_id: uuid.UUID,
    *,
    name: str,
    action: dict[str, Any],
    cron: str | None = None,
    timezone: str | None = None,
    event_type: str | None = None,
    conditions: list[dict[str, Any]] | None = None,
    cooldown_seconds: int = 0,
    max_per_day: int = 10,
    enabled: bool = True,
    goal_id: uuid.UUID | None = None,
) -> tuple[Rule, Schedule | None]:
    """A schedule-triggered automation (``cron``) or an event rule (``event_type``)."""
    await _check_capacity(db, owner_id)
    _limits(cooldown_seconds, max_per_day)
    rule = Rule(
        owner_id=owner_id,
        name=_name(name),
        enabled=enabled,
        action=_action(action),
        conditions=_conditions(conditions or []),
        cooldown_seconds=cooldown_seconds,
        max_per_day=max_per_day,
        goal_id=goal_id,
    )
    schedule = None
    if cron is not None:
        if event_type is not None:
            raise AutomationError("Give either a schedule or an event type")
        tz = timezone or "UTC"
        schedule = Schedule(
            owner_id=owner_id,
            cron=" ".join(cron.split()),
            timezone=tz,
            enabled=enabled,
            next_run_at=next_run(cron, tz),
        )
        db.add(schedule)
        await db.flush()
        rule.event_type = SCHEDULE_FIRED
        rule.schedule_id = schedule.id
    else:
        if event_type is None or not re.match(EVENT_TYPE_PATTERN, event_type):
            raise AutomationError("Invalid event type")
        if event_type.startswith("simai.schedule."):
            raise AutomationError("Schedule events belong to scheduled automations")
        rule.event_type = event_type
    db.add(rule)
    await db.flush()
    return rule, schedule


async def get(db: AsyncSession, owner_id: uuid.UUID, rule_id: uuid.UUID) -> Rule:
    rule = (
        await db.execute(select(Rule).where(Rule.id == rule_id, Rule.owner_id == owner_id))
    ).scalar_one_or_none()
    if rule is None:
        raise AutomationNotFoundError(str(rule_id))
    return rule


async def schedule_of(db: AsyncSession, rule: Rule) -> Schedule | None:
    if rule.schedule_id is None:
        return None
    return await db.get(Schedule, rule.schedule_id)


async def update(
    db: AsyncSession,
    owner_id: uuid.UUID,
    rule_id: uuid.UUID,
    *,
    name: str | None = None,
    enabled: bool | None = None,
    action: dict[str, Any] | None = None,
    cron: str | None = None,
    timezone: str | None = None,
    cooldown_seconds: int | None = None,
    max_per_day: int | None = None,
) -> tuple[Rule, Schedule | None]:
    rule = await get(db, owner_id, rule_id)
    schedule = await schedule_of(db, rule)
    if name is not None:
        rule.name = _name(name)
    if action is not None:
        rule.action = _action(action)
    _limits(
        rule.cooldown_seconds if cooldown_seconds is None else cooldown_seconds,
        rule.max_per_day if max_per_day is None else max_per_day,
    )
    if cooldown_seconds is not None:
        rule.cooldown_seconds = cooldown_seconds
    if max_per_day is not None:
        rule.max_per_day = max_per_day
    if (cron is not None or timezone is not None) and schedule is None:
        raise AutomationError("This automation has no schedule")
    if schedule is not None:
        if cron is not None:
            schedule.cron = " ".join(cron.split())
        if timezone is not None:
            schedule.timezone = timezone
        if enabled is not None:
            schedule.enabled = enabled
        schedule.next_run_at = (
            next_run(schedule.cron, schedule.timezone) if schedule.enabled else None
        )
        schedule.updated_at = utcnow()
    if enabled is not None:
        rule.enabled = enabled
    rule.updated_at = utcnow()
    await db.flush()
    return rule, schedule


async def delete_rule(db: AsyncSession, owner_id: uuid.UUID, rule_id: uuid.UUID) -> None:
    rule = await get(db, owner_id, rule_id)
    schedule_id = rule.schedule_id
    await db.execute(delete(Rule).where(Rule.id == rule.id))
    if schedule_id is not None:
        await db.execute(delete(Schedule).where(Schedule.id == schedule_id))
    await db.flush()


async def list_rules(db: AsyncSession, owner_id: uuid.UUID) -> list[tuple[Rule, Schedule | None]]:
    rows = await db.execute(
        select(Rule, Schedule)
        .outerjoin(Schedule, Schedule.id == Rule.schedule_id)
        .where(Rule.owner_id == owner_id)
        .order_by(Rule.created_at)
    )
    return [(rule, schedule) for rule, schedule in rows.all()]


async def firings(
    db: AsyncSession, owner_id: uuid.UUID, rule_id: uuid.UUID, limit: int = 50
) -> list[RuleFiring]:
    await get(db, owner_id, rule_id)
    rows = await db.execute(
        select(RuleFiring)
        .where(RuleFiring.rule_id == rule_id)
        .order_by(RuleFiring.created_at.desc())
        .limit(limit)
    )
    return list(rows.scalars())


async def recent_events(db: AsyncSession, owner_id: uuid.UUID, limit: int = 50) -> list[Event]:
    rows = await db.execute(
        select(Event)
        .where(Event.owner_id == owner_id)
        .order_by(Event.created_at.desc())
        .limit(limit)
    )
    return list(rows.scalars())


async def add_goal_reminder(
    db: AsyncSession, owner_id: uuid.UUID, goal_id: uuid.UUID, title: str, locale: str
) -> Rule:
    text = GOAL_REMINDER.get(locale, GOAL_REMINDER["en"])
    rule, _ = await create(
        db,
        owner_id,
        name=text["name"].format(title=title)[:MAX_NAME],
        event_type="simai.goal.*",
        conditions=[{"path": "goal_id", "op": "eq", "value": str(goal_id)}],
        action={"kind": "notify", "title": text["title"], "body": "{{message}}"},
        goal_id=goal_id,
    )
    return rule


async def delete_goal_rules(db: AsyncSession, owner_id: uuid.UUID, goal_id: uuid.UUID) -> None:
    await db.execute(delete(Rule).where(Rule.owner_id == owner_id, Rule.goal_id == goal_id))


def rule_out(rule: Rule, schedule: Schedule | None) -> dict[str, Any]:
    return {
        "id": str(rule.id),
        "name": rule.name,
        "enabled": rule.enabled,
        "event_type": rule.event_type,
        "conditions": rule.conditions,
        "action": rule.action,
        "cooldown_seconds": rule.cooldown_seconds,
        "max_per_day": rule.max_per_day,
        "goal_id": str(rule.goal_id) if rule.goal_id else None,
        "last_fired_at": rule.last_fired_at.isoformat() if rule.last_fired_at else None,
        "schedule": None
        if schedule is None
        else {
            "id": str(schedule.id),
            "cron": schedule.cron,
            "timezone": schedule.timezone,
            "enabled": schedule.enabled,
            "next_run_at": schedule.next_run_at.isoformat() if schedule.next_run_at else None,
            "last_fired_at": schedule.last_fired_at.isoformat() if schedule.last_fired_at else None,
        },
        "created_at": rule.created_at.isoformat(),
    }


def firing_out(firing: RuleFiring) -> dict[str, Any]:
    return {
        "id": str(firing.id),
        "event_id": str(firing.event_id),
        "decision": firing.decision,
        "reason": firing.reason,
        "run_id": str(firing.run_id) if firing.run_id else None,
        "notification_id": str(firing.notification_id) if firing.notification_id else None,
        "created_at": firing.created_at.isoformat(),
    }


def event_out(event: Event) -> dict[str, Any]:
    return {
        "id": str(event.id),
        "type": event.type,
        "source": event.source,
        "subject_ref": event.subject_ref,
        "occurred_at": event.occurred_at.isoformat(),
        "processed_at": event.processed_at.isoformat() if event.processed_at else None,
    }
