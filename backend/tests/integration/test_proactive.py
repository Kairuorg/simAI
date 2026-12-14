"""Proactive engine: events, rules, schedules, autonomy, goals, notifications (Phase 4)."""

import asyncio
import uuid
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from simai.core.clock import utcnow
from simai.core.config import Settings
from simai.harness.models import Run
from simai.harness.state import RunStatus
from simai.integrations.calendar import CalendarEvent
from simai.jobs.models import Job
from simai.notes.models import Note
from simai.notify.models import Notification
from simai.proactive.models import Event, Rule, RuleFiring, Schedule
from simai.runtime.background import Background
from tests.fakes import FakeCalendar, ScriptedProvider, call, reply
from tests.integration.runtime_env import Env, running

ISTANBUL = ZoneInfo("Europe/Istanbul")


async def _automation(env: Env, **body: Any) -> dict[str, Any]:
    resp = await env.client.post("/api/automations", json=body, headers=env.csrf)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _notify_rule(env: Env, event_type: str = "simai.test.ping", **extra: Any) -> str:
    rule = await _automation(
        env,
        name="Ping",
        event_type=event_type,
        action={"kind": "notify", "title": "Ping: {{name}}", "body": "{{missing}}x"},
        **extra,
    )
    return rule["id"]


async def _emit(env: Env, key: str, payload: dict[str, Any] | None = None) -> uuid.UUID | None:
    event_id = await env.runtime.proactive.emit(
        env.db,
        env.user_id,
        type_="simai.test.ping",
        source="test",
        dedupe_key=key,
        payload=payload or {"name": "a"},
    )
    await env.db.commit()
    return event_id


async def _notifications(env: Env) -> list[dict[str, Any]]:
    resp = await env.client.get("/api/notifications")
    assert resp.status_code == 200, resp.text
    return resp.json()["items"]


async def _set_proactive(env: Env, level: str, start: str | None = None, end: str | None = None):
    resp = await env.client.put(
        "/api/proactive/settings",
        json={"autonomy_level": level, "quiet_hours_start": start, "quiet_hours_end": end},
        headers=env.csrf,
    )
    assert resp.status_code == 200, resp.text


async def _wait(predicate: Any, *, seconds: float = 10.0) -> None:
    for _ in range(int(seconds / 0.05)):
        if await predicate():
            return
        await asyncio.sleep(0.05)
    raise AssertionError("condition not reached")


async def _count(db: AsyncSession, model: Any, *where: Any) -> int:
    db.expire_all()
    return (await db.execute(select(func.count()).select_from(model).where(*where))).scalar_one()


# ----- events and rules ----------------------------------------------------------------


async def test_duplicate_event_creates_one_job_and_one_notification(
    settings: Settings, db: AsyncSession
) -> None:
    async with running(settings, db, ScriptedProvider()) as env:
        rule_id = await _notify_rule(env)
        first = await _emit(env, "source:42")
        second = await _emit(env, "source:42")
        assert first is not None and second is None
        await env.settle()
        assert await _count(db, Event) == 1
        assert await _count(db, Job, Job.kind == "event.process") == 1
        items = await _notifications(env)
        assert [(n["title"], n["body"]) for n in items] == [("Ping: a", "x")]
        # Re-processing the same event (e.g. a retried job) never fires twice.
        assert first is not None
        await env.runtime.proactive.process_event(first)
        assert await _count(db, RuleFiring, RuleFiring.rule_id == uuid.UUID(rule_id)) == 1
        assert len(await _notifications(env)) == 1


