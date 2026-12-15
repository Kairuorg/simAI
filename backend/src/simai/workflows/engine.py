"""Workflow engine (Phase 6): code-defined workflows run as persisted state machines.

A workflow is a fixed sequence of steps written in code (no user DSL):

- ``Collect``: deterministic data gathering that may use the network. It runs in its own
  job, outside any transaction; the result is merged into the record afterwards.
- ``Condition``: a predicate over the collected data; false ends the workflow (or jumps).
- ``Approval``: waits for the owner (notification + review page). The owner may pick a
  subset of the offered items. Expires after a while.
- ``ModelStep``: a tool-less model run through the harness; the answer is validated by
  code and stored, or rejected with a reason (later steps fall back).
- ``Act``: a deterministic action inside the transaction (notify, store drafts).

State lives in ``workflow_runs`` (``step`` index, ``status``, ``data``, ``history``).
Every transition happens with the record locked, so a retried job, a duplicate
completion hook or a double click on "approve" changes nothing. Steps that need no
network run inline in the same transaction as the step before them, which keeps the
audit trail in order and saves job round trips.
"""

import logging
import uuid
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from simai.audit import service as audit
from simai.auth import service as auth
from simai.context.engine import ContextEngine
from simai.core.classification import DataClass
from simai.core.clock import utcnow
from simai.harness.engine import Harness
from simai.harness.models import Run
from simai.harness.state import RunSettingsFactory
from simai.jobs import queue as jobs
from simai.jobs.models import Job
from simai.llm.types import ChatMessage, Reasoning
from simai.notify import service as notify
from simai.profile import service as profiles
from simai.stream import service as stream
from simai.stream.schema_v1 import (
    ApprovalRequested,
    ApprovalResolved,
    TaskCompleted,
    TaskCreated,
    TaskFailed,
    TaskStarted,
)
from simai.workflows.models import WorkflowRun

logger = logging.getLogger(__name__)

START_JOB = "workflow.run"
STEP_JOB = "workflow.step"
END = "end"
RETENTION = timedelta(days=30)
HISTORY_LIMIT = 50


class Status:
    RUNNING = "running"
    AWAITING_MODEL = "awaiting_model"
    AWAITING_APPROVAL = "awaiting_approval"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"
    FAILED = "failed"


FINISHED = (Status.COMPLETED, Status.CANCELLED, Status.EXPIRED, Status.FAILED)


class WorkflowError(Exception):
    """A request the workflow cannot accept (wrong state, expired, bad selection)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


# ----- step definitions ------------------------------------------------------------


@dataclass(frozen=True)
class StepEnv:
    """What a step sees: the record's state (a copy) and who it runs for."""

    owner_id: uuid.UUID
    record_id: uuid.UUID
    data: dict[str, Any]
    params: dict[str, Any]
    locale: str
    timezone: str
    now: datetime

    def step(self, name: str) -> dict[str, Any]:
        """Stored outcome of an earlier step (empty if it did not run)."""
        steps: dict[str, Any] = self.data.get("steps", {})
        return steps.get(name, {})


@dataclass(frozen=True)
class Collected:
    data: dict[str, Any]
    # Audit entries written when the data is stored: (action, details). Counts only.
    audit: list[tuple[str, dict[str, Any]]] = field(
        default_factory=list[tuple[str, dict[str, Any]]]
    )


@dataclass(frozen=True)
class Collect:
    name: str
    fn: Callable[[StepEnv], Awaitable[Collected]]


@dataclass(frozen=True)
class Condition:
    name: str
    predicate: Callable[[StepEnv], bool]
    otherwise: str = END  # a later step's name, or END


@dataclass(frozen=True)
class ApprovalRequest:
    title: str
    body: str
    items: list[dict[str, str]]  # {"ref": ..., "label": ...}; the owner selects refs
    link: str


@dataclass(frozen=True)
class Approval:
    name: str
    # None skips the step (e.g. the workflow's params turned review off).
    request: Callable[[StepEnv], ApprovalRequest | None]
    expires: timedelta = timedelta(hours=48)


@dataclass(frozen=True)
class ModelCall:
    system: Callable[[str], str]  # assistant name → system prompt
    text: str
    tainted: bool
    max_tokens: int
    reasoning: Reasoning = "off"
    context_query: str | None = None  # memory retrieval for preferences, if any


