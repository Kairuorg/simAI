"""Automations (schedule or event rules), goals, notifications and autonomy settings."""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Response, status
from pydantic import BaseModel, Field

from simai.api.deps import DbDep, RuntimeDep, SessionDep, api_error
from simai.audit import service as audit
from simai.goals import service as goals
from simai.notify import service as notify
from simai.proactive import service as automations
from simai.profile import service as profiles
from simai.runtime import Runtime

router = APIRouter(prefix="/api", tags=["proactive"])


# ----- automations -------------------------------------------------------------------


class AutomationIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    action: dict[str, Any]
    cron: str | None = Field(default=None, max_length=120)
    timezone: str | None = Field(default=None, max_length=64)
    event_type: str | None = Field(default=None, max_length=96)
    conditions: list[dict[str, Any]] = Field(default_factory=list[dict[str, Any]])
    cooldown_seconds: int = 0
    max_per_day: int = 10
    enabled: bool = True


class AutomationPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    action: dict[str, Any] | None = None
    cron: str | None = Field(default=None, max_length=120)
    timezone: str | None = Field(default=None, max_length=64)
    cooldown_seconds: int | None = None
    max_per_day: int | None = None
    enabled: bool | None = None


def _check_workflow(runtime: Runtime, action: dict[str, Any] | None) -> None:
    """Workflow params are owned by the workflows module: validate them there."""
    if not action or action.get("kind") != "workflow":
        return
    try:
        runtime.workflows.validate_params(str(action.get("workflow")), action.get("params"))
    except ValueError as exc:
        raise api_error(422, "invalid_input", "Invalid workflow parameters") from exc


def _automation_error(exc: Exception) -> Exception:
    if isinstance(exc, automations.AutomationNotFoundError):
        return api_error(404, "not_found", "Automation not found")
    if isinstance(exc, automations.AutomationError):
        return api_error(422, "invalid_input", str(exc))
    return exc


@router.get("/automations")
async def list_automations(current: SessionDep, db: DbDep) -> list[dict[str, Any]]:
    rows = await automations.list_rules(db, current.user.id)
    return [automations.rule_out(rule, schedule) for rule, schedule in rows]


