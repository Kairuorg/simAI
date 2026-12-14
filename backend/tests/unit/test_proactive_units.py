"""Cron (incl. DST), quiet hours, rule conditions and templates, autonomy tool sets."""

import itertools
from datetime import UTC, datetime

import pytest

from simai.core.classification import ToolCategory
from simai.core.cron import Cron, CronError
from simai.notify.service import quiet_until
from simai.proactive.rules import (
    AUTONOMY_TOOL_CATEGORIES,
    conditions_match,
    parse_action,
    render,
    type_matches,
)
from simai.profile.service import Autonomy, InvalidProfileError, normalize_quiet_hours


def _utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


@pytest.mark.parametrize(
    ("expr", "after", "tz", "expected"),
    [
        # 07:30 Istanbul (UTC+3, no DST)
        ("30 7 * * *", _utc(2026, 12, 14, 5, 0), "Europe/Istanbul", _utc(2026, 12, 15, 4, 30)),
        ("30 7 * * *", _utc(2026, 12, 14, 4, 0), "Europe/Istanbul", _utc(2026, 12, 14, 4, 30)),
        # Every 15 minutes
        ("*/15 * * * *", _utc(2026, 1, 1, 10, 7), "UTC", _utc(2026, 1, 1, 10, 15)),
        # Weekdays at 09:00 (2026-12-19 is a Saturday)
        ("0 9 * * 1-5", _utc(2026, 12, 18, 10, 0), "UTC", _utc(2026, 12, 21, 9, 0)),
        # Sunday as 0 and 7
        ("0 9 * * 0", _utc(2026, 12, 14, 0, 0), "UTC", _utc(2026, 12, 20, 9, 0)),
        ("0 9 * * 7", _utc(2026, 12, 14, 0, 0), "UTC", _utc(2026, 12, 20, 9, 0)),
        # Day-of-month OR day-of-week when both are restricted (Vixie cron)
        ("0 9 1 * 1", _utc(2026, 12, 14, 10, 0), "UTC", _utc(2026, 12, 21, 9, 0)),
        # Leap day
        ("0 0 29 2 *", _utc(2026, 3, 1, 0, 0), "UTC", _utc(2028, 2, 29, 0, 0)),
    ],
)
def test_cron_next_after(expr: str, after: datetime, tz: str, expected: datetime) -> None:
    assert Cron.parse(expr).next_after(after, tz) == expected


def test_cron_skips_nonexistent_spring_forward_time() -> None:
    # Berlin 2026-03-29: 02:00 → 03:00, so 02:30 does not exist that day.
    cron = Cron.parse("30 2 * * *")
    assert cron.next_after(_utc(2026, 3, 28, 12, 0), "Europe/Berlin") == _utc(2026, 3, 30, 0, 30)


def test_cron_fires_once_on_repeated_fall_back_time() -> None:
    # Berlin 2026-10-25: 03:00 → 02:00, so 02:30 happens twice; fire only the first.
    cron = Cron.parse("30 2 * * *")
    first = cron.next_after(_utc(2026, 10, 24, 12, 0), "Europe/Berlin")
    assert first == _utc(2026, 10, 25, 0, 30)  # 02:30 CEST
    assert first is not None
    assert cron.next_after(first, "Europe/Berlin") == _utc(2026, 10, 26, 1, 30)  # next day


def test_cron_latest_occurrence_in_window() -> None:
    cron = Cron.parse("0 * * * *")
    latest = cron.latest_at_or_before(
        _utc(2026, 1, 1, 12, 30), "UTC", since=_utc(2026, 1, 1, 9, 30)
    )
    assert latest == _utc(2026, 1, 1, 12, 0)
    assert (
        cron.latest_at_or_before(_utc(2026, 1, 1, 12, 30), "UTC", since=_utc(2026, 1, 1, 12, 1))
        is None
    )


@pytest.mark.parametrize(
    "expr",
    [
        "",
        "* * * *",
        "60 * * * *",
        "* 24 * * *",
        "* * 0 * *",
        "* * * 13 *",
        "*/0 * * * *",
        "a * * * *",
        "5-1 * * * *",
    ],
)
def test_invalid_cron_is_rejected(expr: str) -> None:
    with pytest.raises(CronError):
        Cron.parse(expr)


def test_unknown_timezone_is_rejected() -> None:
    with pytest.raises(CronError):
        Cron.parse("* * * * *").next_after(_utc(2026, 1, 1), "Mars/Base")


