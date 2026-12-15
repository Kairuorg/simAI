"""Assistant profile (onboarding) and model catalog endpoints."""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from simai.api.deps import DbDep, RuntimeDep, SessionDep, api_error
from simai.audit import service as audit
from simai.llm.adapters.openai_compat import OpenAICompatProvider
from simai.llm.catalog import UnknownModelError
from simai.profile import service as profiles
from simai.profile.personality import Character, Personality

router = APIRouter(prefix="/api", tags=["assistant"])


class ProfileOut(BaseModel):
    assistant_name: str
    chat_model: str | None
    effective_model: str
    onboarding_completed: bool


class ProfileIn(BaseModel):
    assistant_name: str = Field(min_length=1, max_length=40)
    chat_model: str | None = Field(default=None, max_length=128)


class ModelOut(BaseModel):
    id: str
    label: str
    provider: Literal["anthropic", "openai_compat"]
    local: bool
    tools: bool
    known: bool
    available: bool
    reason: str | None
    input_usd_per_mtok: str
    output_usd_per_mtok: str
    price_source: str


class ModelsOut(BaseModel):
    default_model: str
    fallback_models: list[str]
    models: list[ModelOut]


@router.get("/profile")
async def get_profile(current: SessionDep, db: DbDep, runtime: RuntimeDep) -> ProfileOut:
    profile = await profiles.get(db, current.user.id)
    await db.commit()
    chat_model = profile.chat_model if profile else None
    return ProfileOut(
        assistant_name=profile.assistant_name if profile else profiles.DEFAULT_NAME,
        chat_model=chat_model,
        effective_model=runtime.route_for(chat_model)[0],
        onboarding_completed=bool(profile and profile.onboarding_completed_at),
    )


@router.put("/profile")
async def put_profile(
    body: ProfileIn, current: SessionDep, db: DbDep, runtime: RuntimeDep
) -> ProfileOut:
    if body.chat_model is not None:
        try:
            runtime.catalog.get(body.chat_model)
        except UnknownModelError as exc:
            raise api_error(422, "unknown_model", "Unknown model") from exc
        if not runtime.gateway.availability(body.chat_model).available:
            raise api_error(422, "model_unavailable", "This model's provider is not configured")
    try:
        profile = await profiles.save(
            db, current.user.id, assistant_name=body.assistant_name, chat_model=body.chat_model
        )
    except profiles.InvalidProfileError as exc:
        raise api_error(422, "invalid_input", str(exc)) from exc
    await audit.record(
        db,
        action="profile.updated",
        actor="user",
        owner_id=current.user.id,
        details={"assistant_name": profile.assistant_name, "chat_model": profile.chat_model},
    )
    await db.commit()
    return ProfileOut(
        assistant_name=profile.assistant_name,
        chat_model=profile.chat_model,
        effective_model=runtime.route_for(profile.chat_model)[0],
        onboarding_completed=True,
    )


@router.get("/profile/personality")
async def get_personality(current: SessionDep, db: DbDep) -> Personality:
    value = await profiles.personality(db, current.user.id)
    await db.commit()
    return value


@router.put("/profile/personality")
async def put_personality(body: Personality, current: SessionDep, db: DbDep) -> Personality:
    """Text style only: no value here reaches the policy engine."""
    value = await profiles.save_personality(db, current.user.id, body)
    await audit.record(
        db,
        action="profile.personality_updated",
        actor="user",
        owner_id=current.user.id,
        details=value.model_dump(mode="json"),
    )
    await db.commit()
    return value


@router.get("/profile/character")
async def get_character(current: SessionDep, db: DbDep) -> Character:
    value = await profiles.character(db, current.user.id)
    await db.commit()
    return value


@router.put("/profile/character")
async def put_character(body: Character, current: SessionDep, db: DbDep) -> Character:
    value = await profiles.save_character(db, current.user.id, body)
    await audit.record(
        db,
        action="profile.character_updated",
        actor="user",
        owner_id=current.user.id,
        details=value.model_dump(mode="json"),
    )
    await db.commit()
    return value


@router.get("/models")
async def list_models(_: SessionDep, runtime: RuntimeDep) -> ModelsOut:
    ids = [m.id for m in runtime.catalog.all()]
    local = runtime.providers.get("openai_compat")
    if isinstance(local, OpenAICompatProvider):
        ids += [f"openai_compat:{name}" for name in await local.list_models()]
    models: list[ModelOut] = []
    for model_id in dict.fromkeys(ids):
        info = runtime.catalog.get(model_id)
        availability = runtime.gateway.availability(model_id)
        models.append(
            ModelOut(
                id=info.id,
                label=info.label,
                provider=info.provider,  # pyright: ignore[reportArgumentType]
                local=info.local,
                tools=info.tools,
                known=info.known,
                available=availability.available,
                reason=availability.reason,
                input_usd_per_mtok=str(info.input_usd_per_mtok),
                output_usd_per_mtok=str(info.output_usd_per_mtok),
                price_source=info.price_source,
            )
        )
    return ModelsOut(
        default_model=runtime.settings.default_chat_model,
        fallback_models=runtime.settings.fallback_model_ids,
        models=models,
    )
