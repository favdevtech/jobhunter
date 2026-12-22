"""Collection runs: queueing, locking, retries, snapshot reconciliation and scheduling."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from leo.alerts import generate_alerts
from leo.collection import FetcherFactory, collect_source, default_fetcher
from leo.importer import reevaluate, refresh_job_status
from leo.models import (
    CollectionRun,
    Company,
    CompanyImportPreview,
    CompanySource,
    Job,
    JobSource,
    utcnow,
)
from leo.sources.registry import SUPPORTED_PROVIDERS

OPEN_STATUSES = ("queued", "running", "retrying")
MAX_ATTEMPTS = 4
BASE_DELAY = 30.0
MAX_BACKOFF = 15 * 60.0
MAX_RETRY_AFTER = 60 * 60.0
MISSED_SNAPSHOTS_TO_DEACTIVATE = 2
STUCK_AFTER = timedelta(hours=2)

# Proposed defaults from the guide: priority 15-30 min, standard 1-2 h, low 12 h.
INTERVALS = {
    "high": timedelta(minutes=20),
    "standard": timedelta(minutes=90),
    "low": timedelta(hours=12),
}


@dataclass
class RunDecision:
    status: str
    retry_in: float | None = None


def retry_delay(attempt: int, retry_after: float | None) -> float:
    """Bounded exponential backoff that never undercuts the provider's Retry-After."""
    backoff = min(BASE_DELAY * 2 ** max(0, attempt - 1), MAX_BACKOFF)
    if retry_after is not None:
        return min(max(retry_after, backoff), MAX_RETRY_AFTER)
    return backoff


def interval_for(priority: str, consecutive_failures: int = 0) -> timedelta:
    base = INTERVALS.get(priority, INTERVALS["standard"])
    return base * min(2**consecutive_failures, 8)


def enqueue_run(
    session: Session,
    source_id: uuid.UUID,
    trigger: str,
    requested_by: uuid.UUID | None = None,
) -> tuple[CollectionRun, bool]:
    """Return (run, created). An open run for the same source is reused."""
    existing = session.scalar(
        select(CollectionRun)
        .where(
            CollectionRun.company_source_id == source_id,
            CollectionRun.status.in_(OPEN_STATUSES),
        )
        .order_by(CollectionRun.created_at.desc())
    )
    if existing is not None:
        return existing, False
    run = CollectionRun(
        company_source_id=source_id,
        trigger=trigger,
        requested_by=requested_by,
        status="queued",
        warnings=[],
    )
    session.add(run)
    session.flush()
    return run, True


def reconcile_snapshot(
    session: Session, source: CompanySource, seen_ids: set[str], now: datetime
) -> int:
    """After a complete successful snapshot, count misses and deactivate stale listings."""
    deactivated = 0
    affected: set[uuid.UUID] = set()
    listings = session.scalars(
        select(JobSource).where(
            JobSource.company_source_id == source.id, JobSource.status == "active"
        )
    ).all()
    for listing in listings:
        if listing.external_job_id in seen_ids:
            continue
        listing.missed_snapshots += 1
        if listing.missed_snapshots >= MISSED_SNAPSHOTS_TO_DEACTIVATE:
            listing.status = "inactive"
            listing.closed_at = now
            deactivated += 1
            affected.add(listing.job_id)
    session.flush()
    for job_id in affected:
        job = session.get(Job, job_id)
        if job is not None:
            refresh_job_status(session, job)
    return deactivated


def _finish(run: CollectionRun, status: str, now: datetime) -> None:
    run.status = status
    run.finished_at = now
    run.next_attempt_at = None


