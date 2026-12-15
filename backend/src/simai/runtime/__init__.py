"""Composition root: builds the gateway, tools, policy and harness from settings."""

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import timedelta

import httpx2
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from simai.auth import service as auth
from simai.chat import service as chat
from simai.context.engine import ContextEngine
from simai.core.classification import DataClass
from simai.core.config import Settings
from simai.core.netguard import NetGuard, OutboundPolicy
from simai.feeds.models import Feed, FeedItem
from simai.feeds.service import ITEM_EVENT, Feeds
from simai.feeds.tools import feeds_tools
from simai.goals.tools import GOAL_TOOLS
from simai.harness.engine import Harness
from simai.harness.events import RunEventBus
from simai.harness.state import RunBudgets, RunSettings
from simai.integrations.calendar import CalendarProvider, calendar_tools
from simai.integrations.google import GoogleClient, GoogleConfig
from simai.integrations.mail import MailProvider, mail_tools
from simai.integrations.models import Integration
from simai.integrations.service import GoogleCalendar, GoogleMail, Integrations
from simai.llm.adapters.anthropic import AnthropicProvider
from simai.llm.adapters.openai_compat import OpenAICompatProvider
from simai.llm.catalog import Catalog, UnknownModelError, split_model_id
from simai.llm.embeddings import EmbeddingBackend, EmbeddingService
from simai.llm.gateway import ModelGateway
from simai.llm.types import ChatProvider
from simai.mcp.models import McpServer
from simai.mcp.service import McpGateway
from simai.memory.service import Memory
from simai.memory.tools import memory_tools
from simai.mfa.service import Mfa
from simai.notes.tools import NOTE_TOOLS
from simai.notify import service as notify
from simai.notify.push import PushConfig, WebPush
from simai.policy.engine import PolicyEngine
from simai.proactive.engine import RUN_KIND as PROACTIVE_RUN
from simai.proactive.engine import Proactive
from simai.stream.service import ClientEventBus
from simai.tools.builtin.clock import TIME_NOW
from simai.tools.executor import ToolExecutor
from simai.tools.registry import ToolRegistry
from simai.tools.spec import Tool
from simai.vault.keyring import Keyring
from simai.vault.service import VaultService
from simai.workflows.briefing import briefing_workflow
from simai.workflows.engine import WorkflowEngine
from simai.workflows.followup import followup_workflow

BUILTIN_TOOLS: tuple[Tool, ...] = (TIME_NOW, *NOTE_TOOLS, *GOAL_TOOLS)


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
    client_bus: ClientEventBus
    harness: Harness
    memory: Memory
    context: ContextEngine
    proactive: Proactive
    integrations: Integrations
    workflows: WorkflowEngine
    feeds: Feeds
    mcp: McpGateway
    mfa: Mfa
    providers: dict[str, ChatProvider] = field(default_factory=dict[str, ChatProvider])
    calendar: CalendarProvider | None = None
    mail: MailProvider | None = None
    push: WebPush | None = None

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

    async def aclose(self) -> None:
        """Close provider HTTP clients."""
        with contextlib.suppress(Exception):
            await self.integrations.aclose()
        if self.push is not None:
            with contextlib.suppress(Exception):
                await self.push.aclose()
        for provider in self.providers.values():
            close = getattr(provider, "aclose", None)
            if close is not None:
                with contextlib.suppress(Exception):
                    await close()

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
    calendar: CalendarProvider | None = None,
    mail: MailProvider | None = None,
    keyring: Keyring | None = None,
    http_transport: httpx2.AsyncBaseTransport | None = None,
) -> Runtime:
    """Wire everything. ``calendar`` overrides the Google adapter (tests); without a
    calendar there is no calendar tool. ``keyring`` enables stored OAuth grants and
    ``http_transport`` replaces the network for integration calls (tests only)."""
    providers = build_providers(settings) if providers is None else providers
    integrations = build_integrations(settings, sessionmaker, keyring, http_transport)
    if calendar is None and integrations.configured():
        calendar = GoogleCalendar(integrations)
    if mail is None and integrations.configured():
        mail = GoogleMail(integrations)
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
    feeds = Feeds(
        sessionmaker,
        build_guard(settings, http_transport),
        max_feeds=settings.feeds_max_per_owner,
    )
    integration_tools = (
        *(calendar_tools(calendar) if calendar is not None else ()),
        *(mail_tools(mail) if mail is not None else ()),
        *feeds_tools(feeds),
    )
    registry = ToolRegistry((*tools, *memory_tools(memory), *integration_tools))
    mcp = McpGateway(
        sessionmaker,
        build_guard(settings, http_transport, mcp=True),
        VaultService(keyring) if keyring is not None else None,
        on_changed=notify_mcp_changed,
    )
    registry.add_provider(mcp)
    executor = ToolExecutor(
        registry,
        PolicyEngine.load(),
        approval_ttl=timedelta(minutes=settings.approval_ttl_minutes),
        emergency_stop=lambda: settings.emergency_stop,
    )
    bus = RunEventBus(sessionmaker)
    harness = Harness(
        sessionmaker, gateway, executor, bus, hooks={chat.RUN_KIND: chat.on_run_finished}
    )
    runtime = Runtime(
        settings,
        catalog,
        gateway,
        registry,
        executor,
        bus,
        ClientEventBus(sessionmaker),
        harness,
        memory,
        context,
        proactive=None,  # pyright: ignore[reportArgumentType] - set below
        integrations=integrations,
        workflows=None,  # pyright: ignore[reportArgumentType] - set below
        feeds=feeds,
        mcp=mcp,
        mfa=Mfa(
            VaultService(keyring) if keyring is not None else None,
            settings.public_url,
            settings.public_origin,
        ),
        providers=providers,
        calendar=calendar,
        mail=mail,
        push=build_push(settings, sessionmaker, keyring, http_transport),
    )

    def run_settings(chat_model: str | None) -> RunSettings:
        route = runtime.route_for(chat_model)
        return RunSettings(
            route=route, budgets=runtime.budgets(), ceiling=runtime.route_ceiling(route)
        )

    proactive = Proactive(
        sessionmaker,
        harness,
        registry,
        context,
        run_settings,
        max_runs_per_day=settings.proactive_max_runs_per_day,
        catchup_seconds=settings.schedule_catchup_seconds,
        emergency_stop=lambda: settings.emergency_stop,
    )
    runtime.proactive = proactive

    async def feed_item_event(db: AsyncSession, feed: Feed, item: FeedItem) -> None:
        # Source "rss" is not internal: runs triggered by it are tainted.
        await proactive.emit(
            db,
            feed.owner_id,
            type_=ITEM_EVENT,
            source="rss",
            dedupe_key=f"feed:{feed.id}:{item.guid_hash}",
            payload={
                "feed_id": str(feed.id),
                "feed_title": feed.title,
                "title": item.title,
                "link": item.link,
                "summary": item.summary,
                "published_at": item.published_at.isoformat() if item.published_at else None,
            },
            subject_ref=f"feed:{feed.id}",
        )

    feeds.sink = feed_item_event
    harness.hooks[PROACTIVE_RUN] = proactive.on_run_finished
    harness.pause_hooks[PROACTIVE_RUN] = proactive.on_run_paused
    runtime.workflows = WorkflowEngine(
        sessionmaker,
        harness,
        context,
        run_settings,
        [briefing_workflow(sessionmaker, calendar), followup_workflow(sessionmaker, mail)],
    )
    for kind in runtime.workflows.run_kinds:
        harness.hooks[kind] = runtime.workflows.on_run_finished
    return runtime


