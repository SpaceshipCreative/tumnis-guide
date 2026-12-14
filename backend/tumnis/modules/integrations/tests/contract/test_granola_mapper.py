"""Read-only Granola mapping on the same synthetic cases for the fake and the MCP client."""

from datetime import UTC, datetime
from importlib import import_module
from pathlib import Path

import pytest

from tumnis.core.clock import FixedClock
from tumnis.modules.integrations.adapters.fake_granola import GranolaFake
from tumnis.modules.integrations.adapters.granola import Granola
from tumnis.modules.integrations.api import Connector
from tumnis.modules.integrations.connector_contract import ConnectorContract, load_recordings

CASES = Path(__file__).resolve().parents[1] / "recordings" / "granola"


@pytest.mark.contract
@pytest.mark.wp("P3-04")
@pytest.mark.req("FR-14.5", "Integrations: Granola")
def test_recordings_map_to_notes() -> None:
    """T-P3-04-01"""
    mapper = import_module("tumnis.modules.integrations.adapters.granola")
    for case in load_recordings(CASES):
        assert [r.model_dump(mode="json") for r in mapper.map_meeting(case.raw)] == case.expected


@pytest.mark.contract
@pytest.mark.wp("P3-04")
@pytest.mark.req("FR-14.5")
class TestGranolaFake(ConnectorContract):
    """T-P3-04-01"""

    impl = "fake"
    provider = "granola"
    recordings_dir = CASES

    @pytest.fixture
    def subject(self) -> Connector:
        return GranolaFake()


@pytest.mark.contract
@pytest.mark.wp("P3-04")
@pytest.mark.req("FR-14.5")
class TestGranolaRecorded(ConnectorContract):
    """T-P3-04-01"""

    impl = "recorded"
    provider = "granola"
    recordings_dir = CASES

    @pytest.fixture
    def subject(self) -> Connector:
        clock = FixedClock(datetime(2026, 3, 9, 12, tzinfo=UTC))
        return Granola(source=GranolaFake(clock=clock), clock=clock)
