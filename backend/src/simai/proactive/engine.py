"""Proactive engine: events → rules → actions, and the scheduler's sources (ADR-0014).

Event pipeline (all deterministic code):

    emit() ── events (UNIQUE owner, dedupe_key) ── job "event.process" (dedupe per event)
      → for each enabled rule of the owner matching the type:
         conditions → emergency stop → cooldown → daily limit → autonomy → budget → action
      → action: in-app notification, an automation run (tools narrowed by autonomy),
        or a coded workflow such as the daily briefing (a "workflow.run" job)

Processing one event is a single transaction: firings, notifications, runs and their
jobs commit together, so a crash mid-way never leaves half an action behind.
"""

import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from simai.audit import service as audit
from simai.auth import service as auth
from simai.context.engine import ContextEngine
from simai.core.classification import DataClass
from simai.core.clock import utcnow
from simai.core.cron import Cron, CronError
from simai.core.ids import uuid7
from simai.goals import service as goals
from simai.harness.engine import Harness
from simai.harness.models import Run
from simai.harness.state import RunSettingsFactory
from simai.jobs import queue as jobs
from simai.jobs.models import Job
from simai.llm import usage as usage_ledger
from simai.llm.types import ChatMessage
from simai.notify import service as notify
from simai.proactive import prompt as prompts
from simai.proactive.models import Event, Rule, RuleFiring, Schedule
from simai.proactive.rules import (
    AUTONOMY_TOOL_CATEGORIES,
    AgentRunAction,
    AnyAction,
    NotifyAction,
    WorkflowAction,
    conditions_match,
    parse_action,
    render,
    type_matches,
)
from simai.profile import service as profiles
from simai.profile.service import Autonomy
from simai.tools.registry import ToolRegistry

logger = logging.getLogger(__name__)

JOB_KIND = "event.process"
# Handled by simai.workflows (wired in simai.runtime); the payload holds ids only.
WORKFLOW_JOB_KIND = "workflow.run"
RUN_KIND = "proactive"
SCHEDULE_FIRED = "simai.schedule.fired"
GOAL_EVENT = "simai.goal.{kind}"
# Sources whose payload the platform produced itself; anything else is untrusted.
INTERNAL_SOURCES = frozenset({"scheduler", "user", "goals"})
SCHEDULE_BATCH = 50
GOAL_SCAN_SECONDS = 60.0
RESULT_CHARS = 4000
EVENT_RETENTION = timedelta(days=30)

GOAL_TEXT = {
    "tr": {"due_soon": "Son tarihe 24 saatten az kaldı.", "overdue": "Son tarih geçti."},
    "en": {"due_soon": "Due in less than 24 hours.", "overdue": "This goal is overdue."},
}


def _start_of_utc_day(now: datetime) -> datetime:
    return now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)


