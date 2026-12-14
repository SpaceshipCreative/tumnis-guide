"""Granola's readable notes, meeting boundaries and deterministic calendar matching."""

from datetime import UTC, datetime, timedelta
from importlib import import_module
from uuid import UUID

import pytest
from hypothesis import given
from hypothesis import strategies as st

pytestmark = [pytest.mark.wp("P3-04"), pytest.mark.req("FR-14.4", "Integrations: Granola")]
rules = import_module("tumnis.modules.integrations.rules")
NOW = datetime(2026, 3, 9, 12, tzinfo=UTC)


@pytest.mark.xfail(strict=True, reason="spec:P3-04")
def test_extracts_items_from_known_headings() -> None:
    """T-P3-04-02"""
    for title in ("Action items", "Next steps", "To-dos", "Follow ups"):
        note = (
            f"## {title}\n- [ ] @Jo Send proof by Friday\n  - include price\n"
            "* Pat: Call\n- (Lee) Book\n## Other\n- Skip"
        )
        assert [(x.text, x.owner, x.due_hint) for x in rules.extract_action_items(note)] == [
            ("@Jo Send proof by Friday; include price", "Jo", "by Friday"),
            ("Pat: Call", "Pat", None),
            ("(Lee) Book", "Lee", None),
        ]


@pytest.mark.xfail(strict=True, reason="spec:P3-04")
def test_no_heading_means_no_items() -> None:
    """T-P3-04-03"""
    assert rules.extract_action_items("# Agenda\n- Next steps for later\n- Book room") == []
    assert rules.extract_action_items("## Action items\n- [x] Already done") == []


def event(i: int, minutes: int, people: tuple[str, ...]) -> object:
    start = NOW + timedelta(minutes=minutes)
    return rules.EventLite(UUID(int=i), str(i), start, start + timedelta(minutes=30), people)


@pytest.mark.xfail(strict=True, reason="spec:P3-04")
def test_links_by_time_overlap_and_attendees() -> None:
    """T-P3-04-04"""
    people = ("jo@example.org",)
    note = rules.NoteTimes(NOW, NOW + timedelta(minutes=25), people)
    previous = event(1, -30, people)
    current = event(2, 0, ("JO@example.org", "sam@example.org"))
    assert rules.link_note_to_event(note, [current]) == UUID(int=2)
    assert rules.link_note_to_event(note, [previous, event(3, 1, people)]) == UUID(int=3)
    assert rules.link_note_to_event(note, [event(4, 0, ("x@example.org",))]) is None
    assert rules.link_note_to_event(note, [event(5, 60, people)]) is None
    assert (
        rules.link_note_to_event(note, [current, event(6, 0, (*people, "sam@example.org"))]) is None
    )


@pytest.mark.xfail(strict=True, reason="spec:P3-04")
@given(st.permutations([1, 2, 3]))
def test_link_is_order_independent(order: list[int]) -> None:
    """T-P3-04-05"""
    people = ("jo@example.org",)
    note = rules.NoteTimes(NOW, NOW + timedelta(minutes=30), people)
    assert rules.link_note_to_event(note, [event(i, i, people) for i in order]) == UUID(int=1)


@pytest.mark.xfail(strict=True, reason="spec:P3-04")
def test_basic_plan_window_is_30_days() -> None:
    """T-P3-04-08"""
    for plan in ("basic", "unknown"):
        assert rules.granola_window_start(NOW, plan, 90) == NOW - timedelta(days=30)
        assert rules.granola_window_start(NOW, plan, 2) == NOW - timedelta(days=2)
    assert rules.granola_window_start(NOW, "paid", 90) == NOW - timedelta(days=90)
    assert rules.post_meeting_schedule(NOW) == [
        NOW + timedelta(minutes=i) for i in (5, 15, 45, 120)
    ]