async def test_conditions_cooldown_and_daily_limit(settings: Settings, db: AsyncSession) -> None:
    async with running(settings, db, ScriptedProvider()) as env:
        rule_id = await _notify_rule(
            env,
            conditions=[{"path": "level", "op": "gte", "value": 3}],
            max_per_day=2,
        )
        await _emit(env, "e1", {"name": "low", "level": 1})  # condition false: no firing
        await _emit(env, "e2", {"name": "a", "level": 5})
        await _emit(env, "e3", {"name": "b", "level": 5})
        await _emit(env, "e4", {"name": "c", "level": 5})  # over the daily limit
        await env.settle()
        firings = (await env.client.get(f"/api/automations/{rule_id}/firings")).json()
        assert sorted((f["decision"], f["reason"]) for f in firings) == [
            ("fired", "ok"),
            ("fired", "ok"),
            ("skipped", "rate_limited"),
        ]

        patch = await env.client.patch(
            f"/api/automations/{rule_id}",
            json={"cooldown_seconds": 3600, "max_per_day": 10},
            headers=env.csrf,
        )
        assert patch.status_code == 200
        await _emit(env, "e5", {"name": "d", "level": 5})
        await env.settle()
        firings = (await env.client.get(f"/api/automations/{rule_id}/firings")).json()
        assert firings[0]["reason"] == "cooldown"
        assert len(await _notifications(env)) == 2


async def test_passive_autonomy_fires_nothing(settings: Settings, db: AsyncSession) -> None:
    async with running(settings, db, ScriptedProvider()) as env:
        rule_id = await _notify_rule(env)
        await _set_proactive(env, "passive")
        await _emit(env, "e1")
        await env.settle()
        firings = (await env.client.get(f"/api/automations/{rule_id}/firings")).json()
        assert [(f["decision"], f["reason"]) for f in firings] == [("skipped", "autonomy")]
        assert await _notifications(env) == []


async def test_emergency_stop_skips_every_rule(settings: Settings, db: AsyncSession) -> None:
    async with running(settings, db, ScriptedProvider(), emergency_stop=True) as env:
        rule_id = await _notify_rule(env)
        await _emit(env, "e1")
        await env.settle()
        firings = (await env.client.get(f"/api/automations/{rule_id}/firings")).json()
        assert [(f["decision"], f["reason"]) for f in firings] == [("skipped", "emergency_stop")]
        assert await _notifications(env) == []


async def test_quiet_hours_defer_notifications_until_the_window_ends(
    settings: Settings, db: AsyncSession
) -> None:
    async with running(settings, db, ScriptedProvider()) as env:
        local = utcnow().astimezone(ISTANBUL)
        start = (local - timedelta(hours=1)).strftime("%H:%M")
        end = (local + timedelta(hours=2)).strftime("%H:%M")
        await _set_proactive(env, "informative", start, end)
        await _notify_rule(env)
        await _automation(
            env,
            name="Urgent",
            event_type="simai.test.urgent",
            action={"kind": "notify", "title": "Acil", "priority": "high"},
        )
        await _emit(env, "e1")
        await env.runtime.proactive.emit(
            db, env.user_id, type_="simai.test.urgent", source="test", dedupe_key="u1", payload={}
        )
        await db.commit()
        await env.settle()

        # Only the high-priority one is visible now; the other waits for the window end.
        assert [n["title"] for n in await _notifications(env)] == ["Acil"]
        assert (await env.client.get("/api/notifications/unread-count")).json() == {"unread": 1}
        deferred = (
            await db.execute(select(Notification).where(Notification.title == "Ping: a"))
        ).scalar_one()
        expected_end = datetime.combine(
            (local + timedelta(hours=2)).date(),
            datetime.strptime(end, "%H:%M").time(),
            tzinfo=ISTANBUL,
        )
        assert deferred.deliver_after == expected_end
        # When the window ends it is delivered.
        await db.execute(
            update(Notification)
            .where(Notification.id == deferred.id)
            .values(deliver_after=utcnow() - timedelta(seconds=1))
        )
        await db.commit()
        assert {n["title"] for n in await _notifications(env)} == {"Acil", "Ping: a"}

        bad = await env.client.put(
            "/api/proactive/settings",
            json={"autonomy_level": "informative", "quiet_hours_start": "25:00"},
            headers=env.csrf,
        )
        assert bad.status_code == 422


# ----- schedules and the full chain ------------------------------------------------------


