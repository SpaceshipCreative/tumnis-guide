"""Calendar matching never treats the first matching attendee as sufficient evidence."""

from importlib import import_module
from uuid import UUID

import pytest


@pytest.mark.wp("P3-20")
@pytest.mark.req("FR-1.3", "FR-2.6", "FR-14.2")
@pytest.mark.xfail(strict=True, reason="spec:P3-20")
def test_verified_links_take_precedence_and_every_attendee_can_make_a_match_ambiguous() -> None:
    """T-P3-20-01"""
    rules = import_module("tumnis.modules.planning.rules")
    candidates = rules.meeting_candidates
    a, b, c = (UUID(int=i) for i in (1, 2, 3))
    links = {
        a: [rules.ProjectLink(kind="person", value="Jo@example.org")],
        b: [rules.ProjectLink(kind="domain", value="example.org")],
        c: [rules.ProjectLink(kind="person", value="pat@example.net")],
    }
    assert candidates([], links, set()) == set()
    assert candidates(["jo@sub.example.org"], links, set()) == set()
    assert candidates([" PAT@EXAMPLE.NET ", "pat@example.net"], links, set()) == {c}
    assert candidates(["jo@example.org"], links, set()) == {a, b}
    attendees = ["pat@example.net", "jo@example.org"]
    assert candidates(attendees, links, set()) == {a, b, c}
    assert candidates(attendees, links, {a}) == {a}
    assert candidates(attendees, links, {a, c}) == {a, c}
    assert candidates(["jo@example.org"], {a: links[a], b: links[b]}, {c}) == set()
