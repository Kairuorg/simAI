"""ToolExecutor: validate → policy → (approval) → execute → record.

This is the only code path that runs a tool. Every call is persisted *before* the
policy decision and marked ``executing`` (and committed) before the handler runs,
so a crash mid-execution is detectable: such calls become ``uncertain`` and are
never re-executed automatically.
"""

import asyncio
import json
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from simai.audit import service as audit
from simai.core.classification import DataClass
from simai.core.clock import utcnow
from simai.core.hashing import hash_json, sha256_hex
from simai.core.logging import redact_value
from simai.core.untrusted import wrap_untrusted
from simai.llm.types import ToolUseBlock
from simai.policy import approvals
from simai.policy.approvals import ApprovalError, ApprovalStatus
from simai.policy.engine import Decision, PolicyEngine, PolicyInput
from simai.tools.models import ToolCall
from simai.tools.registry import ToolRegistry
from simai.tools.spec import Tool, ToolContext, ToolError, ToolParams

logger = logging.getLogger(__name__)

MAX_RESULT_CHARS = 8_000


class Status:
    PROPOSED = "proposed"
    DENIED = "denied"
    AWAITING_APPROVAL = "awaiting_approval"
    EXECUTING = "executing"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    UNCERTAIN = "uncertain"


@dataclass(frozen=True, slots=True)
class ExecContext:
    owner_id: uuid.UUID
    run_id: uuid.UUID
    trace_id: str
    seq: int
    tainted: bool
    timezone: str
    # Where the owner sees the run (web route); used for approval prompts.
    link: str = "/"
    # The most sensitive data the run holds (policy: remote calls with confidential data).
    data_class: DataClass = DataClass.PERSONAL


@dataclass(frozen=True, slots=True)
class ToolOutcome:
    tool_call_id: uuid.UUID
    tool_name: str
    status: str
    content: str
    is_error: bool
    approval_id: uuid.UUID | None = None
    tainted: bool = False

    @property
    def awaiting(self) -> bool:
        return self.status == Status.AWAITING_APPROVAL


def _truncate(text: str) -> str:
    if len(text) <= MAX_RESULT_CHARS:
        return text
    return f"{text[:MAX_RESULT_CHARS]}…[truncated {len(text) - MAX_RESULT_CHARS} characters]"


def _validation_message(exc: ValidationError) -> str:
    # Field locations and messages only; never echo the submitted values.
    parts = [
        f"{'.'.join(str(p) for p in err['loc']) or '(root)'}: {err['msg']}"
        for err in exc.errors(include_input=False, include_url=False)
    ]
    return "Invalid arguments - " + "; ".join(parts)