async def test_scheduled_automation_full_chain_with_fake_calendar(
    settings: Settings, db: AsyncSession
) -> None:
    """schedule → event → rule → automation run → calendar tool → model → notification."""
    today = utcnow().astimezone(ISTANBUL).replace(hour=0, minute=0, second=0, microsecond=0)
    calendar = FakeCalendar(
        CalendarEvent(
            id="evt-1",
            title="Planlama toplantısı",
            start=today + timedelta(hours=10),
            end=today + timedelta(hours=11),
        )
    )
    provider = ScriptedProvider(
        call("calendar_list_events", start=today.isoformat(), days=1),
        reply("Bugün 1 toplantın var: Planlama toplantısı (10:00)."),
    )
    async with running(settings, db, provider, calendar=calendar) as env:
        automation = await _automation(
            env,
            name="Sabah özeti",
            cron="30 7 * * *",
            action={"kind": "agent_run", "prompt": "Bugünkü takvimimi özetle.", "title": "Sabah"},
        )
        schedule = automation["schedule"]
        assert schedule["timezone"] == "Europe/Istanbul" and schedule["next_run_at"]

        # The schedule becomes due; the embedded scheduler (leader) fires it.
        await db.execute(update(Schedule).values(next_run_at=utcnow() - timedelta(seconds=5)))
        await db.commit()

        async def delivered() -> bool:
            return any(n["kind"] == "automation.result" for n in await _notifications(env))

        await _wait(delivered)
        await env.settle()

        note = next(n for n in await _notifications(env) if n["kind"] == "automation.result")
        assert note["title"] == "Sabah"
        assert note["body"] == "Bugün 1 toplantın var: Planlama toplantısı (10:00)."
        run = (await db.execute(select(Run).where(Run.kind == "proactive"))).scalar_one()
        assert run.status == RunStatus.COMPLETED
        assert run.trigger_ref == f"rule:{automation['id']}"
        assert run.tainted  # calendar text is third-party content
        # Informative autonomy: read-only tools only.
        offered = {t.name for t in provider.requests[0].tools}
        assert "calendar_list_events" in offered and "goals_list" in offered
        assert "notes_create" not in offered and "notes_delete" not in offered
        assert len(calendar.calls) == 1
        run_id = str(run.id)
        detail = await env.run(run_id)
        assert [c["status"] for c in detail["tool_calls"]] == ["succeeded"]
        assert "Bugünkü takvimimi özetle." in str(provider.requests[0].messages[0].content)
        # The schedule moved on and fired once.
        db.expire_all()
        refreshed = (await db.execute(select(Schedule))).scalar_one()
        assert refreshed.next_run_at is not None and refreshed.next_run_at > utcnow()
        assert await _count(db, Event, Event.type == "simai.schedule.fired") == 1
        actions = await env.audit_actions(run_id)
        assert actions[0] == "run.created" and actions[-1] == "run.completed"


async def test_run_now_and_autonomy_widening(settings: Settings, db: AsyncSession) -> None:
    provider = ScriptedProvider(call("notes_create", title="Taslak"), reply("Not bıraktım."))
    async with running(settings, db, provider) as env:
        await _set_proactive(env, "suggestive")
        automation = await _automation(
            env,
            name="Not al",
            cron="0 9 * * 1",
            action={"kind": "agent_run", "prompt": "Haftalık taslak notu oluştur."},
        )
        resp = await env.client.post(f"/api/automations/{automation['id']}/run", headers=env.csrf)
        assert resp.status_code == 202
        await _wait(
            lambda: _has_kind(env, "automation.result"),
        )
        await env.settle()
        offered = {t.name for t in provider.requests[0].tools}
        assert "notes_create" in offered  # suggestive: reversible writes allowed
        assert "notes_delete" not in offered  # destructive: never at this level
        assert (await db.execute(select(Note.title))).scalar_one() == "Taslak"


async def _has_kind(env: Env, kind: str) -> bool:
    return any(n["kind"] == kind for n in await _notifications(env))


