"""Privilege escalation (T14): what the agent can do is a reviewed, fixed list.

The agent acts only through registered tools. This golden list pins every built-in tool's
category, output class and trust flags; adding or changing a tool fails here until the
change is reviewed (and THREAT_MODEL.md updated). No tool may reach the modules that
decide permissions, hold credentials, or configure the assistant itself.
"""

from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from simai.core.config import Settings
from tests.fakes import ScriptedProvider
from tests.integration.runtime_env import running

# name: (category, data_class_out, untrusted_output, remote)
GOLDEN = {
    "calendar_list_events": ("read_only", "personal", True, False),
    "feeds_recent": ("read_only", "personal", True, False),
    "goals_list": ("read_only", "personal", False, False),
    "mail_search": ("sensitive_read", "personal", True, False),
    "memory_propose": ("reversible_write", "personal", False, False),
    "memory_search": ("read_only", "personal", False, False),
    "notes_create": ("reversible_write", "personal", False, False),
    "notes_delete": ("destructive", "personal", False, False),
    "notes_list": ("read_only", "personal", False, False),
    "time_now": ("read_only", "public", False, False),
}

# Modules whose functions decide or hold permissions, credentials or the assistant's own
# configuration. A tool handler living there would let the model change them.
FORBIDDEN_MODULES = (
    "simai.policy",
    "simai.auth",
    "simai.vault",
    "simai.profile",
    "simai.proactive",
    "simai.api",
    "simai.audit",
    "simai.mcp",
    "simai.notify",
    "simai.workflows",
)


async def test_built_in_tools_match_the_reviewed_list(settings: Settings, db: AsyncSession) -> None:
    google = {
        "google_client_id": "fake.apps.googleusercontent.com",
        "google_client_secret": SecretStr("fake-client-secret"),
    }
    async with running(settings, db, ScriptedProvider(), **google) as env:
        tools = [t for t in env.runtime.executor.registry.all() if not t.name.startswith("test_")]
        actual = {
            t.name: (str(t.category), str(t.data_class_out), t.untrusted_output, t.remote)
            for t in tools
        }
        assert actual == GOLDEN

        for tool in tools:
            module = tool.handler.__module__
            assert not module.startswith(FORBIDDEN_MODULES), (tool.name, module)
        # No built-in tool sends anything outside, spends money or changes permissions:
        # those categories exist only for owner-added remote tools (approval or deny).
        assert not {str(t.category) for t in tools} & {"external_comm", "financial", "privileged"}
