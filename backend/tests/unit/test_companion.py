"""Companion presence (server half of the state table) and the generated protocol types."""

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from simai.companion.presence import Facts, _most_important, pick_state  # pyright: ignore[reportPrivateUsage]
from simai.harness.models import Run
from simai.stream.schema_v1 import ServerState, task_kind, task_link
from simai.stream.typescript import render

NOW = datetime(2026, 12, 15, 9, 0, tzinfo=UTC)
SOON = NOW + timedelta(seconds=3)
PAST = NOW - timedelta(seconds=1)

# One row per fact, highest priority first (state-machine.md §3).
SINGLE: list[tuple[Facts, ServerState]] = [
    (Facts(approvals=1), "waiting_approval"),
    (Facts(failed=1), "error"),
    (Facts(paused=True), "paused"),
    (Facts(notification_until=SOON), "notification"),
    (Facts(success_until=SOON), "success"),
    (Facts(activity="writing"), "writing"),
    (Facts(activity="reading"), "reading"),
    (Facts(activity="researching"), "researching"),
    (Facts(activity="thinking"), "thinking"),
    (Facts(activity="working"), "working"),
    (Facts(), "idle"),
]


@pytest.mark.parametrize(("facts", "state"), SINGLE)
def test_each_fact_alone(facts: Facts, state: ServerState) -> None:
    assert pick_state(facts, NOW) == state


def _merge(a: Facts, b: Facts) -> Facts:
    fields = {}
    for name in Facts.__slots__:  # pyright: ignore[reportAttributeAccessIssue]
        x, y = getattr(a, name), getattr(b, name)
        fields[name] = x if x not in (None, 0, False) else y
    return Facts(**fields)


PAIRS = [
    (SINGLE[i], SINGLE[j])
    for i in range(len(SINGLE) - 1)
    for j in range(i + 1, len(SINGLE) - 1)
    if not (SINGLE[i][0].activity and SINGLE[j][0].activity)  # one active task at a time
]


@pytest.mark.parametrize(("high", "low"), PAIRS)
def test_every_competing_pair_keeps_the_higher_state(
    high: tuple[Facts, ServerState], low: tuple[Facts, ServerState]
) -> None:
    assert pick_state(_merge(high[0], low[0]), NOW) == high[1]


def test_a_failure_never_shows_success() -> None:
    facts = Facts(failed=1, success_until=SOON, activity="thinking")
    assert pick_state(facts, NOW) == "error"


def test_transient_states_end() -> None:
    assert pick_state(Facts(notification_until=PAST, success_until=PAST), NOW) == "idle"
    assert pick_state(Facts(success_until=PAST, activity="reading"), NOW) == "reading"


def _run(kind: str, status: str, minutes: int) -> Run:
    return Run(
        id=uuid.uuid4(), kind=kind, status=status, created_at=NOW - timedelta(minutes=minutes)
    )


def test_most_important_task_prefers_chat_then_recent() -> None:
    newer_automation = _run("proactive", "executing", 1)
    older_chat = _run("chat", "executing", 5)
    waiting_chat = _run("chat", "awaiting_approval", 0)
    picked = _most_important([newer_automation, older_chat, waiting_chat])
    assert picked is older_chat
    assert _most_important([newer_automation, _run("proactive", "queued", 3)]) is newer_automation
    assert _most_important([waiting_chat]) is None


def test_task_kinds_and_links() -> None:
    conv = uuid.uuid4()
    assert task_kind("chat") == "chat"
    assert task_kind("proactive") == "automation"
    assert task_kind("followup") == "followup"
    assert task_kind("test_workflow") == "other"
    assert task_link(f"conversation:{conv}") == f"/chat?c={conv}"
    assert task_link("workflow:abc") == "/workflows/abc"
    assert task_link("rule:abc") == "/automations"
    assert task_link("unknown") == "/"


def test_generated_typescript_is_current() -> None:
    target = Path(__file__).resolve().parents[3] / "packages/companion-protocol/src/v1.ts"
    assert target.read_text(encoding="utf-8") == render(), (
        "Stale protocol types: run "
        "`PYTHONPATH=src uv run python tools/gen_companion_protocol.py` in backend/"
    )
