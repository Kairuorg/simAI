"""Google OAuth framework: connect (PKCE, state), refresh, expiry → reconnect, revoke, health.

All Google traffic goes to ``tests/support/google_stub.FakeGoogle`` (no real account).
"""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from simai.core.config import Settings
from simai.integrations.errors import ReauthRequiredError
from simai.integrations.models import Integration, OAuthState
from simai.integrations.service import GoogleCalendar
from simai.notify.models import Notification
from simai.vault.models import Secret
from tests.fakes import ScriptedProvider, call, reply
from tests.integration.conftest import ORIGIN, PUBLIC_URL
from tests.integration.runtime_env import Env, running
from tests.support.google_stub import EMAIL, FakeGoogle, event

NOW = datetime.now(UTC).replace(microsecond=0)


def _google(fake: FakeGoogle) -> dict[str, Any]:
    return {"http_transport": fake.transport(), **fake.settings()}


async def _start(env: Env) -> str:
    resp = await env.client.post("/api/integrations/google/connect", headers=env.csrf)
    assert resp.status_code == 200, resp.text
    return resp.json()["url"]


async def _callback(env: Env, query: dict[str, str]) -> str:
    resp = await env.client.get("/api/integrations/google/callback", params=query)
    assert resp.status_code == 303, resp.text
    return resp.headers["location"]


async def _connect(env: Env, fake: FakeGoogle) -> str:
    target, query = fake.authorize(await _start(env))
    assert target == f"{PUBLIC_URL}/api/integrations/google/callback"
    return await _callback(env, query)


async def _connection(env: Env) -> dict[str, Any] | None:
    resp = await env.client.get("/api/integrations")
    assert resp.status_code == 200
    return resp.json()["providers"][0]["connection"]


async def _count(db: AsyncSession, model: Any) -> int:
    return (await db.execute(select(func.count()).select_from(model))).scalar_one()


async def _reauth_notifications(db: AsyncSession) -> list[Notification]:
    return list(
        (
            await db.execute(select(Notification).where(Notification.kind == "integration.reauth"))
        ).scalars()
    )


async def _audit(env: Env) -> list[dict[str, Any]]:
    resp = await env.client.get("/api/activity/audit", params={"limit": 500})
    return [e for e in resp.json() if e["action"].startswith("integration.")]


async def _expire_access_in_db(db: AsyncSession) -> None:
    await db.execute(
        update(Integration).values(access_expires_at=datetime.now(UTC) - timedelta(minutes=5))
    )
    await db.commit()


async def test_connect_stores_an_encrypted_grant_and_never_exposes_tokens(
    settings: Settings, db: AsyncSession
) -> None:
    fake = FakeGoogle()
    async with running(settings, db, ScriptedProvider(), **_google(fake)) as env:
        assert (await env.client.get("/api/integrations")).json()["providers"][0][
            "configured"
        ] is True
        location = await _connect(env, fake)
        assert location == f"{PUBLIC_URL}/integrations?connected=google"

        listing = await env.client.get("/api/integrations")
        connection = listing.json()["providers"][0]["connection"]
        assert connection["status"] == "active"
        assert connection["account_label"] == EMAIL
        assert "https://www.googleapis.com/auth/calendar.readonly" in connection["scopes"]
        assert "ya29." not in listing.text and "1//" not in listing.text

        # The grant is in the vault, encrypted; no token is stored in clear anywhere.
        (refresh,) = fake.refresh_tokens
        secret = (await db.execute(select(Secret))).scalar_one()
        assert refresh.encode() not in secret.ciphertext
        assert secret.kind == "oauth.google"
        assert await _count(db, OAuthState) == 0  # the state was single use

        entries = await _audit(env)
        assert [e["action"] for e in reversed(entries)] == [
            "integration.connect_started",
            "integration.connected",
        ]
        assert EMAIL not in json.dumps(entries)  # account e-mail stays out of the audit log
        # PKCE + offline access were requested; the authorization code was exchanged once.
        assert fake.token_requests == ["authorization_code"]


