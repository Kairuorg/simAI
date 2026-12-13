"""Event bus, chat history, tool registry, profile names, redaction."""

import asyncio
import uuid
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from simai.chat.models import Message
from simai.chat.service import _history  # pyright: ignore[reportPrivateUsage]
from simai.core.classification import ToolCategory
from simai.core.logging import REDACTED, is_sensitive_key, redact_value
from simai.harness import events as events_module
from simai.harness.events import RunEventBus
from simai.notes.tools import CreateNoteParams
from simai.profile.service import InvalidProfileError, normalize_name
from simai.runtime import BUILTIN_TOOLS
from simai.tools.executor import _validation_message  # pyright: ignore[reportPrivateUsage]
from simai.tools.registry import ToolRegistry
from simai.tools.spec import Tool


async def test_event_bus_replay_resume_and_close() -> None:
    bus = RunEventBus()
    run_id = uuid.uuid4()
    for i in range(3):
        await bus.publish(run_id, "text.delta", {"i": i})
    await bus.close(run_id)
    everything = [e async for e in bus.subscribe(run_id)]
    assert [e.seq for e in everything if e] == [1, 2, 3]
    tail = [e async for e in bus.subscribe(run_id, after=2)]
    assert [e.data for e in tail if e] == [{"i": 2}]
    assert [e async for e in bus.subscribe(uuid.uuid4())] == []


async def test_event_bus_live_delivery_and_keepalive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(events_module, "KEEPALIVE_SECONDS", 0.01)
    bus = RunEventBus()
    run_id = uuid.uuid4()
    await bus.publish(run_id, "run.status", {"status": "queued"})
    received: list[str | None] = []

    async def consume() -> None:
        async for event in bus.subscribe(run_id):
            received.append(event.type if event else None)

    task = asyncio.create_task(consume())
    await asyncio.sleep(0.05)
    await bus.publish(run_id, "text.delta", {"text": "a"})
    await bus.close(run_id)
    await asyncio.wait_for(task, 1)
    assert received[0] == "run.status" and received[-1] == "text.delta"
    assert None in received  # at least one keep-alive tick while idle


def _msg(role: str, content: str, status: str = "ok") -> Message:
    return Message(role=role, content=content, status=status, created_at=datetime.now(UTC))


def test_history_skips_failed_turns_and_merges_users() -> None:
    history = _history(
        [
            _msg("assistant", "orphan"),
            _msg("user", "a"),
            _msg("assistant", "", status="failed"),
            _msg("user", "b"),
            _msg("assistant", "c"),
            _msg("user", "d"),
        ]
    )
    assert [m.role for m in history] == ["user", "assistant", "user"]
    assert [b.text for b in history[0].content] == ["a", "b"]  # pyright: ignore[reportAttributeAccessIssue]


def test_registry_rules() -> None:
    registry = ToolRegistry(BUILTIN_TOOLS)
    assert [s.name for s in registry.specs(["time_now", "notes_list", "nope"])] == [
        "notes_list",
        "time_now",
    ]
    with pytest.raises(ValueError, match="Duplicate"):
        registry.register(BUILTIN_TOOLS[0])
    with pytest.raises(ValueError, match="Invalid tool name"):
        ToolRegistry(
            [
                Tool(
                    name="Bad.Name",
                    description="",
                    params=CreateNoteParams,
                    handler=BUILTIN_TOOLS[0].handler,
                    category=ToolCategory.READ_ONLY,
                )
            ]
        )
    assert all(t.input_schema.get("additionalProperties") is False for t in BUILTIN_TOOLS)


def test_validation_message_never_echoes_values() -> None:
    with pytest.raises(ValidationError) as info:
        CreateNoteParams.model_validate(
            {"title": "", "body": "sk-ant-secret-value", "x": "hidden-value"}
        )
    message = _validation_message(info.value)
    assert "title" in message and "x" in message
    assert "secret-value" not in message and "hidden-value" not in message


def test_assistant_name_rules() -> None:
    assert normalize_name("  Nova ") == "Nova"
    for bad in ("", " ", "x" * 41, "a\u0000b", "a\u202eb"):
        with pytest.raises(InvalidProfileError):
            normalize_name(bad)


def test_token_counts_are_not_redacted_but_secrets_are() -> None:
    assert not is_sensitive_key("input_tokens") and not is_sensitive_key("output_tokens")
    assert is_sensitive_key("access_token") and is_sensitive_key("api_key")
    assert redact_value(
        "d", {"input_tokens": 5, "api_key": "x", "items": ["sk-ant-api03-abcdefghijklmnopqrst"]}
    ) == {
        "input_tokens": 5,
        "api_key": REDACTED,
        "items": [REDACTED],
    }
