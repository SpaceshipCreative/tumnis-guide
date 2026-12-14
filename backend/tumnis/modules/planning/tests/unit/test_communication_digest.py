"""One workspace-local digest per calendar day, including days off."""

from datetime import UTC, date, datetime
from importlib import import_module
from zoneinfo import ZoneInfo

import pytest


@pytest.mark.wp("P3-19")
@pytest.mark.req("FR-1.1", "FR-2.6")
@pytest.mark.xfail(strict=True, reason="spec:P3-19")
def test_digest_rolls_at_local_midnight_on_short_long_and_nonworking_days() -> None:
    """T-P3-19-01"""
    calendar = import_module("tumnis.modules.planning.rules").digest_calendar
    tz = ZoneInfo("America/New_York")
    weekdays = frozenset(range(5))
    before = calendar(datetime(2026, 3, 8, 4, 59, tzinfo=UTC), tz, weekdays)
    assert before.day == date(2026, 3, 7)
    assert before.refresh_at == datetime(2026, 3, 8, 5, tzinfo=UTC)
    spring = calendar(before.refresh_at, tz, weekdays)
    assert spring.day == date(2026, 3, 8)
    assert not spring.is_workday
    assert calendar(before.refresh_at, tz, weekdays | {6}).is_workday
    assert spring.refresh_at == datetime(2026, 3, 9, 4, tzinfo=UTC)
    monday = calendar(spring.refresh_at, tz, weekdays)
    assert monday.day == date(2026, 3, 9)
    assert monday.is_workday
    for hour in (4, 5, 6):
        fall = calendar(datetime(2026, 11, 1, hour, tzinfo=UTC), tz, weekdays)
        assert fall.day == date(2026, 11, 1)
        assert fall.refresh_at == datetime(2026, 11, 2, 5, tzinfo=UTC)
