"""Conversation operations and the chat completion hook."""

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from simai.chat.models import Conversation, Message
from simai.chat.prompt import system_prompt
from simai.context.engine import BuiltContext, ContextEngine
from simai.core.classification import DataClass
from simai.core.clock import utcnow
from simai.harness.engine import Harness
from simai.harness.models import Run
from simai.harness.state import RunBudgets
from simai.llm.types import ChatMessage
from simai.profile import service as profiles

RUN_KIND = "chat"
MAX_MESSAGE_CHARS = 20_000
HISTORY_MESSAGES = 30
HISTORY_CHARS = 60_000
TITLE_CHARS = 60


class ConversationNotFoundError(LookupError):
    pass


class ConversationBusyError(RuntimeError):
    """A run for this conversation is still active."""


@dataclass(frozen=True, slots=True)
class ChatSettings:
    assistant_name: str
    route: list[str]
    locale: str
    timezone: str
    budgets: RunBudgets
    # Highest data class every model in the route may receive (context selection).
    ceiling: DataClass = DataClass.PERSONAL


def trigger_ref(conversation_id: uuid.UUID) -> str:
    return f"conversation:{conversation_id}"


async def create_conversation(
    db: AsyncSession, owner_id: uuid.UUID, title: str | None = None
) -> Conversation:
    conversation = Conversation(owner_id=owner_id, title=(title or "").strip()[:200])
    db.add(conversation)
    await db.flush()
    return conversation


async def list_conversations(db: AsyncSession, owner_id: uuid.UUID) -> list[Conversation]:
    rows = await db.execute(
        select(Conversation)
        .where(Conversation.owner_id == owner_id)
        .order_by(Conversation.updated_at.desc())
        .limit(200)
    )
    return list(rows.scalars())


async def get_conversation(
    db: AsyncSession, owner_id: uuid.UUID, conversation_id: uuid.UUID
) -> Conversation:
    conversation = (
        await db.execute(
            select(Conversation).where(
                Conversation.id == conversation_id, Conversation.owner_id == owner_id
            )
        )
    ).scalar_one_or_none()
    if conversation is None:
        raise ConversationNotFoundError(str(conversation_id))
    return conversation


async def delete_conversation(
    db: AsyncSession, owner_id: uuid.UUID, conversation_id: uuid.UUID
) -> None:
    deleted = (
        await db.execute(
            delete(Conversation)
            .where(Conversation.id == conversation_id, Conversation.owner_id == owner_id)
            .returning(Conversation.id)
        )
    ).scalar_one_or_none()
    if deleted is None:
        raise ConversationNotFoundError(str(conversation_id))


async def list_messages(db: AsyncSession, conversation: Conversation) -> list[Message]:
    rows = await db.execute(
        select(Message)
        .where(Message.conversation_id == conversation.id)
        .order_by(Message.created_at, Message.id)
    )
    return list(rows.scalars())


def _history(messages: list[Message]) -> list[ChatMessage]:
    """Recent successful turns, newest last, within a size limit; starts with a user turn."""
    usable = [m for m in messages if m.role == "user" or (m.status == "ok" and m.content)]
    picked: list[Message] = []
    size = 0
    for message in reversed(usable[-HISTORY_MESSAGES:]):
        size += len(message.content)
        if size > HISTORY_CHARS and picked:
            break
        picked.append(message)
    picked.reverse()
    while picked and picked[0].role != "user":
        picked.pop(0)
    history: list[ChatMessage] = []
    for message in picked:
        if history and history[-1].role == message.role:
            # Two user turns in a row (a previous run failed): merge them.
            history[-1].content.extend(ChatMessage.user_text(message.content).content)
        elif message.role == "user":
            history.append(ChatMessage.user_text(message.content))
        else:
            history.append(ChatMessage.assistant_text(message.content))
    return history


async def post_user_message(
    db: AsyncSession,
    harness: Harness,
    *,
    owner_id: uuid.UUID,
    conversation_id: uuid.UUID,
    content: str,
    settings: ChatSettings,
    context: ContextEngine | None = None,
) -> tuple[Message, Run, BuiltContext]:
    text = content.strip()
    if not text or len(text) > MAX_MESSAGE_CHARS:
        raise ValueError(f"Message must be 1-{MAX_MESSAGE_CHARS} characters")
    conversation = await get_conversation(db, owner_id, conversation_id)
    if await harness.active_run(db, trigger_ref(conversation.id)) is not None:
        raise ConversationBusyError("The assistant is still working on this conversation")
    message = Message(conversation_id=conversation.id, owner_id=owner_id, role="user", content=text)
    db.add(message)
    if not conversation.title:
        conversation.title = text.splitlines()[0][:TITLE_CHARS]
    conversation.updated_at = utcnow()
    await db.flush()
    history = _history(await list_messages(db, conversation))
    built = (
        await context.build_chat(db, owner_id, text, ceiling=settings.ceiling)
        if context is not None
        else BuiltContext()
    )
    run = await harness.create_run(
        db,
        owner_id=owner_id,
        kind=RUN_KIND,
        trigger_ref=trigger_ref(conversation.id),
        system=system_prompt(
            assistant_name=settings.assistant_name,
            locale=settings.locale,
            timezone=settings.timezone,
            personality=await profiles.personality(db, owner_id),
        ),
        messages=history,
        route=settings.route,
        data_class=max(DataClass.PERSONAL, built.data_class, key=lambda d: d.rank),
        timezone=settings.timezone,
        budgets=settings.budgets,
        # Only the current turn carries the memory block; stored messages stay raw.
        context=built.block if built.items else None,
    )
    message.run_id = run.id
    if context is not None:
        await context.save_snapshot(db, owner_id, run.id, built)
    await db.flush()
    return message, run, built


async def on_run_finished(db: AsyncSession, run: Run, text: str, outcome: str) -> dict[str, Any]:
    """Completion hook: store the assistant's reply (or the failure) in the conversation."""
    conversation_id = uuid.UUID(run.trigger_ref.removeprefix("conversation:"))
    conversation = (
        await db.execute(select(Conversation).where(Conversation.id == conversation_id))
    ).scalar_one_or_none()
    if conversation is None:  # deleted while the run was active
        return {}
    message = Message(
        conversation_id=conversation.id,
        owner_id=run.owner_id,
        role="assistant",
        content=text,
        status=outcome,
        run_id=run.id,
    )
    db.add(message)
    conversation.updated_at = utcnow()
    await db.flush()
    return message_out(message)


def message_out(message: Message) -> dict[str, Any]:
    return {
        "id": str(message.id),
        "conversation_id": str(message.conversation_id),
        "role": message.role,
        "content": message.content,
        "status": message.status,
        "run_id": str(message.run_id) if message.run_id else None,
        "created_at": message.created_at.isoformat(),
    }
