"""IDOR sweep: a second account can never reach the owner's resources by id (T14).

Every API route that takes a resource id is listed below with a valid body (so the
request reaches the ownership check, not schema validation). A signed-in stranger asks
for the owner's real ids and must get 404. A new route with an id fails the
completeness check until it is added here.
"""

import re
from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from simai.api.app import create_app
from simai.auth.models import User
from simai.auth.passwords import hash_password
from simai.core.clock import utcnow
from simai.core.config import Settings
from simai.feeds.models import Feed
from simai.integrations.models import Integration
from simai.mcp.models import McpServer, McpTool
from simai.notify import service as notify
from simai.notify.models import PushSubscription
from simai.workflows.models import QuoteFollowup, WorkflowRun
from tests.fakes import ScriptedProvider, call, reply
from tests.integration.runtime_env import ORIGIN, Env, running
from tests.support.soft_authenticator import SoftAuthenticator

STRANGER = ("stranger@example.com", "stranger password 1234")

# (method, path, body). {name} placeholders are filled with the owner's real ids.
ATTACKS: list[tuple[str, str, dict[str, Any] | None]] = [
    ("GET", "/api/conversations/{conversation}", None),
    ("DELETE", "/api/conversations/{conversation}", None),
    ("POST", "/api/conversations/{conversation}/messages", {"content": "hi"}),
    ("GET", "/api/runs/{run}", None),
    ("GET", "/api/runs/{run}/events", None),
    ("POST", "/api/runs/{run}/cancel", None),
    ("POST", "/api/approvals/{approval}/approve", None),
    ("POST", "/api/approvals/{approval}/reject", None),
    ("POST", "/api/approvals/{approval}/passkey-options", None),
    ("GET", "/api/memory/{memory}", None),
    ("PATCH", "/api/memory/{memory}", {"content": "changed"}),
    ("DELETE", "/api/memory/{memory}", None),
    ("POST", "/api/memory/{memory}/approve", {}),
    ("POST", "/api/memory/{memory}/reject", None),
    ("DELETE", "/api/memory/suppressions/{suppression}", None),
    ("PATCH", "/api/goals/{goal}", {"title": "changed"}),
    ("DELETE", "/api/goals/{goal}", None),
    ("PATCH", "/api/automations/{rule}", {"name": "changed"}),
    ("DELETE", "/api/automations/{rule}", None),
    ("GET", "/api/automations/{rule}/firings", None),
    ("POST", "/api/automations/{rule}/run", None),
    ("POST", "/api/notifications/{notification}/read", None),
    ("DELETE", "/api/notifications/{notification}", None),
    ("PATCH", "/api/feeds/{feed}", {"paused": True}),
    ("DELETE", "/api/feeds/{feed}", None),
    ("POST", "/api/feeds/{feed}/refresh", None),
    ("DELETE", "/api/mcp/servers/{server}", None),
    ("POST", "/api/mcp/servers/{server}/refresh", None),
    ("POST", "/api/mcp/tools/{tool}/enable", {"category": "read_only"}),
    ("POST", "/api/mcp/tools/{tool}/disable", None),
    ("DELETE", "/api/push/subscriptions/{subscription}", None),
    ("DELETE", "/api/integrations/{integration}", None),
    ("POST", "/api/integrations/{integration}/check", None),
    ("GET", "/api/workflow-runs/{workflow_run}", None),
    ("POST", "/api/workflow-runs/{workflow_run}/decision", {"approve": True}),
    ("PATCH", "/api/followups/{followup}", {"status": "dismissed"}),
    ("DELETE", "/api/security/passkeys/{passkey}", None),
    ("DELETE", "/api/security/sessions/{session}", None),
]

# Routes with a path parameter that is not an owned resource id.
NOT_RESOURCES = {
    "/api/integrations/{provider}/connect": "provider name; starts the owner's own OAuth",
    "/api/integrations/{provider}/callback": "OAuth redirect; bound to a state row per owner",
}


