"""The agent loop.

    queued → executing ⇄ awaiting_approval → completed | failed | cancelled

Each model call and each tool step is checkpointed to ``runs.checkpoint``. Budgets
(iterations, per-run cost, daily cost, wall clock) are checked in code before every
model call; the gateway additionally caps ``max_tokens`` to what the budget can pay.
"""

import asyncio
import logging
import secrets
import time
import uuid
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from simai.audit import service as audit
from simai.core.classification import DataClass
from simai.core.clock import utcnow
from simai.core.hashing import hash_json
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
from simai.llm import usage as usage_ledger
from simai.llm.errors import BudgetExhaustedError, ModelError
from simai.llm.gateway import CallContext, ModelGateway
from simai.llm.types import ChatMessage, ChatRequest, TextBlock, ToolResultBlock, ToolUseBlock
from simai.policy import approvals
from simai.tools.executor import ExecContext, ToolExecutor, ToolOutcome

logger = logging.getLogger(__name__)

REPEAT_LIMIT = 3  # the same tool with the same arguments this many times → stop


class CompletionHook(Protocol):
    """Called once when a run reaches a terminal state. Returns data for the client."""

    async def __call__(
        self, db: AsyncSession, run: Run, text: str, outcome: str
    ) -> dict[str, Any]: ...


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
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._sessionmaker = sessionmaker
        self.gateway = gateway
        self.executor = executor
        self.bus = bus
        self.hooks: dict[str, CompletionHook] = dict(hooks or {})
        self._clock = clock
        self._tasks: set[asyncio.Task[None]] = set()
        self._locks: dict[uuid.UUID, asyncio.Lock] = {}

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
    ) -> Run:
        checkpoint = Checkpoint(
            system=system,
            messages=messages,
            history_len=len(messages),
            tools=self.executor.offered_tools(),
            data_class=data_class,
            timezone=timezone,
            context=context if messages else None,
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
        )
        db.add(run)
        await db.flush()
        await audit.record(
            db,
            action="run.created",
            actor="user",
            owner_id=owner_id,
            target=trigger_ref,
            run_id=run.id,
            trace_id=run.trace_id,
            details={"kind": kind, "route": route, "tools": checkpoint.tools},
        )
        return run

    def start(self, run_id: uuid.UUID) -> asyncio.Task[None]:
        task = asyncio.create_task(self.execute(run_id), name=f"run-{run_id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def wait_idle(self) -> None:
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def shutdown(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*list(self._tasks), return_exceptions=True)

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

    async def recover(self) -> int:
        """At startup: runs interrupted mid-step fail; runs awaiting approval are kept."""
        async with self._sessionmaker() as db:
            await self.executor.mark_interrupted(db)
            rows = await db.execute(
                select(Run).where(Run.status.in_([RunStatus.QUEUED, RunStatus.EXECUTING]))
            )
            runs = list(rows.scalars())
            for run in runs:
                await self._fail(
                    db, run, "interrupted", "The server restarted while this run was active."
                )
            await db.commit()
            return len(runs)

    async def expire_approvals(self) -> int:
        """Expire overdue approvals and resume their runs so the model learns the outcome."""
        async with self._sessionmaker() as db:
            expired = await approvals.expire_due(db, self._clock())
            await db.commit()
        for run_id in {a.run_id for a in expired}:
            self.start(run_id)
        return len(expired)

    # ----- execution --------------------------------------------------------------

    async def execute(self, run_id: uuid.UUID) -> None:
        lock = self._locks.setdefault(run_id, asyncio.Lock())
        async with lock, self._sessionmaker() as db:
            run = await db.get(Run, run_id)
            if run is None or run.status not in {RunStatus.QUEUED, RunStatus.AWAITING_APPROVAL}:
                return
            try:
                await self._drive(db, run)
            except Exception:
                logger.exception("run_crashed", extra={"run_id": str(run_id)})
                await db.rollback()
                run = await db.get(Run, run_id)
                if run is not None and run.status in ACTIVE_STATUSES:
                    await self._fail(
                        db, run, "internal_error", "Unexpected error in the agent loop."
                    )
        if not lock.locked():
            self._locks.pop(run_id, None)

    async def _drive(self, db: AsyncSession, run: Run) -> None:
        cp = Checkpoint.model_validate(run.checkpoint)
        budgets = RunBudgets.model_validate(run.budgets)
        usage = RunUsage.model_validate(run.usage)
        resumed = run.status == RunStatus.AWAITING_APPROVAL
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
        await db.commit()
        await self.bus.publish(run.id, "run.status", {"status": RunStatus.EXECUTING})
        segment_started = time.monotonic()

        if cp.pending is not None and not await self._resolve_pending(db, run, cp, usage):
            return

        while True:
            if await self._cancelled(db, run, cp):
                return
            if time.monotonic() - segment_started > budgets.wall_clock_seconds:
                await self._fail(db, run, "budget_exceeded", "Time limit reached.", cp=cp)
                return
            if cp.iteration >= budgets.max_iterations:
                await self._fail(db, run, "budget_exceeded", "Step limit reached.", cp=cp)
                return
            cap = await self._remaining_cost(db, run, budgets, usage)
            if cap <= 0:
                await self._fail(db, run, "budget_exceeded", "Cost limit reached.", cp=cp)
                return

            async def on_text(text: str) -> None:
                await self.bus.publish(run.id, "text.delta", {"text": text})

            try:
                result = await self.gateway.stream(
                    db,
                    ChatRequest(
                        system=cp.system,
                        messages=self._with_context(cp),
                        tools=self.executor.registry.specs(cp.tools),
                        data_class=cp.data_class,
                    ),
                    route=run.route,
                    ctx=CallContext(owner_id=run.owner_id, run_id=run.id, trace_id=run.trace_id),
                    on_text=on_text,
                    cost_cap=cap,
                )
            except BudgetExhaustedError:
                await self._fail(db, run, "budget_exceeded", "Cost limit reached.", cp=cp)
                return
            except ModelError as exc:
                await self._fail(db, run, exc.kind, str(exc), cp=cp)
                return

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
