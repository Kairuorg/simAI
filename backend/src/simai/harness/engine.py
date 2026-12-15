"""The agent loop.

    queued → executing ⇄ awaiting_approval → completed | failed | cancelled

Each model call and each tool step is checkpointed to ``runs.checkpoint``. Budgets
(iterations, per-run cost, daily cost, wall clock) are checked in code before every
model call; the gateway additionally caps ``max_tokens`` to what the budget can pay.

Runs execute in a worker process as ``run.execute`` jobs (ADR-0014). A run that was
executing when its worker died is resumed from the checkpoint by the next worker:
tool calls caught mid-execution become ``uncertain`` and are never re-run.
"""

import asyncio
import logging
import secrets
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from simai.audit import service as audit
from simai.core.classification import DataClass
from simai.core.clock import utcnow
from simai.core.hashing import hash_json
from simai.core.pg import advisory_lock
from simai.harness.events import RunEventBus
from simai.harness.models import Run
from simai.harness.state import (
    ACTIVE_STATUSES,
    Checkpoint,
    PendingTools,
    RunBudgets,
    RunStatus,
    RunUsage,
)
from simai.jobs import queue as jobs
from simai.jobs.models import Job
from simai.jobs.worker import RetryLater
from simai.llm import usage as usage_ledger
from simai.llm.errors import BudgetExhaustedError, ModelError
from simai.llm.gateway import CallContext, ModelGateway
from simai.llm.types import (
    ChatMessage,
    ChatRequest,
    Reasoning,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
)
from simai.policy import approvals
from simai.stream import service as stream
from simai.stream.schema_v1 import (
    Activity,
    TaskCompleted,
    TaskCreated,
    TaskFailed,
    TaskProgress,
    TaskStarted,
    task_kind,
    task_link,
)
from simai.tools.executor import ExecContext, ToolExecutor, ToolOutcome

logger = logging.getLogger(__name__)

REPEAT_LIMIT = 3  # the same tool with the same arguments this many times → stop
JOB_KIND = "run.execute"
TEXT_FLUSH_SECONDS = 0.05  # streamed text is batched into events this often


class CompletionHook(Protocol):
    """Called once when a run reaches a terminal state. Returns data for the client."""

    async def __call__(
        self, db: AsyncSession, run: Run, text: str, outcome: str
    ) -> dict[str, Any]: ...


class PauseHook(Protocol):
    """Called when a run starts waiting for approval (e.g. to notify the owner)."""

    async def __call__(self, db: AsyncSession, run: Run, pending: int) -> None: ...


class _TextBatcher:
    """Coalesces streamed text deltas so each token is not a database write.

    Text is published at most ``TEXT_FLUSH_SECONDS`` after it arrives, even if the
    stream then stalls.
    """

    def __init__(self, publish: Callable[[str], Awaitable[None]]) -> None:
        self._publish = publish
        self._parts: list[str] = []
        self._lock = asyncio.Lock()
        self._timer: asyncio.Task[None] | None = None

    async def add(self, text: str) -> None:
        self._parts.append(text)
        if self._timer is None or self._timer.done():
            self._timer = asyncio.create_task(self._later())

    async def _later(self) -> None:
        await asyncio.sleep(TEXT_FLUSH_SECONDS)
        try:
            await self.flush()
        except Exception:
            logger.warning("text_delta_publish_failed", exc_info=True)

    async def flush(self) -> None:
        async with self._lock:
            if self._parts:
                text, self._parts = "".join(self._parts), []
                await self._publish(text)

    async def close(self) -> None:
        await self.flush()
        if self._timer is not None:
            self._timer.cancel()


def _start_of_utc_day(now: datetime) -> datetime:
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


