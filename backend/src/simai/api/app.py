"""FastAPI application factory."""

import asyncio
import contextlib
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import timedelta

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from simai import __version__
from simai.api.middleware import OriginCheckMiddleware, SecurityHeadersMiddleware
from simai.api.ratelimit import RateLimiter
from simai.api.routes import activity, assistant, health, memory
from simai.api.routes import approvals as approval_routes
from simai.api.routes import auth as auth_routes
from simai.api.routes import chat as chat_routes
from simai.auth import service as auth
from simai.core.config import Environment, Settings, get_settings
from simai.core.db import create_engine, create_sessionmaker
from simai.llm.embeddings import EmbeddingBackend
from simai.llm.types import ChatProvider
from simai.runtime import BUILTIN_TOOLS, Runtime, build_runtime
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


MAINTENANCE_INTERVAL_SECONDS = 30.0


async def _maintenance(runtime: Runtime, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    """Periodic housekeeping: expire overdue approvals, embed memories missing a vector."""
    while True:
        await asyncio.sleep(MAINTENANCE_INTERVAL_SECONDS)
        try:
            await runtime.harness.expire_approvals()
        except Exception:
            logger.exception("maintenance_failed")
        try:
            async with sessionmaker() as db:
                if await runtime.memory.backfill(db):
                    await db.commit()
        except Exception:
            logger.exception("memory_backfill_failed")


async def _close_providers(runtime: Runtime) -> None:
    for provider in runtime.providers.values():
        close = getattr(provider, "aclose", None)
        if close is not None:
            with contextlib.suppress(Exception):
                await close()


def create_app(
    settings: Settings | None = None,
    *,
    providers: dict[str, ChatProvider] | None = None,
    tools: tuple[Tool, ...] | None = None,
    embedding_backend: EmbeddingBackend | None = None,
) -> FastAPI:
    """Build the app. ``providers``/``tools``/``embedding_backend`` are test overrides."""
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        engine = create_engine(settings.database_url.get_secret_value())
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
        )
        app.state.runtime = runtime
        if not runtime.providers:
            logger.warning(
                "No model provider configured: "
                "set ANTHROPIC_API_KEY or SIMAI_OPENAI_COMPAT_BASE_URL"
            )
        if settings.emergency_stop:
            logger.warning("EMERGENCY STOP is active: all tool calls are denied")
        interrupted = await runtime.harness.recover()
        if interrupted:
            logger.warning("Marked %d interrupted runs as failed", interrupted)
        await _announce_setup_code(app, settings)
        maintenance = asyncio.create_task(
            _maintenance(runtime, app.state.sessionmaker), name="maintenance"
        )
        try:
            yield
        finally:
            maintenance.cancel()
            await runtime.harness.shutdown()
            await _close_providers(runtime)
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

    app.include_router(health.router)
    app.include_router(auth_routes.router)
    app.include_router(assistant.router)
    app.include_router(chat_routes.router)
    app.include_router(approval_routes.router)
    app.include_router(activity.router)
    app.include_router(memory.router)

    app.add_middleware(OriginCheckMiddleware, allowed_origin=settings.public_origin)
    app.add_middleware(SecurityHeadersMiddleware, hsts=settings.cookie_secure)
    return app