async def test_callback_rejects_replay_forgery_denial_expiry_and_missing_grants(
    settings: Settings, db: AsyncSession
) -> None:
    fake = FakeGoogle()
    async with running(settings, db, ScriptedProvider(), **_google(fake)) as env:
        _, query = fake.authorize(await _start(env))
        assert (await _callback(env, query)).endswith("connected=google")
        # Replaying the same callback (state already used).
        assert (await _callback(env, query)).endswith("error=state_invalid")
        # A forged state.
        assert (await _callback(env, {"state": "forged", "code": "x"})).endswith(
            "error=state_invalid"
        )
        # The owner pressed "Cancel" on Google's consent screen.
        url = await _start(env)
        state = dict(p.split("=", 1) for p in url.split("?", 1)[1].split("&"))["state"]
        assert (await _callback(env, {"state": state, "error": "access_denied"})).endswith(
            "error=denied"
        )
        # An expired authorization.
        _, query = fake.authorize(await _start(env))
        await db.execute(update(OAuthState).values(expires_at=NOW - timedelta(minutes=1)))
        await db.commit()
        assert (await _callback(env, query)).endswith("error=state_invalid")
        # Calendar permission unticked on the consent screen: rejected and revoked.
        fake.granted_scopes = ("openid", "https://www.googleapis.com/auth/userinfo.email")
        _, query = fake.authorize(await _start(env))
        assert (await _callback(env, query)).endswith("error=scope_missing")
        assert len(fake.revoked) == 1
        # No refresh token returned: rejected (it could not survive an hour).
        fake.granted_scopes = (
            *fake.granted_scopes,
            "https://www.googleapis.com/auth/calendar.readonly",
        )
        fake.issue_refresh_token = False
        _, query = fake.authorize(await _start(env))
        assert (await _callback(env, query)).endswith("error=no_refresh_token")
        # Without a session cookie the callback does nothing.
        fake.issue_refresh_token = True
        _, query = fake.authorize(await _start(env))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=env.app),
            base_url="http://testserver",
            headers={"Origin": ORIGIN},
        ) as anonymous:
            resp = await anonymous.get("/api/integrations/google/callback", params=query)
        assert resp.headers["location"].endswith("error=session")
        # The first, valid connection is untouched by all of the above.
        connection = await _connection(env)
        assert connection is not None and connection["status"] == "active"


async def test_not_configured_without_client_credentials(
    settings: Settings, db: AsyncSession
) -> None:
    async with running(settings, db, ScriptedProvider()) as env:
        provider = (await env.client.get("/api/integrations")).json()["providers"][0]
        assert provider == {"provider": "google", "configured": False, "connection": None}
        resp = await env.client.post("/api/integrations/google/connect", headers=env.csrf)
        assert resp.status_code == 409
        assert resp.json()["error"] == "not_configured"


async def test_refresh_then_expired_grant_asks_the_owner_to_reconnect(
    settings: Settings, db: AsyncSession
) -> None:
    """Token-expiry scenario (Google "Testing" apps lose refresh tokens after 7 days)."""
    start = NOW.replace(hour=9, minute=0, second=0)
    fake = FakeGoogle(event("m1", "Planlama", start))
    async with running(settings, db, ScriptedProvider(), **_google(fake)) as env:
        await _connect(env, fake)
        calendar = env.runtime.briefing.calendar
        assert isinstance(calendar, GoogleCalendar)
        window = (start - timedelta(hours=1), start + timedelta(hours=1))

        # Valid access token: no refresh.
        assert [e.title for e in await calendar.list_events(env.user_id, *window, limit=5)] == [
            "Planlama"
        ]
        assert fake.token_requests == ["authorization_code"]
        # The API rejects the access token (401): refreshed once, then it works.
        fake.expire_access()
        assert len(await calendar.list_events(env.user_id, *window, limit=5)) == 1
        assert fake.token_requests[-1] == "refresh_token"
        # The stored access token is about to expire: refreshed before the call.
        await _expire_access_in_db(db)
        await calendar.list_events(env.user_id, *window, limit=5)
        assert fake.token_requests.count("refresh_token") == 2
        # Never more than what SimAI needs: the fields filter is always sent.
        assert all("fields" in q for q in fake.api_requests)

        # The grant expires at Google.
        fake.expire_grant()
        await _expire_access_in_db(db)
        with pytest.raises(ReauthRequiredError):
            await calendar.list_events(env.user_id, *window, limit=5)
        with pytest.raises(ReauthRequiredError):
            await calendar.list_events(env.user_id, *window, limit=5)
        connection = await _connection(env)
        assert connection is not None
        assert connection["status"] == "needs_reauth"
        assert connection["last_error"] == "invalid_grant"
        notes = await _reauth_notifications(db)
        assert len(notes) == 1  # told once, not on every failed call
        assert notes[0].priority == "high" and notes[0].link == "/integrations"
        assert [e["action"] for e in await _audit(env)].count("integration.needs_reauth") == 1

        # Reconnecting restores access with a new grant (the old secret is gone).
        await _connect(env, fake)
        connection = await _connection(env)
        assert connection is not None and connection["status"] == "active"
        assert await _count(db, Secret) == 1
        assert len(await calendar.list_events(env.user_id, *window, limit=5)) == 1