@dataclass(frozen=True)
class ModelStep:
    name: str
    run_kind: str
    # None: nothing to ask the model; the step is recorded as "nothing".
    build: Callable[[StepEnv], ModelCall | None]
    # Model text → (accepted output as JSON-able data, or None; reason).
    accept: Callable[[str, StepEnv], tuple[dict[str, Any] | None, str]]
    min_data_class: DataClass = DataClass.PERSONAL


@dataclass(frozen=True)
class Act:
    name: str
    # Runs inside the transaction; may set ``record.result``. Returns a data patch.
    fn: Callable[[AsyncSession, StepEnv, WorkflowRun], Awaitable[dict[str, Any] | None]]


Step = Collect | Condition | Approval | ModelStep | Act
# Called when a workflow is cancelled or expires (e.g. to release reserved items).
CloseHook = Callable[[AsyncSession, StepEnv, WorkflowRun], Awaitable[None]]


@dataclass(frozen=True)
class WorkflowDefinition:
    name: str
    version: int
    steps: tuple[Step, ...]
    params: type[BaseModel]
    on_closed: CloseHook | None = None

    def __post_init__(self) -> None:
        names = [s.name for s in self.steps]
        if len(set(names)) != len(names):
            raise ValueError(f"duplicate step names in {self.name}")
        for index, step in enumerate(self.steps):
            if isinstance(step, Condition) and step.otherwise != END:
                target = names.index(step.otherwise)  # ValueError if unknown
                if target <= index:
                    raise ValueError("conditions may only jump forward")

    def index(self, name: str) -> int:
        return [s.name for s in self.steps].index(name)


# ----- the engine ------------------------------------------------------------------


def _patched(record: WorkflowRun, patch: dict[str, Any]) -> None:
    record.data = {**record.data, **patch}  # reassign: JSONB change tracking


def _step_outcome(record: WorkflowRun, name: str, outcome: dict[str, Any]) -> None:
    steps = {**record.data.get("steps", {}), name: outcome}
    _patched(record, {"steps": steps})


