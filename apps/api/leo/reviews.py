"""Human review: eligibility dispositions, duplicate resolution and candidate edits."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from leo.geo import COUNTRY_NAMES
from leo.importer import posting_text, reevaluate, refresh_job_status
from leo.models import (
    Candidate,
    Job,
    JobDuplicateCandidate,
    JobMatch,
    JobSource,
    ReviewResolution,
    User,
    utcnow,
)

DISPOSITIONS = {"eligible", "excluded"}


class ReviewError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def review_queue(session: Session, candidate_id: uuid.UUID) -> list[tuple[Job, JobMatch]]:
    """Open review items: current "review" decisions without a disposition, active jobs only."""
    rows = session.execute(
        select(Job, JobMatch)
        .join(JobMatch, JobMatch.job_id == Job.id)
        .where(
            JobMatch.candidate_id == candidate_id,
            JobMatch.is_current.is_(True),
            JobMatch.decision == "review",
            JobMatch.resolution.is_(None),
            Job.status == "active",
        )
        .order_by(Job.discovered_at.desc(), Job.id)
    ).all()
    return [(job, match) for job, match in rows]


def resolve_review(
    session: Session,
    match_id: uuid.UUID,
    reviewer: User,
    allowed_candidates: set[uuid.UUID],
    disposition: str,
    evidence: list[str],
    note: str | None,
) -> JobMatch:
    match = session.get(JobMatch, match_id, with_for_update=True)
    if match is None or match.candidate_id not in allowed_candidates:
        raise ReviewError(404, "Review item not found")
    if not match.is_current:
        raise ReviewError(409, "The posting or profile changed; review the new decision instead")
    if match.decision != "review":
        raise ReviewError(409, "Only decisions marked for review can be resolved")
    if match.resolution is not None:
        raise ReviewError(409, "This item was already resolved")
    if disposition not in DISPOSITIONS:
        raise ReviewError(422, "Disposition must be eligible or excluded")
    job = session.get(Job, match.job_id)
    assert job is not None
    text = posting_text(job)
    quotes = [q.strip() for q in evidence if q.strip()]
    if not quotes:
        raise ReviewError(422, "Quote at least one passage from the posting as evidence")
    missing = [q for q in quotes if q not in text]
    if missing:
        raise ReviewError(422, "Evidence must be quoted exactly from the posting")

    now = utcnow()
    match.resolution = disposition
    match.resolved_by = reviewer.id
    match.resolved_at = now
    session.add(
        ReviewResolution(
            job_match_id=match.id,
            candidate_id=match.candidate_id,
            job_id=match.job_id,
            reviewer_id=reviewer.id,
            machine_decision=match.decision,
            disposition=disposition,
            evidence=quotes,
            note=(note or "").strip()[:2000] or None,
        )
    )
    session.flush()
    return match


def resolve_duplicate(
    session: Session, duplicate_id: uuid.UUID, reviewer: User, same: bool
) -> JobDuplicateCandidate:
    """Mark a lookalike pair as distinct, or merge the newer opening into the older one."""
    pair = session.get(JobDuplicateCandidate, duplicate_id, with_for_update=True)
    if pair is None:
        raise ReviewError(404, "Duplicate candidate not found")
    if pair.status != "open":
        raise ReviewError(409, "This pair was already resolved")
    pair.resolved_by = reviewer.id
    pair.resolved_at = utcnow()
    if not same:
        pair.status = "distinct"
        session.flush()
        return pair

    duplicate = session.get(Job, pair.job_id)
    keep = session.get(Job, pair.other_job_id)
    assert duplicate is not None and keep is not None
    # Provenance is preserved: listings move to the kept opening, nothing is deleted.
    session.execute(
        update(JobSource).where(JobSource.job_id == duplicate.id).values(job_id=keep.id)
    )
    session.execute(
        update(JobMatch).where(JobMatch.job_id == duplicate.id).values(is_current=False)
    )
    duplicate.status = "merged"
    duplicate.merged_into_id = keep.id
    pair.status = "merged"
    session.flush()
    refresh_job_status(session, keep)
    session.flush()
    return pair


CANDIDATE_FIELDS = (
    "country_code",
    "timezone",
    "b2b_available",
    "work_authorizations",
    "remote_only",
)


def update_candidate(session: Session, candidate: Candidate, changes: dict[str, Any]) -> int:
    """Apply profile edits, bump the version and recompute that candidate's decisions."""
    if "country_code" in changes and changes["country_code"] not in COUNTRY_NAMES:
        raise ReviewError(422, "Unknown country code")
    if "work_authorizations" in changes:
        codes = [c.upper() for c in changes["work_authorizations"]]
        if any(c not in COUNTRY_NAMES for c in codes):
            raise ReviewError(422, "Unknown country code in work authorizations")
        changes["work_authorizations"] = sorted(set(codes))
    if "timezone" in changes and changes["timezone"]:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            ZoneInfo(changes["timezone"])
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ReviewError(422, "Unknown time zone") from exc
    changed = False
    for key in CANDIDATE_FIELDS:
        if key in changes and getattr(candidate, key) != changes[key]:
            setattr(candidate, key, changes[key])
            changed = True
    if not changed:
        return 0
    candidate.version += 1
    session.flush()
    return reevaluate(session, candidate)
