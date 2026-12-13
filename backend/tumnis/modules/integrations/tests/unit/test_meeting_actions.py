"""Project routing and identities for a person's review of saved action items."""

from importlib import import_module
from uuid import UUID

import pytest


@pytest.mark.wp("P3-17")
@pytest.mark.req("FR-2.6", "FR-14.3", "J5")
@pytest.mark.xfail(strict=True, reason="spec:P3-17")
def test_meeting_choices_preserve_source_identity_and_never_guess_a_client() -> None:
    """T-P3-17-01"""
    rules = import_module("tumnis.modules.integrations.rules")

    note, project, other = UUID(int=1), UUID(int=2), UUID(int=3)
    people = {"jo@example.org": project, "team@example.net": None}
    companies = {"example.org": other, "example.com": project}
    attendees = [
        " Jo@Example.org ",
        "sales@example.com",
        "info@example.com",
        "unknown",
        "unlinked@example.net",
    ]
    assert rules.meeting_clients(attendees, people, companies) == (
        project,
        ["jo@example.org", "example.com"],
    )
    for ambiguous in (
        [],
        ["unlinked@example.net"],
        [*attendees, "press@example.org"],
        [*attendees, "team@example.net"],
    ):
        assert rules.meeting_clients(ambiguous, people, companies) == (None, [])
    actions = rules.meeting_actions(note, [" Send   proof ", "", "Call Jo", "Send proof"])
    assert list(actions.values()) == ["Send proof", "Call Jo"]
    assert rules.meeting_actions(note, ["Call Jo", "Send proof"]) == actions
    assert actions.keys().isdisjoint(rules.meeting_actions(other, ["Send proof", "Call Jo"]))
    assert actions.keys().isdisjoint(rules.meeting_actions(note, ["Send revised proof"]))
