"""Alembic environment (async). Reads the DB URL from SIMAI_DATABASE_URL."""

import asyncio
import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

# Import every module's models so metadata is complete.
import simai.audit.models
import simai.auth.models
import simai.chat.models
import simai.context.models
import simai.feeds.models
import simai.goals.models
import simai.harness.models
import simai.integrations.models
import simai.jobs.models
import simai.llm.models
import simai.mcp.models
import simai.memory.models
import simai.mfa.models
import simai.notes.models
import simai.notify.models
import simai.policy.models
import simai.proactive.models
import simai.profile.models
import simai.stream.models
import simai.tools.models
import simai.vault.models
import simai.workflows.models  # noqa: F401
from simai.core.db import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _database_url() -> str:
    url = config.attributes.get("database_url") or os.environ.get("SIMAI_DATABASE_URL")
    if not url:
        raise RuntimeError("SIMAI_DATABASE_URL is not set")
    return url


def run_migrations_offline() -> None:
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def _do_run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    engine = create_async_engine(_database_url())
    async with engine.connect() as connection:
        await connection.run_sync(_do_run)
    await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
