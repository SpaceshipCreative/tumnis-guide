"""Scrubbed Discord conversations. The worker must never map a discarded DM."""

from importlib import import_module
from pathlib import Path

import pytest

from tumnis.core.clock import FixedClock
from tumnis.modules.integrations.adapters.chat_discord import Discord, DiscordFake
from tumnis.modules.integrations.api import Connector
from tumnis.modules.integrations.connector_contract import ConnectorContract, load_recordings
from tumnis.modules.integrations.rules import ConnectionSettings

CASES = Path(__file__).resolve().parents[1] / "recordings" / "chat_discord"
pytestmark = [pytest.mark.contract, pytest.mark.wp("P3-05"), pytest.mark.req("Integrations: Chat")]


def test_recordings_map_to_messages_and_threads() -> None:
    """T-P3-05-01"""
    discord = import_module("tumnis.modules.integrations.adapters.chat_discord")
    cases = load_recordings(CASES)
    assert {case.name for case in cases} >= {
        "channel_history_page1",
        "channel_history_page2",
        "message_edited",
        "message_deleted",
        "thread_replies",
        "dm_not_allowlisted",
    }
    for case in cases:
        rows = discord.Discord.map(case.raw)
        assert [row.model_dump(mode="json") for row in rows] == case.expected


@pytest.mark.contract
@pytest.mark.req("FR-14.5")
@pytest.mark.wp("P3-05")
class TestDiscordFake(ConnectorContract):
    """T-P3-05-01"""

    impl = "fake"
    provider = "discord"
    recordings_dir = CASES

    @pytest.fixture
    def subject(self, clock: FixedClock) -> Connector:
        return _scripted(clock)


def _scripted(clock: FixedClock) -> DiscordFake:
    fake = DiscordFake(
        clock=clock,
        settings=ConnectionSettings(
            allowlist=["111111111111111111"], extra={"guild_id": "222222222222222222"}
        ),
    )
    sample = next(c for c in load_recordings(CASES) if c.name == "channel_history_page1")
    fake.script("/channels/111111111111111111/messages", [sample.raw.payload])
    return fake


@pytest.mark.contract
@pytest.mark.req("FR-14.5")
@pytest.mark.wp("P3-05")
class TestDiscordRecorded(ConnectorContract):
    """T-P3-05-01"""

    impl = "recorded"
    provider = "discord"
    recordings_dir = CASES

    @pytest.fixture
    def subject(self, clock: FixedClock) -> Connector:
        source = _scripted(clock)
        return Discord(source=source, settings=source.settings, clock=clock)
