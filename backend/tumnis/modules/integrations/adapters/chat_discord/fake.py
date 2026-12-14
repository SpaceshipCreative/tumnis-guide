"""A scriptable Discord reader and its connector. Never touches the network."""

from typing import Any

from tumnis.core.adapters.registry import Health
from tumnis.core.clock import Clock, SystemClock
from tumnis.modules.integrations.adapters.chat_discord.client import NAME, DiscordResponseError
from tumnis.modules.integrations.adapters.chat_discord.connector import Discord
from tumnis.modules.integrations.api import DiscordPage
from tumnis.modules.integrations.rules import ConnectionSettings


class DiscordFake:
    provider = Discord.provider
    kind = Discord.kind
    capabilities = Discord.capabilities
    map = staticmethod(Discord.map)

    def __init__(
        self, *, clock: Clock | None = None, settings: ConnectionSettings | None = None
    ) -> None:
        self.clock = clock or SystemClock()
        self.settings = settings or ConnectionSettings(extra={"guild_id": "222222222222222222"})
        self.calls: list[tuple[str, dict[str, str]]] = []
        self._scripts: dict[str, list[Any]] = {}

    def script(self, path: str, response: dict[str, Any] | list[Any] | Exception) -> None:
        self._scripts.setdefault(path, []).append(response)

    async def get(self, path: str, **params: str) -> Any:
        self.calls.append((path, params))
        if self._scripts.get(path):
            result = self._scripts[path].pop(0)
            if isinstance(result, Exception):
                raise result
            return result
        if path == "/users/@me":
            return {"id": "999999999999999999", "bot": True}
        if path.endswith("/channels"):
            return [{"id": "111111111111111111", "type": 0, "name": "studio"}]
        if path.endswith("/threads/active"):
            return {"threads": []}
        if path.endswith("/messages"):
            return []
        raise DiscordResponseError(NAME, "read", "Unscripted Discord route")

    async def sync(self, cursor: dict[str, Any] | None) -> DiscordPage:
        return await Discord(source=self, clock=self.clock, settings=self.settings).sync(cursor)

    async def health(self) -> Health:
        return "ok"