@router.post("/automations", status_code=status.HTTP_201_CREATED)
async def create_automation(
    body: AutomationIn, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    _check_workflow(runtime, body.action)
    try:
        rule, schedule = await automations.create(
            db,
            current.user.id,
            name=body.name,
            action=body.action,
            cron=body.cron,
            timezone=body.timezone or (current.user.timezone if body.cron else None),
            event_type=body.event_type,
            conditions=body.conditions,
            cooldown_seconds=body.cooldown_seconds,
            max_per_day=body.max_per_day,
            enabled=body.enabled,
        )
    except Exception as exc:
        raise _automation_error(exc) from exc
    await audit.record(
        db,
        action="automation.created",
        actor="user",
        owner_id=current.user.id,
        target=f"rule:{rule.id}",
        details={"action": rule.action["kind"], "event_type": rule.event_type},
    )
    await db.commit()
    return automations.rule_out(rule, schedule)


@router.patch("/automations/{rule_id}")
async def update_automation(
    rule_id: uuid.UUID, body: AutomationPatch, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    _check_workflow(runtime, body.action)
    try:
        rule, schedule = await automations.update(
            db, current.user.id, rule_id, **body.model_dump(exclude_unset=True)
        )
    except Exception as exc:
        raise _automation_error(exc) from exc
    await audit.record(
        db,
        action="automation.updated",
        actor="user",
        owner_id=current.user.id,
        target=f"rule:{rule.id}",
        details={"fields": sorted(body.model_dump(exclude_unset=True))},
    )
    await db.commit()
    return automations.rule_out(rule, schedule)


@router.delete("/automations/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_automation(rule_id: uuid.UUID, current: SessionDep, db: DbDep) -> Response:
    try:
        await automations.delete_rule(db, current.user.id, rule_id)
    except Exception as exc:
        raise _automation_error(exc) from exc
    await audit.record(
        db,
        action="automation.deleted",
        actor="user",
        owner_id=current.user.id,
        target=f"rule:{rule_id}",
    )
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/automations/{rule_id}/run", status_code=status.HTTP_202_ACCEPTED)
async def run_automation_now(
    rule_id: uuid.UUID, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    try:
        rule = await automations.get(db, current.user.id, rule_id)
    except Exception as exc:
        raise _automation_error(exc) from exc
    schedule = await automations.schedule_of(db, rule)
    if schedule is None:
        raise api_error(409, "not_scheduled", "Only scheduled automations can be run manually")
    if not rule.enabled:
        raise api_error(409, "disabled", "Enable the automation first")
    event_id = await runtime.proactive.run_now(db, schedule)
    await db.commit()
    return {"event_id": str(event_id)}


@router.get("/automations/{rule_id}/firings")
async def automation_firings(
    rule_id: uuid.UUID, current: SessionDep, db: DbDep
) -> list[dict[str, Any]]:
    try:
        rows = await automations.firings(db, current.user.id, rule_id)
    except Exception as exc:
        raise _automation_error(exc) from exc
    return [automations.firing_out(f) for f in rows]


@router.get("/events")
async def recent_events(current: SessionDep, db: DbDep) -> list[dict[str, Any]]:
    return [automations.event_out(e) for e in await automations.recent_events(db, current.user.id)]


# ----- goals -------------------------------------------------------------------------


class GoalIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4000)
    due_at: datetime | None = None
    remind: bool = True


class GoalPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    due_at: datetime | None = None
    clear_due: bool = False
    progress: int | None = Field(default=None, ge=0, le=100)
    status: Literal["active", "done", "archived"] | None = None


def _goal_error(exc: Exception) -> Exception:
    if isinstance(exc, goals.GoalNotFoundError):
        return api_error(404, "not_found", "Goal not found")
    if isinstance(exc, goals.GoalError):
        return api_error(422, "invalid_input", str(exc))
    return exc


@router.get("/goals")
async def list_goals(
    current: SessionDep,
    db: DbDep,
    status_filter: Annotated[
        Literal["active", "done", "archived"] | None, Query(alias="status")
    ] = None,
) -> list[dict[str, Any]]:
    rows = await goals.list_for_owner(db, current.user.id, status=status_filter)
    return [goals.goal_out(g) for g in rows]


@router.post("/goals", status_code=status.HTTP_201_CREATED)
async def create_goal(body: GoalIn, current: SessionDep, db: DbDep) -> dict[str, Any]:
    try:
        goal = await goals.create(
            db, current.user.id, title=body.title, description=body.description, due_at=body.due_at
        )
    except Exception as exc:
        raise _goal_error(exc) from exc
    if body.remind and goal.due_at is not None:
        await automations.add_goal_reminder(
            db, current.user.id, goal.id, goal.title, current.user.locale
        )
    await audit.record(
        db, action="goal.created", actor="user", owner_id=current.user.id, target=f"goal:{goal.id}"
    )
    await db.commit()
    return goals.goal_out(goal)


@router.patch("/goals/{goal_id}")
async def update_goal(
    goal_id: uuid.UUID, body: GoalPatch, current: SessionDep, db: DbDep
) -> dict[str, Any]:
    try:
        goal = await goals.update(
            db, current.user.id, goal_id, **body.model_dump(exclude_unset=True)
        )
    except Exception as exc:
        raise _goal_error(exc) from exc
    await audit.record(
        db,
        action="goal.updated",
        actor="user",
        owner_id=current.user.id,
        target=f"goal:{goal.id}",
        details={"fields": sorted(body.model_dump(exclude_unset=True))},
    )
    await db.commit()
    return goals.goal_out(goal)


@router.delete("/goals/{goal_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_goal(goal_id: uuid.UUID, current: SessionDep, db: DbDep) -> Response:
    try:
        await goals.delete(db, current.user.id, goal_id)
    except Exception as exc:
        raise _goal_error(exc) from exc
    await automations.delete_goal_rules(db, current.user.id, goal_id)
    await audit.record(
        db, action="goal.deleted", actor="user", owner_id=current.user.id, target=f"goal:{goal_id}"
    )
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ----- notifications -----------------------------------------------------------------


@router.get("/notifications")
async def list_notifications(
    current: SessionDep,
    db: DbDep,
    unread: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:
    rows = await notify.list_for_owner(db, current.user.id, unread_only=unread, limit=limit)
    return {
        "unread": await notify.unread_count(db, current.user.id),
        "items": [notify.notification_out(n) for n in rows],
    }


@router.get("/notifications/unread-count")
async def unread_notifications(current: SessionDep, db: DbDep) -> dict[str, int]:
    return {"unread": await notify.unread_count(db, current.user.id)}


@router.post("/notifications/{notification_id}/read", status_code=status.HTTP_204_NO_CONTENT)
async def read_notification(notification_id: uuid.UUID, current: SessionDep, db: DbDep) -> Response:
    if not await notify.mark_read(db, current.user.id, notification_id):
        raise api_error(404, "not_found", "Notification not found")
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/notifications/read-all")
async def read_all_notifications(current: SessionDep, db: DbDep) -> dict[str, int]:
    count = await notify.mark_all_read(db, current.user.id)
    await db.commit()
    return {"marked": count}


@router.delete("/notifications/{notification_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_notification(
    notification_id: uuid.UUID, current: SessionDep, db: DbDep
) -> Response:
    if not await notify.delete_one(db, current.user.id, notification_id):
        raise api_error(404, "not_found", "Notification not found")
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ----- autonomy and quiet hours --------------------------------------------------------


class ProactiveSettings(BaseModel):
    autonomy_level: profiles.Autonomy
    quiet_hours_start: str | None = Field(default=None, max_length=5)
    quiet_hours_end: str | None = Field(default=None, max_length=5)


@router.get("/proactive/settings")
async def get_proactive_settings(current: SessionDep, db: DbDep) -> ProactiveSettings:
    profile = await profiles.get(db, current.user.id)
    return ProactiveSettings(
        autonomy_level=await profiles.autonomy(db, current.user.id),
        quiet_hours_start=profile.quiet_hours_start if profile else None,
        quiet_hours_end=profile.quiet_hours_end if profile else None,
    )


@router.put("/proactive/settings")
async def put_proactive_settings(
    body: ProactiveSettings, current: SessionDep, db: DbDep
) -> ProactiveSettings:
    try:
        profile = await profiles.save_proactive(
            db,
            current.user.id,
            autonomy_level=body.autonomy_level,
            quiet_hours_start=body.quiet_hours_start,
            quiet_hours_end=body.quiet_hours_end,
        )
    except profiles.InvalidProfileError as exc:
        raise api_error(422, "invalid_input", str(exc)) from exc
    await audit.record(
        db,
        action="proactive.settings_updated",
        actor="user",
        owner_id=current.user.id,
        details={
            "autonomy_level": profile.autonomy_level,
            "quiet_hours": [profile.quiet_hours_start, profile.quiet_hours_end],
        },
    )
    await db.commit()
    return ProactiveSettings(
        autonomy_level=profiles.Autonomy(profile.autonomy_level),
        quiet_hours_start=profile.quiet_hours_start,
        quiet_hours_end=profile.quiet_hours_end,
    )