def execute_run(
    session: Session,
    run_id: uuid.UUID,
    fetcher_factory: FetcherFactory = default_fetcher,
) -> RunDecision:
    """Execute one attempt of a run. Safe to call again for a finished run (no-op)."""
    run = session.get(CollectionRun, run_id)
    if run is None:
        raise LookupError("run not found")
    if run.status not in OPEN_STATUSES:
        return RunDecision(status=run.status)

    now = utcnow()
    run.status = "running"
    run.attempts += 1
    run.started_at = run.started_at or now
    session.commit()

    # Lock the source row for the rest of this transaction. A concurrent run skips.
    source = session.scalar(
        select(CompanySource)
        .where(CompanySource.id == run.company_source_id)
        .with_for_update(skip_locked=True)
    )
    run = session.get(CollectionRun, run_id)  # reload after commit
    assert run is not None
    if source is None:
        run.error_summary = "another run for this source is in progress"
        _finish(run, "skipped", utcnow())
        session.commit()
        return RunDecision(status="skipped")

    outcome = collect_source(session, source.id, fetcher_factory)
    now = utcnow()
    run.warnings = outcome.warnings[:50]
    run.records_seen = outcome.records_seen
    run.created = outcome.created
    run.updated = outcome.updated
    run.unchanged = outcome.unchanged
    run.rejected = outcome.rejected
    run.complete = outcome.complete
    run.reactivated = outcome.reactivated

    if outcome.error is not None:
        error = outcome.error
        run.error_summary = f"{error.kind}: {error}"[:2000]
        if error.temporary and run.attempts < MAX_ATTEMPTS:
            delay = retry_delay(run.attempts, error.retry_after)
            run.status = "retrying"
            run.next_attempt_at = now + timedelta(seconds=delay)
            session.commit()
            return RunDecision(status="retrying", retry_in=delay)
        _finish(run, "failed", now)
        source.consecutive_failures += 1
        source.next_run_at = now + interval_for(
            source.company.priority, source.consecutive_failures
        )
        session.commit()
        return RunDecision(status="failed")

    if outcome.complete:
        run.deactivated = reconcile_snapshot(session, source, set(outcome.seen_external_ids), now)
        status = "succeeded"
    else:
        # A partial snapshot never closes anything.
        status = "partial"
        run.error_summary = "; ".join(outcome.warnings)[:2000] or "incomplete snapshot"
    source.consecutive_failures = 0
    _finish(run, status, now)
    session.commit()
    # New eligible jobs become alerts right away. Delivery happens in its own task.
    generate_alerts(session, now)
    session.commit()
    return RunDecision(status=status)


def schedule_due(session: Session, now: datetime | None = None) -> list[uuid.UUID]:
    """Queue runs for active sources whose next run time has come. The caller commits."""
    now = now or utcnow()
    due = session.scalars(
        select(CompanySource)
        .join(Company, Company.id == CompanySource.company_id)
        .where(
            CompanySource.is_active.is_(True),
            CompanySource.provider.in_(SUPPORTED_PROVIDERS),
            (CompanySource.next_run_at.is_(None)) | (CompanySource.next_run_at <= now),
        )
        .with_for_update(skip_locked=True, of=CompanySource)
    ).all()
    queued: list[uuid.UUID] = []
    for source in due:
        run, created = enqueue_run(session, source.id, "schedule")
        source.next_run_at = now + interval_for(
            source.company.priority, source.consecutive_failures
        )
        if created:
            queued.append(run.id)
    session.flush()
    return queued


def daily_maintenance(session: Session, now: datetime | None = None) -> dict[str, int]:
    """Fail runs stuck after a crash and expire stale import previews. The caller commits."""
    now = now or utcnow()
    stuck = session.scalars(
        select(CollectionRun).where(
            CollectionRun.status == "running", CollectionRun.started_at < now - STUCK_AFTER
        )
    ).all()
    for run in stuck:
        run.error_summary = "interrupted: worker stopped before the run finished"
        _finish(run, "failed", now)
    previews = session.scalars(
        select(CompanyImportPreview).where(
            CompanyImportPreview.status == "pending", CompanyImportPreview.expires_at < now
        )
    ).all()
    for preview in previews:
        preview.status = "expired"
    session.flush()
    # Decisions made by an older rule version are recomputed.
    recomputed = reevaluate(session)
    return {
        "stuck_runs_failed": len(stuck),
        "previews_expired": len(previews),
        "decisions_recomputed": recomputed,
    }
