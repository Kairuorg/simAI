"""Helpers for agent-runtime integration tests: an app wired to scripted providers."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import httpx
import httpx2
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from simai.api.app import create_app
from simai.auth import service as auth
from simai.core.config import Settings
from simai.integrations.calendar import CalendarProvider
from simai.runtime import BUILTIN_TOOLS, Runtime
from tests.fakes import EMBED_DIMS, TEST_TOOLS, FakeEmbedder, ScriptedProvider
from tests.integration.conftest import ORIGIN

PASSWORD = "correct horse battery staple"
EMAIL = "owner@example.com"


async def _no_sleep(_: float) -> None:
    return None


@dataclass
class Env:
    app: FastAPI
    client: httpx.AsyncClient
    db: AsyncSession
    user_id: uuid.UUID

    @property
    def runtime(self) -> Runtime:
        return self.app.state.runtime

    @property
    def csrf(self) -> dict[str, str]:
        return {"X-CSRF-Token": self.client.cookies["simai_csrf"]}

    async def new_conversation(self) -> str:
        resp = await self.client.post("/api/conversations", json={}, headers=self.csrf)
        assert resp.status_code == 201, resp.text
        return resp.json()["id"]

    async def say(self, text: str, conversation_id: str | None = None) -> tuple[str, str]:
        """Post a user message; return (conversation_id, run_id). Does not wait."""
        conversation_id = conversation_id or await self.new_conversation()
        resp = await self.client.post(
            f"/api/conversations/{conversation_id}/messages",
            json={"content": text},
            headers=self.csrf,
        )
        assert resp.status_code == 202, resp.text
        return conversation_id, resp.json()["run"]["id"]

    async def settle(self) -> None:
        """Wait until the job queue is idle (runs finished or waiting for approval)."""
        background = getattr(self.app.state, "background", None)
        if background is not None:
            await background.worker.wait_idle()

    async def run(self, run_id: str) -> dict[str, Any]:
        resp = await self.client.get(f"/api/runs/{run_id}")
        assert resp.status_code == 200, resp.text
        return resp.json()

    async def messages(self, conversation_id: str) -> list[dict[str, Any]]:
        resp = await self.client.get(f"/api/conversations/{conversation_id}")
        assert resp.status_code == 200, resp.text
        return resp.json()["messages"]

    async def decide(self, approval_id: str, verdict: str) -> httpx.Response:
        return await self.client.post(f"/api/approvals/{approval_id}/{verdict}", headers=self.csrf)

    async def audit_actions(self, run_id: str) -> list[str]:
        resp = await self.client.get("/api/activity/audit", params={"run_id": run_id, "limit": 500})
        return [e["action"] for e in reversed(resp.json())]


@asynccontextmanager
async def running(
    settings: Settings,
    db: AsyncSession,
    *providers: ScriptedProvider,
    embedder: FakeEmbedder | None = None,
    calendar: CalendarProvider | None = None,
    http_transport: httpx2.AsyncBaseTransport | None = None,
    from_settings: bool = False,
    **overrides: Any,
) -> AsyncIterator[Env]:
    """``from_settings``: build real providers from the settings (e.g. the stub LLM)."""
    app = create_app(
        settings.model_copy(update={"embedding_dims": EMBED_DIMS, **overrides}),
        providers=None if from_settings else {p.name: p for p in providers},
        tools=BUILTIN_TOOLS + TEST_TOOLS,
        embedding_backend=embedder,
        calendar=calendar,
        http_transport=http_transport,
    )
    async with app.router.lifespan_context(app):
        app.state.runtime.gateway.sleep = _no_sleep
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver", headers={"Origin": ORIGIN}
        ) as client:
            code = await auth.issue_setup_token(db, timedelta(minutes=10))
            await db.commit()
            resp = await client.post(
                "/api/setup", json={"setup_code": code, "email": EMAIL, "password": PASSWORD}
            )
            assert resp.status_code == 201, resp.text
            env = Env(app, client, db, uuid.UUID(resp.json()["id"]))
            try:
                yield env
            finally:
                await asyncio.wait_for(env.settle(), timeout=10)