class Harness:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        gateway: ModelGateway,
        executor: ToolExecutor,
        bus: RunEventBus,
        *,
        hooks: dict[str, CompletionHook] | None = None,
        pause_hooks: dict[str, PauseHook] | None = None,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._engine: Any = sessionmaker.kw["bind"]
        self.gateway = gateway
        self.executor = executor
        self.bus = bus
        self.hooks: dict[str, CompletionHook] = dict(hooks or {})
        self.pause_hooks: dict[str, PauseHook] = dict(pause_hooks or {})
        self._clock = clock
        # Last reported activity per run in this process (task.progress is sent on change).
        self._activity: dict[uuid.UUID, Activity] = {}

    # ----- lifecycle -------------------------------------------------------------

    async def create_run(
        self,
        db: AsyncSession,
        *,
        owner_id: uuid.UUID,
        kind: str,
        trigger_ref: str,
        system: str,
        messages: list[ChatMessage],
        route: list[str],
        data_class: DataClass,
        timezone: str,
        budgets: RunBudgets,
        context: str | None = None,
        tools: list[str] | None = None,
        actor: str = "user",
        tainted: bool = False,
        max_tokens: int | None = None,
        reasoning: Reasoning = "default",
    ) -> Run:
        await self.executor.registry.sync(db)
        offered = self.executor.offered_tools()
        checkpoint = Checkpoint(
            system=system,
            messages=messages,
            history_len=len(messages),
            tools=offered if tools is None else [t for t in offered if t in tools],
            data_class=data_class,
            timezone=timezone,
            context=context if messages else None,
            max_tokens=max_tokens,
            reasoning=reasoning,
        )
        run = Run(
            owner_id=owner_id,
            trace_id=secrets.token_hex(16),
            kind=kind,
            trigger_ref=trigger_ref,
            status=RunStatus.QUEUED,
            route=route,
            budgets=budgets.model_dump(mode="json"),
            usage=RunUsage().model_dump(mode="json"),
            checkpoint=checkpoint.model_dump(mode="json"),
            tainted=tainted,
        )
        db.add(run)
        await db.flush()
        await stream.publish(
            db,
            owner_id,
            TaskCreated(
                task_id=str(run.id),
                kind=task_kind(kind),
                origin="user" if actor == "user" else "system",
            ),
        )
        await audit.record(
            db,
            action="run.created",
            actor=actor,
            owner_id=owner_id,
            target=trigger_ref,
            run_id=run.id,
            trace_id=run.trace_id,
            details={"kind": kind, "route": route, "tools": checkpoint.tools},
        )
        return run

    async def enqueue(self, db: AsyncSession, run: Run, reason: str) -> None:
        """Queue the run for a worker in the caller's transaction (start or resume).

        ``reason`` makes the job unique, e.g. ``start`` or ``approval:<id>``. A
        "queued" event is written in the same transaction, so it precedes the worker's.
        """
        await jobs.enqueue(
            db,
            JOB_KIND,
            {"run_id": str(run.id)},
            owner_id=run.owner_id,
            dedupe_key=f"run:{run.id}:{reason}",
            max_attempts=20,
        )
        await self.bus.publish(run.id, "run.status", {"status": RunStatus.QUEUED}, db=db)

    async def handle_job(self, job: Job) -> None:
        """Worker entry point. One worker at a time may drive a run (advisory lock)."""
        run_id = uuid.UUID(str(job.payload["run_id"]))
        async with advisory_lock(self._engine, f"run:{run_id}") as acquired:
            if not acquired:
                raise RetryLater(1.0)
            await self.execute(run_id)

    @staticmethod
    async def count_runs(
        db: AsyncSession, owner_id: uuid.UUID, *, kind: str, since: datetime
    ) -> int:
        return (
            await db.execute(
                select(func.count()).where(
                    Run.owner_id == owner_id, Run.kind == kind, Run.created_at > since
                )
            )
        ).scalar_one()

    async def active_run(self, db: AsyncSession, trigger_ref: str) -> Run | None:
        return (
            await db.execute(
                select(Run)
                .where(Run.trigger_ref == trigger_ref, Run.status.in_(list(ACTIVE_STATUSES)))
                .order_by(Run.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

    async def forget_runs(
        self, db: AsyncSession, owner_id: uuid.UUID, trigger_ref: str
    ) -> list[uuid.UUID]:
        """Drop the transcript copies kept in finished runs (e.g. when a chat is deleted).

        Status, usage and errors stay for the activity view; message content does not.
        Returns the affected run ids so other modules can redact their own records.
        """
        runs = (
            await db.execute(
                select(Run).where(
                    Run.owner_id == owner_id,
                    Run.trigger_ref == trigger_ref,
                    Run.status.not_in(list(ACTIVE_STATUSES)),
                )
            )
        ).scalars()
        ids: list[uuid.UUID] = []
        for run in runs:
            cp = Checkpoint.model_validate(run.checkpoint)
            cp.messages, cp.history_len, cp.context, cp.pending = [], 0, None, None
            run.checkpoint = cp.model_dump(mode="json")
            ids.append(run.id)
        await db.flush()
        return ids

    async def get_run(self, db: AsyncSession, run_id: uuid.UUID, owner_id: uuid.UUID) -> Run | None:
        return (
            await db.execute(select(Run).where(Run.id == run_id, Run.owner_id == owner_id))
        ).scalar_one_or_none()

    async def request_cancel(self, db: AsyncSession, run: Run) -> None:
        """Cancel between steps; a run waiting for approval is cancelled immediately."""
        if run.status not in ACTIVE_STATUSES:
            return
        run.cancel_requested = True
        if run.status == RunStatus.AWAITING_APPROVAL:
            await self.executor.cancel_pending(db, run.owner_id, run.id)
            await self._finish(db, run, RunStatus.CANCELLED, outcome="cancelled")
        else:
            await db.commit()

    async def reconcile(self) -> int:
        """Queue runs that are active but have no job (e.g. created before an upgrade)."""
        async with self._sessionmaker() as db:
            runs = list(
                (
                    await db.execute(
                        select(Run).where(Run.status.in_([RunStatus.QUEUED, RunStatus.EXECUTING]))
                    )
                ).scalars()
            )
            orphans = [
                run
                for run in runs
                if not await jobs.has_active(db, JOB_KIND, "run_id", str(run.id))
            ]
            for run in orphans:
                await self.enqueue(db, run, "reconcile")
            await db.commit()
            return len(orphans)

    async def expire_approvals(self) -> int:
        """Expire overdue approvals and resume their runs so the model learns the outcome."""
        async with self._sessionmaker() as db:
            expired = await approvals.expire_due(db, self._clock())
            for approval in expired:
                run = await db.get(Run, approval.run_id)
                if run is not None and run.status == RunStatus.AWAITING_APPROVAL:
                    await self.enqueue(db, run, f"expired:{approval.id}")
            await db.commit()
        return len(expired)

    # ----- execution --------------------------------------------------------------

    async def execute(self, run_id: uuid.UUID) -> None:
        """Drive a run until it finishes or waits. The caller holds the run's lock."""
        async with self._sessionmaker() as db:
            run = await db.get(Run, run_id)
            if run is None or run.status not in ACTIVE_STATUSES:
                return
            try:
                if run.status == RunStatus.EXECUTING:
                    await self._recover(db, run)
                await self._drive(db, run)
            except Exception:
                logger.exception("run_crashed", extra={"run_id": str(run_id)})
                await db.rollback()
                run = await db.get(Run, run_id)
                if run is not None and run.status in ACTIVE_STATUSES:
                    await self._fail(
                        db, run, "internal_error", "Unexpected error in the agent loop."
                    )

    async def _recover(self, db: AsyncSession, run: Run) -> None:
        """The previous worker died mid-run: settle its in-flight tool calls, then continue."""
        interrupted = await self.executor.mark_interrupted(db, run_id=run.id)
        await audit.record(
            db,
            action="run.recovered",
            actor="system",
            owner_id=run.owner_id,
            run_id=run.id,
            trace_id=run.trace_id,
            details={"interrupted_tool_calls": interrupted},
        )
        await db.commit()
        await self.bus.publish(run.id, "run.recovered", {})

    async def _drive(self, db: AsyncSession, run: Run) -> None:
        # Owner-approved dynamic tools (MCP) as of now; a tool disabled or changed since
        # the run started is then unknown and refused by the executor.
        await self.executor.registry.sync(db)
        cp = Checkpoint.model_validate(run.checkpoint)
        budgets = RunBudgets.model_validate(run.budgets)
        usage = RunUsage.model_validate(run.usage)
        resumed = run.status != RunStatus.QUEUED
        run.status = RunStatus.EXECUTING
        run.started_at = run.started_at or self._clock()
        await audit.record(
            db,
            action="run.resumed" if resumed else "run.started",
            actor="system",
            owner_id=run.owner_id,
            run_id=run.id,
            trace_id=run.trace_id,
            details={},
        )
        await stream.publish(
            db,
            run.owner_id,
            TaskStarted(task_id=str(run.id), kind=task_kind(run.kind), resumed=resumed),
        )
        self._activity.pop(run.id, None)
        await db.commit()
        await self.bus.publish(run.id, "run.status", {"status": RunStatus.EXECUTING})
        segment_started = time.monotonic()

        if cp.pending is not None and not await self._resolve_pending(db, run, cp, usage):
            return
        if not await self._answer_dangling_turn(db, run, cp, usage):
            return
        while True:
            cap = await self._preflight(db, run, cp, budgets, usage, segment_started)
            if cap is None:
                return
            if await self._progress(db, run, "thinking"):
                await db.commit()

            async def publish_text(text: str) -> None:
                await self.bus.publish(run.id, "text.delta", {"text": text})

            batcher = _TextBatcher(publish_text)
            try:
                result = await self.gateway.stream(
                    db,
                    ChatRequest(
                        system=cp.system,
                        messages=self._with_context(cp),
                        tools=self.executor.registry.specs(cp.tools),
                        data_class=cp.data_class,
                        max_tokens=cp.max_tokens,
                        reasoning=cp.reasoning,
                    ),
                    route=run.route,
                    ctx=CallContext(owner_id=run.owner_id, run_id=run.id, trace_id=run.trace_id),
                    on_text=batcher.add,
                    cost_cap=cap,
                )
            except BudgetExhaustedError:
                await batcher.close()
                await self._fail(db, run, "budget_exceeded", "Cost limit reached.", cp=cp)
                return
            except ModelError as exc:
                await batcher.close()
                await self._fail(db, run, exc.kind, str(exc), cp=cp)
                return
            await batcher.close()

            cp.iteration += 1
            usage.add_call(result.result.usage, result.cost, result.model.id)
            cp.messages.append(ChatMessage(role="assistant", content=result.result.content))
            self._save(run, cp, usage)
            await db.commit()
            await self.bus.publish(run.id, "usage", self._usage_event(usage))
            if await self._cancelled(db, run, cp):
                return

            uses = [b for b in result.result.content if isinstance(b, ToolUseBlock)]
            stop = result.result.stop_reason
            if stop == "tool_use" and uses:
                if await self._remaining_cost(db, run, budgets, usage) <= 0:
                    # Hard stop before any side effect once the budget is spent.
                    await self._fail(db, run, "budget_exceeded", "Cost limit reached.", cp=cp)
                    return
                if not await self._run_tools(db, run, cp, usage, uses):
                    return
                continue
            outcome = {"refusal": "refusal", "max_tokens": "truncated"}.get(stop, "ok")
            await self._finish(db, run, RunStatus.COMPLETED, outcome=outcome, cp=cp)
            return

    async def _preflight(
        self,
        db: AsyncSession,
        run: Run,
        cp: Checkpoint,
        budgets: RunBudgets,
        usage: RunUsage,
        segment_started: float,
    ) -> Decimal | None:
        """Checks before a model call. Returns the cost cap, or None if the run stopped."""
        if await self._cancelled(db, run, cp):
            return None
        reason = None
        if time.monotonic() - segment_started > budgets.wall_clock_seconds:
            reason = "Time limit reached."
        elif cp.iteration >= budgets.max_iterations:
            reason = "Step limit reached."
        cap = await self._remaining_cost(db, run, budgets, usage)
        if reason is None and cap <= 0:
            reason = "Cost limit reached."
        if reason is not None:
            await self._fail(db, run, "budget_exceeded", reason, cp=cp)
            return None
        return cap

    async def _answer_dangling_turn(
        self, db: AsyncSession, run: Run, cp: Checkpoint, usage: RunUsage
    ) -> bool:
        """After a crash between the model's turn and its tool results, finish that turn.

        Returns False if the run stopped or is waiting.
        """
        if cp.pending is not None or len(cp.messages) <= cp.history_len:
            return True
        last = cp.messages[-1]
        if last.role != "assistant":
            return True
        uses = [b for b in last.content if isinstance(b, ToolUseBlock)]
        if not uses:
            await self._finish(db, run, RunStatus.COMPLETED, outcome="ok", cp=cp)
            return False
        # Same seq numbers as before the crash, so finished calls are found, not re-run.
        return await self._run_tools(db, run, cp, usage, uses)

    async def _cancelled(self, db: AsyncSession, run: Run, cp: Checkpoint) -> bool:
        """Finish the run as cancelled if the owner asked; checked between steps."""
        await db.refresh(run, ["cancel_requested"])
        if run.cancel_requested:
            await self._finish(db, run, RunStatus.CANCELLED, outcome="cancelled", cp=cp)
            return True
        return False

    async def _run_tools(
        self, db: AsyncSession, run: Run, cp: Checkpoint, usage: RunUsage, uses: list[ToolUseBlock]
    ) -> bool:
        """Run one turn's tool uses. Returns False if the run stopped or is waiting."""
        for use in uses:
            key = f"{use.name}:{hash_json(use.input)}"
            cp.call_counts[key] = cp.call_counts.get(key, 0) + 1
            if cp.call_counts[key] >= REPEAT_LIMIT:
                await self._fail(
                    db,
                    run,
                    "loop_detected",
                    f"The same {use.name} call was repeated {REPEAT_LIMIT} times.",
                    cp=cp,
                )
                return False
        cp.pending = PendingTools(order=[u.id for u in uses])
        for use in uses:
            cp.seq += 1
            # Committed by the executor before the tool runs (its durable marker).
            await self._progress(db, run, self._tool_activity(use.name))
            outcome = await self.executor.handle(db, self._exec_ctx(run, cp), use)
            usage.tool_calls += 1
            await self._apply(run, cp, use.id, outcome)
        self._save(run, cp, usage)
        await db.commit()
        if cp.pending.awaiting:
            await self._pause(db, run)
            return False
        self._flush_pending(cp)
        self._save(run, cp, usage)
        await db.commit()
        return True

    async def _resolve_pending(
        self, db: AsyncSession, run: Run, cp: Checkpoint, usage: RunUsage
    ) -> bool:
        pending = cp.pending
        if pending is None:
            return True
        for use_id, call_id in list(pending.awaiting.items()):
            outcome = await self.executor.resume(db, self._exec_ctx(run, cp), uuid.UUID(call_id))
            if outcome.awaiting:
                continue
            del pending.awaiting[use_id]
            await self._apply(run, cp, use_id, outcome)
        self._save(run, cp, usage)
        await db.commit()
        if pending.awaiting:
            await self._pause(db, run)
            return False
        self._flush_pending(cp)
        self._save(run, cp, usage)
        await db.commit()
        return True

    async def _apply(self, run: Run, cp: Checkpoint, use_id: str, outcome: ToolOutcome) -> None:
        assert cp.pending is not None  # noqa: S101 - internal invariant
        if outcome.awaiting:
            cp.pending.awaiting[use_id] = str(outcome.tool_call_id)
        else:
            cp.pending.results[use_id] = ToolResultBlock(
                tool_use_id=use_id,
                content=outcome.content or "(no output)",
                is_error=outcome.is_error,
            )
        if outcome.tainted:
            run.tainted = True
        tool = self.executor.registry.get(outcome.tool_name)
        # Tool output raises the run's data class; the gateway then only sends the
        # transcript to providers whose ceiling allows it.
        if (
            tool is not None
            and outcome.status == "succeeded"
            and tool.data_class_out.rank > cp.data_class.rank
        ):
            cp.data_class = tool.data_class_out
        await self.bus.publish(
            run.id,
            "tool.call",
            {
                "tool_call_id": str(outcome.tool_call_id),
                "name": outcome.tool_name,
                "status": outcome.status,
                "is_error": outcome.is_error,
                "approval_id": str(outcome.approval_id) if outcome.approval_id else None,
            },
        )

    @staticmethod
    def _flush_pending(cp: Checkpoint) -> None:
        pending = cp.pending
        if pending is None:
            return
        cp.messages.append(
            ChatMessage(role="user", content=[pending.results[use_id] for use_id in pending.order])
        )
        cp.pending = None

    async def _pause(self, db: AsyncSession, run: Run) -> None:
        run.status = RunStatus.AWAITING_APPROVAL
        self._activity.pop(run.id, None)
        hook = self.pause_hooks.get(run.kind)
        if hook is not None:
            pending = await approvals.list_for_owner(
                db, run.owner_id, status="pending", run_id=run.id
            )
            await hook(db, run, len(pending))
        await audit.record(
            db,
            action="run.awaiting_approval",
            actor="system",
            owner_id=run.owner_id,
            run_id=run.id,
            trace_id=run.trace_id,
            details={},
        )
        await db.commit()
        for approval in await approvals.list_for_owner(
            db, run.owner_id, status="pending", run_id=run.id
        ):
            await self.bus.publish(
                run.id,
                "approval.requested",
                {
                    "approval_id": str(approval.id),
                    "tool_name": approval.tool_name,
                    "category": approval.category,
                    "display": approval.display,
                    "expires_at": approval.expires_at.isoformat(),
                },
            )
        await self.bus.publish(run.id, "run.status", {"status": RunStatus.AWAITING_APPROVAL})
        await self.bus.close(run.id)

    def _tool_activity(self, name: str) -> Activity:
        tool = self.executor.registry.get(name)
        return tool.activity if tool is not None and tool.activity is not None else "working"

    async def _progress(self, db: AsyncSession, run: Run, activity: Activity) -> bool:
        """Record what the run is doing now (for the companion), if it changed."""
        if self._activity.get(run.id) == activity:
            return False
        self._activity[run.id] = activity
        await stream.publish(
            db,
            run.owner_id,
            TaskProgress(task_id=str(run.id), kind=task_kind(run.kind), activity=activity),
        )
        return True

    async def _publish_end(self, db: AsyncSession, run: Run, status: RunStatus) -> None:
        self._activity.pop(run.id, None)
        kind, link = task_kind(run.kind), task_link(run.trigger_ref)
        if status == RunStatus.COMPLETED:
            event = TaskCompleted(task_id=str(run.id), kind=kind, link=link)
        else:
            error = run.error or {}
            event = TaskFailed(
                task_id=str(run.id),
                kind=kind,
                status="cancelled" if status == RunStatus.CANCELLED else "failed",
                error_code=str(error["kind"])[:48] if error.get("kind") else None,
                link=link,
            )
        await stream.publish(db, run.owner_id, event)

    async def _remaining_cost(
        self, db: AsyncSession, run: Run, budgets: RunBudgets, usage: RunUsage
    ) -> Decimal:
        spent_today = await usage_ledger.spent_since(
            db, run.owner_id, _start_of_utc_day(self._clock())
        )
        return min(budgets.max_cost_usd - usage.cost_usd, budgets.daily_limit_usd - spent_today)

    @staticmethod
    def _exec_ctx(run: Run, cp: Checkpoint) -> ExecContext:
        return ExecContext(
            owner_id=run.owner_id,
            run_id=run.id,
            trace_id=run.trace_id,
            seq=cp.seq,
            tainted=run.tainted,
            timezone=cp.timezone,
            link=task_link(run.trigger_ref),
            data_class=cp.data_class,
        )

    @staticmethod
    def _save(run: Run, cp: Checkpoint, usage: RunUsage) -> None:
        run.checkpoint = cp.model_dump(mode="json")
        run.usage = usage.model_dump(mode="json")

    @staticmethod
    def _usage_event(usage: RunUsage) -> dict[str, Any]:
        return {**usage.model_dump(mode="json"), "cost_usd": str(usage.cost_usd)}

    @staticmethod
    def _with_context(cp: Checkpoint) -> list[ChatMessage]:
        """Messages to send: the context block goes first in the triggering user turn."""
        if not cp.context:
            return cp.messages
        messages = list(cp.messages)
        turn = messages[cp.history_len - 1]
        messages[cp.history_len - 1] = turn.model_copy(
            update={"content": [TextBlock(text=cp.context), *turn.content]}
        )
        return messages

    @staticmethod
    def _run_text(cp: Checkpoint | None) -> str:
        if cp is None:
            return ""
        parts = [
            block.text
            for message in cp.messages[cp.history_len :]
            if message.role == "assistant"
            for block in message.content
            if isinstance(block, TextBlock) and block.text
        ]
        return "\n\n".join(parts)

    async def _fail(
        self, db: AsyncSession, run: Run, kind: str, message: str, *, cp: Checkpoint | None = None
    ) -> None:
        run.error = {"kind": kind, "message": message}
        if cp is None:
            cp = Checkpoint.model_validate(run.checkpoint)
        await self._finish(db, run, RunStatus.FAILED, outcome="failed", cp=cp)

    async def _finish(
        self,
        db: AsyncSession,
        run: Run,
        status: RunStatus,
        *,
        outcome: str,
        cp: Checkpoint | None = None,
    ) -> None:
        if cp is None:
            cp = Checkpoint.model_validate(run.checkpoint)
        run.status = status
        run.ended_at = self._clock()
        if cp.context is not None:
            cp.context = None
            run.checkpoint = cp.model_dump(mode="json")
        hook = self.hooks.get(run.kind)
        message: dict[str, Any] = {}
        if hook is not None:
            message = await hook(db, run, self._run_text(cp), outcome)
        await self._publish_end(db, run, status)
        await audit.record(
            db,
            action=f"run.{status}",
            actor="system",
            owner_id=run.owner_id,
            run_id=run.id,
            trace_id=run.trace_id,
            details={"outcome": outcome, "error": run.error, "usage": run.usage},
        )
        await db.commit()
        if message:
            await self.bus.publish(run.id, "message.created", message)
        await self.bus.publish(run.id, "run.status", {"status": status, "error": run.error})
        await self.bus.close(run.id)


async def run_kinds(
    db: AsyncSession, owner_id: uuid.UUID, run_ids: list[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """The kind (chat, proactive, briefing, followup...) of each of the owner's runs."""
    if not run_ids:
        return {}
    rows = await db.execute(
        select(Run.id, Run.kind).where(Run.owner_id == owner_id, Run.id.in_(run_ids))
    )
    return {run_id: kind for run_id, kind in rows.all()}
