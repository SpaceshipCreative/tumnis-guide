"""The Generation slot's process-wide wiring (P1-03): the deployment's settings and the one
provider instance `generation_api` asks.

The worker calls `decisions.api.configure_generation(settings.generation, net_policy=...)`
once at start. The provider is built on first use through the adapter registry (so the
api process never imports the vLLM adapter): the fake under `TUMNIS_ADAPTERS=fake`, the
real `VllmGeneration` when an endpoint and a model are set, otherwise none, and a caller
gets `None` (the first action stays pending). Tests pass a provider directly.
"""

from __future__ import annotations

from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network, ip_address, ip_network
from typing import Final
from urllib.parse import urlsplit

from tumnis.core.adapters.registry import current_mode, resolve
from tumnis.core.clock import SystemClock
from tumnis.core.net import NetPolicy
from tumnis.modules.decisions.adapters.port import GenerationProvider
from tumnis.settings import GenerationSettings

ADAPTER: Final = "decisions.vllm_generation"
_LOCAL_NETS: Final[tuple[IPv4Network | IPv6Network, ...]] = (
    ip_network("127.0.0.0/8"),
    ip_network("::1/128"),
    ip_network("10.0.0.0/8"),
    ip_network("172.16.0.0/12"),
    ip_network("192.168.0.0/16"),
    ip_network("100.64.0.0/10"),
    ip_network("fc00::/7"),
)
_LOCAL_SUFFIXES: Final = (".localhost", ".local", ".lan", ".internal", ".home.arpa")


@dataclass
class _Slot:
    settings: GenerationSettings
    net_policy: NetPolicy
    provider: GenerationProvider | None = None
    built: bool = False


_slot = _Slot(GenerationSettings(), NetPolicy(mode="self-hosted"))


def configure(
    settings: GenerationSettings,
    *,
    net_policy: NetPolicy | None = None,
    provider: GenerationProvider | None = None,
) -> None:
    """Replace the slot's settings; `provider` (tests) is used as is, otherwise the next
    call builds one from the settings."""
    global _slot  # noqa: PLW0603  # one Generation slot per process
    _slot = _Slot(
        settings,
        net_policy or NetPolicy(mode="self-hosted"),
        provider,
        built=provider is not None,
    )


def settings() -> GenerationSettings:
    return _slot.settings


def is_local_url(base_url: str | None) -> bool:
    """Whether `base_url` points to a local/LAN endpoint rather than a remote hosted API
    (Data flow rule 6)."""
    if base_url is None:
        return True
    host = (urlsplit(base_url).hostname or "").rstrip(".").lower()
    if not host:
        return False
    try:
        addr: IPv4Address | IPv6Address = ip_address(host)
    except ValueError:
        return host == "localhost" or "." not in host or host.endswith(_LOCAL_SUFFIXES)
    return any(addr in net for net in _LOCAL_NETS)


def is_local_endpoint() -> bool:
    """Whether the active Generation slot stays on the local deployment/LAN."""
    active = provider()
    if active is None:
        return False
    if bool(getattr(active, "hosted", False)):
        return False
    return is_local_url(_slot.settings.base_url)


def provider() -> GenerationProvider | None:
    """The configured provider, built once; None when the slot has no endpoint."""
    if not _slot.built:
        _slot.provider = _build(_slot.settings, _slot.net_policy)
        _slot.built = True
    return _slot.provider


def _build(cfg: GenerationSettings, net_policy: NetPolicy) -> GenerationProvider | None:
    mode = current_mode()
    if mode == "fake":
        fake: GenerationProvider = resolve(ADAPTER, "fake")
        return fake
    if cfg.base_url is None or cfg.model is None:
        return None
    real: GenerationProvider = resolve(
        ADAPTER,
        "real",
        base_url=cfg.base_url,
        model=cfg.model,
        net_policy=net_policy,
        clock=SystemClock(),
    )
    return real
