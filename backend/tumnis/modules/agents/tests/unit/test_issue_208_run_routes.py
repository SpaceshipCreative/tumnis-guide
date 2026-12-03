"""Session-only restriction for run trigger and run cancellation routes (#208)."""

from __future__ import annotations

import pytest

from tumnis.core.routing import TumnisRoute
from tumnis.modules.agents import router


@pytest.mark.req("SEC-2", "FR-14.10")
@pytest.mark.wp("P2-04")
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/tasks/{task_id}/run"),
        ("POST", "/runs/{run_id}/cancel"),
    ],
)
def test_issue_208_run_control_routes_require_session(method: str, path: str) -> None:
    """T-ISSUE-208-04
    Triggering (`POST /tasks/{task_id}/run`) and cancelling (`POST /runs/{run_id}/cancel`)
    runs are UI-only actions requiring a human session (`auth="session"`).
    """
    matches = [
        route
        for route in router.router.routes
        if isinstance(route, TumnisRoute)
        and route.path == path
        and method in (route.methods or set())
    ]
    assert len(matches) == 1, (method, path)
    assert matches[0].policy.auth == "session"
