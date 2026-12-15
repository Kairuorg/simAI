"""Read and update the assistant profile."""

import re
import unicodedata
import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from simai.core.clock import utcnow
from simai.profile.models import AssistantProfile
from simai.profile.personality import (
    Character,
    Personality,
    load_character,
    load_personality,
)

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


class Autonomy(StrEnum):
    """What the assistant may start on its own (ADR-0014). Policy still applies on top."""

    PASSIVE = "passive"  # nothing proactive
    INFORMATIVE = "informative"  # notifications; automations with read-only tools
    SUGGESTIVE = "suggestive"  # + reversible writes (drafts, notes, memory proposals)
    CONTROLLED = "controlled"  # + sensitive reads and external communication (approval)
    ADVANCED = "advanced"  # every tool the policy offers


DEFAULT_AUTONOMY = Autonomy.INFORMATIVE
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def normalize_quiet_hours(start: str | None, end: str | None) -> tuple[str | None, str | None]:
    if start is None and end is None:
        return None, None
    if start is None or end is None or not _HHMM.match(start) or not _HHMM.match(end):
        raise InvalidProfileError("Quiet hours need a start and an end as HH:MM")
    if start == end:
        raise InvalidProfileError("Quiet hours start and end must differ")
    return start, end


async def save_proactive(
    db: AsyncSession,
    owner_id: uuid.UUID,
    *,
    autonomy_level: str,
    quiet_hours_start: str | None,
    quiet_hours_end: str | None,
) -> AssistantProfile:
    try:
        level = Autonomy(autonomy_level)
    except ValueError as exc:
        raise InvalidProfileError("Unknown autonomy level") from exc
    start, end = normalize_quiet_hours(quiet_hours_start, quiet_hours_end)
    profile = await get(db, owner_id)
    if profile is None:
        profile = AssistantProfile(owner_id=owner_id, assistant_name=DEFAULT_NAME)
        db.add(profile)
    profile.autonomy_level = level
    profile.quiet_hours_start = start
    profile.quiet_hours_end = end
    await db.flush()
    return profile


async def autonomy(db: AsyncSession, owner_id: uuid.UUID) -> Autonomy:
    profile = await get(db, owner_id)
    if profile is None or not profile.autonomy_level:
        return DEFAULT_AUTONOMY
    try:
        return Autonomy(profile.autonomy_level)
    except ValueError:
        return Autonomy.PASSIVE  # unknown value: fail closed


async def mark_errors_seen(db: AsyncSession, owner_id: uuid.UUID, now: datetime) -> None:
    """The owner looked at the failures; the companion stops showing "error"."""
    profile = await _ensure(db, owner_id)
    profile.companion_errors_seen_at = now
    await db.flush()


async def _ensure(db: AsyncSession, owner_id: uuid.UUID) -> AssistantProfile:
    profile = await get(db, owner_id)
    if profile is None:
        profile = AssistantProfile(owner_id=owner_id, assistant_name=DEFAULT_NAME)
        db.add(profile)
    return profile


async def personality(db: AsyncSession, owner_id: uuid.UUID) -> Personality:
    profile = await get(db, owner_id)
    return load_personality(profile.personality if profile else None)


async def character(db: AsyncSession, owner_id: uuid.UUID) -> Character:
    profile = await get(db, owner_id)
    return load_character(profile.character if profile else None)


async def save_personality(
    db: AsyncSession, owner_id: uuid.UUID, value: Personality
) -> Personality:
    profile = await _ensure(db, owner_id)
    profile.personality = value.model_dump(mode="json")
    await db.flush()
    return value


async def save_character(db: AsyncSession, owner_id: uuid.UUID, value: Character) -> Character:
    profile = await _ensure(db, owner_id)
    profile.character = value.model_dump(mode="json")
    await db.flush()
    return value