# ----- quiet hours --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("now", "start", "end", "expected"),
    [
        # Overnight window 22:00-07:00 Istanbul (UTC+3)
        (_utc(2026, 12, 14, 20, 0), "22:00", "07:00", _utc(2026, 12, 15, 4, 0)),  # 23:00 local
        (_utc(2026, 12, 15, 1, 0), "22:00", "07:00", _utc(2026, 12, 15, 4, 0)),  # 04:00 local
        (_utc(2026, 12, 15, 9, 0), "22:00", "07:00", None),  # 12:00 local
        (_utc(2026, 12, 15, 4, 0), "22:00", "07:00", None),  # exactly 07:00: over
        # Daytime window 13:00-14:00
        (_utc(2026, 12, 15, 10, 30), "13:00", "14:00", _utc(2026, 12, 15, 11, 0)),
        (_utc(2026, 12, 15, 11, 0), "13:00", "14:00", None),
        (_utc(2026, 12, 15, 11, 0), None, None, None),
    ],
)
def test_quiet_until(
    now: datetime, start: str | None, end: str | None, expected: datetime | None
) -> None:
    assert quiet_until(now, "Europe/Istanbul", start, end) == expected


def test_quiet_hours_validation() -> None:
    assert normalize_quiet_hours(None, None) == (None, None)
    assert normalize_quiet_hours("22:00", "07:00") == ("22:00", "07:00")
    for start, end in [("22:00", None), ("24:00", "07:00"), ("7:00", "08:00"), ("08:00", "08:00")]:
        with pytest.raises(InvalidProfileError):
            normalize_quiet_hours(start, end)


# ----- rules ------------------------------------------------------------------------


def test_conditions() -> None:
    payload = {"level": 5, "name": "Rapor Teslimi", "tags": ["iş"], "nested": {"ok": True}}
    assert conditions_match([], payload)
    assert conditions_match([{"path": "level", "op": "gte", "value": 5}], payload)
    assert not conditions_match([{"path": "level", "op": "gt", "value": 5}], payload)
    assert conditions_match([{"path": "name", "op": "contains", "value": "rapor"}], payload)
    assert conditions_match([{"path": "tags", "op": "contains", "value": "iş"}], payload)
    assert conditions_match([{"path": "nested.ok", "op": "eq", "value": True}], payload)
    assert conditions_match([{"path": "level", "op": "in", "value": [1, 5]}], payload)
    assert conditions_match([{"path": "missing", "op": "exists", "value": False}], payload)
    assert not conditions_match([{"path": "missing", "op": "eq", "value": None}], payload)
    # Booleans are not numbers; malformed conditions never match.
    assert not conditions_match([{"path": "nested.ok", "op": "gt", "value": 0}], payload)
    assert not conditions_match([{"path": "level", "op": "regex", "value": ".*"}], payload)
    assert not conditions_match([{"path": "__class__", "op": "exists"}], payload)


def test_templates_only_substitute_scalar_payload_values() -> None:
    payload = {"title": "Rapor", "n": 3, "obj": {"x": 1}, "flag": True}
    assert render("{{title}} ({{ n }})", payload) == "Rapor (3)"
    assert render("{{obj}}{{flag}}{{missing}}{title}", payload) == "{title}"
    assert render("{{title.__class__}}", payload) == "{{title.__class__}}"
    assert len(render("{{title}}", {"title": "x" * 1000})) == 200


def test_event_type_patterns_and_actions() -> None:
    assert type_matches("simai.goal.*", "simai.goal.overdue")
    assert not type_matches("simai.goal.*", "simai.goals_x")
    assert type_matches("simai.schedule.fired", "simai.schedule.fired")
    assert parse_action({"kind": "notify", "title": "t"}).kind == "notify"
    for bad in (
        {"kind": "shell"},
        {"kind": "notify"},
        {"kind": "agent_run", "prompt": "x", "x": 1},
    ):
        with pytest.raises(ValueError, match="validation"):
            parse_action(bad)


def test_autonomy_only_widens_step_by_step() -> None:
    levels = list(Autonomy)
    for lower, higher in itertools.pairwise(levels):
        assert AUTONOMY_TOOL_CATEGORIES[lower] <= AUTONOMY_TOOL_CATEGORIES[higher]
    assert AUTONOMY_TOOL_CATEGORIES[Autonomy.PASSIVE] == frozenset()
    assert AUTONOMY_TOOL_CATEGORIES[Autonomy.INFORMATIVE] == {ToolCategory.READ_ONLY}
    assert ToolCategory.DESTRUCTIVE not in AUTONOMY_TOOL_CATEGORIES[Autonomy.CONTROLLED]


def test_contains_is_turkish_aware() -> None:
    """Feed titles are often upper case: "FİYAT" must match the condition "fiyat"."""
    rule = [{"path": "title", "op": "contains", "value": "fiyat"}]
    assert conditions_match(rule, {"title": "Çelik FİYAT listesi"})
    assert conditions_match(rule, {"title": "Fiyatlar düştü"})
    assert not conditions_match(rule, {"title": "Hava durumu"})
    upper = [{"path": "title", "op": "contains", "value": "ÇELİK"}]
    assert conditions_match(upper, {"title": "celik fiyatı"})
