"""HTTP client for permitted provider hosts only."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from leo.netsafety import (
    ResolutionError,
    Resolver,
    UnsafeURLError,
    check_public_destination,
    system_resolver,
)
from leo.sources.base import FetchError

USER_AGENT = "LeoJobHunter/0.1 (job discovery; respects provider rate limits)"
MAX_BYTES = 10 * 1024 * 1024
MAX_REDIRECTS = 3


def parse_retry_after(value: str | None, now: datetime | None = None) -> float | None:
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - (now or datetime.now(UTC))).total_seconds())


class SafeFetcher:
    """GET JSON from an allowlisted set of hosts, checking every redirect hop."""

    def __init__(
        self,
        allowed_hosts: frozenset[str],
        *,
        transport: httpx.BaseTransport | None = None,
        resolver: Resolver = system_resolver,
        timeout: float = 20.0,
    ) -> None:
        self.allowed_hosts = allowed_hosts
        self.resolver = resolver
        self.client = httpx.Client(
            transport=transport,
            timeout=timeout,
            follow_redirects=False,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        )

    def close(self) -> None:
        self.client.close()

    def _check(self, url: str) -> None:
        host = (urlsplit(url).hostname or "").lower()
        if host not in self.allowed_hosts:
            raise FetchError("blocked", f"host {host!r} is not a configured source host")
        try:
            check_public_destination(url, self.resolver)
        except ResolutionError as exc:
            raise FetchError("network", str(exc)) from exc
        except UnsafeURLError as exc:
            raise FetchError("blocked", str(exc)) from exc

    def get_json(self, url: str, params: dict[str, Any] | None = None) -> Any:
        current = str(httpx.URL(url, params=params)) if params else url
        for _ in range(MAX_REDIRECTS + 1):
            self._check(current)
            try:
                with self.client.stream("GET", current) as response:
                    if response.is_redirect:
                        location = response.headers.get("location")
                        if not location:
                            raise FetchError(
                                "http", "redirect without location", status=response.status_code
                            )
                        current = urljoin(current, location)
                        continue
                    if response.status_code == 429:
                        raise FetchError(
                            "throttled",
                            "provider rate limit reached",
                            status=429,
                            retry_after=parse_retry_after(response.headers.get("retry-after")),
                        )
                    if response.status_code >= 400:
                        raise FetchError(
                            "http",
                            f"provider returned HTTP {response.status_code}",
                            status=response.status_code,
                            retry_after=parse_retry_after(response.headers.get("retry-after")),
                        )
                    body = bytearray()
                    for chunk in response.iter_bytes():
                        body.extend(chunk)
                        if len(body) > MAX_BYTES:
                            raise FetchError("invalid", "response exceeds size limit")
            except httpx.TimeoutException as exc:
                raise FetchError("timeout", "provider did not respond in time") from exc
            except httpx.TransportError as exc:
                raise FetchError("network", f"network error: {type(exc).__name__}") from exc
            try:
                return json.loads(bytes(body))
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise FetchError("invalid", "provider returned invalid JSON") from exc
        raise FetchError("http", "too many redirects")
