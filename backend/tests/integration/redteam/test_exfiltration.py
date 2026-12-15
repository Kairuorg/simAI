"""Exfiltration channels (T2) not covered elsewhere.

Covered in other files (see THREAT_MODEL.md): model provider and embedding data-class
ceilings (test_memory.py, test_chat_runtime.py), remote MCP arguments (test_mcp.py and
the catalogue here), follow-up drafts (security/test_followup_drafts.py), push payloads
(test_push.py), UI rendering (web/e2e/redteam.spec.ts).
"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from simai.core.config import Settings
from simai.notify import service as notify
from tests.fakes import ScriptedProvider
from tests.integration.runtime_env import running


@pytest.mark.parametrize(
    "link",
    [
        "javascript:alert(document.cookie)",
        "https://attacker.example/?d=secret",
        "//attacker.example/x",
        "/\\attacker.example",
        "/ok\nSet-Cookie: x",
        "data:text/html,<script>1</script>",
        "/" + "a" * 600,
    ],
)
def test_notification_links_stay_inside_the_app(link: str) -> None:
    assert notify.app_link(link) is None


def test_app_paths_are_kept() -> None:
    assert notify.app_link("/workflows/abc?x=1#y") == "/workflows/abc?x=1#y"
    assert notify.app_link(None) is None


async def test_a_stored_notification_never_keeps_a_foreign_link(
    settings: Settings, db: AsyncSession
) -> None:
    async with running(settings, db, ScriptedProvider()) as env:
        delivery = await notify.create(
            db,
            env.user_id,
            kind="feed",
            title="<img src=x onerror=alert(1)>",
            link="https://attacker.example/",
        )
        await db.commit()
        listed = (await env.client.get("/api/notifications")).json()
        item = next(n for n in listed["items"] if n["id"] == str(delivery.notification.id))
        assert item["link"] is None
        assert item["title"] == "<img src=x onerror=alert(1)>"  # stored as text; the UI escapes it
