import asyncio

import pytest
from alembic import command

from tests.integration.conftest import _alembic_config

pytestmark = pytest.mark.integration


async def test_models_match_migrations(db_url: str) -> None:
    """Fails if a model changed without a corresponding Alembic migration."""
    await asyncio.to_thread(command.check, _alembic_config(db_url))
