"""Integration fixtures: a real PostgreSQL database, migrated with Alembic.

Requires SIMAI_TEST_DATABASE_URL, e.g. with the dev stack running:
  SIMAI_TEST_DATABASE_URL=postgresql+asyncpg://simai:<pw>@127.0.0.1:55432/simai_test
The suite fails (it does not skip) when the variable is missing.
"""

import asyncio
import os
from collections.abc import AsyncGenerator
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from simai.api.app import create_app
from simai.core.config import Environment, Settings
from simai.vault.keyring import generate_key_line

BACKEND_DIR = Path(__file__).resolve().parents[2]
PUBLIC_URL = "http://localhost:8080"
ORIGIN = PUBLIC_URL
TABLES = (
    "client_events",
    "mcp_tools",
    "mcp_servers",
    "feed_items",
    "feeds",
    "push_subscriptions",
    "push_keys",
    "quote_followups",
    "workflow_runs",
    "oauth_states",
    "integrations",
    "rule_firings",
    "rules",
    "schedules",
    "events",
    "notifications",
    "goals",
    "jobs",
    "run_events",
    "context_snapshots",
    "memory_embeddings",
    "memory_versions",
    "memory_items",
    "memory_suppressions",
    "memory_settings",
    "audit_log",
    "notes",
    "usage_ledger",
    "approvals",
    "tool_calls",
    "runs",
    "messages",
    "conversations",
    "assistant_profiles",
    "secrets",
    "sessions",
    "setup_tokens",
    "users",
)


def _db_url() -> str:
    url = os.environ.get("SIMAI_TEST_DATABASE_URL")
    if not url:
        pytest.fail("SIMAI_TEST_DATABASE_URL is not set (integration tests need PostgreSQL)")
    if not url.rstrip("/").endswith("_test"):
        pytest.fail("Refusing to run: test database name must end with '_test'")
    return url


def _alembic_config(url: str) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.attributes["database_url"] = url
    return cfg


@pytest.fixture(scope="session")
async def db_url() -> str:
    url = _db_url()
    engine = create_async_engine(url)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    await engine.dispose()
    # Alembic's env.py calls asyncio.run(), so run it in a worker thread.
    await asyncio.to_thread(command.upgrade, _alembic_config(url), "head")
    return url


@pytest.fixture(scope="session")
async def engine(db_url: str) -> AsyncGenerator[AsyncEngine]:
    eng = create_async_engine(db_url)
    yield eng
    await eng.dispose()


@pytest.fixture
async def db(engine: AsyncEngine) -> AsyncGenerator[AsyncSession]:
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {', '.join(TABLES)} CASCADE"))
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        yield session


@pytest.fixture
def master_key_file(tmp_path: Path) -> Path:
    path = tmp_path / "master.key"
    path.write_text(generate_key_line(1))
    path.chmod(0o600)
    return path


@pytest.fixture
def settings(db_url: str, master_key_file: Path) -> Settings:
    return Settings(  # pyright: ignore[reportCallIssue]
        env=Environment.TEST,
        database_url=db_url,  # pyright: ignore[reportArgumentType]
        public_url=PUBLIC_URL,
        master_key_file=master_key_file,
        # Jobs and the scheduler run inside the test app, polling fast.
        embedded_worker=True,
        worker_poll_seconds=0.05,
        scheduler_tick_seconds=0.1,
        maintenance_interval_seconds=3600,
    )


@pytest.fixture
async def app(settings: Settings, db: AsyncSession) -> AsyncGenerator[FastAPI]:
    application = create_app(settings)
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture
async def client(app: FastAPI) -> AsyncGenerator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver", headers={"Origin": ORIGIN}
    ) as c:
        yield c