REAUTH_TEXT = {
    "tr": ("Google bağlantısını yenile", "Erişimin süresi doldu ya da geri alındı."),
    "en": ("Reconnect Google", "Access expired or was revoked."),
}


async def notify_reauth(db: AsyncSession, integration: Integration) -> None:
    """Tell the owner (high priority) that an integration must be connected again."""
    user = await auth.get_user(db, integration.owner_id)
    title, body = REAUTH_TEXT.get(user.locale if user else "tr", REAUTH_TEXT["tr"])
    await notify.create(
        db,
        integration.owner_id,
        kind="integration.reauth",
        title=title,
        body=body,
        priority=notify.Priority.HIGH,
        source={"integration_id": str(integration.id)},
        link="/integrations",
        group_key=f"integration:{integration.id}:reauth",
    )


def build_guard(
    settings: Settings, transport: httpx2.AsyncBaseTransport | None = None, *, mcp: bool = False
) -> NetGuard:
    """SSRF guard for owner-chosen URLs. MCP: 1 MB, 30 s (redirects are refused per call)."""
    policy = OutboundPolicy(
        allow_http=settings.outbound_allow_http,
        allow_hosts=settings.outbound_hosts,
        max_bytes=1024 * 1024 if mcp else 2 * 1024 * 1024,
        timeout_seconds=30.0 if mcp else 10.0,
    )
    return NetGuard(policy, transport=transport)


MCP_CHANGED_TEXT = {
    "tr": (
        "MCP aracı değişti: yeniden onay gerekiyor",
        "{server} sunucusundaki {count} aracın tanımı değişti ya da kaldırıldı. "
        "Bu araçlar sen yeniden inceleyip onaylayana kadar kullanılmayacak.",
    ),
    "en": (
        "MCP tool changed: review needed",
        "{count} tool(s) on {server} changed or disappeared. They stay off until you "
        "review and approve them again.",
    ),
}


async def notify_mcp_changed(db: AsyncSession, server: McpServer, tools: list[str]) -> None:
    user = await auth.get_user(db, server.owner_id)
    title, body = MCP_CHANGED_TEXT.get(user.locale if user else "tr", MCP_CHANGED_TEXT["tr"])
    await notify.create(
        db,
        server.owner_id,
        kind="mcp.changed",
        title=title,
        body=body.format(server=server.name, count=len(tools)),
        priority=notify.Priority.HIGH,
        source={"mcp_server_id": str(server.id)},
        link="/mcp",
        group_key=f"mcp:{server.id}:changed",
    )


def build_push(
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    keyring: Keyring | None,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> WebPush:
    config = PushConfig(
        hosts=tuple(settings.webpush_hosts),
        allow_http=settings.webpush_allow_http,
        subject=settings.webpush_contact,
        ttl_seconds=settings.webpush_ttl_seconds,
    )
    vault = VaultService(keyring) if keyring is not None else None
    return WebPush.create(sessionmaker, vault, config, transport)


def build_integrations(
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    keyring: Keyring | None,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> Integrations:
    config = GoogleConfig.from_settings(settings)
    google = GoogleClient.create(config, transport) if config is not None else None
    return Integrations(
        sessionmaker,
        VaultService(keyring) if keyring is not None else None,
        google,
        health_interval=timedelta(hours=settings.integration_health_hours),
        on_needs_reauth=notify_reauth,
    )
