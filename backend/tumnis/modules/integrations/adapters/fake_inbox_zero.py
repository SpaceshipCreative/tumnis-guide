"""Script MCP responses without a deployment or mailbox credentials."""

from typing import Any

from tumnis.core.adapters.registry import Health
from tumnis.core.clock import Clock, SystemClock
from tumnis.modules.integrations.adapters.inbox_zero import InboxZero
from tumnis.modules.integrations.api import SyncPage


class InboxZeroFake:
    provider = InboxZero.provider
    kind = InboxZero.kind
    capabilities = InboxZero.capabilities
    map = staticmethod(InboxZero.map)

    def __init__(self, *, clock: Clock | None = None, mailbox: str = "me@example.com") -> None:
        self.account = {"id": "box", "email": mailbox, "provider": "google"}
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._replies: dict[str, list[dict[str, Any]]] = {}
        self._reader = InboxZero(source=self, clock=clock or SystemClock(), mailbox=mailbox)

    async def health(self) -> Health:
        return await self._reader.health()

    async def sync(self, cursor: dict[str, Any] | None) -> SyncPage:
        return await self._reader.sync(cursor)

    def script(self, tool: str, result: dict[str, Any]) -> None:
        self._replies.setdefault(tool, []).append(result)

    async def inputs(self) -> dict[str, Any]:
        return {"list_email_accounts": {}, "search_inbox": {}, "read_thread": {}}

    async def call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((tool, args))
        if self._replies.get(tool):
            return self._replies[tool].pop(0)
        if tool == "list_email_accounts":
            return {"accounts": [self.account]}
        if tool == "search_inbox":
            return {"emailAccount": self.account, "messages": [], "hasMore": False}
        raise AssertionError(tool)
