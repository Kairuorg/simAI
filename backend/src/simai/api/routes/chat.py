"""Conversations, messages, runs and the run event stream (SSE)."""

import json
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from simai.api.deps import DbDep, RuntimeDep, SessionDep, api_error
from simai.chat import service as chat
from simai.context import engine as context_engine
from simai.harness.models import Run
from simai.harness.state import RunStatus
from simai.policy import approvals
from simai.profile import service as profiles
from simai.tools import executor as tool_calls

router = APIRouter(prefix="/api", tags=["chat"])


class ConversationOut(BaseModel):
    id: str
    title: str
    created_at: datetime
    updated_at: datetime


class ConversationIn(BaseModel):
    title: str | None = Field(default=None, max_length=200)


class MessageIn(BaseModel):
    content: str = Field(min_length=1, max_length=chat.MAX_MESSAGE_CHARS)


class RunRef(BaseModel):
    id: str
    status: str


class ConversationDetailOut(BaseModel):
    conversation: ConversationOut
    messages: list[dict[str, Any]]
    active_run: RunRef | None


class PostMessageOut(BaseModel):
    message: dict[str, Any]
    run: RunRef


def _conversation_out(c: Any) -> ConversationOut:
    return ConversationOut(
        id=str(c.id), title=c.title, created_at=c.created_at, updated_at=c.updated_at
    )


def approval_out(a: Any) -> dict[str, Any]:
    return {
        "id": str(a.id),
        "run_id": str(a.run_id),
        "tool_call_id": str(a.tool_call_id),
        "tool_name": a.tool_name,
        "category": a.category,
        "display": a.display,
        "reason": a.reason,
        "status": a.status,
        "created_at": a.created_at.isoformat(),
        "expires_at": a.expires_at.isoformat(),
        "decided_at": a.decided_at.isoformat() if a.decided_at else None,
    }


def run_out(run: Run) -> dict[str, Any]:
    return {
        "id": str(run.id),
        "status": run.status,
        "kind": run.kind,
        "route": run.route,
        "usage": run.usage,
        "budgets": run.budgets,
        "tainted": run.tainted,
        "error": run.error,
        "created_at": run.created_at.isoformat(),
        "ended_at": run.ended_at.isoformat() if run.ended_at else None,
    }


@router.get("/conversations")
async def list_conversations(current: SessionDep, db: DbDep) -> list[ConversationOut]:
    rows = await chat.list_conversations(db, current.user.id)
    await db.commit()
    return [_conversation_out(c) for c in rows]


@router.post("/conversations", status_code=status.HTTP_201_CREATED)
async def create_conversation(
    body: ConversationIn, current: SessionDep, db: DbDep
) -> ConversationOut:
    conversation = await chat.create_conversation(db, current.user.id, body.title)
    await db.commit()
    return _conversation_out(conversation)


async def _conversation(db: DbDep, owner_id: uuid.UUID, conversation_id: uuid.UUID) -> Any:
    try:
        return await chat.get_conversation(db, owner_id, conversation_id)
    except chat.ConversationNotFoundError as exc:
        raise api_error(404, "not_found", "Conversation not found") from exc