class Proactive:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        harness: Harness,
        registry: ToolRegistry,
        context: ContextEngine | None,
        run_settings: RunSettingsFactory,
        *,
        max_runs_per_day: int = 20,
        catchup_seconds: float = 3600.0,
        emergency_stop: Callable[[], bool] = lambda: False,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._sessionmaker = sessionmaker
        self.harness = harness
        self.registry = registry
        self.context = context
        self.run_settings = run_settings
        self.max_runs_per_day = max_runs_per_day
        self.catchup = timedelta(seconds=catchup_seconds)
        self._emergency_stop = emergency_stop
        self._clock = clock
        self._last_goal_scan = datetime.min.replace(tzinfo=UTC)

    # ----- events ----------------------------------------------------------------

    @staticmethod
    async def emit(
        db: AsyncSession,
        owner_id: uuid.UUID,
        *,
        type_: str,
        source: str,
        dedupe_key: str,
        payload: dict[str, Any],
        data_class: DataClass = DataClass.PERSONAL,
        subject_ref: str | None = None,
        occurred_at: datetime | None = None,
    ) -> uuid.UUID | None:
        """Store an event once; queue its processing. None if it was a duplicate."""
        now = utcnow()
        event_id = (
            await db.execute(
                insert(Event)
                .values(
                    id=uuid7(),
                    owner_id=owner_id,
                    type=type_,
                    schema_version=1,
                    occurred_at=occurred_at or now,
                    source=source,
                    dedupe_key=dedupe_key,
                    data_class=data_class,
                    subject_ref=subject_ref,
                    payload=payload,
                    created_at=now,
                )
                .on_conflict_do_nothing(constraint="uq_events_owner_id_dedupe_key")
                .returning(Event.id)
            )
        ).scalar_one_or_none()
        if event_id is not None:
            await jobs.enqueue(
                db,
                JOB_KIND,
                {"event_id": str(event_id)},
                owner_id=owner_id,
                dedupe_key=f"event:{event_id}",
            )
        return event_id

    async def handle_job(self, job: Job) -> None:
        await self.process_event(uuid.UUID(str(job.payload["event_id"])))

    async def process_event(self, event_id: uuid.UUID) -> None:
        async with self._sessionmaker() as db:
            event = (
                await db.execute(select(Event).where(Event.id == event_id).with_for_update())
            ).scalar_one_or_none()
            if event is None or event.processed_at is not None:
                return
            now = self._clock()
            rules = [
                rule
                for rule in (
                    await db.execute(
                        select(Rule)
                        .where(Rule.owner_id == event.owner_id, Rule.enabled.is_(True))
                        .order_by(Rule.created_at, Rule.id)
                        # Concurrent events see each other's firings (cooldown, limits).
                        .with_for_update()
                    )
                ).scalars()
                if type_matches(rule.event_type, event.type) and self._bound(rule, event)
            ]
            level = await profiles.autonomy(db, event.owner_id)
            fired = 0
            for rule in rules:
                if not conditions_match(rule.conditions, event.payload):
                    continue
                firing = await self._fire(db, rule, event, level, now)
                fired += firing.decision == "fired"
            event.processed_at = now
            await audit.record(
                db,
                action="event.processed",
                actor="system",
                owner_id=event.owner_id,
                target=f"event:{event.id}",
                details={"type": event.type, "rules_matched": len(rules), "fired": fired},
            )
            await db.commit()

    @staticmethod
    def _bound(rule: Rule, event: Event) -> bool:
        """A rule attached to a schedule only reacts to that schedule's events."""
        if rule.schedule_id is None:
            return True
        return event.subject_ref == f"schedule:{rule.schedule_id}"

    async def _fire(
        self, db: AsyncSession, rule: Rule, event: Event, level: Autonomy, now: datetime
    ) -> RuleFiring:
        exists = (
            await db.execute(
                select(RuleFiring).where(
                    RuleFiring.rule_id == rule.id, RuleFiring.event_id == event.id
                )
            )
        ).scalar_one_or_none()
        if exists is not None:
            return exists
        firing = RuleFiring(
            owner_id=rule.owner_id, rule_id=rule.id, event_id=event.id, decision="skipped"
        )
        try:
            action = parse_action(rule.action)
        except ValueError:
            firing.reason = "invalid_action"
        else:
            firing.reason = await self._gate(db, rule, action, level, now)
            if firing.reason == "ok":
                firing.decision = "fired"
                rule.last_fired_at = now
                if isinstance(action, NotifyAction):
                    firing.notification_id = await self._notify(db, rule, event, action, now)
                elif isinstance(action, WorkflowAction):
                    await self._start_workflow(db, rule, event, action)
                else:
                    firing.run_id = await self._start_run(db, rule, event, action, level)
        db.add(firing)
        await db.flush()
        await audit.record(
            db,
            action=f"rule.{firing.decision}",
            actor="system",
            owner_id=rule.owner_id,
            target=f"rule:{rule.id}",
            run_id=firing.run_id,
            details={"event_id": str(event.id), "reason": firing.reason},
        )
        return firing

    async def _gate(
        self,
        db: AsyncSession,
        rule: Rule,
        action: AnyAction,
        level: Autonomy,
        now: datetime,
    ) -> str:
        """Deterministic checks, in order. Returns "ok" or the reason to skip."""
        if self._emergency_stop():
            return "emergency_stop"
        if (
            rule.last_fired_at is not None
            and rule.cooldown_seconds > 0
            and now - rule.last_fired_at < timedelta(seconds=rule.cooldown_seconds)
        ):
            return "cooldown"
        fired_today = (
            await db.execute(
                select(func.count()).where(
                    RuleFiring.rule_id == rule.id,
                    RuleFiring.decision == "fired",
                    RuleFiring.created_at > now - timedelta(days=1),
                )
            )
        ).scalar_one()
        if fired_today >= rule.max_per_day:
            return "rate_limited"
        if level == Autonomy.PASSIVE:
            return "autonomy"
        if isinstance(action, AgentRunAction | WorkflowAction):  # both call a model
            settings = self.run_settings(None)
            spent = await usage_ledger.spent_since(db, rule.owner_id, _start_of_utc_day(now))
            if spent >= settings.budgets.daily_limit_usd:
                return "budget"
            runs_today = await self.harness.count_runs(
                db, rule.owner_id, kind=RUN_KIND, since=now - timedelta(days=1)
            )
            if runs_today >= self.max_runs_per_day:
                return "budget"
        return "ok"

    async def _notify(
        self, db: AsyncSession, rule: Rule, event: Event, action: NotifyAction, now: datetime
    ) -> uuid.UUID:
        delivery = await notify.create(
            db,
            rule.owner_id,
            kind="automation",
            title=render(action.title, event.payload),
            body=render(action.body, event.payload),
            priority=notify.Priority(action.priority),
            source={"rule_id": str(rule.id), "event_id": str(event.id)},
            dedupe_key=f"rule:{rule.id}:event:{event.id}",
            now=now,
        )
        return delivery.notification.id

    @staticmethod
    async def _start_workflow(
        db: AsyncSession, rule: Rule, event: Event, action: WorkflowAction
    ) -> None:
        """Hand over to the workflow's job handler (registered by the composition root)."""
        await jobs.enqueue(
            db,
            WORKFLOW_JOB_KIND,
            {
                "workflow": action.workflow,
                "owner_id": str(rule.owner_id),
                "rule_id": str(rule.id),
                "event_id": str(event.id),
                "occurred_at": event.occurred_at.isoformat(),
                "title": action.title or rule.name,
                "params": action.params,
            },
            owner_id=rule.owner_id,
            dedupe_key=f"workflow:rule:{rule.id}:event:{event.id}",
        )

    def allowed_tools(self, level: Autonomy) -> list[str]:
        categories = AUTONOMY_TOOL_CATEGORIES[level]
        return [tool.name for tool in self.registry.all() if tool.category in categories]

    async def _start_run(
        self,
        db: AsyncSession,
        rule: Rule,
        event: Event,
        action: AgentRunAction,
        level: Autonomy,
    ) -> uuid.UUID:
        user = await auth.get_user(db, rule.owner_id)
        profile = await profiles.get(db, rule.owner_id)
        locale = user.locale if user else "tr"
        timezone = user.timezone if user else "UTC"
        settings = self.run_settings(profile.chat_model if profile else None)
        await self.registry.sync(db)
        untrusted = event.source not in INTERNAL_SOURCES
        text = prompts.instruction(
            name=rule.name,
            prompt=action.prompt,
            event_type=event.type,
            occurred_at=event.occurred_at.isoformat(timespec="minutes"),
            payload=event.payload,
            untrusted=untrusted,
        )
        built = None
        if self.context is not None:
            built = await self.context.build_chat(
                db, rule.owner_id, action.prompt, ceiling=settings.ceiling
            )
        event_class = DataClass(event.data_class)
        data_class = max(
            DataClass.PERSONAL,
            event_class,
            built.data_class if built is not None else DataClass.PUBLIC,
            key=lambda d: d.rank,
        )
        run = await self.harness.create_run(
            db,
            owner_id=rule.owner_id,
            kind=RUN_KIND,
            trigger_ref=f"rule:{rule.id}",
            system=prompts.system_prompt(
                assistant_name=profile.assistant_name if profile else profiles.DEFAULT_NAME,
                locale=locale,
                timezone=timezone,
            ),
            messages=[ChatMessage.user_text(text)],
            route=settings.route,
            data_class=data_class,
            timezone=timezone,
            budgets=settings.budgets,
            context=built.block if built is not None and built.items else None,
            tools=self.allowed_tools(level),
            actor="system",
            tainted=untrusted,
        )
        if self.context is not None and built is not None:
            await self.context.save_snapshot(db, rule.owner_id, run.id, built)
        await self.harness.enqueue(db, run, "start")
        return run.id

    # ----- run hooks -------------------------------------------------------------

    async def on_run_finished(
        self, db: AsyncSession, run: Run, text: str, outcome: str
    ) -> dict[str, Any]:
        """Deliver an automation's result (or failure) as a notification."""
        rule = await self._rule_for_run(db, run)
        name = rule.name if rule is not None else "Automation"
        title = name
        if rule is not None:
            try:
                action = parse_action(rule.action)
                if isinstance(action, AgentRunAction) and action.title:
                    title = action.title
            except ValueError:
                pass
        ok = outcome == "ok"
        body = text if ok and text else (run.error or {}).get("message", "") or outcome
        await notify.create(
            db,
            run.owner_id,
            kind="automation.result" if ok else "automation.failed",
            title=title,
            body=body[:RESULT_CHARS],
            priority=notify.Priority.NORMAL,
            source={"run_id": str(run.id), "rule_id": str(rule.id) if rule else None},
            dedupe_key=f"run:{run.id}:finished",
        )
        return {}

    async def on_run_paused(self, db: AsyncSession, run: Run, pending: int) -> None:
        """An automation waits for approval: tell the owner (nobody is watching live)."""
        rule = await self._rule_for_run(db, run)
        await notify.create(
            db,
            run.owner_id,
            kind="approval.needed",
            title=rule.name if rule is not None else "Automation",
            body=str(pending),
            priority=notify.Priority.HIGH,
            source={"run_id": str(run.id), "rule_id": str(rule.id) if rule else None},
            link="/notifications",
            group_key=f"approvals:{run.id}",
        )

    @staticmethod
    async def _rule_for_run(db: AsyncSession, run: Run) -> Rule | None:
        if not run.trigger_ref.startswith("rule:"):
            return None
        try:
            rule_id = uuid.UUID(run.trigger_ref.removeprefix("rule:"))
        except ValueError:
            return None
        return await db.get(Rule, rule_id)

    @staticmethod
    async def purge(db: AsyncSession, *, older_than: timedelta = EVENT_RETENTION) -> int:
        """Retention: processed events (and their firings, by cascade) after 30 days."""
        result = await db.execute(
            delete(Event)
            .where(Event.processed_at.is_not(None), Event.created_at < utcnow() - older_than)
            .returning(Event.id)
        )
        return len(result.all())

    # ----- scheduler sources -----------------------------------------------------

    async def tick(self) -> None:
        """One scheduler pass (only the leader runs it)."""
        await self.fire_schedules()
        now = self._clock()
        if (now - self._last_goal_scan).total_seconds() >= GOAL_SCAN_SECONDS:
            self._last_goal_scan = now
            await self.scan_goals()

    async def fire_schedules(self) -> int:
        """Emit events for due schedules. Missed runs: only the latest within the grace window."""
        now = self._clock()
        fired = 0
        async with self._sessionmaker() as db:
            due = list(
                (
                    await db.execute(
                        select(Schedule)
                        .where(Schedule.enabled.is_(True), Schedule.next_run_at <= now)
                        .order_by(Schedule.next_run_at)
                        .limit(SCHEDULE_BATCH)
                        .with_for_update(skip_locked=True)
                    )
                ).scalars()
            )
            for schedule in due:
                fired += await self._fire_schedule(db, schedule, now)
            await db.commit()
        return fired

    async def _fire_schedule(self, db: AsyncSession, schedule: Schedule, now: datetime) -> int:
        try:
            cron = Cron.parse(schedule.cron)
            due = schedule.next_run_at or now
            horizon = now - self.catchup
            # Latest occurrence after the due one (several were missed), within the window.
            latest = cron.latest_at_or_before(now, schedule.timezone, since=max(due, horizon))
            occurrence = latest or (due if due >= horizon else None)
            schedule.next_run_at = cron.next_after(now, schedule.timezone)
        except CronError:
            logger.warning("schedule_invalid", extra={"schedule_id": str(schedule.id)})
            schedule.enabled = False
            schedule.next_run_at = None
            return 0
        if occurrence is None:
            # Missed by more than the grace window (e.g. long downtime): skip it.
            await audit.record(
                db,
                action="schedule.missed",
                actor="system",
                owner_id=schedule.owner_id,
                target=f"schedule:{schedule.id}",
                details={},
            )
            return 0
        schedule.last_fired_at = now
        await self.emit(
            db,
            schedule.owner_id,
            type_=SCHEDULE_FIRED,
            source="scheduler",
            dedupe_key=f"schedule:{schedule.id}:{occurrence.isoformat()}",
            payload={"schedule_id": str(schedule.id), "scheduled_for": occurrence.isoformat()},
            subject_ref=f"schedule:{schedule.id}",
            occurred_at=occurrence,
        )
        return 1

    async def run_now(self, db: AsyncSession, schedule: Schedule) -> uuid.UUID | None:
        """Manual trigger from the UI ("run now")."""
        return await self.emit(
            db,
            schedule.owner_id,
            type_=SCHEDULE_FIRED,
            source="user",
            dedupe_key=f"schedule:{schedule.id}:manual:{uuid7()}",
            payload={"schedule_id": str(schedule.id), "manual": True},
            subject_ref=f"schedule:{schedule.id}",
        )

    async def scan_goals(self) -> int:
        """Emit due-soon / overdue events (each once per due date, by dedupe key)."""
        now = self._clock()
        emitted = 0
        async with self._sessionmaker() as db:
            locales: dict[uuid.UUID, str] = {}
            for signal in await goals.deadline_signals(db, now):
                goal = signal.goal
                if goal.owner_id not in locales:
                    user = await auth.get_user(db, goal.owner_id)
                    locales[goal.owner_id] = user.locale if user else "tr"
                due = goal.due_at.isoformat() if goal.due_at else ""
                text = GOAL_TEXT.get(locales[goal.owner_id], GOAL_TEXT["en"])[signal.kind]
                if await self.emit(
                    db,
                    goal.owner_id,
                    type_=GOAL_EVENT.format(kind=signal.kind),
                    source="goals",
                    dedupe_key=f"goal:{goal.id}:{signal.kind}:{due}",
                    payload={
                        "goal_id": str(goal.id),
                        "title": goal.title,
                        "due_at": due,
                        "kind": signal.kind,
                        "message": text,
                    },
                    subject_ref=f"goal:{goal.id}",
                ):
                    emitted += 1
            await db.commit()
        return emitted
