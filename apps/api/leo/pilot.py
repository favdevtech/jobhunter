"""Pilot measurement report: what was measured, kept apart from what is planned.

Usage: python -m leo.pilot [--days 7] [--markdown]
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from leo.models import (
    CollectionRun,
    Company,
    CompanySource,
    Job,
    JobDuplicateCandidate,
    JobSource,
    ReviewResolution,
    utcnow,
)
from leo.sources.registry import SUPPORTED_PROVIDERS


def planned_target() -> int:
    return int(os.environ.get("PILOT_TARGET_EMPLOYERS", "100"))


def build_report(session: Session, days: int = 7, now: datetime | None = None) -> dict[str, Any]:
    now = now or utcnow()
    since = now - timedelta(days=days)
    live = CompanySource.provider.in_(SUPPORTED_PROVIDERS)

    configured_employers = (
        session.scalar(
            select(func.count(func.distinct(CompanySource.company_id))).where(
                live, CompanySource.is_active.is_(True)
            )
        )
        or 0
    )
    runs = session.execute(
        select(CollectionRun.status, func.count())
        .join(CompanySource, CompanySource.id == CollectionRun.company_source_id)
        .where(live, CollectionRun.created_at >= since)
        .group_by(CollectionRun.status)
    ).all()
    run_counts = {status: n for status, n in runs}
    measured_employers = (
        session.scalar(
            select(func.count(func.distinct(CompanySource.company_id)))
            .join(CollectionRun, CollectionRun.company_source_id == CompanySource.id)
            .where(
                live,
                CollectionRun.status == "succeeded",
                CollectionRun.complete.is_(True),
                CollectionRun.created_at >= since,
            )
        )
        or 0
    )

    listings = (
        session.scalar(
            select(func.count())
            .select_from(JobSource)
            .join(CompanySource, CompanySource.id == JobSource.company_source_id)
            .where(live)
        )
        or 0
    )
    jobs_with_listings = (
        session.scalar(
            select(func.count(func.distinct(JobSource.job_id)))
            .join(CompanySource, CompanySource.id == JobSource.company_source_id)
            .where(live)
        )
        or 0
    )
    merged_listings = listings - jobs_with_listings
    stale = (
        session.scalar(
            select(func.count())
            .select_from(JobSource)
            .join(CompanySource, CompanySource.id == JobSource.company_source_id)
            .where(live, JobSource.status.in_(("inactive", "closed")))
        )
        or 0
    )
    open_duplicates = (
        session.scalar(
            select(func.count())
            .select_from(JobDuplicateCandidate)
            .where(JobDuplicateCandidate.status == "open")
        )
        or 0
    )
    reviews = session.execute(
        select(ReviewResolution.disposition, func.count())
        .where(ReviewResolution.created_at >= since)
        .group_by(ReviewResolution.disposition)
    ).all()

    lags = [
        (discovered - published).total_seconds() / 3600
        for discovered, published in session.execute(
            select(Job.discovered_at, Job.published_at)
            .join(JobSource, JobSource.job_id == Job.id)
            .join(CompanySource, CompanySource.id == JobSource.company_source_id)
            .where(live, Job.published_at.is_not(None), Job.discovered_at >= since)
        )
        if published is not None and discovered >= published
    ]
    durations = [
        (finished - started).total_seconds()
        for started, finished in session.execute(
            select(CollectionRun.started_at, CollectionRun.finished_at).where(
                CollectionRun.created_at >= since,
                CollectionRun.started_at.is_not(None),
                CollectionRun.finished_at.is_not(None),
            )
        )
        if started and finished
    ]
    db_bytes = session.execute(text("SELECT pg_database_size(current_database())")).scalar()

    status = "measured" if measured_employers > 0 else "pending"
    return {
        "status": status,
        "status_note": (
            "Measured from successful live collection runs."
            if status == "measured"
            else "Pending: no live source has completed a successful run in this window. "
            "Figures below are configuration and fixture data, not pilot results."
        ),
        "window_days": days,
        "generated_at": now.isoformat(),
        "coverage": {
            "planned_employers": planned_target(),
            "configured_employers": configured_employers,
            "measured_employers": measured_employers,
            "all_employers": session.scalar(select(func.count()).select_from(Company)) or 0,
        },
        "collections": {
            "succeeded": run_counts.get("succeeded", 0),
            "partial": run_counts.get("partial", 0),
            "failed": run_counts.get("failed", 0),
            "skipped": run_counts.get("skipped", 0),
            "retrying_or_open": sum(
                run_counts.get(s, 0) for s in ("queued", "running", "retrying")
            ),
        },
        "duplicates": {
            "listings": listings,
            "openings": jobs_with_listings,
            "merged_listings": merged_listings,
            "duplicate_rate": round(merged_listings / listings, 4) if listings else None,
            "open_lookalike_pairs": open_duplicates,
        },
        "stale_links": {"inactive_or_closed_listings": stale},
        "eligibility_reviews": {d: n for d, n in reviews},
        "time_to_discovery_hours": {
            "samples": len(lags),
            "median": round(statistics.median(lags), 2) if lags else None,
            "p90": round(sorted(lags)[int(0.9 * (len(lags) - 1))], 2) if lags else None,
        },
        "resources": {
            "run_seconds_avg": round(statistics.mean(durations), 2) if durations else None,
            "run_seconds_max": round(max(durations), 2) if durations else None,
            "database_bytes": int(db_bytes or 0),
        },
    }


def to_markdown(report: dict[str, Any]) -> str:
    c = report["coverage"]
    lines = [
        f"# Pilot report ({report['window_days']} days to {report['generated_at'][:16]} UTC)",
        "",
        f"**Status: {report['status']}.** {report['status_note']}",
        "",
        "| Coverage | Employers |",
        "|---|---|",
        f"| Planned | {c['planned_employers']} |",
        f"| Configured (active boards) | {c['configured_employers']} |",
        f"| Measured (complete successful run in window) | {c['measured_employers']} |",
        "",
        "| Metric | Value |",
        "|---|---|",
    ]
    for section in (
        "collections",
        "duplicates",
        "stale_links",
        "eligibility_reviews",
        "time_to_discovery_hours",
        "resources",
    ):
        for key, value in report[section].items():
            lines.append(f"| {section}.{key} | {value if value is not None else 'n/a'} |")
    return "\n".join(lines) + "\n"


def main() -> None:
    from leo.db import get_sessionmaker

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--markdown", action="store_true")
    args = parser.parse_args()
    with get_sessionmaker()() as session:
        report = build_report(session, args.days)
    print(to_markdown(report) if args.markdown else json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
