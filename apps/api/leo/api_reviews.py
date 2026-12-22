"""Review queue, duplicate resolution and candidate profile routes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from leo.alerts import generate_alerts
from leo.deps import AdminDep, SessionDep, UserDep, accessible_candidates, authorized_candidate
from leo.geo import default_timezone
from leo.importer import posting_text
from leo.models import Job, JobDuplicateCandidate
from leo.reviews import (
    ReviewError,
    resolve_duplicate,
    resolve_review,
    review_queue,
    update_candidate,
)

router = APIRouter(prefix="/api/v1")


class ReviewItem(BaseModel):
    match_id: uuid.UUID
    job_id: uuid.UUID
    candidate_id: uuid.UUID
    title: str
    company: str
    apply_url: str
    reason_codes: list[str]
    evidence: list[str]
    explanation: str
    posting_text: str
    decided_at: datetime


class ResolveIn(BaseModel):
    disposition: Literal["eligible", "excluded"]
    evidence: list[str] = Field(min_length=1, max_length=10)
    note: str | None = Field(default=None, max_length=2000)


class ResolveOut(BaseModel):
    match_id: uuid.UUID
    decision: str
    resolution: str
    resolved_at: datetime


class DuplicateOut(BaseModel):
    id: uuid.UUID
    reason: str
    status: str
    job_id: uuid.UUID
    job_title: str
    other_job_id: uuid.UUID
    other_job_title: str
    company: str


class DuplicateResolveIn(BaseModel):
    same_opening: bool


class CandidateDetail(BaseModel):
    id: uuid.UUID
    slug: str
    display_name: str
    country_code: str
    timezone: str
    timezone_is_default: bool
    remote_only: bool
    b2b_available: bool | None
    work_authorizations: list[str]
    version: int


class CandidatePatch(BaseModel):
    country_code: str | None = Field(default=None, min_length=2, max_length=2)
    timezone: str | None = Field(default=None, max_length=64)
    b2b_available: bool | None = None
    work_authorizations: list[str] | None = Field(default=None, max_length=60)
    remote_only: bool | None = None


def _error(exc: ReviewError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=str(exc))


@router.get("/reviews")
def list_reviews(candidate_id: uuid.UUID, user: UserDep, session: SessionDep) -> list[ReviewItem]:
    candidate = authorized_candidate(session, user, candidate_id)
    return [
        ReviewItem(
            match_id=m.id,
            job_id=j.id,
            candidate_id=candidate.id,
            title=j.title,
            company=j.company.name,
            apply_url=j.apply_url,
            reason_codes=m.reason_codes,
            evidence=m.evidence,
            explanation=m.explanation,
            posting_text=posting_text(j),
            decided_at=m.decided_at,
        )
        for j, m in review_queue(session, candidate.id)
    ]


@router.post("/reviews/{match_id}/resolve")
def resolve(match_id: uuid.UUID, body: ResolveIn, user: UserDep, session: SessionDep) -> ResolveOut:
    allowed = {c.id for c in accessible_candidates(session, user)}
    try:
        match = resolve_review(
            session, match_id, user, allowed, body.disposition, body.evidence, body.note
        )
    except ReviewError as exc:
        raise _error(exc) from exc
    generate_alerts(session)
    session.commit()
    assert match.resolution is not None and match.resolved_at is not None
    return ResolveOut(
        match_id=match.id,
        decision=match.decision,
        resolution=match.resolution,
        resolved_at=match.resolved_at,
    )


@router.get("/duplicates")
def list_duplicates(user: AdminDep, session: SessionDep) -> list[DuplicateOut]:
    pairs = session.scalars(
        select(JobDuplicateCandidate)
        .where(JobDuplicateCandidate.status == "open")
        .order_by(JobDuplicateCandidate.created_at)
    ).all()
    out = []
    for p in pairs:
        job = session.get(Job, p.job_id)
        other = session.get(Job, p.other_job_id)
        if job is None or other is None:
            continue
        out.append(
            DuplicateOut(
                id=p.id,
                reason=p.reason,
                status=p.status,
                job_id=job.id,
                job_title=job.title,
                other_job_id=other.id,
                other_job_title=other.title,
                company=job.company.name,
            )
        )
    return out


@router.post("/duplicates/{duplicate_id}/resolve")
def resolve_dup(
    duplicate_id: uuid.UUID, body: DuplicateResolveIn, user: AdminDep, session: SessionDep
) -> dict[str, str]:
    try:
        pair = resolve_duplicate(session, duplicate_id, user, body.same_opening)
    except ReviewError as exc:
        raise _error(exc) from exc
    session.commit()
    return {"id": str(pair.id), "status": pair.status}


def _candidate_detail(c: object) -> CandidateDetail:
    from leo.models import Candidate

    assert isinstance(c, Candidate)
    return CandidateDetail(
        id=c.id,
        slug=c.slug,
        display_name=c.display_name,
        country_code=c.country_code,
        timezone=c.timezone or default_timezone(c.country_code),
        timezone_is_default=c.timezone is None,
        remote_only=c.remote_only,
        b2b_available=c.b2b_available,
        work_authorizations=c.work_authorizations or [],
        version=c.version,
    )


@router.get("/candidates/{candidate_id}")
def get_candidate(candidate_id: uuid.UUID, user: UserDep, session: SessionDep) -> CandidateDetail:
    return _candidate_detail(authorized_candidate(session, user, candidate_id))


@router.patch("/candidates/{candidate_id}")
def patch_candidate(
    candidate_id: uuid.UUID, body: CandidatePatch, user: UserDep, session: SessionDep
) -> dict[str, object]:
    candidate = authorized_candidate(session, user, candidate_id)
    changes = body.model_dump(exclude_unset=True)
    if "country_code" in changes and changes["country_code"]:
        changes["country_code"] = changes["country_code"].upper()
    try:
        written = update_candidate(session, candidate, changes)
    except ReviewError as exc:
        raise _error(exc) from exc
    generate_alerts(session)
    session.commit()
    return {"candidate": _candidate_detail(candidate), "decisions_recomputed": written}
