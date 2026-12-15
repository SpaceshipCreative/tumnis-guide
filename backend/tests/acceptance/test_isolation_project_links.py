"""Project writes in the tenant isolation sweep must reach the route with valid links."""

from __future__ import annotations

import re

import pytest

from tests.acceptance._isolation import _body, find_case
from tests.meta.test_route_registry import _app


@pytest.mark.wp("P3-05")
@pytest.mark.req("Hosted readiness", "ADR-0009")
@pytest.mark.parametrize(
    ("method", "path"), [("POST", "/v1/projects"), ("PATCH", "/v1/projects/{project_id}")]
)
def test_isolation_sweep_builds_valid_discord_channel_links(method: str, path: str) -> None:
    """T-P3-05-90"""
    case = find_case(_app(), method, path)
    body, _ = _body(case.route, path, {})
    assert any(
        link["kind"] == "chat_channel" and re.fullmatch(r"[0-9]{17,20}", link["value"])
        for link in body["links"] or []
    )