class ToolExecutor:
    def __init__(
        self,
        registry: ToolRegistry,
        policy: PolicyEngine,
        *,
        approval_ttl: timedelta,
        emergency_stop: Callable[[], bool] = lambda: False,
    ) -> None:
        self.registry = registry
        self._policy = policy
        self._approval_ttl = approval_ttl
        self._emergency_stop = emergency_stop

    def offered_tools(self) -> list[str]:
        """Tools the model may see: policy pre-filter, so denied tools are never offered."""
        stop = self._emergency_stop()
        return [
            t.name
            for t in self.registry.all()
            if self._policy.visible(t.name, t.category, emergency_stop=stop)
        ]

    async def handle(self, db: AsyncSession, ctx: ExecContext, use: ToolUseBlock) -> ToolOutcome:
        params_hash = hash_json(use.input)
        key = sha256_hex(f"{ctx.run_id}:{ctx.seq}:{use.name}:{params_hash}")
        existing = (
            await db.execute(select(ToolCall).where(ToolCall.idempotency_key == key))
        ).scalar_one_or_none()
        if existing is not None:
            return self._outcome(existing)

        tool = self.registry.get(use.name)
        call = ToolCall(
            owner_id=ctx.owner_id,
            run_id=ctx.run_id,
            seq=ctx.seq,
            provider_call_id=use.id[:128],
            tool_name=use.name[:64],
            tool_version=tool.version if tool else None,
            category=tool.category if tool else None,
            schema_hash=tool.schema_hash if tool else None,
            params=use.input,
            params_hash=params_hash,
            idempotency_key=key,
            status=Status.PROPOSED,
        )
        db.add(call)
        await db.flush()

        if tool is None:
            return await self._finish(
                db,
                ctx,
                call,
                Status.DENIED,
                error="unknown_tool",
                message=f"Unknown tool {use.name!r}. Use only the tools provided.",
                decision=Decision.DENY,
                rule="unknown_tool",
            )
        if use.input_error is not None:
            return await self._finish(
                db,
                ctx,
                call,
                Status.FAILED,
                error="invalid_arguments",
                message=f"Invalid arguments - {use.input_error}",
            )
        try:
            params = tool.params.model_validate(use.input)
        except ValidationError as exc:
            return await self._finish(
                db,
                ctx,
                call,
                Status.FAILED,
                error="invalid_arguments",
                message=_validation_message(exc),
            )

        decision = self._policy.evaluate(
            PolicyInput(
                tool_name=tool.name,
                category=tool.category,
                tainted=ctx.tainted,
                emergency_stop=self._emergency_stop(),
                remote=tool.remote,
                data_class=ctx.data_class,
            )
        )
        call.decision, call.decision_rule = decision.decision, decision.rule
        if decision.decision is Decision.DENY:
            return await self._finish(
                db,
                ctx,
                call,
                Status.DENIED,
                error="policy_denied",
                message=f"Denied by policy ({decision.reason}). Do not retry this call.",
                decision=decision.decision,
                rule=decision.rule,
            )
        if decision.decision is Decision.REQUIRE_APPROVAL:
            return await self._request_approval(db, ctx, call, tool, params, decision.reason)
        await self._audit_decision(db, ctx, call)
        return await self._run(db, ctx, call, tool, params)

    async def resume(
        self, db: AsyncSession, ctx: ExecContext, tool_call_id: uuid.UUID
    ) -> ToolOutcome:
        """Continue a call that was waiting for approval, according to the decision."""
        call = (
            await db.execute(
                select(ToolCall).where(
                    ToolCall.id == tool_call_id, ToolCall.owner_id == ctx.owner_id
                )
            )
        ).scalar_one()
        if call.status != Status.AWAITING_APPROVAL:
            return self._outcome(call)
        approval = await approvals.get_for_tool_call(db, call.id)
        if approval is None or approval.status == ApprovalStatus.PENDING:
            return self._outcome(call)
        if approval.status == ApprovalStatus.REJECTED:
            return await self._finish(
                db,
                ctx,
                call,
                Status.DENIED,
                error="approval_rejected",
                message="The user rejected this action. Do not retry it unless the user asks.",
                decision=Decision.DENY,
                rule="user_rejected",
            )
        if approval.status == ApprovalStatus.EXPIRED:
            return await self._finish(
                db,
                ctx,
                call,
                Status.DENIED,
                error="approval_expired",
                message=(
                    "The approval request expired before the user decided. "
                    "The action was not taken."
                ),
                decision=Decision.DENY,
                rule="approval_expired",
            )
        tool = self.registry.get(call.tool_name)
        if tool is None or tool.schema_hash != call.schema_hash:
            return await self._finish(
                db,
                ctx,
                call,
                Status.DENIED,
                error="approval_mismatch",
                message="The tool changed after approval; the action was not taken.",
                decision=Decision.DENY,
                rule="schema_changed",
            )
        try:
            # Recomputed from what is stored *now*: any change since approval is caught here.
            await approvals.consume(
                db, call.id, approvals.action_hash(tool.name, tool.schema_hash, call.params)
            )
            params = tool.params.model_validate(call.params)
        except (ApprovalError, ValidationError) as exc:
            code = exc.code if isinstance(exc, ApprovalError) else "invalid_arguments"
            return await self._finish(
                db,
                ctx,
                call,
                Status.DENIED,
                error=code,
                message="The approved action could not be verified; it was not taken.",
                decision=Decision.DENY,
                rule=code,
            )
        await audit.record(
            db,
            action="approval.consumed",
            actor="system",
            owner_id=ctx.owner_id,
            target=call.tool_name,
            run_id=ctx.run_id,
            trace_id=ctx.trace_id,
            details={"tool_call_id": str(call.id), "approval_id": str(approval.id)},
        )
        return await self._run(db, ctx, call, tool, params)

    async def cancel_pending(
        self, db: AsyncSession, owner_id: uuid.UUID, run_id: uuid.UUID
    ) -> None:
        """Withdraw the run's open approval requests (run cancelled by the owner)."""
        await approvals.expire_for_run(db, run_id)
        await db.execute(
            update(ToolCall)
            .where(
                ToolCall.owner_id == owner_id,
                ToolCall.run_id == run_id,
                ToolCall.status == Status.AWAITING_APPROVAL,
            )
            .values(
                status=Status.DENIED,
                decision=Decision.DENY,
                decision_rule="run_cancelled",
                ended_at=utcnow(),
                error={"kind": "run_cancelled", "message": "The run was cancelled."},
            )
        )

    async def mark_interrupted(self, db: AsyncSession, *, run_id: uuid.UUID | None = None) -> int:
        return await mark_interrupted(db, run_id=run_id)

    async def _request_approval(
        self,
        db: AsyncSession,
        ctx: ExecContext,
        call: ToolCall,
        tool: Tool,
        params: ToolParams,
        reason: str,
    ) -> ToolOutcome:
        preview: dict[str, Any] | None = None
        if tool.preview is not None:
            try:
                preview = await tool.preview(
                    ToolContext(ctx.owner_id, ctx.run_id, ctx.timezone, db, ctx.tainted), params
                )
            except ToolError as exc:
                preview = {"error": str(exc)}
        approval = await approvals.create(
            db,
            owner_id=ctx.owner_id,
            run_id=ctx.run_id,
            tool_call_id=call.id,
            tool_name=tool.name,
            category=tool.category,
            action=approvals.action_hash(tool.name, tool.schema_hash, call.params),
            display={"params": redact_value("params", call.params), "preview": preview},
            reason=reason,
            ttl=self._approval_ttl,
            link=ctx.link,
        )
        call.status = Status.AWAITING_APPROVAL
        call.approval_id = approval.id
        await audit.record(
            db,
            action="approval.requested",
            actor="system",
            owner_id=ctx.owner_id,
            target=tool.name,
            run_id=ctx.run_id,
            trace_id=ctx.trace_id,
            details={
                "tool_call_id": str(call.id),
                "approval_id": str(approval.id),
                "reason": reason,
            },
        )
        await db.commit()
        return self._outcome(call)

    async def _run(
        self, db: AsyncSession, ctx: ExecContext, call: ToolCall, tool: Tool, params: ToolParams
    ) -> ToolOutcome:
        call.status = Status.EXECUTING
        call.started_at = utcnow()
        await db.commit()  # durable marker before any side effect
        tctx = ToolContext(ctx.owner_id, ctx.run_id, ctx.timezone, db, ctx.tainted)
        try:
            async with db.begin_nested():
                output = await asyncio.wait_for(tool.handler(tctx, params), tool.timeout_seconds)
        except ToolError as exc:
            return await self._finish(
                db, ctx, call, Status.FAILED, error="tool_error", message=f"Error: {exc}"
            )
        except TimeoutError:
            # A non-idempotent call may have had an effect: never retry it blindly.
            status = Status.FAILED if tool.idempotent else Status.UNCERTAIN
            return await self._finish(
                db,
                ctx,
                call,
                status,
                error="timeout",
                message="The tool timed out; its outcome is unknown. Do not retry automatically.",
            )
        except Exception:
            logger.exception("tool_failed", extra={"tool": tool.name, "run_id": str(ctx.run_id)})
            return await self._finish(
                db,
                ctx,
                call,
                Status.FAILED,
                error="internal_error",
                message="The tool failed with an internal error.",
            )
        text = _truncate(json.dumps(output, ensure_ascii=False, default=str))
        call.result = {
            "output": json.loads(json.dumps(output, default=str)),
            # Kept with the result so a replay wraps and taints it again (see _outcome).
            "untrusted": tool.untrusted_output,
        }
        if tool.untrusted_output:
            # Neutralised after truncation, so a cut can never leave a tag half-open.
            text = wrap_untrusted(tool.name, text)
        return await self._finish(
            db, ctx, call, Status.SUCCEEDED, content=text, tainted=tool.untrusted_output
        )

    async def _finish(
        self,
        db: AsyncSession,
        ctx: ExecContext,
        call: ToolCall,
        status: str,
        *,
        error: str | None = None,
        message: str = "",
        content: str = "",
        decision: str | None = None,
        rule: str | None = None,
        tainted: bool = False,
    ) -> ToolOutcome:
        call.status = status
        call.ended_at = utcnow()
        if decision is not None:
            call.decision, call.decision_rule = decision, rule
        if error is not None:
            call.error = {"kind": error, "message": message}
        await audit.record(
            db,
            action="tool.call",
            actor="assistant",
            owner_id=ctx.owner_id,
            target=call.tool_name,
            run_id=ctx.run_id,
            trace_id=ctx.trace_id,
            details={
                "tool_call_id": str(call.id),
                "status": status,
                "decision": call.decision,
                "rule": call.decision_rule,
                "error": error,
                "params": redact_value("params", call.params),
            },
        )
        await db.commit()
        return ToolOutcome(
            tool_call_id=call.id,
            tool_name=call.tool_name,
            status=status,
            content=content if error is None else message,
            is_error=error is not None,
            approval_id=call.approval_id,
            tainted=tainted,
        )

    async def _audit_decision(self, db: AsyncSession, ctx: ExecContext, call: ToolCall) -> None:
        await audit.record(
            db,
            action="tool.decision",
            actor="system",
            owner_id=ctx.owner_id,
            target=call.tool_name,
            run_id=ctx.run_id,
            trace_id=ctx.trace_id,
            details={
                "tool_call_id": str(call.id),
                "decision": call.decision,
                "rule": call.decision_rule,
            },
        )

    def _untrusted(self, call: ToolCall) -> bool:
        """Whether a stored result holds third-party content.

        Recorded with the result; for older rows the tool's spec decides, and a tool that
        no longer exists (a removed MCP tool) is treated as untrusted.
        """
        flag = (call.result or {}).get("untrusted")
        if isinstance(flag, bool):
            return flag
        tool = self.registry.get(call.tool_name)
        return True if tool is None else tool.untrusted_output

    def _outcome(self, call: ToolCall) -> ToolOutcome:
        """The outcome of a call that already exists (replay, resume, approval wait).

        A replayed result is wrapped and taints the run exactly as on the first run, so
        a crash between the tool's commit and the run's commit cannot drop the taint.
        """
        error = call.error or {}
        tainted = False
        if call.status == Status.SUCCEEDED:
            content = _truncate(json.dumps((call.result or {}).get("output"), ensure_ascii=False))
            if self._untrusted(call):
                content = wrap_untrusted(call.tool_name, content)
                tainted = True
        else:
            content = str(error.get("message", ""))
        return ToolOutcome(
            tool_call_id=call.id,
            tool_name=call.tool_name,
            status=call.status,
            content=content,
            is_error=call.status not in {Status.SUCCEEDED, Status.AWAITING_APPROVAL},
            approval_id=call.approval_id,
            tainted=tainted,
        )


