"""FastAPI application factory."""

import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import timedelta

import httpx2
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncEngine

from simai import __version__
from simai.api.middleware import OriginCheckMiddleware, SecurityHeadersMiddleware
from simai.api.ratelimit import RateLimiter
from simai.api.routes import activity, assistant, health, memory
from simai.api.routes import approvals as approval_routes
from simai.api.routes import auth as auth_routes
from simai.api.routes import chat as chat_routes
from simai.api.routes import companion as companion_routes
from simai.api.routes import feeds as feed_routes
from simai.api.routes import integrations as integration_routes
from simai.api.routes import mcp as mcp_routes
from simai.api.routes import proactive as proactive_routes
from simai.api.routes import push as push_routes
from simai.api.routes import security as security_routes
from simai.api.routes import workflows as workflow_routes
from simai.auth import service as auth
from simai.core.config import Environment, Settings, get_settings
from simai.core.db import create_sessionmaker, engine_for
from simai.core.pg import Listener
from simai.harness.events import CHANNEL as RUN_EVENTS_CHANNEL
from simai.integrations.calendar import CalendarProvider
from simai.llm.embeddings import EmbeddingBackend
from simai.llm.types import ChatProvider
from simai.runtime import BUILTIN_TOOLS, Runtime, build_runtime
from simai.runtime.background import Background
from simai.stream.service import CHANNEL as CLIENT_EVENTS_CHANNEL
from simai.tools.spec import Tool
from simai.vault.keyring import Keyring

logger = logging.getLogger(__name__)


async def _announce_setup_code(app: FastAPI, settings: Settings) -> None:
    async with app.state.sessionmaker() as db:
        code = await auth.issue_setup_token(db, timedelta(minutes=settings.setup_token_ttl_minutes))
        await db.commit()
    if code:
        # Intentionally printed once: the operator needs it to create the first account.
        # It is single-use, expires, and is invalidated on every restart.
        logger.warning(
            "SETUP REQUIRED - open %s and enter this one-time setup code (valid %d min): %s",
            settings.public_url.rstrip("/") + "/setup",
            settings.setup_token_ttl_minutes,
            code,
        )


def _start_background(
    app: FastAPI, runtime: Runtime, engine: AsyncEngine, stop: asyncio.Event
) -> asyncio.Task[None]:
    """Embedded mode: run jobs and the scheduler inside the API process."""
    app.state.background = Background(runtime, app.state.sessionmaker, engine)
    return asyncio.create_task(app.state.background.run(stop), name="background")


def create_app(
    settings: Settings | None = None,
    *,
    providers: dict[str, ChatProvider] | None = None,
    tools: tuple[Tool, ...] | None = None,
    embedding_backend: EmbeddingBackend | None = None,
    calendar: CalendarProvider | None = None,
    http_transport: httpx2.AsyncBaseTransport | None = None,
) -> FastAPI:
    """Build the app. Keyword arguments are test overrides (providers, tools, calendar...)."""
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        engine = engine_for(
            settings, jobs=settings.worker_concurrency if settings.embedded_worker else 0
        )
        app.state.engine = engine
        app.state.sessionmaker = create_sessionmaker(engine)
        if settings.master_key_file is not None:
            app.state.keyring = Keyring.from_file(settings.master_key_file)
        else:
            app.state.keyring = None
            logger.warning("SIMAI_MASTER_KEY_FILE not set: secret storage is disabled")
        runtime = build_runtime(
            settings,
            app.state.sessionmaker,
            providers=providers,
            tools=BUILTIN_TOOLS if tools is None else tools,
            embedding_backend=embedding_backend,
            calendar=calendar,
            keyring=app.state.keyring,
            http_transport=http_transport,
        )
        app.state.runtime = runtime
        if not runtime.providers:
            logger.warning(
                "No model provider configured: "
                "set ANTHROPIC_API_KEY or SIMAI_OPENAI_COMPAT_BASE_URL"
            )
        if settings.emergency_stop:
            logger.warning("EMERGENCY STOP is active: all tool calls are denied")
        # API processes listen for run events (SSE); workers execute runs.
        listener = Listener(engine, RUN_EVENTS_CHANNEL, CLIENT_EVENTS_CHANNEL)
        runtime.bus.listener = runtime.client_bus.listener = listener
        await listener.start()
        await _announce_setup_code(app, settings)
        stop = asyncio.Event()
        background = (
            _start_background(app, runtime, engine, stop) if settings.embedded_worker else None
        )
        try:
            yield
        finally:
            stop.set()
            if background is not None:
                await background
            await listener.close()
            await runtime.aclose()
            await engine.dispose()

    app = FastAPI(
        title="SimAI API",
        version=__version__,
        lifespan=lifespan,
        # No public schema/docs outside dev.
        openapi_url="/api/openapi.json" if settings.env is Environment.DEV else None,
        docs_url="/api/docs" if settings.env is Environment.DEV else None,
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.auth_rate_limiter = RateLimiter(max_events=10, window_seconds=15 * 60)

    @app.exception_handler(HTTPException)
    async def _http_error(_: Request, exc: HTTPException) -> JSONResponse:  # pyright: ignore[reportUnusedFunction]
        detail = (
            exc.detail
            if isinstance(exc.detail, dict)
            else {"error": "http_error", "message": str(exc.detail)}
        )
        return JSONResponse(detail, status_code=exc.status_code, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:  # pyright: ignore[reportUnusedFunction]
        # Return field locations only, never the submitted values (may contain passwords).
        fields = [".".join(str(p) for p in err.get("loc", ())) for err in exc.errors()]
        return JSONResponse(
            {"error": "invalid_input", "message": "Invalid request", "fields": fields},
            status_code=422,
        )

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:  # pyright: ignore[reportUnusedFunction]
        logger.exception("unhandled_error", exc_info=exc)
        return JSONResponse(
            {"error": "internal_error", "message": "Internal server error"}, status_code=500
        )

    for module in (
        health,
        auth_routes,
        assistant,
        chat_routes,
        approval_routes,
        activity,
        memory,
        proactive_routes,
        integration_routes,
        workflow_routes,
        push_routes,
        feed_routes,
        mcp_routes,
        companion_routes,
        security_routes,
    ):
        app.include_router(module.router)

    app.add_middleware(OriginCheckMiddleware, allowed_origin=settings.public_origin)
    app.add_middleware(SecurityHeadersMiddleware, hsts=settings.cookie_secure)
    return app
