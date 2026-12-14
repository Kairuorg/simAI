"""Web Push (Phase 6.3): VAPID key in the vault, allow-listed subscriptions, encrypted
delivery with id/title/link only, quiet hours, cleanup of dead subscriptions.

The push service is ``FakePush`` (tests/support/push_stub.py): it verifies the VAPID
signature and decrypts every message with the subscription's private key."""

from datetime import timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from simai.core.clock import utcnow
from simai.core.config import Settings
from simai.jobs.models import Job
from simai.notify import service as notify
from simai.notify.models import PushSubscription
from simai.notify.push import MAX_FAILURES
from simai.vault.models import Secret
from tests.integration.runtime_env import Env, running
from tests.support.push_stub import FakePush

HOST = "push.example.test"


def _env(push: FakePush) -> dict[str, Any]:
    return {
        "http_transport": push.transport(),
        "webpush_endpoint_hosts": f"fcm.googleapis.com,{HOST}",
    }


async def _subscribe(env: Env, sub: dict[str, Any], label: str = "Test browser") -> dict[str, Any]:
    resp = await env.client.post(
        "/api/push/subscriptions", json={**sub, "label": label}, headers=env.csrf
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _notify(db: AsyncSession, env: Env, **kwargs: Any) -> str:
    delivery = await notify.create(
        db,
        env.user_id,
        kind=kwargs.pop("kind", "test.event"),
        title=kwargs.pop("title", "2 teklif yanıtsız"),
        body=kwargs.pop("body", "GİZLİ GÖVDE: müşteri adı ve tutar"),
        **kwargs,
    )
    await db.commit()
    await env.settle()
    return str(delivery.notification.id)


async def test_key_is_created_once_and_kept_in_vault(settings: Settings, db: AsyncSession) -> None:
    async with running(settings, db) as env:
        first = (await env.client.get("/api/push/key")).json()["public_key"]
        second = (await env.client.get("/api/push/key")).json()["public_key"]
        assert first == second and len(first) == 87  # base64url of a 65-byte point
        kinds = (
            await db.execute(select(Secret.kind).where(Secret.owner_id == env.user_id))
        ).scalars()
        assert list(kinds) == ["webpush.vapid"]


async def test_without_master_key_push_is_unavailable(settings: Settings, db: AsyncSession) -> None:
    async with running(settings, db, master_key_file=None) as env:
        resp = await env.client.get("/api/push/key")
        assert resp.status_code == 503
        assert resp.json()["error"] == "push_unavailable"


async def test_subscription_endpoint_must_be_allow_listed(
    settings: Settings, db: AsyncSession
) -> None:
    push = FakePush(base_url=f"https://{HOST}")
    async with running(settings, db, **_env(push)) as env:
        good = push.new_subscription()
        bad_urls = [
            "http://push.example.test/push/x",  # not https
            "https://evil.example/push/x",  # not a push service
            "https://169.254.169.254/latest/meta-data",  # metadata service (SSRF)
            "https://127.0.0.1:5432/x",
            "https://push.example.test.evil.example/push/x",  # suffix trick
            "https://user:pw@push.example.test/push/x",  # credentials
            "ftp://push.example.test/x",
        ]
        for url in bad_urls:
            resp = await env.client.post(
                "/api/push/subscriptions",
                json={"endpoint": url, "keys": good["keys"]},
                headers=env.csrf,
            )
            assert resp.status_code == 422, url
        bad_keys = {"p256dh": "B" + "A" * 86, "auth": good["keys"]["auth"]}  # not on the curve
        resp = await env.client.post(
            "/api/push/subscriptions",
            json={"endpoint": good["endpoint"], "keys": bad_keys},
            headers=env.csrf,
        )
        assert resp.status_code == 422
        # CSRF is required like every other mutation.
        resp = await env.client.post("/api/push/subscriptions", json=good)
        assert resp.status_code == 403
        out = await _subscribe(env, good)
        assert out["service"] == HOST and out["this_device"] is True
        listed = (await env.client.get("/api/push/subscriptions")).json()["subscriptions"]
        assert len(listed) == 1 and "endpoint" not in listed[0]
        # Same browser subscribing again updates the row instead of duplicating it.
        await _subscribe(env, good, label="Renamed")
        listed = (await env.client.get("/api/push/subscriptions")).json()["subscriptions"]
        assert [s["label"] for s in listed] == ["Renamed"]
        resp = await env.client.get("/api/activity/audit", params={"limit": 50})
        assert "push.subscribed" in [e["action"] for e in resp.json()]


async def test_test_push_is_encrypted_and_signed(settings: Settings, db: AsyncSession) -> None:
    push = FakePush(base_url=f"https://{HOST}")
    async with running(settings, db, **_env(push)) as env:
        key = (await env.client.get("/api/push/key")).json()["public_key"]
        await _subscribe(env, push.new_subscription())
        resp = await env.client.post("/api/push/test", json={}, headers=env.csrf)
        assert resp.json() == {"sent": 1, "failed": 0, "removed": 0}
        assert push.rejected == []
        [msg] = push.received
        assert msg["payload"]["title"] == "SimAI bildirimleri bu cihazda açık."
        assert msg["payload"]["link"] == "/notifications"
        assert msg["sub"] == "http://localhost:8080"  # VAPID contact defaults to the origin
        assert msg["ttl"] == 24 * 3600
        assert msg["k"] == key  # signed with the key the browser was given


async def test_notification_push_carries_no_body(settings: Settings, db: AsyncSession) -> None:
    push = FakePush(base_url=f"https://{HOST}")
    async with running(settings, db, **_env(push)) as env:
        await env.client.get("/api/push/key")
        await _subscribe(env, push.new_subscription())
        await _subscribe(env, push.new_subscription(), label="Phone")
        notification_id = await _notify(db, env, link="/followups", priority=notify.Priority.HIGH)
        assert len(push.received) == 2
        for msg in push.received:
            assert msg["payload"] == {
                "id": notification_id,
                "title": "2 teklif yanıtsız",
                "link": "/followups",
            }
            assert msg["urgency"] == "high"
            assert "GİZLİ" not in str(msg)
        # Low priority never pushes; merged group updates do not push again.
        await _notify(db, env, priority=notify.Priority.LOW, title="low")
        await _notify(db, env, group_key="g", title="g1")
        await _notify(db, env, group_key="g", title="g2")
        assert [m["payload"]["title"] for m in push.received[2:]] == ["g1", "g1"]
        # Off-site links are never pushed.
        await _notify(db, env, link="//evil.example/x", title="x")
        assert push.received[-1]["payload"]["link"] == "/notifications"


async def test_no_subscription_no_job(settings: Settings, db: AsyncSession) -> None:
    push = FakePush(base_url=f"https://{HOST}")
    async with running(settings, db, **_env(push)) as env:
        await _notify(db, env)
        count = (
            await db.execute(select(func.count()).where(Job.kind == notify.PUSH_JOB))
        ).scalar_one()
        assert count == 0 and push.received == []


async def _quiet_now(db: AsyncSession, env: Env) -> None:
    tz = (
        await db.execute(text("SELECT timezone FROM users WHERE id = :id"), {"id": env.user_id})
    ).scalar_one()
    local = utcnow().astimezone(ZoneInfo(tz))
    start = (local - timedelta(hours=1)).strftime("%H:%M")
    end = (local + timedelta(hours=2)).strftime("%H:%M")
    resp = await env.client.put(
        "/api/proactive/settings",
        json={"autonomy_level": "informative", "quiet_hours_start": start, "quiet_hours_end": end},
        headers=env.csrf,
    )
    assert resp.status_code == 200, resp.text


async def test_quiet_hours_delay_push_and_read_cancels_it(
    settings: Settings, db: AsyncSession
) -> None:
    push = FakePush(base_url=f"https://{HOST}")
    async with running(settings, db, **_env(push)) as env:
        await env.client.get("/api/push/key")
        await _subscribe(env, push.new_subscription())
        await _quiet_now(db, env)
        read_id = await _notify(db, env, title="okunacak")
        kept_id = await _notify(db, env, title="sabah gösterilecek")
        assert push.received == []
        jobs = list((await db.execute(select(Job).where(Job.kind == notify.PUSH_JOB))).scalars())
        assert len(jobs) == 2 and all(j.run_after > utcnow() + timedelta(minutes=30) for j in jobs)
        resp = await env.client.post(f"/api/notifications/{read_id}/read", headers=env.csrf)
        assert resp.status_code == 204
        # Quiet hours end: make the notifications and their jobs due now.
        past = utcnow() - timedelta(seconds=1)
        await db.execute(text("UPDATE notifications SET deliver_after = :t"), {"t": past})
        await db.execute(update(Job).where(Job.kind == notify.PUSH_JOB).values(run_after=past))
        await db.execute(text("SELECT pg_notify('simai_jobs', 'push.deliver')"))
        await db.commit()
        await env.settle()
        assert [m["payload"]["id"] for m in push.received] == [kept_id]


async def test_dead_subscriptions_are_removed(settings: Settings, db: AsyncSession) -> None:
    push = FakePush(base_url=f"https://{HOST}")
    async with running(settings, db, **_env(push)) as env:
        await env.client.get("/api/push/key")
        gone = push.new_subscription()
        flaky = push.new_subscription()
        await _subscribe(env, gone)
        await _subscribe(env, flaky)
        push.set_status(gone["endpoint"], 410)
        push.set_status(flaky["endpoint"], 503)
        resp = await env.client.post("/api/push/test", json={}, headers=env.csrf)
        assert resp.json() == {"sent": 0, "failed": 1, "removed": 1}
        for _ in range(MAX_FAILURES - 1):
            await env.client.post("/api/push/test", json={}, headers=env.csrf)
        remaining = (
            await db.execute(select(func.count()).select_from(PushSubscription))
        ).scalar_one()
        assert remaining == 0


async def test_unsubscribe(settings: Settings, db: AsyncSession) -> None:
    push = FakePush(base_url=f"https://{HOST}")
    async with running(settings, db, **_env(push)) as env:
        a, b = push.new_subscription(), push.new_subscription()
        sub_a = await _subscribe(env, a)
        await _subscribe(env, b)
        resp = await env.client.post(
            "/api/push/subscriptions/remove", json={"endpoint": b["endpoint"]}, headers=env.csrf
        )
        assert resp.status_code == 204
        resp = await env.client.delete(f"/api/push/subscriptions/{sub_a['id']}", headers=env.csrf)
        assert resp.status_code == 204
        resp = await env.client.delete(f"/api/push/subscriptions/{sub_a['id']}", headers=env.csrf)
        assert resp.status_code == 404
        resp = await env.client.post("/api/push/test", json={}, headers=env.csrf)
        assert resp.status_code == 409
