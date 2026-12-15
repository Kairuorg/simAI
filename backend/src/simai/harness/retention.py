"""Retention for agent runs (see PRIVACY.md).

- After ``content_days`` a finished run keeps its status, usage, errors and hashes, but
  not the transcript, tool parameters/results or approval previews.
- After ``metadata_days`` the run and its tool calls, approvals and context snapshot
  are deleted.
"""

import uuid
from datetime import datetime

from sqlalchemy import ColumnElement, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from simai.context.engine import delete_snapshots
from simai.harness.models import Run, RunEventRow
from simai.harness.state import ACTIVE_STATUSES, Checkpoint
from simai.policy import approvals
from simai.tools import executor as tool_calls


def _finished_before(cutoff: datetime) -> ColumnElement[bool]:
    return Run.status.not_in(list(ACTIVE_STATUSES)) & (
        func.coalesce(Run.ended_at, Run.created_at) < cutoff
    )


async def forget_content(db: AsyncSession, cutoff: datetime, *, batch: int = 500) -> int:
    """Strip transcripts and tool payloads of runs that finished before ``cutoff``."""
    runs = list(
        (
            await db.execute(
                select(Run)
                .where(
                    _finished_before(cutoff),
                    func.jsonb_array_length(Run.checkpoint["messages"]) > 0,
                )
                .limit(batch)
            )
        ).scalars()
    )
    ids: list[uuid.UUID] = []
    for run in runs:
        cp = Checkpoint.model_validate(run.checkpoint)
        cp.messages, cp.history_len, cp.context, cp.pending = [], 0, None, None
        run.checkpoint = cp.model_dump(mode="json")
        ids.append(run.id)
    await tool_calls.redact_runs(db, ids)
    await approvals.redact_runs(db, ids)
    await db.flush()
    return len(ids)


async def delete_old(db: AsyncSession, cutoff: datetime, *, batch: int = 1000) -> int:
    """Delete runs (and what belongs to them) that finished before ``cutoff``."""
    ids = list(
        (await db.execute(select(Run.id).where(_finished_before(cutoff)).limit(batch))).scalars()
    )
    if not ids:
        return 0
    await tool_calls.delete_for_runs(db, ids)
    await approvals.delete_for_runs(db, ids)
    await delete_snapshots(db, ids)
    await db.execute(delete(RunEventRow).where(RunEventRow.run_id.in_(ids)))
    await db.execute(delete(Run).where(Run.id.in_(ids)))
    return len(ids)
