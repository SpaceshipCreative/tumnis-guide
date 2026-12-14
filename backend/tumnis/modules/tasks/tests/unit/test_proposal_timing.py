from datetime import UTC, datetime, timedelta
from importlib import import_module

import pytest


@pytest.mark.req("FR-6.2")
@pytest.mark.wp("P3-07")
@pytest.mark.xfail(strict=True, reason="spec:P3-07")
def test_visible_time_ignores_background_tabs_and_counts_a_group_once() -> None:
    """T-P3-07-43"""
    rules = import_module("tumnis.modules.tasks.rules")
    start = datetime(2026, 3, 9, 14, tzinfo=UTC)
    first = rules.review_seconds(start, None, start + timedelta(seconds=6))
    assert first == 6
    tomorrow = start + timedelta(days=1)
    assert rules.review_seconds(None, first, tomorrow) == 6
    full = rules.review_seconds(tomorrow, first, tomorrow + timedelta(seconds=14))
    assert full == 20
    assert rules.shared_review_seconds([full, 14, None]) == pytest.approx(20 / 3)
    assert rules.shared_review_seconds([None, None]) is None
    assert rules.review_seconds(tomorrow, None, start) == 0
