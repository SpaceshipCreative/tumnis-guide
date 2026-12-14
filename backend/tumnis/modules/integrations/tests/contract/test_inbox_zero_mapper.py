"""Synthetic responses, without real mailbox data."""

from importlib import import_module
from pathlib import Path

import pytest

from tumnis.modules.integrations.connector_contract import load_recordings

CASES = Path(__file__).resolve().parents[1] / "recordings" / "inbox_zero"
pytestmark = [pytest.mark.contract, pytest.mark.wp("P3-03"), pytest.mark.req("FR-14.1")]


@pytest.mark.xfail(strict=True, reason="spec:P3-03")
def test_recordings_map_to_expected_records() -> None:
    """T-P3-03-01"""
    mapper = import_module("tumnis.modules.integrations.adapters.inbox_zero")
    for case in load_recordings(CASES):
        assert [r.model_dump(mode="json") for r in mapper.map_thread(case.raw)] == case.expected


@pytest.mark.req("SEC-4")
@pytest.mark.xfail(strict=True, reason="spec:P3-03")
def test_html_is_sanitized_and_remote_images_blocked() -> None:
    """T-P3-03-02"""
    mapper = import_module("tumnis.modules.integrations.adapters.inbox_zero")
    raw = load_recordings(CASES)[0].raw
    message = raw.payload["messages"][0]
    message["html"] = '<p>Safe</p><script>bad()</script><img src="https://example.org/pixel">'
    message["cc"] = "Sam <sam@example.com>"
    *_, thread, mail = mapper.map_thread(raw)
    assert mail.body_html_sanitized == "<p>Safe</p>"
    assert mail.body_text == "Send a proof?"
    assert "sam@example.com" in thread.participants
