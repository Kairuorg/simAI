"""The E2E LLM stub is itself tested, so a browser failure points at the app, not the stub."""

import json
import math

from tests.support.llm_stub import EMBED_DIMS, MEMORY, REPLY, embed, plan


def _names(chunks: list[dict[str, object]]) -> list[str]:
    return [
        call["function"]["name"]  # pyright: ignore[reportUnknownVariableType, reportIndexIssue]
        for c in chunks
        for choice in c["choices"]  # pyright: ignore[reportUnknownVariableType, reportGeneralTypeIssues]
        for call in choice["delta"].get("tool_calls", [])  # pyright: ignore[reportUnknownVariableType, reportUnknownMemberType, reportIndexIssue]
    ]


def test_plain_reply() -> None:
    chunks = plan([{"role": "user", "content": "Merhaba"}])
    text = "".join(c["choices"][0]["delta"].get("content", "") for c in chunks)
    assert text == REPLY


def test_create_then_delete_then_report() -> None:
    user = {"role": "user", "content": "Notu sil"}
    assert _names(plan([user])) == ["notes_create"]
    created = {
        "role": "assistant",
        "tool_calls": [{"id": "c1", "function": {"name": "notes_create"}}],
    }
    result = {"role": "tool", "content": json.dumps({"id": "01a27197-c3e8-70e8-a3bd-215f83fb8ccb"})}
    delete = plan([user, created, result])
    assert _names(delete) == ["notes_delete"]
    assert "01a27197-c3e8-70e8-a3bd-215f83fb8ccb" in json.dumps(delete)
    deleted = {
        "role": "assistant",
        "tool_calls": [{"id": "c2", "function": {"name": "notes_delete"}}],
    }
    rejected = {"role": "tool", "content": "The user rejected this action."}
    final = plan([user, created, result, deleted, rejected])
    assert "".join(c["choices"][0]["delta"].get("content", "") for c in final) == "İşlem yapılmadı."


def test_memory_proposal_then_reply() -> None:
    user = {"role": "user", "content": "Bunu hatırla: kahveyi sütsüz içerim"}
    first = plan([user])
    assert _names(first) == ["memory_propose"]
    assert MEMORY in json.dumps(first, ensure_ascii=False)
    proposed = {
        "role": "assistant",
        "tool_calls": [{"id": "c1", "function": {"name": "memory_propose"}}],
    }
    result = {"role": "tool", "content": '{"status": "pending_user_approval"}'}
    final = plan([user, proposed, result])
    text = "".join(c["choices"][0]["delta"].get("content", "") for c in final)
    assert text == "Not ettim; onayını bekliyor."


def test_stub_embeddings_are_deterministic_unit_vectors() -> None:
    a, b = embed("Kahveyi sütsüz içerim."), embed("kahveyi SÜTSÜZ içerim")
    assert a == b and len(a) == EMBED_DIMS
    assert math.isclose(sum(v * v for v in a), 1.0)
