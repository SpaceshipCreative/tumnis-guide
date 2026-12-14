"""Exercise the real SDK against a synthetic Streamable HTTP MCP server."""

import json
from datetime import UTC, datetime
from importlib import import_module
from typing import Any

import httpx
import pytest

from tumnis.core.clock import FixedClock
from tumnis.modules.integrations.adapters.mcp_client import McpSource


async def public(host: str, port: int) -> list[str]:
    return ["203.0.113.10"]


async def token() -> str:
    return "synthetic"


@pytest.mark.contract
@pytest.mark.wp("P3-04")
@pytest.mark.req("FR-14.4", "FR-14.9")
@pytest.mark.xfail(strict=True, reason="spec:P3-04")
async def test_discover_inputs_and_read_mcp_text_with_pagination() -> None:
    """T-P3-04-14"""
    calls: list[str] = []
    inputs = {
        "list_meetings": {"cursor": {}, "time_range": {"enum": ["last_30_days"]}},
        "get_meetings": {"meeting_ids": {"type": "array"}},
        "get_account_info": {},
        "share_note": {},
    }

    def serve(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer synthetic"
        packet = json.loads(request.content)
        if "id" not in packet:
            return httpx.Response(202)
        method = packet["method"]
        result: dict[str, Any]
        if method == "initialize":
            result = {
                "protocolVersion": packet["params"]["protocolVersion"],
                "serverInfo": {"name": "fixture", "version": "1"},
                "capabilities": {"tools": {}},
            }
        elif method == "tools/list":
            result = {
                "tools": [
                    {"name": k, "inputSchema": {"type": "object", "properties": v}}
                    for k, v in inputs.items()
                ]
            }
        else:
            tool = packet["params"]["name"]
            args = packet["params"]["arguments"]
            calls.append(tool)
            data: dict[str, Any]
            if tool == "get_account_info":
                data = {"email": "owner@example.org", "active_workspace": {"id": "work"}}
            elif tool == "list_meetings":
                assert args["time_range"] == "last_30_days"
                data = (
                    {"meetings": []}
                    if args.get("cursor") == "next"
                    else {
                        "meetings": [{"id": "one", "date": "2026-03-08T09:00:00Z"}],
                        "next_cursor": "next",
                    }
                )
            else:
                assert tool == "get_meetings"
                assert args == {"meeting_ids": ["one"]}
                data = {
                    "meetings": [
                        {
                            "id": "one",
                            "date": "2026-03-08T09:00:00Z",
                            "summary": "Ready",
                            "transcript": "excluded",
                        }
                    ]
                }
            result = {"content": [{"type": "text", "text": json.dumps(data)}]}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": packet["id"], "result": result})

    source = McpSource(
        provider="granola",
        server_url="https://mcp.example.org/mcp",
        token=token,
        resolver=public,
        transport=httpx.MockTransport(serve),
    )
    connector = import_module("tumnis.modules.integrations.adapters.granola").Granola(
        source=source, clock=FixedClock(datetime(2026, 3, 9, tzinfo=UTC))
    )
    first = await connector.sync({"since": "2026-03-01T00:00:00Z"})
    assert first.has_more
    assert "excluded" not in first.model_dump_json()
    assert connector.map(first.items[0])[-1].body_text == "Ready"
    second = await connector.sync(first.next_cursor)
    assert not second.has_more
    assert calls == [
        "get_account_info",
        "list_meetings",
        "get_meetings",
        "get_account_info",
        "list_meetings",
    ]