async def _owner_resources(env: Env, db: AsyncSession) -> dict[str, str]:
    owner = env.user_id
    ids: dict[str, str] = {}
    post = env.client.post
    ids["conversation"], ids["run"] = await env.say("Mesaj gönder")
    await env.settle()
    ids["approval"] = (await env.run(ids["run"]))["approvals"][0]["id"]
    memory = await post(
        "/api/memory",
        json={"content": "Kahveyi sütsüz içerim.", "type": "preference"},
        headers=env.csrf,
    )
    ids["memory"] = memory.json()["id"]
    suppression = await post("/api/memory/suppressions", json={"pattern": "x"}, headers=env.csrf)
    ids["suppression"] = suppression.json()["id"]
    ids["goal"] = (await post("/api/goals", json={"title": "Rapor"}, headers=env.csrf)).json()["id"]
    rule = await post(
        "/api/automations",
        json={
            "name": "Ping",
            "event_type": "simai.test.ping",
            "action": {"kind": "notify", "title": "Ping"},
        },
        headers=env.csrf,
    )
    ids["rule"] = rule.json()["id"]
    delivery = await notify.create(db, owner, kind="test", title="Bildirim")
    ids["notification"] = str(delivery.notification.id)
    passkey = await post("/api/security/passkeys/options", headers=env.csrf)
    device = SoftAuthenticator(origin=ORIGIN, rp_id="localhost")
    added = await post(
        "/api/security/passkeys",
        json={
            "challenge_token": passkey.json()["challenge_token"],
            "credential": device.register(passkey.json()["options"]),
        },
        headers=env.csrf,
    )
    ids["passkey"] = added.json()["passkeys"][0]["id"]
    ids["session"] = (await env.client.get("/api/security/sessions")).json()[0]["id"]

    now = utcnow()
    feed = Feed(owner_id=owner, url="https://feeds.example.test/rss", title="Feed")
    server = McpServer(
        owner_id=owner, slug="srv", name="Srv", url="https://mcp.example.test/", auth="none"
    )
    db.add_all([feed, server])
    await db.flush()
    tool = McpTool(
        owner_id=owner,
        server_id=server.id,
        remote_name="lookup",
        local_name="mcp_srv_lookup",
        title="Lookup",
        description="d",
        input_schema={"type": "object"},
        definition_hash="0" * 64,
        status="pending",
    )
    subscription = PushSubscription(
        owner_id=owner,
        endpoint="https://fcm.googleapis.com/fcm/send/owner",
        p256dh="k",
        auth="a",
        label="Mac",
    )
    integration = Integration(
        owner_id=owner,
        provider="google",
        account_label="owner@example.com",
        scopes=[],
        status="active",
    )
    workflow = WorkflowRun(
        owner_id=owner,
        workflow="followup",
        dedupe_key="idor",
        status="waiting",
        data={},
        history=[],
        expires_at=now + timedelta(days=1),
    )
    followup = QuoteFollowup(
        owner_id=owner,
        message_id="m1",
        thread_id="t1",
        recipient="client@example.com",
        subject="Teklif",
        sent_at=now - timedelta(days=5),
        status="drafted",
    )
    db.add_all([tool, subscription, integration, workflow, followup])
    await db.commit()
    ids.update(
        feed=str(feed.id),
        server=str(server.id),
        tool=str(tool.id),
        subscription=str(subscription.id),
        integration=str(integration.id),
        workflow_run=str(workflow.id),
        followup=str(followup.id),
    )
    return ids


async def _stranger(env: Env, db: AsyncSession) -> httpx.AsyncClient:
    db.add(User(email=STRANGER[0], password_hash=hash_password(STRANGER[1])))
    await db.commit()
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=env.app),
        base_url="http://testserver",
        headers={"Origin": ORIGIN},
    )
    login = await client.post(
        "/api/auth/login", json={"email": STRANGER[0], "password": STRANGER[1]}
    )
    assert login.status_code == 200, login.text
    client.headers["X-CSRF-Token"] = client.cookies["simai_csrf"]
    return client


def test_every_id_route_is_in_the_sweep(settings: Settings) -> None:
    # From the OpenAPI document: newer FastAPI wraps included routers lazily, so
    # app.routes does not list them.
    paths: dict[str, dict[str, Any]] = create_app(settings).openapi()["paths"]
    with_ids = {
        (method.upper(), path)
        for path, operations in paths.items()
        if "{" in path and path not in NOT_RESOURCES
        for method in operations
    }
    assert len(with_ids) >= len(ATTACKS)  # the route list is really there
    covered = {(m, p) for m, p, _ in ATTACKS}
    assert with_ids == {(m, p) for m, p in with_ids if (m, _normalise(p)) in covered}, (
        "routes missing from the IDOR sweep: "
        f"{sorted(r for r in with_ids if (r[0], _normalise(r[1])) not in covered)}"
    )


def _normalise(path: str) -> str:
    """Map FastAPI's parameter names onto the sweep's (``{rule_id}`` → ``{rule}``)."""
    names = {
        "conversation_id": "conversation",
        "run_id": "run",
        "approval_id": "approval",
        "memory_id": "memory",
        "suppression_id": "suppression",
        "goal_id": "goal",
        "rule_id": "rule",
        "notification_id": "notification",
        "feed_id": "feed",
        "server_id": "server",
        "tool_id": "tool",
        "subscription_id": "subscription",
        "integration_id": "integration",
        "record_id": "workflow_run",
        "followup_id": "followup",
        "passkey_id": "passkey",
        "session_id": "session",
    }

    def rename(match: re.Match[str]) -> str:
        name = match.group(1)
        return "{" + names.get(name, name) + "}"

    return re.sub(r"\{(\w+)\}", rename, path)


async def test_a_stranger_gets_404_for_every_owner_resource(
    settings: Settings, db: AsyncSession
) -> None:
    provider = ScriptedProvider(call("test_send_message", text="hi"), reply("ok"))
    async with running(settings, db, provider) as env:
        ids = await _owner_resources(env, db)
        stranger = await _stranger(env, db)
        try:
            leaks = []
            for method, path, body in ATTACKS:
                url = path.format(**ids)
                resp = await stranger.request(method, url, json=body)
                # The handler's own "not found", not an unmatched route (a typo would
                # pass vacuously): our API errors carry an error code.
                if resp.status_code != 404 or "error" not in resp.text:
                    leaks.append(f"{method} {path} → {resp.status_code} {resp.text[:120]}")
            assert leaks == []
        finally:
            await stranger.aclose()

        # Control: the owner reaches the same ids (so the sweep used real ones).
        for method, path, _ in ATTACKS:
            if method == "GET" and not path.endswith("/events"):
                resp = await env.client.get(path.format(**ids))
                assert resp.status_code == 200, (path, resp.text[:200])

        # Nothing of the owner's changed.
        run = await env.run(ids["run"])
        assert run["approvals"][0]["status"] == "pending"
        assert (
            await env.client.get(f"/api/conversations/{ids['conversation']}")
        ).status_code == 200
        assert (await env.client.get(f"/api/memory/{ids['memory']}")).json()["content"] == (
            "Kahveyi sütsüz içerim."
        )
        assert (await env.decide(ids["approval"], "reject")).status_code == 200