@router.get("/conversations/{conversation_id}")
async def get_conversation(
    conversation_id: uuid.UUID, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> ConversationDetailOut:
    conversation = await _conversation(db, current.user.id, conversation_id)
    messages = await chat.list_messages(db, conversation)
    active = await runtime.harness.active_run(db, chat.trigger_ref(conversation.id))
    await db.commit()
    return ConversationDetailOut(
        conversation=_conversation_out(conversation),
        messages=[chat.message_out(m) for m in messages],
        active_run=RunRef(id=str(active.id), status=active.status) if active else None,
    )


@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(
    conversation_id: uuid.UUID, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> Response:
    conversation = await _conversation(db, current.user.id, conversation_id)
    if await runtime.harness.active_run(db, chat.trigger_ref(conversation.id)) is not None:
        raise api_error(409, "conversation_busy", "Cancel the active run first")
    # Runs, tool calls and approvals outlive the conversation (activity, costs, audit),
    # but their copies of the conversation's content must not.
    run_ids = await runtime.harness.forget_runs(
        db, current.user.id, chat.trigger_ref(conversation.id)
    )
    await tool_calls.redact_for_runs(db, current.user.id, run_ids)
    await approvals.redact_for_runs(db, current.user.id, run_ids)
    await chat.delete_conversation(db, current.user.id, conversation.id)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/conversations/{conversation_id}/messages", status_code=status.HTTP_202_ACCEPTED)
async def post_message(
    conversation_id: uuid.UUID, body: MessageIn, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> PostMessageOut:
    profile = await profiles.get(db, current.user.id)
    route = runtime.route_for(profile.chat_model if profile else None)
    if not any(runtime.gateway.availability(m).available for m in route):
        raise api_error(409, "no_model_configured", "No configured model provider is available")
    settings = chat.ChatSettings(
        assistant_name=profile.assistant_name if profile else profiles.DEFAULT_NAME,
        route=route,
        locale=current.user.locale,
        timezone=current.user.timezone,
        budgets=runtime.budgets(),
        ceiling=runtime.route_ceiling(route),
    )
    try:
        message, run, built = await chat.post_user_message(
            db,
            runtime.harness,
            owner_id=current.user.id,
            conversation_id=conversation_id,
            content=body.content,
            settings=settings,
            context=runtime.context,
        )
    except chat.ConversationNotFoundError as exc:
        raise api_error(404, "not_found", "Conversation not found") from exc
    except chat.ConversationBusyError as exc:
        raise api_error(409, "conversation_busy", str(exc)) from exc
    except ValueError as exc:
        raise api_error(422, "invalid_input", str(exc)) from exc
    await db.commit()
    # Open the event channel before responding so the client never sees an empty stream.
    await runtime.bus.publish(run.id, "run.status", {"status": RunStatus.QUEUED})
    if built.items:
        await runtime.bus.publish(
            run.id,
            "context.used",
            {
                "items": [
                    {"id": str(i.id), "type": i.type, "preview": i.content[:120]}
                    for i in built.items
                ]
            },
        )
    runtime.harness.start(run.id)
    return PostMessageOut(
        message=chat.message_out(message), run=RunRef(id=str(run.id), status=run.status)
    )


async def _run(db: DbDep, runtime: RuntimeDep, owner_id: uuid.UUID, run_id: uuid.UUID) -> Run:
    run = await runtime.harness.get_run(db, run_id, owner_id)
    if run is None:
        raise api_error(404, "not_found", "Run not found")
    return run


@router.get("/runs/{run_id}")
async def get_run(
    run_id: uuid.UUID, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> dict[str, Any]:
    run = await _run(db, runtime, current.user.id, run_id)
    calls = await tool_calls.list_for_run(db, current.user.id, run.id)
    pending = await approvals.list_for_owner(db, current.user.id, run_id=run.id)
    snapshot = await context_engine.get_snapshot(db, current.user.id, run.id)
    await db.commit()
    return {
        **run_out(run),
        "context": snapshot.items if snapshot else [],
        "tool_calls": [
            {
                "id": str(c.id),
                "name": c.tool_name,
                "status": c.status,
                "decision": c.decision,
                "rule": c.decision_rule,
                "error": c.error,
                "approval_id": str(c.approval_id) if c.approval_id else None,
            }
            for c in calls
        ],
        "approvals": [approval_out(a) for a in pending],
    }


@router.post("/runs/{run_id}/cancel", status_code=status.HTTP_202_ACCEPTED)
async def cancel_run(
    run_id: uuid.UUID, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> RunRef:
    run = await _run(db, runtime, current.user.id, run_id)
    await runtime.harness.request_cancel(db, run)
    return RunRef(id=str(run.id), status=run.status)


def _sse(event: str, data: dict[str, Any], event_id: int | None = None) -> str:
    head = f"id: {event_id}\n" if event_id is not None else ""
    return f"{head}event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


@router.get("/runs/{run_id}/events")
async def run_events(
    run_id: uuid.UUID,
    request: Request,
    current: SessionDep,
    db: DbDep,
    runtime: RuntimeDep,
    after: int = Query(default=0, ge=0),
) -> StreamingResponse:
    run = await _run(db, runtime, current.user.id, run_id)
    snapshot = {"status": run.status, "error": run.error}
    await db.commit()
    header = request.headers.get("last-event-id", "")
    position = max(after, int(header) if header.isdigit() else 0)
    bus = runtime.bus

    async def stream() -> AsyncIterator[str]:
        yield "retry: 3000\n\n"
        if not bus.has(run_id):
            # No live channel (finished long ago, or server restarted): report the stored state.
            yield _sse("run.status", snapshot)
            return
        async for event in bus.subscribe(run_id, position):
            if await request.is_disconnected():
                return
            if event is None:
                yield ": keep-alive\n\n"
                continue
            yield _sse(event.type, event.data, event.seq)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
