"""Scripted Granola MCP replies. No browser, token or network in fake mode."""

from typing import Any

from tumnis.core.adapters.registry import Health
from tumnis.core.clock import Clock, SystemClock
from tumnis.modules.integrations.adapters.granola import Granola
from tumnis.modules.integrations.api import SyncPage


class GranolaFake:
    kind = Granola.kind
    provider = Granola.provider
    capabilities = Granola.capabilities
    map = staticmethod(Granola.map)

    def __init__(self, *, clock: Clock | None = None) -> None:
        self.workspace = "example"
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._pages: list[list[dict[str, Any]]] = []
        self._current: list[dict[str, Any]] = []
        self._reader = Granola(source=self, clock=clock or SystemClock())

    async def sync(self, cursor: dict[str, Any] | None) -> SyncPage:
        return await self._reader.sync(cursor)

    async def health(self) -> Health:
        return await self._reader.health()

    def script(self, *pages: list[dict[str, Any]]) -> None:
        self._pages.extend(pages)

    async def inputs(self) -> dict[str, Any]:
        return {
            "get_account_info": {},
            "list_meetings": {"properties": {"time_range": {"enum": ["last_30_days"]}}},
            "get_meetings": {"properties": {"meeting_ids": {"type": "array"}}},
        }

    async def call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((tool, args))
        if tool == "get_account_info":
            return {"email": "owner@example.org", "active_workspace": {"id": self.workspace}}
        if tool == "list_meetings":
            self._current = self._pages.pop(0) if self._pages else []
            return {"meetings": [{"id": m["id"], "date": m["start_at"]} for m in self._current]}
        if tool == "get_meetings":
            return {"meetings": [m for m in self._current if m["id"] in args["meeting_ids"]]}
        raise AssertionError(tool)