async def list_for_run(db: AsyncSession, owner_id: uuid.UUID, run_id: uuid.UUID) -> list[ToolCall]:
    rows = await db.execute(
        select(ToolCall)
        .where(ToolCall.owner_id == owner_id, ToolCall.run_id == run_id)
        .order_by(ToolCall.seq, ToolCall.created_at)
    )
    return list(rows.scalars())


async def redact_for_runs(db: AsyncSession, owner_id: uuid.UUID, run_ids: list[uuid.UUID]) -> None:
    """Remove parameters and results of finished runs' tool calls (hashes stay)."""
    if run_ids:
        await db.execute(
            update(ToolCall)
            .where(ToolCall.owner_id == owner_id, ToolCall.run_id.in_(run_ids))
            .values(params={}, result=None)
        )


async def mark_interrupted(db: AsyncSession, *, run_id: uuid.UUID | None = None) -> int:
    """After a crash: calls caught mid-execution become ``uncertain`` (never re-run).

    Scoped to one run when ``run_id`` is given (other workers may be executing tools).
    """
    now = utcnow()
    scope = [ToolCall.run_id == run_id] if run_id is not None else []
    executing = await db.execute(
        update(ToolCall)
        .where(ToolCall.status == Status.EXECUTING, *scope)
        .values(
            status=Status.UNCERTAIN,
            ended_at=now,
            error={
                "kind": "interrupted",
                "message": "Process stopped during execution; outcome unknown.",
            },
        )
        .returning(ToolCall.id)
    )
    proposed = await db.execute(
        update(ToolCall)
        .where(ToolCall.status == Status.PROPOSED, *scope)
        .values(
            status=Status.FAILED,
            ended_at=now,
            error={"kind": "interrupted", "message": "Process stopped before execution."},
        )
        .returning(ToolCall.id)
    )
    return len(executing.all()) + len(proposed.all())


async def redact_runs(db: AsyncSession, run_ids: list[uuid.UUID]) -> None:
    """Retention: drop parameters and results of these runs' calls (hashes stay)."""
    if run_ids:
        await db.execute(
            update(ToolCall).where(ToolCall.run_id.in_(run_ids)).values(params={}, result=None)
        )


async def delete_for_runs(db: AsyncSession, run_ids: list[uuid.UUID]) -> None:
    if run_ids:
        await db.execute(delete(ToolCall).where(ToolCall.run_id.in_(run_ids)))
