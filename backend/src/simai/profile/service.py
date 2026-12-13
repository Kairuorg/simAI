"""Read and update the assistant profile."""

import unicodedata
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from simai.core.clock import utcnow
from simai.profile.models import AssistantProfile

DEFAULT_NAME = "SimAI"
MAX_NAME_LENGTH = 40


class InvalidProfileError(ValueError):
    pass


def normalize_name(name: str) -> str:
    cleaned = unicodedata.normalize("NFC", name).strip()
    if not cleaned or len(cleaned) > MAX_NAME_LENGTH:
        raise InvalidProfileError(f"Name must be 1-{MAX_NAME_LENGTH} characters")
    if any(unicodedata.category(ch).startswith("C") for ch in cleaned):
        raise InvalidProfileError("Name contains control characters")
    return cleaned


async def get(db: AsyncSession, owner_id: uuid.UUID) -> AssistantProfile | None:
    return (
        await db.execute(select(AssistantProfile).where(AssistantProfile.owner_id == owner_id))
    ).scalar_one_or_none()


async def save(
    db: AsyncSession, owner_id: uuid.UUID, *, assistant_name: str, chat_model: str | None
) -> AssistantProfile:
    name = normalize_name(assistant_name)
    profile = await get(db, owner_id)
    if profile is None:
        profile = AssistantProfile(owner_id=owner_id, assistant_name=name)
        db.add(profile)
    profile.assistant_name = name
    profile.chat_model = chat_model
    if profile.onboarding_completed_at is None:
        profile.onboarding_completed_at = utcnow()
    await db.flush()
    return profile
