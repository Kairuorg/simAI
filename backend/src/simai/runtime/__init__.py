"""Composition root: builds the gateway, tools, policy and harness from settings."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from simai.chat import service as chat
from simai.context.engine import ContextEngine
from simai.core.classification import DataClass
from simai.core.config import Settings
from simai.harness.engine import Harness
from simai.harness.events import RunEventBus
from simai.harness.state import RunBudgets
from simai.llm.adapters.anthropic import AnthropicProvider
from simai.llm.adapters.openai_compat import OpenAICompatProvider
from simai.llm.catalog import Catalog, UnknownModelError, split_model_id
from simai.llm.embeddings import EmbeddingBackend, EmbeddingService
from simai.llm.gateway import ModelGateway
from simai.llm.types import ChatProvider
from simai.memory.service import Memory
from simai.memory.tools import memory_tools
from simai.notes.tools import NOTE_TOOLS
from simai.policy.engine import PolicyEngine
from simai.tools.builtin.clock import TIME_NOW
from simai.tools.executor import ToolExecutor
from simai.tools.registry import ToolRegistry
from simai.tools.spec import Tool

BUILTIN_TOOLS: tuple[Tool, ...] = (TIME_NOW, *NOTE_TOOLS)


def build_providers(settings: Settings) -> dict[str, ChatProvider]:
    providers: dict[str, ChatProvider] = {}
    if settings.anthropic_api_key is not None and settings.anthropic_api_key.get_secret_value():
        providers["anthropic"] = AnthropicProvider.create(
            api_key=settings.anthropic_api_key.get_secret_value(),
            base_url=settings.anthropic_base_url,
            connect_timeout=settings.model_connect_timeout_seconds,
            read_timeout=settings.model_read_timeout_seconds,
        )
    if settings.openai_compat_base_url:
        key = settings.openai_compat_api_key
        providers["openai_compat"] = OpenAICompatProvider.create(
            base_url=settings.openai_compat_base_url,
            api_key=key.get_secret_value() if key else None,
            connect_timeout=settings.model_connect_timeout_seconds,
            read_timeout=settings.model_read_timeout_seconds,
        )
    return providers


def provider_ceilings(settings: Settings) -> dict[str, DataClass]:
    return {
        "anthropic": settings.anthropic_max_data_class,
        "openai_compat": settings.openai_compat_max_data_class,
    }


def build_embedder(
    settings: Settings,
    providers: dict[str, ChatProvider],
    backend: EmbeddingBackend | None = None,
) -> EmbeddingService | None:
    """Embedding service for ``SIMAI_EMBEDDING_MODEL``, or None (full-text search only)."""
    if not settings.embedding_model:
        return None
    try:
        provider, _ = split_model_id(settings.embedding_model)
    except UnknownModelError:
        return None
    if backend is None:
        candidate = providers.get(provider)
        backend = candidate if isinstance(candidate, OpenAICompatProvider) else None
    if backend is None:
        return None
    return EmbeddingService(
        model_id=settings.embedding_model,
        backend=backend,
        dims=settings.embedding_dims,
        max_data_class=provider_ceilings(settings)[provider],
        timeout=settings.embedding_timeout_seconds,
    )


@dataclass
class Runtime:
    settings: Settings
    catalog: Catalog
    gateway: ModelGateway
    registry: ToolRegistry
    executor: ToolExecutor
    bus: RunEventBus
    harness: Harness
    memory: Memory
    context: ContextEngine
    providers: dict[str, ChatProvider] = field(default_factory=dict[str, ChatProvider])

    def route_for(self, chat_model: str | None) -> list[str]:
        return [chat_model or self.settings.default_chat_model, *self.settings.fallback_model_ids]

    def route_ceiling(self, route: list[str]) -> DataClass:
        """Highest data class every available model in the route may receive."""
        ceilings = provider_ceilings(self.settings)
        allowed = [
            ceilings[self.catalog.get(m).provider]
            for m in route
            if self.gateway.availability(m).available
        ]
        return min(allowed, key=lambda d: d.rank) if allowed else DataClass.PUBLIC

    def budgets(self) -> RunBudgets:
        s = self.settings
        return RunBudgets(
            max_iterations=s.run_max_iterations,
            max_cost_usd=s.run_max_cost_usd,
            daily_limit_usd=s.daily_cost_limit_usd,
            wall_clock_seconds=s.run_wall_clock_seconds,
        )


def build_runtime(
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    providers: dict[str, ChatProvider] | None = None,
    tools: tuple[Tool, ...] = BUILTIN_TOOLS,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    embedding_backend: EmbeddingBackend | None = None,
) -> Runtime:
    providers = build_providers(settings) if providers is None else providers
    catalog = Catalog.load()
    ceilings = provider_ceilings(settings)
    gateway = ModelGateway(catalog, providers, ceilings, sleep=sleep)
    configured = [ceilings[name] for name in providers if name in ceilings]
    memory = Memory(
        build_embedder(settings, providers, embedding_backend),
        tool_ceiling=min(configured, key=lambda d: d.rank) if configured else DataClass.PERSONAL,
    )
    context = ContextEngine(
        memory, max_items=settings.memory_context_items, max_chars=settings.memory_context_chars
    )
    registry = ToolRegistry((*tools, *memory_tools(memory)))
    executor = ToolExecutor(
        registry,
        PolicyEngine.load(),
        approval_ttl=timedelta(minutes=settings.approval_ttl_minutes),
        emergency_stop=lambda: settings.emergency_stop,
    )
    bus = RunEventBus()
    harness = Harness(
        sessionmaker, gateway, executor, bus, hooks={chat.RUN_KIND: chat.on_run_finished}
    )
    return Runtime(
        settings, catalog, gateway, registry, executor, bus, harness, memory, context, providers
    )
