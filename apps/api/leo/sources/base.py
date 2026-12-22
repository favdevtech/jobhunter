"""Adapter contract shared by all providers."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Protocol

from leo.importer import NormalizedPosting

FetchErrorKind = Literal["timeout", "throttled", "http", "invalid", "blocked", "network"]


class FetchError(Exception):
    """A failed fetch. `temporary` errors may be retried; others need attention."""

    def __init__(
        self,
        kind: FetchErrorKind,
        message: str,
        *,
        status: int | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.status = status
        self.retry_after = retry_after

    @property
    def temporary(self) -> bool:
        if self.kind in {"timeout", "throttled", "network"}:
            return True
        return self.kind == "http" and self.status is not None and self.status >= 500


@dataclass(frozen=True)
class SourceRef:
    """What an adapter needs to know about one board."""

    company: str
    provider: str
    board: str
    config: dict[str, Any] = field(default_factory=dict)


@dataclass
class AdapterResult:
    postings: list[NormalizedPosting]
    complete: bool
    cursor: str | None = None
    warnings: list[str] = field(default_factory=list)


class JsonFetcher(Protocol):
    def get_json(self, url: str, params: dict[str, Any] | None = None) -> Any: ...


class Adapter(Protocol):
    provider: str
    allowed_hosts: frozenset[str]

    def board_url(self, source: SourceRef) -> str: ...

    def fetch(
        self,
        source: SourceRef,
        fetcher: JsonFetcher,
        now: datetime,
        cursor: str | None = None,
    ) -> AdapterResult: ...