class WorkflowEngine:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        harness: Harness,
        context: ContextEngine | None,
        run_settings: RunSettingsFactory,
        definitions: Iterable[WorkflowDefinition],
        *,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._sessionmaker = sessionmaker
        self.harness = harness
        self.context = context
        self.run_settings = run_settings
        self.definitions = {d.name: d for d in definitions}
        self._clock = clock

    @property
    def run_kinds(self) -> set[str]:
        return {
            s.run_kind
            for d in self.definitions.values()
            for s in d.steps
            if isinstance(s, ModelStep)
        }

    def validate_params(self, workflow: str, params: dict[str, Any] | None) -> dict[str, Any]:
        """Params as the workflow will use them; raises ValueError when invalid."""
        definition = self.definitions.get(workflow)
        if definition is None:
            raise ValueError(f"unknown workflow {workflow}")
        try:
            return definition.params.model_validate(params or {}).model_dump(mode="json")
        except ValidationError as exc:
            raise ValueError(str(exc)) from exc

    # ----- entry points (jobs) -------------------------------------------------------

    async def handle_start(self, job: Job) -> None:
        """``workflow.run``: create the record (once per rule + event) and drive it."""
        payload = job.payload
        definition = self.definitions.get(str(payload.get("workflow")))
        if definition is None:
            logger.warning("unknown_workflow", extra={"workflow": payload.get("workflow")})
            return
        owner_id = uuid.UUID(str(payload["owner_id"]))
        dedupe_key = f"rule:{payload.get('rule_id')}:event:{payload.get('event_id')}"
        try:
            params = self.validate_params(definition.name, payload.get("params"))
        except ValueError:
            logger.warning("invalid_workflow_params", extra={"workflow": definition.name})
            return
        async with self._sessionmaker() as db:
            user = await auth.get_user(db, owner_id)
            if user is None:
                return
            now = self._clock()
            data: dict[str, Any] = {
                "locale": user.locale,
                "timezone": user.timezone,
                "params": params,
                "trigger": {
                    "rule_id": payload.get("rule_id"),
                    "event_id": payload.get("event_id"),
                    "occurred_at": str(payload.get("occurred_at") or now.isoformat()),
                    "title": str(payload.get("title") or "")[:200] or None,
                },
                "steps": {},
            }
            record_id = (
                await db.execute(
                    insert(WorkflowRun)
                    .values(
                        owner_id=owner_id,
                        workflow=definition.name,
                        version=definition.version,
                        dedupe_key=dedupe_key,
                        status=Status.RUNNING,
                        step=0,
                        data=data,
                        result={},
                        history=[],
                        created_at=now,
                    )
                    .on_conflict_do_nothing(constraint="uq_workflow_runs_owner_id_dedupe_key")
                    .returning(WorkflowRun.id)
                )
            ).scalar_one_or_none()
            if record_id is None:
                return  # a retried job: the workflow already started
            record = await db.get(WorkflowRun, record_id)
            if record is None:  # pragma: no cover - just inserted
                return
            await audit.record(
                db,
                action="workflow.started",
                actor="system",
                owner_id=owner_id,
                target=f"workflow:{record.id}",
                details={"workflow": definition.name, "version": definition.version},
            )
            task_id = str(record.id)
            await stream.publish(
                db,
                owner_id,
                TaskCreated(
                    task_id=task_id, kind="workflow", origin="system", title=record.workflow
                ),
            )
            await stream.publish(db, owner_id, TaskStarted(task_id=task_id, kind="workflow"))
            await self._drive(db, record, definition)
            await db.commit()

    async def handle_step(self, job: Job) -> None:
        """``workflow.step``: run a Collect step (network I/O outside the transaction)."""
        record_id = uuid.UUID(str(job.payload["workflow_run_id"]))
        index = int(job.payload["step"])
        async with self._sessionmaker() as db:
            record = await db.get(WorkflowRun, record_id)
            if record is None or record.status != Status.RUNNING or record.step != index:
                return
            definition = self.definitions.get(record.workflow)
            if definition is None:
                return
            step = definition.steps[index]
            if not isinstance(step, Collect):  # pragma: no cover - only collects are queued
                return
            env = self._env(record)
        collected = await step.fn(env)
        async with self._sessionmaker() as db:
            record = await self._locked(db, record_id)
            if record is None or record.status != Status.RUNNING or record.step != index:
                return  # another worker finished this step
            _patched(record, collected.data)
            for action, details in collected.audit:
                await audit.record(
                    db,
                    action=action,
                    actor="system",
                    owner_id=record.owner_id,
                    target=f"workflow:{record.id}",
                    details=details,
                )
            self._history(record, step.name, "collected")
            record.step = index + 1
            await self._drive(db, record, definition)
            await db.commit()

    async def on_run_finished(
        self, db: AsyncSession, run: Run, text: str, outcome: str
    ) -> dict[str, Any]:
        """Harness completion hook for every ModelStep's run kind."""
        record = (
            await db.execute(
                select(WorkflowRun).where(WorkflowRun.run_id == run.id).with_for_update()
            )
        ).scalar_one_or_none()
        if record is None or record.status != Status.AWAITING_MODEL:
            return {}
        definition = self.definitions.get(record.workflow)
        if definition is None:
            return {}
        step = definition.steps[record.step]
        if not isinstance(step, ModelStep):  # pragma: no cover - state and step agree
            return {}
        if outcome != "ok":
            output, reason = None, f"run_{outcome}"
        else:
            try:
                output, reason = step.accept(text, self._env(record))
            except Exception:
                logger.exception("workflow_accept_failed", extra={"workflow": record.workflow})
                output, reason = None, "validator_error"
        _step_outcome(
            record, step.name, {"output": output, "reason": reason, "run_id": str(run.id)}
        )
        self._history(record, step.name, reason)
        record.status = Status.RUNNING
        record.step += 1
        await self._drive(db, record, definition)
        return {}

    # ----- owner decisions -----------------------------------------------------------

    async def decide(
        self,
        db: AsyncSession,
        owner_id: uuid.UUID,
        record_id: uuid.UUID,
        *,
        approve: bool,
        selected: list[str],
    ) -> WorkflowRun:
        """Approve (with a selection) or reject a waiting approval step. Single use."""
        record = await self._locked(db, record_id)
        if record is None or record.owner_id != owner_id:
            raise WorkflowError("not_found")
        if record.status != Status.AWAITING_APPROVAL:
            raise WorkflowError("not_awaiting_approval")
        definition = self.definitions.get(record.workflow)
        if definition is None:
            raise WorkflowError("unknown_workflow")
        step = definition.steps[record.step]
        if not isinstance(step, Approval):  # pragma: no cover - state and step agree
            raise WorkflowError("not_awaiting_approval")
        if record.expires_at is not None and record.expires_at <= self._clock():
            await self._close(db, record, definition, Status.EXPIRED, "approval_expired")
            raise WorkflowError("expired")
        offered = {item["ref"] for item in record.data["steps"][step.name].get("items", [])}
        chosen = list(dict.fromkeys(selected))
        if approve and (not chosen or not set(chosen) <= offered):
            raise WorkflowError("invalid_selection")
        outcome = {**record.data["steps"][step.name], "approved": approve}
        outcome["selected"] = chosen if approve else []
        _step_outcome(record, step.name, outcome)
        record.expires_at = None
        await stream.publish(
            db,
            owner_id,
            ApprovalResolved(
                workflow_run_id=str(record.id), resolution="approved" if approve else "rejected"
            ),
        )
        await audit.record(
            db,
            action="workflow.approval_decided",
            actor="user",
            owner_id=owner_id,
            target=f"workflow:{record.id}",
            details={
                "approved": approve,
                "selected": len(outcome["selected"]),
                "offered": len(offered),
            },
        )
        if not approve:
            self._history(record, step.name, "rejected")
            await self._close(db, record, definition, Status.CANCELLED, "rejected")
            return record
        self._history(record, step.name, "approved")
        record.status = Status.RUNNING
        record.step += 1
        await self._drive(db, record, definition)
        return record

    async def expire(self) -> int:
        """Maintenance: close approvals nobody answered in time."""
        async with self._sessionmaker() as db:
            records = list(
                (
                    await db.execute(
                        select(WorkflowRun)
                        .where(
                            WorkflowRun.status == Status.AWAITING_APPROVAL,
                            WorkflowRun.expires_at <= self._clock(),
                        )
                        .limit(100)
                        .with_for_update(skip_locked=True)
                    )
                ).scalars()
            )
            for record in records:
                definition = self.definitions.get(record.workflow)
                if definition is not None:
                    await self._close(db, record, definition, Status.EXPIRED, "approval_expired")
            await db.commit()
        return len(records)

    # ----- queries and retention -----------------------------------------------------

    @staticmethod
    async def get(
        db: AsyncSession, owner_id: uuid.UUID, record_id: uuid.UUID
    ) -> WorkflowRun | None:
        record = await db.get(WorkflowRun, record_id)
        return record if record is not None and record.owner_id == owner_id else None

    @staticmethod
    async def latest(
        db: AsyncSession,
        owner_id: uuid.UUID,
        workflow: str,
        *,
        status: str | None = Status.COMPLETED,
    ) -> WorkflowRun | None:
        """The newest run of a workflow (with ``status``; any status when None)."""
        conditions = [WorkflowRun.owner_id == owner_id, WorkflowRun.workflow == workflow]
        if status is not None:
            conditions.append(WorkflowRun.status == status)
        return (
            await db.execute(
                select(WorkflowRun)
                .where(*conditions)
                .order_by(WorkflowRun.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

    @staticmethod
    async def failed_since(db: AsyncSession, owner_id: uuid.UUID, since: datetime) -> int:
        found = await db.execute(
            select(func.count()).where(
                WorkflowRun.owner_id == owner_id,
                WorkflowRun.status == Status.FAILED,
                WorkflowRun.finished_at > since,
            )
        )
        return int(found.scalar_one())

    @staticmethod
    async def last_completed_at(db: AsyncSession, owner_id: uuid.UUID) -> datetime | None:
        found = await db.execute(
            select(func.max(WorkflowRun.finished_at)).where(
                WorkflowRun.owner_id == owner_id, WorkflowRun.status == Status.COMPLETED
            )
        )
        return found.scalar_one()

    @staticmethod
    async def running(db: AsyncSession, owner_id: uuid.UUID) -> list[WorkflowRun]:
        """Workflows executing a step in the engine itself (not waiting for a model run)."""
        rows = await db.execute(
            select(WorkflowRun)
            .where(WorkflowRun.owner_id == owner_id, WorkflowRun.status == Status.RUNNING)
            .order_by(WorkflowRun.created_at.desc())
            .limit(20)
        )
        return list(rows.scalars())

    @staticmethod
    async def waiting(db: AsyncSession, owner_id: uuid.UUID) -> list[WorkflowRun]:
        return list(
            (
                await db.execute(
                    select(WorkflowRun)
                    .where(
                        WorkflowRun.owner_id == owner_id,
                        WorkflowRun.status == Status.AWAITING_APPROVAL,
                    )
                    .order_by(WorkflowRun.created_at.desc())
                    .limit(20)
                )
            ).scalars()
        )

    async def purge(self, db: AsyncSession, *, older_than: timedelta = RETENTION) -> int:
        """Drop old records (their collected data) and the model runs' transcripts."""
        old = list(
            (
                await db.execute(
                    select(WorkflowRun.id, WorkflowRun.owner_id)
                    .where(
                        WorkflowRun.created_at < self._clock() - older_than,
                        WorkflowRun.status.in_(FINISHED),
                    )
                    .limit(200)
                )
            ).all()
        )
        for record_id, owner_id in old:
            await self.harness.forget_runs(db, owner_id, f"workflow:{record_id}")
        if old:
            await db.execute(delete(WorkflowRun).where(WorkflowRun.id.in_([r[0] for r in old])))
        return len(old)

    # ----- internals -----------------------------------------------------------------

    async def _locked(self, db: AsyncSession, record_id: uuid.UUID) -> WorkflowRun | None:
        return (
            await db.execute(
                select(WorkflowRun).where(WorkflowRun.id == record_id).with_for_update()
            )
        ).scalar_one_or_none()

    def _env(self, record: WorkflowRun) -> StepEnv:
        data = record.data
        return StepEnv(
            owner_id=record.owner_id,
            record_id=record.id,
            data=dict(data),
            params=dict(data.get("params", {})),
            locale=str(data.get("locale", "tr")),
            timezone=str(data.get("timezone", "UTC")),
            now=self._clock(),
        )

    def _history(self, record: WorkflowRun, step: str, outcome: str) -> None:
        entry = {"step": step, "outcome": outcome, "at": self._clock().isoformat()}
        record.history = [*record.history, entry][-HISTORY_LIMIT:]

    async def _drive(
        self, db: AsyncSession, record: WorkflowRun, definition: WorkflowDefinition
    ) -> None:
        """Run steps inline until one must wait (network, model, owner) or the end."""
        while record.status == Status.RUNNING:
            if record.step >= len(definition.steps):
                await self._close(db, record, definition, Status.COMPLETED, "done")
                return
            step = definition.steps[record.step]
            env = self._env(record)
            if isinstance(step, Collect):
                await jobs.enqueue(
                    db,
                    STEP_JOB,
                    {"workflow_run_id": str(record.id), "step": record.step},
                    owner_id=record.owner_id,
                    dedupe_key=f"wf:{record.id}:step:{record.step}",
                )
                return
            if isinstance(step, Condition):
                if step.predicate(env):
                    self._history(record, step.name, "true")
                    record.step += 1
                elif step.otherwise == END:
                    self._history(record, step.name, "false")
                    await self._close(db, record, definition, Status.COMPLETED, step.name)
                    return
                else:
                    self._history(record, step.name, "false")
                    record.step = definition.index(step.otherwise)
            elif isinstance(step, Approval):
                await self._request_approval(db, record, step, env)
            elif isinstance(step, ModelStep):
                await self._start_model(db, record, step, env)
            else:
                patch = await step.fn(db, env, record)
                if patch:
                    _patched(record, patch)
                self._history(record, step.name, "done")
                record.step += 1

    async def _request_approval(
        self, db: AsyncSession, record: WorkflowRun, step: Approval, env: StepEnv
    ) -> None:
        request = step.request(env)
        if request is None:
            _step_outcome(record, step.name, {"skipped": True})
            self._history(record, step.name, "skipped")
            record.step += 1
            return
        _step_outcome(record, step.name, {"items": request.items})
        record.status = Status.AWAITING_APPROVAL
        record.expires_at = self._clock() + step.expires
        await notify.create(
            db,
            record.owner_id,
            kind="workflow.approval",
            title=request.title,
            body=request.body,
            source={"workflow_run_id": str(record.id)},
            link=request.link,
            dedupe_key=f"workflow:{record.id}:approval:{record.step}",
        )
        await stream.publish(
            db,
            record.owner_id,
            ApprovalRequested(
                workflow_run_id=str(record.id),
                title=stream.short(request.title),
                link=request.link or f"/workflows/{record.id}",
                expires_at=record.expires_at,
            ),
        )
        await audit.record(
            db,
            action="workflow.approval_requested",
            actor="system",
            owner_id=record.owner_id,
            target=f"workflow:{record.id}",
            details={"step": step.name, "items": len(request.items)},
        )
        self._history(record, step.name, "requested")

    async def _start_model(
        self, db: AsyncSession, record: WorkflowRun, step: ModelStep, env: StepEnv
    ) -> None:
        call = step.build(env)
        if call is None:
            _step_outcome(record, step.name, {"output": None, "reason": "nothing"})
            self._history(record, step.name, "nothing")
            record.step += 1
            return
        profile = await profiles.get(db, record.owner_id)
        settings = self.run_settings(profile.chat_model if profile else None)
        if settings.ceiling.rank < step.min_data_class.rank:
            # No configured model may receive this data: later steps use the fallback.
            _step_outcome(record, step.name, {"output": None, "reason": "data_class"})
            self._history(record, step.name, "data_class")
            record.step += 1
            return
        built = None
        if self.context is not None and call.context_query:
            built = await self.context.build_chat(
                db, record.owner_id, call.context_query, ceiling=settings.ceiling
            )
        run = await self.harness.create_run(
            db,
            owner_id=record.owner_id,
            kind=step.run_kind,
            trigger_ref=f"workflow:{record.id}",
            system=call.system(profile.assistant_name if profile else profiles.DEFAULT_NAME),
            messages=[ChatMessage.user_text(call.text)],
            route=settings.route,
            data_class=max(
                step.min_data_class,
                built.data_class if built is not None else DataClass.PUBLIC,
                key=lambda d: d.rank,
            ),
            timezone=env.timezone,
            budgets=settings.budgets,
            context=built.block if built is not None and built.items else None,
            tools=[],
            actor="system",
            tainted=call.tainted,
            max_tokens=call.max_tokens,
            reasoning=call.reasoning,
        )
        if self.context is not None and built is not None:
            await self.context.save_snapshot(db, record.owner_id, run.id, built)
        await self.harness.enqueue(db, run, "start")
        record.run_id = run.id
        record.status = Status.AWAITING_MODEL
        self._history(record, step.name, "started")

    async def _close(
        self,
        db: AsyncSession,
        record: WorkflowRun,
        definition: WorkflowDefinition,
        status: str,
        outcome: str,
    ) -> None:
        if status == Status.EXPIRED and record.status == Status.AWAITING_APPROVAL:
            await stream.publish(
                db,
                record.owner_id,
                ApprovalResolved(workflow_run_id=str(record.id), resolution="expired"),
            )
        record.status = status
        record.finished_at = self._clock()
        record.expires_at = None
        link = f"/workflows/{record.id}"
        if status == Status.COMPLETED:
            end: TaskCompleted | TaskFailed = TaskCompleted(
                task_id=str(record.id), kind="workflow", title=record.workflow, link=link
            )
        else:
            end = TaskFailed(
                task_id=str(record.id),
                kind="workflow",
                status=(
                    "cancelled"
                    if status == Status.CANCELLED
                    else "expired"
                    if status == Status.EXPIRED
                    else "failed"
                ),
                error_code=outcome[:48],
                title=record.workflow,
                link=link,
            )
        await stream.publish(db, record.owner_id, end)
        if status != Status.COMPLETED and definition.on_closed is not None:
            await definition.on_closed(db, self._env(record), record)
        action = "workflow.approval_expired" if status == Status.EXPIRED else "workflow.completed"
        await audit.record(
            db,
            action=action,
            actor="system",
            owner_id=record.owner_id,
            target=f"workflow:{record.id}",
            details={"workflow": record.workflow, "status": status, "outcome": outcome},
        )
        await db.flush()