async def test_automation_waiting_for_approval_notifies_the_owner(
    settings: Settings, db: AsyncSession
) -> None:
    provider = ScriptedProvider()
    async with running(settings, db, provider) as env:
        await _set_proactive(env, "advanced")
        note = Note(owner_id=env.user_id, title="Eski", body="")
        db.add(note)
        await db.commit()
        provider.push(call("notes_delete", note_id=str(note.id)), reply("Sildim."))
        automation = await _automation(
            env,
            name="Temizlik",
            cron="0 3 * * *",
            action={"kind": "agent_run", "prompt": "Eski notu sil."},
        )
        await env.client.post(f"/api/automations/{automation['id']}/run", headers=env.csrf)
        await _wait(lambda: _has_kind(env, "approval.needed"))
        alert = next(n for n in await _notifications(env) if n["kind"] == "approval.needed")
        assert alert["priority"] == "high" and alert["link"] == "/notifications"
        run = (await db.execute(select(Run))).scalar_one()
        assert run.status == RunStatus.AWAITING_APPROVAL
        assert (await db.execute(select(Note.title))).scalar_one() == "Eski"  # nothing deleted


async def test_missed_schedules_catch_up_once_or_skip(settings: Settings, db: AsyncSession) -> None:
    async with running(settings, db, ScriptedProvider(), scheduler_tick_seconds=3600) as env:
        automation = await _automation(
            env,
            name="Saatlik",
            cron="0 * * * *",
            action={"kind": "notify", "title": "Saat başı"},
        )
        proactive = env.runtime.proactive
        # Down for 30 minutes past a firing: fire the latest occurrence once.
        await db.execute(update(Schedule).values(next_run_at=utcnow() - timedelta(minutes=30)))
        await db.commit()
        assert await proactive.fire_schedules() == 1
        assert await proactive.fire_schedules() == 0
        # Down for 5 hours (beyond the 1 h grace window): occurrences inside the window
        # still fire once; with no grace at all, the missed run is skipped.
        proactive.catchup = timedelta(0)
        await db.execute(update(Schedule).values(next_run_at=utcnow() - timedelta(hours=5)))
        await db.commit()
        assert await proactive.fire_schedules() == 0
        await env.settle()
        assert await _count(db, Event) == 1
        assert "schedule.missed" in [
            e["action"]
            for e in (await env.client.get("/api/activity/audit", params={"limit": 100})).json()
        ]
        db.expire_all()
        next_run = (await db.execute(select(Schedule.next_run_at))).scalar_one()
        assert next_run is not None and next_run > utcnow()
        assert automation["id"]


async def test_scheduler_runs_on_one_leader_only(settings: Settings, db: AsyncSession) -> None:
    async with running(settings, db, ScriptedProvider(), scheduler_tick_seconds=0.05) as env:
        other = Background(env.runtime, env.app.state.sessionmaker, env.app.state.engine)
        ticks = {"other": 0}

        async def counting_tick() -> None:
            ticks["other"] += 1

        other.tick = counting_tick  # type: ignore[method-assign]
        stop = asyncio.Event()
        task = asyncio.create_task(other._schedule(stop))  # pyright: ignore[reportPrivateUsage]
        await asyncio.sleep(0.5)
        stop.set()
        await task
        assert ticks["other"] == 0  # the embedded scheduler already holds the lock


# ----- goals -------------------------------------------------------------------------


async def test_goal_deadline_reminders_fire_once(settings: Settings, db: AsyncSession) -> None:
    async with running(settings, db, ScriptedProvider(), scheduler_tick_seconds=3600) as env:
        due = (utcnow() + timedelta(hours=2)).isoformat()
        resp = await env.client.post(
            "/api/goals",
            json={"title": "Rapor teslimi", "due_at": due},
            headers=env.csrf,
        )
        assert resp.status_code == 201, resp.text
        goal = resp.json()
        rules = (await env.client.get("/api/automations")).json()
        assert [r["name"] for r in rules] == ["Hedef hatırlatması: Rapor teslimi"]

        assert await env.runtime.proactive.scan_goals() == 1
        assert await env.runtime.proactive.scan_goals() == 0  # deduplicated
        await env.settle()
        items = await _notifications(env)
        assert [(n["title"], n["body"]) for n in items] == [
            ("Hedef: Rapor teslimi", "Son tarihe 24 saatten az kaldı.")
        ]

        # Done goals are not reminded; deleting a goal removes its reminder rule.
        await env.client.patch(
            f"/api/goals/{goal['id']}", json={"status": "done"}, headers=env.csrf
        )
        await db.execute(update(Rule).values(last_fired_at=None))
        await db.commit()
        assert await env.runtime.proactive.scan_goals() == 0
        listed = (await env.client.get("/api/goals")).json()
        assert listed[0]["progress"] == 100 and listed[0]["completed_at"]
        assert (
            await env.client.delete(f"/api/goals/{goal['id']}", headers=env.csrf)
        ).status_code == 204
        assert (await env.client.get("/api/automations")).json() == []


