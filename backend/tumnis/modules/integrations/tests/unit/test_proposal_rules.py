from importlib import import_module

import pytest
from hypothesis import given
from hypothesis import strategies as st


@pytest.mark.wp("P3-07")
@pytest.mark.req("UX 2")
@pytest.mark.xfail(strict=True, reason="spec:P3-07")
@given(
    actors=st.lists(st.sampled_from(["agent", "system", "user"]), min_size=1),
    confidence=st.floats(min_value=0, max_value=1),
    threshold=st.floats(min_value=0, max_value=1),
    action=st.sampled_from(["accept", "edit", "reject", "snooze"]),
)
def test_proposals_never_auto_accepted(
    actors: list[str], confidence: float, threshold: float, action: str
) -> None:
    """T-P3-07-04"""
    rules = import_module("tumnis.modules.integrations.rules")
    status = "pending"
    for actor in actors:
        previous = status
        status = rules.proposal_status(status, action, actor, duplicate=confidence >= threshold)
        if previous not in ("pending", "snoozed") or actor != "user":
            assert status == previous
        elif action in ("accept", "edit"):
            assert status == "accepted"
        elif action == "snooze":
            assert status == "snoozed"
        else:
            assert status == ("rejected_duplicate" if confidence >= threshold else "rejected")
