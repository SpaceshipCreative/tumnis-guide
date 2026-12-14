from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from tumnis.modules.integrations import api
from tumnis.modules.integrations.tests.integration._triage import RECORDINGS, Inbox, script

if TYPE_CHECKING:
    from dbos import DBOS

pytestmark = [pytest.mark.integration, pytest.mark.enable_socket]


@pytest.mark.wp("P3-06")
@pytest.mark.req("FR-14.8")
@pytest.mark.xfail(strict=True, reason="spec:P3-06")
async def test_recorded_inboxes_route_as_expected(inbox: Inbox, dbos: DBOS) -> None:
    """T-P3-06-14"""
    await inbox.project()
    for provider in ("inbox_zero", "granola"):
        for path in sorted((RECORDINGS / provider).glob("*.json")):
            case = json.loads(path.read_text())
            script(inbox.jev, case["meta"]["choice"], case["meta"]["actionable"])
            event = await inbox.ingest(api.RawItem.model_validate(case["raw"]))
            assert await inbox.run(event) == case["meta"]["expected_route"], path.name
