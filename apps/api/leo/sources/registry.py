"""Supported providers."""

from __future__ import annotations

from leo.sources.ashby import AshbyAdapter
from leo.sources.base import Adapter
from leo.sources.greenhouse import GreenhouseAdapter
from leo.sources.lever import LeverAdapter

ADAPTERS: dict[str, Adapter] = {
    a.provider: a for a in (GreenhouseAdapter(), LeverAdapter(), AshbyAdapter())
}
SUPPORTED_PROVIDERS = frozenset(ADAPTERS)


def get_adapter(provider: str) -> Adapter:
    try:
        return ADAPTERS[provider]
    except KeyError as exc:
        raise ValueError(f"unsupported provider {provider!r}") from exc
