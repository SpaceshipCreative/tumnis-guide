"""Calendar dates and explicit resolution of requests to clients."""

from datetime import date
from importlib import import_module

import pytest


@pytest.mark.wp("P3-18")
@pytest.mark.req("FR-2.6", "REL-2")
@pytest.mark.xfail(strict=True, reason="spec:P3-18")
def test_check_in_dates_move_forward_and_closed_requests_stay_closed() -> None:
    """T-P3-18-01"""
    rules = import_module("tumnis.modules.tasks.rules")
    past, yesterday, today, later = [date(2026, 3, day) for day in (7, 8, 9, 12)]
    rules.validate_client_dates(past, yesterday, today=today)
    rules.validate_client_dates(today, today, today=today)
    for requested, check_in in [(later, later), (today, yesterday)]:
        with pytest.raises(ValueError, match="date"):
            rules.validate_client_dates(requested, check_in, today=today)

    change = rules.client_expectation_change
    assert change("waiting", "check_later", past, today, today=today) == {"check_in_on": today}
    assert change("waiting", "check_later", today, later, today=today) == {"check_in_on": later}
    for current, new in [(today, None), (past, yesterday), (later, today), (later, later)]:
        with pytest.raises(ValueError, match="date"):
            change("waiting", "check_later", current, new, today=today)
    for action, status in [("receive", "received"), ("cancel", "cancelled")]:
        assert change("waiting", action, later, None, today=today) == {"status": status}
        with pytest.raises(ValueError, match="date"):
            change("waiting", action, today, later, today=today)
        for attempt in ("receive", "cancel", "check_later"):
            with pytest.raises(rules.ExpectationClosed):
                change(status, attempt, today, None, today=today)
