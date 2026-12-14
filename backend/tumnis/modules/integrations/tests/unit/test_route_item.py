"""The first matching row wins even when several conditions hold."""

from importlib import import_module
from pathlib import Path
from typing import Any

import pytest
import yaml
from hypothesis import given
from hypothesis import strategies as st

pytestmark = pytest.mark.wp("P3-06")
TABLE = yaml.safe_load((Path(__file__).parent / "data/route_table.yaml").read_text())
probabilities = st.floats(0, 1)


def route(
    *,
    choice: str | None = "p01",
    confidence: float = 0.99,
    probability: float | None = 0.99,
    prior: str | None = None,
    paused: bool = False,
    archived: bool = False,
    outgoing: bool = False,
    deleted: bool = False,
    threshold: float = 0.85,
    yes: float = 0.85,
) -> Any:
    rules = import_module("tumnis.modules.integrations.rules")
    return rules.route_item(
        rules.TriageInputs(
            already_triaged_route=rules.TriageRoute(prior) if prior else None,
            deleted=deleted,
            match=rules.ProjectMatch(choice, confidence) if choice else None,
            match_threshold=threshold,
            project_archived=archived,
            project_paused=paused,
            actionable=probability,
            actionable_threshold=yes,
            from_self_only=outgoing,
        )
    )


@pytest.mark.req("FR-14.8")
@pytest.mark.parametrize("row", TABLE)
@pytest.mark.xfail(strict=True, reason="spec:P3-06")
def test_route_table(row: dict[str, Any]) -> None:
    """T-P3-06-01"""
    assert route(**{k: v for k, v in row.items() if k != "route"}) == row["route"]


@pytest.mark.req("FR-14.8")
@pytest.mark.xfail(strict=True, reason="spec:P3-06")
@given(
    choice=st.sampled_from([None, "unknown", "p01"]),
    confidence=probabilities,
    probability=st.none() | probabilities,
    threshold=probabilities,
    yes=st.floats(0.5, 1),
    prior=st.sampled_from([None, *sorted({r["route"] for r in TABLE})]),
    deleted=st.booleans(),
    archived=st.booleans(),
    paused=st.booleans(),
    outgoing=st.booleans(),
)
def test_route_is_total(**case: Any) -> None:
    """T-P3-06-02"""
    actual = route(**case)
    assert isinstance(actual, import_module("tumnis.modules.integrations.rules").TriageRoute)
    if actual == "proposal_run":
        assert case["choice"] == "p01"
        assert case["confidence"] >= case["threshold"]
        assert case["probability"] >= case["yes"]
        assert not any(case[key] for key in ("deleted", "archived", "paused", "prior", "outgoing"))


@pytest.mark.req("FR-11.4")
@pytest.mark.xfail(strict=True, reason="spec:P3-06")
@given(
    confidence=st.floats(0, 1, exclude_max=True),
    deleted=st.booleans(),
    prior=st.sampled_from([None, "review_actionable"]),
)
def test_low_confidence_never_proposes(confidence: float, deleted: bool, prior: str | None) -> None:
    """T-P3-06-03"""
    assert route(confidence=confidence, threshold=1, deleted=deleted, prior=prior) in {
        "review_project",
        "skip",
        "duplicate_item",
    }
