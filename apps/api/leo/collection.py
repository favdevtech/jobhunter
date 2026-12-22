"""Run one source: fetch through its adapter and import the postings."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from leo.importer import import_posting
from leo.models import CompanySource, utcnow
from leo.sources.base import FetchError, JsonFetcher, SourceRef
from leo.sources.http import SafeFetcher
from leo.sources.registry import get_adapter

FetcherFactory = Callable[[frozenset[str]], JsonFetcher]


def default_fetcher(allowed_hosts: frozenset[str]) -> JsonFetcher:
    return SafeFetcher(allowed_hosts)


@dataclass
class SourceRunOutcome:
    status: str  # succeeded | partial | failed
    records_seen: int = 0
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    rejected: int = 0
    reactivated: int = 0
    complete: bool = False
    cursor: str | None = None
    warnings: list[str] = field(default_factory=list)
    error: FetchError | None = None
    seen_external_ids: list[str] = field(default_factory=list)


def source_ref(source: CompanySource) -> SourceRef:
    return SourceRef(
        company=source.company.name,
        provider=source.provider,
        board=source.board_identifier,
        config=dict(source.config or {}),
    )


def collect_source(
    session: Session,
    source_id: uuid.UUID,
    fetcher_factory: FetcherFactory = default_fetcher,
) -> SourceRunOutcome:
    """Fetch and import one source. The caller owns the transaction."""
    source = session.get(CompanySource, source_id)
    if source is None:
        raise LookupError("source not found")
    adapter = get_adapter(source.provider)
    now = utcnow()
    source.last_attempt_at = now
    fetcher = fetcher_factory(adapter.allowed_hosts)
    try:
        result = adapter.fetch(source_ref(source), fetcher, now)
    except FetchError as exc:
        source.last_error = f"{exc.kind}: {exc}"
        return SourceRunOutcome(status="failed", error=exc)
    finally:
        close = getattr(fetcher, "close", None)
        if callable(close):
            close()

    outcome = SourceRunOutcome(
        status="succeeded" if result.complete else "partial",
        complete=result.complete,
        cursor=result.cursor,
        warnings=list(result.warnings),
        rejected=sum(1 for w in result.warnings if w.startswith("skipped")),
    )
    for posting in result.postings:
        imported = import_posting(session, posting)
        outcome.records_seen += 1
        outcome.seen_external_ids.append(posting.external_job_id)
        if imported.reactivated:
            outcome.reactivated += 1
        if imported.job_created:
            outcome.created += 1
        elif imported.job_updated:
            outcome.updated += 1
        else:
            outcome.unchanged += 1
    source.last_error = None if result.complete else "; ".join(result.warnings)[:2000] or None
    if result.complete:
        source.last_success_at = now
    return outcome