async def test_calendar_tool_tells_the_model_to_ask_for_a_reconnect(
    settings: Settings, db: AsyncSession
) -> None:
    fake = FakeGoogle()
    provider = ScriptedProvider(
        call("calendar_list_events", start=NOW.isoformat(), days=1), reply("Tamam.")
    )
    async with running(settings, db, provider, **_google(fake)) as env:
        await _connect(env, fake)
        fake.expire_grant()
        await _expire_access_in_db(db)
        _, run_id = await env.say("Bugün takvimimde ne var?")
        await env.settle()
        run = await env.run(run_id)
        assert run["status"] == "completed"
        (tool,) = run["tool_calls"]
        assert tool["name"] == "calendar_list_events"
        assert tool["status"] == "failed"
        assert "reconnect" in json.dumps(provider.requests[1].model_dump(mode="json"))


async def test_forbidden_and_rate_limited_calendar_answers(
    settings: Settings, db: AsyncSession
) -> None:
    fake = FakeGoogle()
    async with running(settings, db, ScriptedProvider(), **_google(fake)) as env:
        await _connect(env, fake)
        calendar = env.runtime.briefing.calendar
        assert calendar is not None
        window = (NOW, NOW + timedelta(days=1))
        fake.fail_calendar = [(403, "rateLimitExceeded")]
        with pytest.raises(Exception, match="rate limited"):
            await calendar.list_events(env.user_id, *window, limit=5)
        connection = await _connection(env)
        assert connection is not None and connection["status"] == "active"  # transient
        fake.fail_calendar = [(403, "insufficientPermissions")]
        with pytest.raises(ReauthRequiredError):
            await calendar.list_events(env.user_id, *window, limit=5)
        connection = await _connection(env)
        assert connection is not None and connection["status"] == "needs_reauth"


async def test_disconnect_revokes_at_google_and_deletes_the_grant(
    settings: Settings, db: AsyncSession
) -> None:
    fake = FakeGoogle()
    async with running(settings, db, ScriptedProvider(), **_google(fake)) as env:
        await _connect(env, fake)
        (refresh,) = fake.refresh_tokens
        connection = await _connection(env)
        assert connection is not None
        resp = await env.client.delete(f"/api/integrations/{connection['id']}", headers=env.csrf)
        assert resp.status_code == 204
        assert refresh in fake.revoked
        assert await _count(db, Secret) == 0
        assert await _count(db, Integration) == 0
        assert await _connection(env) is None
        (entry,) = [e for e in await _audit(env) if e["action"] == "integration.disconnected"]
        assert entry["details"]["revoked_at_provider"] is True
        again = await env.client.delete(f"/api/integrations/{connection['id']}", headers=env.csrf)
        assert again.status_code == 404


async def test_health_check_and_manual_check_detect_a_revoked_grant(
    settings: Settings, db: AsyncSession
) -> None:
    fake = FakeGoogle()
    async with running(settings, db, ScriptedProvider(), **_google(fake)) as env:
        await _connect(env, fake)
        connection = await _connection(env)
        assert connection is not None
        check = await env.client.post(
            f"/api/integrations/{connection['id']}/check", headers=env.csrf
        )
        assert check.status_code == 200 and check.json()["status"] == "active"

        # Not yet due: nothing is checked.
        assert await env.runtime.integrations.health_check() == 0
        old = datetime.now(UTC) - timedelta(hours=7)
        await db.execute(update(Integration).values(last_health_at=old))
        await db.commit()
        refreshes = fake.token_requests.count("refresh_token")
        assert await env.runtime.integrations.health_check() == 1
        assert fake.token_requests.count("refresh_token") == refreshes + 1

        # The owner revoked SimAI in their Google account.
        fake.expire_grant()
        await db.execute(update(Integration).values(last_health_at=old))
        await db.commit()
        assert await env.runtime.integrations.health_check() == 1
        connection = await _connection(env)
        assert connection is not None and connection["status"] == "needs_reauth"
        assert len(await _reauth_notifications(db)) == 1
        check = await env.client.post(
            f"/api/integrations/{connection['id']}/check", headers=env.csrf
        )
        assert check.status_code == 409
        assert check.json()["error"] == "reauth_required"
