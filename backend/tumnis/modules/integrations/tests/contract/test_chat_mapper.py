"""Scrubbed Discord conversations. The worker must never map a discarded DM."""

from importlib import import_module
from pathlib import Path

import pytest

from tumnis.modules.integrations.connector_contract import load_recordings

CASES = Path(__file__).resolve().parents[1] / "recordings" / "chat_discord"
pytestmark = [pytest.mark.contract, pytest.mark.wp("P3-05"), pytest.mark.req("Integrations: Chat")]


@pytest.mark.xfail(strict=True, reason="spec:P3-05")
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
