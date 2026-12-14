"""Read-only Granola mapping on the same synthetic cases for the fake and the MCP client."""

from importlib import import_module
from pathlib import Path

import pytest

from tumnis.modules.integrations.connector_contract import load_recordings

CASES = Path(__file__).resolve().parents[1] / "recordings" / "granola"


@pytest.mark.contract
@pytest.mark.wp("P3-04")
@pytest.mark.req("FR-14.5", "Integrations: Granola")
@pytest.mark.xfail(strict=True, reason="spec:P3-04")
def test_recordings_map_to_notes() -> None:
    """T-P3-04-01"""
    mapper = import_module("tumnis.modules.integrations.adapters.granola")
    for case in load_recordings(CASES):
        assert [r.model_dump(mode="json") for r in mapper.map_meeting(case.raw)] == case.expected
