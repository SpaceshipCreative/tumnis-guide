"""Discord v10. Keep the authenticated surface to the handful of GETs we use."""

import math
import re
from collections.abc import Awaitable, Callable
from http import HTTPStatus
from typing import Any, Protocol

import httpx

from tumnis.core.adapters.base import Adapter, AdapterRejected, AdapterUnavailable, CallPolicy
from tumnis.core.adapters.retry import RetryPolicy
from tumnis.core.clock import Clock, SystemClock
from tumnis.core.net import NetPolicy, Resolver, guarded_client, system_resolver
from tumnis.modules.integrations.api import ReauthRequired, connector_adapter_name

ID = r"[0-9]{17,20}"
_READ = re.compile(
    rf"/users/@me|/guilds/{ID}/(?:channels|threads/active)|/channels/{ID}(?:/messages(?:/{ID})?)?"
)
BASE_URL = "https://discord.com/api/v10"
NAME = connector_adapter_name("discord")


class DiscordReader(Protocol):
    async def get(self, path: str, **params: str) -> Any: ...


class DiscordResponseError(AdapterRejected):
    """Only safe status text may appear in Settings."""


_UNKNOWN_MESSAGE = 10008


def _retry_after(response: httpx.Response) -> float | None:
    try:
        seconds = float(response.headers.get("Retry-After") or response.json()["retry_after"])
    except (ValueError, KeyError, TypeError, OverflowError):
        return None
    return seconds if math.isfinite(seconds) and seconds >= 0 else None


def _result(response: httpx.Response, path: str) -> Any:
    status = response.status_code
    if status == HTTPStatus.UNAUTHORIZED:
        raise ReauthRequired("discord", "Replace the Discord bot token")
    if status == HTTPStatus.TOO_MANY_REQUESTS or response.is_server_error:
        raise AdapterUnavailable(
            NAME, "read", f"HTTP {status}", retry_after_s=_retry_after(response)
        )
    if status == HTTPStatus.FORBIDDEN:
        raise DiscordResponseError(
            NAME, "read", "Check the bot's View Channel and Read Message History permissions"
        )
    try:
        data = response.json()
    except ValueError:
        data = None
    if status == HTTPStatus.OK and isinstance(data, dict | list):
        return data
    if (
        status == HTTPStatus.NOT_FOUND
        and "/messages/" in path
        and isinstance(data, dict)
        and data.get("code") == _UNKNOWN_MESSAGE
    ):
        return {"code": _UNKNOWN_MESSAGE}
    raise DiscordResponseError(NAME, "read", "Discord did not return the requested data")


class DiscordClient(Adapter):
    name = NAME

    def __init__(
        self,
        *,
        token: str,
        clock: Clock | None = None,
        policy: NetPolicy | None = None,
        wait: Callable[[], Awaitable[None]] | None = None,
        resolver: Resolver = system_resolver,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(
            clock=clock or SystemClock(),
            policy=CallPolicy(timeout_s=20, retry=RetryPolicy(max_attempts=1)),
        )
        self._token = token
        self._net = policy or NetPolicy(mode="hosted")
        self._wait = wait
        self._resolver = resolver
        self._transport = transport

    async def get(self, path: str, **params: str) -> Any:
        if not _READ.fullmatch(path) or params.keys() - {"before", "limit"}:
            raise AdapterRejected(NAME, "read", "Unknown Discord endpoint")
        if self._wait is not None:
            await self._wait()

        async def fetch() -> Any:
            async with guarded_client(
                self._net, timeout=15, resolver=self._resolver, inner=self._transport
            ) as http:
                try:
                    response = await http.get(
                        BASE_URL + path,
                        params=params,
                        headers={
                            "Authorization": f"Bot {self._token}",
                            "User-Agent": (
                                "DiscordBot (https://github.com/SpaceshipCreative/tumnis-guide, "
                                "0.1.0)"
                            ),
                        },
                    )
                except httpx.HTTPError:
                    raise AdapterUnavailable(NAME, "read", "Discord is unreachable") from None
            return _result(response, path)

        return await self.call("read", fetch, idempotent=True)
