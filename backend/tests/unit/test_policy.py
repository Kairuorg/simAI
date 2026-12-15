from pathlib import Path

import pytest

from simai.core.classification import DataClass, ToolCategory
from simai.policy.approvals import action_hash
from simai.policy.engine import Decision, PolicyConfigError, PolicyEngine, PolicyInput

ENGINE = PolicyEngine.load()


@pytest.mark.parametrize(
    ("category", "expected"),
    [
        (ToolCategory.READ_ONLY, Decision.ALLOW),
        (ToolCategory.REVERSIBLE_WRITE, Decision.ALLOW),
        (ToolCategory.SENSITIVE_READ, Decision.ALLOW),
        (ToolCategory.EXTERNAL_COMM, Decision.REQUIRE_APPROVAL),
        (ToolCategory.DESTRUCTIVE, Decision.REQUIRE_APPROVAL),
        (ToolCategory.FINANCIAL, Decision.DENY),
        (ToolCategory.PRIVILEGED, Decision.DENY),
    ],
)
def test_default_rules(category: ToolCategory, expected: Decision) -> None:
    assert ENGINE.evaluate(PolicyInput("t", category)).decision is expected


def test_taint_escalates_but_never_loosens() -> None:
    sensitive = ENGINE.evaluate(PolicyInput("t", ToolCategory.SENSITIVE_READ, tainted=True))
    assert sensitive.decision is Decision.REQUIRE_APPROVAL
    assert sensitive.rule == "tainted:sensitive_read"
    assert (
        ENGINE.evaluate(PolicyInput("t", ToolCategory.FINANCIAL, tainted=True)).decision
        is Decision.DENY
    )
    assert (
        ENGINE.evaluate(PolicyInput("t", ToolCategory.READ_ONLY, tainted=True)).decision
        is Decision.ALLOW
    )


def test_remote_tools_in_a_tainted_run_always_need_approval() -> None:
    clean = ENGINE.evaluate(PolicyInput("mcp_x_y", ToolCategory.READ_ONLY, remote=True))
    assert clean.decision is Decision.ALLOW
    tainted = ENGINE.evaluate(
        PolicyInput("mcp_x_y", ToolCategory.READ_ONLY, tainted=True, remote=True)
    )
    assert tainted.decision is Decision.REQUIRE_APPROVAL and tainted.rule == "tainted:remote"
    # Stricter rules still win.
    destructive = ENGINE.evaluate(
        PolicyInput("mcp_x_y", ToolCategory.FINANCIAL, tainted=True, remote=True)
    )
    assert destructive.decision is Decision.DENY


@pytest.mark.parametrize(
    ("data_class", "expected"),
    [
        (DataClass.PUBLIC, Decision.ALLOW),
        (DataClass.PERSONAL, Decision.ALLOW),  # an ordinary chat: remote search stays usable
        (DataClass.CONFIDENTIAL, Decision.REQUIRE_APPROVAL),
        (DataClass.RESTRICTED, Decision.REQUIRE_APPROVAL),
    ],
)
def test_confidential_data_never_reaches_a_remote_tool_unseen(
    data_class: DataClass, expected: Decision
) -> None:
    result = ENGINE.evaluate(
        PolicyInput("mcp_x_y", ToolCategory.READ_ONLY, remote=True, data_class=data_class)
    )
    assert result.decision is expected
    if expected is Decision.REQUIRE_APPROVAL:
        assert result.rule == "sensitive:remote"
    # Local tools are not affected; stricter rules still win.
    local = ENGINE.evaluate(PolicyInput("t", ToolCategory.READ_ONLY, data_class=data_class))
    assert local.decision is Decision.ALLOW
    paid = ENGINE.evaluate(
        PolicyInput("mcp_x_y", ToolCategory.FINANCIAL, remote=True, data_class=data_class)
    )
    assert paid.decision is Decision.DENY


def test_remote_sensitive_floor_must_be_a_data_class(tmp_path: Path) -> None:
    bad = tmp_path / "p.toml"
    bad.write_text(
        '[categories]\nread_only = "allow"\n'
        '[remote]\nsensitive = "require_approval"\nsensitive_from = "secret"\n'
    )
    with pytest.raises(PolicyConfigError):
        PolicyEngine.load(bad)


def test_emergency_stop_wins() -> None:
    result = ENGINE.evaluate(PolicyInput("t", ToolCategory.READ_ONLY, emergency_stop=True))
    assert (result.decision, result.rule) == (Decision.DENY, "emergency_stop")
    assert not ENGINE.visible("t", ToolCategory.READ_ONLY, emergency_stop=True)


def test_deny_by_default_and_tool_override(tmp_path: Path) -> None:
    path = tmp_path / "p.toml"
    path.write_text('[categories]\nread_only = "allow"\n[tools]\nspecial = "require_approval"\n')
    engine = PolicyEngine.load(path)
    assert engine.evaluate(PolicyInput("x", ToolCategory.DESTRUCTIVE)).rule == "default_deny"
    assert (
        engine.evaluate(PolicyInput("special", ToolCategory.READ_ONLY)).decision
        is Decision.REQUIRE_APPROVAL
    )
    assert not engine.visible("x", ToolCategory.EXTERNAL_COMM, emergency_stop=False)


def test_invalid_policy_file_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "p.toml"
    path.write_text('[categories]\nread_only = "maybe"\n')
    with pytest.raises(PolicyConfigError):
        PolicyEngine.load(path)


def test_action_hash_binds_tool_schema_and_params() -> None:
    base = action_hash("notes_delete", "s1", {"note_id": "a", "x": 1})
    assert base == action_hash(
        "notes_delete", "s1", {"x": 1, "note_id": "a"}
    )  # key order irrelevant
    assert base != action_hash("notes_delete", "s1", {"note_id": "b", "x": 1})
    assert base != action_hash("notes_delete", "s2", {"note_id": "a", "x": 1})
    assert base != action_hash("notes_create", "s1", {"note_id": "a", "x": 1})


def test_data_class_ordering() -> None:
    assert DataClass.PERSONAL.allows(DataClass.INTERNAL)
    assert not DataClass.INTERNAL.allows(DataClass.PERSONAL)
    assert DataClass.RESTRICTED.allows(DataClass.RESTRICTED)
