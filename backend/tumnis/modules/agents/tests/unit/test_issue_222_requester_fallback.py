"""System-created task runs still resolve a valid agent actor for START transition (#222)."""

from __future__ import annotations

import uuid

import pytest

from tumnis.core.types import ACTOR_REF_PATTERN, SYSTEM_ACTOR
from tumnis.modules.agents import workflows
from tumnis.modules.tasks import api as tasks


@pytest.mark.req("FR-4.5", "FR-3.2")
@pytest.mark.wp("P2-04")
def test_issue_222_requester_falls_back_to_profile_api_key_for_system_runs() -> None:
    """T-ISSUE-222-02
    When a run row was created by `SYSTEM_ACTOR`, `_requester` falls back to the profile's
    API key (`api_key:<uuid>`), which satisfies `ACTOR_CHECK` and `ActorKind.AGENT` so
    `prepare_run` moves the task to `in_progress`.
    """
    key_id = uuid.uuid4()
    actor = workflows._requester(str(SYSTEM_ACTOR), profile_api_key_id=key_id)
    assert actor == f"api_key:{key_id}"
    assert ACTOR_REF_PATTERN.match(str(actor))
    assert tasks.actor_kind(actor) is tasks.ActorKind.AGENT
