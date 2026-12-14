"""Reconciliation is a suggestion until a person decides."""

from datetime import date
from importlib import import_module

import pytest


@pytest.mark.wp("P3-21")
@pytest.mark.req("FR-14.8")
@pytest.mark.xfail(strict=True, reason="spec:P3-21")
def test_evidence_priority_and_explicit_deadline_choice() -> None:
    """T-P3-21-03"""
    rules = import_module("tumnis.modules.tasks.rules")
    evidence = {
        "same_source": True,
        "suggested": True,
        "title": " Send   Proof ",
        "task_title": "send proof",
        "contact": "Jo@example.org",
        "task_contact": "jo@example.org",
    }
    reason = rules.commitment_reason
    assert reason(**evidence) == "source"
    evidence["same_source"] = False
    assert reason(**evidence) == "suggested"
    evidence["suggested"] = False
    assert reason(**evidence) == "title"
    evidence["title"] = "Book tickets"
    assert reason(**evidence) == "contact"
    evidence["task_contact"] = "example.org"
    assert reason(**evidence) == "contact"
    evidence["task_contact"] = "ample.org"
    assert reason(**evidence) == "other"
    assert reason(**{**evidence, "contact": None, "task_contact": None}) == "other"

    old, new = date(2026, 3, 10), date(2026, 3, 12)
    choose = rules.commitment_date
    assert choose(old, None, None) == old
    assert choose(old, old, None) == old
    for existing in (old, None):
        with pytest.raises(ValueError, match="date"):
            choose(existing, new, None)
        assert choose(existing, new, "task") == existing
        assert choose(existing, new, "proposal") == new