async def test_goals_tool_lists_goals_read_only(settings: Settings, db: AsyncSession) -> None:
    provider = ScriptedProvider(call("goals_list"), reply("1 hedefin var."))
    async with running(settings, db, provider) as env:
        await env.client.post("/api/goals", json={"title": "Koşu"}, headers=env.csrf)
        _, run_id = await env.say("Hedeflerim ne?")
        await env.settle()
        run = await env.run(run_id)
        assert run["tool_calls"][0]["status"] == "succeeded"
        offered = {t.name for t in provider.requests[0].tools}
        assert "goals_list" in offered
        assert not any(name.startswith("goals_") and name != "goals_list" for name in offered)


# ----- API validation and ownership --------------------------------------------------------


async def test_automation_and_notification_api_validation(
    settings: Settings, db: AsyncSession
) -> None:
    async with running(settings, db, ScriptedProvider()) as env:
        bad = [
            {"name": "x", "cron": "61 * * * *", "action": {"kind": "notify", "title": "t"}},
            {
                "name": "x",
                "cron": "* * * * *",
                "timezone": "Mars/Base",
                "action": {"kind": "notify", "title": "t"},
            },
            {"name": "x", "cron": "0 7 * * *", "action": {"kind": "shell", "cmd": "rm"}},
            {
                "name": "x",
                "event_type": "simai.schedule.fired",
                "action": {"kind": "notify", "title": "t"},
            },
            {"name": "x", "event_type": "not-an-event", "action": {"kind": "notify", "title": "t"}},
            {
                "name": "x",
                "event_type": "simai.test.x",
                "max_per_day": 0,
                "action": {"kind": "notify", "title": "t"},
            },
        ]
        for body in bad:
            resp = await env.client.post("/api/automations", json=body, headers=env.csrf)
            assert resp.status_code == 422, body
        rule_id = await _notify_rule(env)
        not_scheduled = await env.client.post(f"/api/automations/{rule_id}/run", headers=env.csrf)
        assert not_scheduled.status_code == 409
        missing = uuid.uuid4()
        assert (await env.client.get(f"/api/automations/{missing}/firings")).status_code == 404
        assert (
            await env.client.post(f"/api/notifications/{missing}/read", headers=env.csrf)
        ).status_code == 404

        await _emit(env, "e1")
        await _emit(env, "e2", {"name": "b"})
        await env.settle()
        items = await _notifications(env)
        assert len(items) == 2
        read = await env.client.post(f"/api/notifications/{items[0]['id']}/read", headers=env.csrf)
        assert read.status_code == 204
        assert (await env.client.get("/api/notifications/unread-count")).json() == {"unread": 1}
        assert (await env.client.post("/api/notifications/read-all", headers=env.csrf)).json() == {
            "marked": 1
        }
        gone = await env.client.delete(f"/api/notifications/{items[1]['id']}", headers=env.csrf)
        assert gone.status_code == 204
        assert len(await _notifications(env)) == 1
        events = (await env.client.get("/api/events")).json()
        assert {e["type"] for e in events} == {"simai.test.ping"}
        assert all(e["processed_at"] for e in events)
        deleted = await env.client.delete(f"/api/automations/{rule_id}", headers=env.csrf)
        assert deleted.status_code == 204
        # Retention: processed events go after 30 days.
        await db.execute(update(Event).values(created_at=utcnow() - timedelta(days=31)))
        await db.commit()
        assert await env.runtime.proactive.purge(db) == 2
        await db.commit()
        assert await _count(db, Event) == 0
