"""HTTP API under /api/v1."""

from __future__ import annotations

import base64
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Cookie, Depends, FastAPI, Header, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import and_, or_, select, text
from sqlalchemy.orm import Session

from leo.config import get_settings
from leo.db import get_session
from leo.models import Candidate, CandidateMembership, Job, JobMatch, JobSource, User
from leo.security import issue_token, read_token, verify_password

SESSION_COOKIE = "leo_session"
DecisionFilter = Literal["eligible", "excluded", "review"]

app = FastAPI(
    title="Leo Job Hunter API",
    version="0.1.0",
    openapi_url="/api/v1/openapi.json",
    docs_url="/api/v1/docs",
)
router = APIRouter(prefix="/api/v1")

SessionDep = Annotated[Session, Depends(get_session)]


# ---------------------------------------------------------------- schemas


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=200)


class CandidateOut(BaseModel):
    id: uuid.UUID
    slug: str
    display_name: str
    country_code: str


class MeOut(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    candidates: list[CandidateOut]


class LoginOut(BaseModel):
    token: str
    user: MeOut


class DecisionOut(BaseModel):
    candidate_id: uuid.UUID
    decision: str
    reason_codes: list[str]
    rule_ids: list[str]
    evidence: list[str]
    explanation: str
    rule_version: str
    candidate_version: int
    job_version: int
    decided_at: datetime


class SourceOut(BaseModel):
    provider: str
    board_identifier: str
    external_job_id: str
    source_url: str
    first_seen_at: datetime
    last_seen_at: datetime


class JobOut(BaseModel):
    id: uuid.UUID
    title: str
    company: str
    apply_url: str
    required_skills: list[str]
    salary: dict[str, Any] | None
    published_at: datetime | None
    discovered_at: datetime
    status: str
    version: int
    decision: DecisionOut | None


class JobDetailOut(JobOut):
    description: str
    sources: list[SourceOut]


class JobPage(BaseModel):
    items: list[JobOut]
    next_cursor: str | None


# ---------------------------------------------------------------- auth


def current_user(
    session: SessionDep,
    authorization: Annotated[str | None, Header()] = None,
    leo_session: Annotated[str | None, Cookie()] = None,
) -> User:
    token = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    elif leo_session:
        token = leo_session
    user_id = read_token(token, get_settings().secret_key) if token else None
    user = None
    if user_id:
        try:
            user = session.get(User, uuid.UUID(user_id))
        except ValueError:
            user = None
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


UserDep = Annotated[User, Depends(current_user)]


def accessible_candidates(session: Session, user: User) -> list[Candidate]:
    return list(
        session.scalars(
            select(Candidate)
            .join(CandidateMembership, CandidateMembership.candidate_id == Candidate.id)
            .where(CandidateMembership.user_id == user.id)
            .order_by(Candidate.slug)
        )
    )


def authorized_candidate(session: Session, user: User, candidate_id: uuid.UUID) -> Candidate:
    """Return the candidate only if the user is a member. Otherwise 404, never 403,
    so that candidate ids cannot be probed."""
    candidate = session.scalar(
        select(Candidate)
        .join(CandidateMembership, CandidateMembership.candidate_id == Candidate.id)
        .where(CandidateMembership.user_id == user.id, Candidate.id == candidate_id)
    )
    if candidate is None:
        raise HTTPException(status_code=404, detail="Candidate not found")
    return candidate


def _me(session: Session, user: User) -> MeOut:
    return MeOut(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        candidates=[
            CandidateOut(
                id=c.id, slug=c.slug, display_name=c.display_name, country_code=c.country_code
            )
            for c in accessible_candidates(session, user)
        ],
    )


# ---------------------------------------------------------------- health


@router.get("/health/live")
def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/ready")
def ready(session: SessionDep) -> JSONResponse:
    try:
        session.execute(text("SELECT 1"))
        revision = session.execute(text("SELECT version_num FROM alembic_version")).scalar()
    except Exception:  # noqa: BLE001 - any failure means not ready
        return JSONResponse({"status": "unavailable", "database": "unreachable"}, status_code=503)
    if not revision:
        return JSONResponse({"status": "unavailable", "database": "not migrated"}, 503)
    return JSONResponse({"status": "ok", "database": "ok", "schema_revision": revision})


# ---------------------------------------------------------------- session


@router.post("/auth/login")
def login(body: LoginRequest, response: Response, session: SessionDep) -> LoginOut:
    user = session.scalar(select(User).where(User.email == body.email.strip().lower()))
    if user is None or not user.is_active or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    settings = get_settings()
    token = issue_token(str(user.id), settings.secret_key, settings.session_ttl_seconds)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.session_ttl_seconds,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
    )
    return LoginOut(token=token, user=_me(session, user))


@router.post("/auth/logout", status_code=204)
def logout(response: Response) -> Response:
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.status_code = 204
    return response


@router.get("/me")
def me(user: UserDep, session: SessionDep) -> MeOut:
    return _me(session, user)


@router.get("/candidates")
def candidates(user: UserDep, session: SessionDep) -> list[CandidateOut]:
    return _me(session, user).candidates


# ---------------------------------------------------------------- jobs


def _decision_out(match: JobMatch | None) -> DecisionOut | None:
    if match is None:
        return None
    return DecisionOut(
        candidate_id=match.candidate_id,
        decision=match.decision,
        reason_codes=match.reason_codes,
        rule_ids=match.rule_ids,
        evidence=match.evidence,
        explanation=match.explanation,
        rule_version=match.rule_version,
        candidate_version=match.candidate_version,
        job_version=match.job_version,
        decided_at=match.decided_at,
    )


def _job_out(job: Job, match: JobMatch | None) -> JobOut:
    return JobOut(
        id=job.id,
        title=job.title,
        company=job.company.name,
        apply_url=job.apply_url,
        required_skills=job.required_skills,
        salary=job.salary,
        published_at=job.published_at,
        discovered_at=job.discovered_at,
        status=job.status,
        version=job.version,
        decision=_decision_out(match),
    )


def _encode_cursor(job: Job) -> str:
    return base64.urlsafe_b64encode(f"{job.discovered_at.isoformat()}|{job.id}".encode()).decode()


def _decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        stamp, job_id = base64.urlsafe_b64decode(cursor.encode()).decode().split("|")
        return datetime.fromisoformat(stamp), uuid.UUID(job_id)
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=422, detail="Invalid cursor") from exc


@router.get("/jobs")
def list_jobs(
    user: UserDep,
    session: SessionDep,
    candidate_id: uuid.UUID,
    decision: DecisionFilter | None = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> JobPage:
    candidate = authorized_candidate(session, user, candidate_id)
    query = (
        select(Job, JobMatch)
        .join(
            JobMatch,
            and_(
                JobMatch.job_id == Job.id,
                JobMatch.candidate_id == candidate.id,
                JobMatch.is_current.is_(True),
            ),
        )
        .order_by(Job.discovered_at.desc(), Job.id.desc())
    )
    if decision:
        query = query.where(JobMatch.decision == decision)
    if cursor:
        stamp, last_id = _decode_cursor(cursor)
        query = query.where(
            or_(Job.discovered_at < stamp, and_(Job.discovered_at == stamp, Job.id < last_id))
        )
    rows = session.execute(query.limit(limit + 1)).all()
    items = [_job_out(job, match) for job, match in rows[:limit]]
    next_cursor = _encode_cursor(rows[limit - 1][0]) if len(rows) > limit else None
    return JobPage(items=items, next_cursor=next_cursor)


@router.get("/jobs/{job_id}")
def get_job(
    job_id: uuid.UUID, candidate_id: uuid.UUID, user: UserDep, session: SessionDep
) -> JobDetailOut:
    candidate = authorized_candidate(session, user, candidate_id)
    job = session.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    match = session.scalar(
        select(JobMatch).where(
            JobMatch.job_id == job.id,
            JobMatch.candidate_id == candidate.id,
            JobMatch.is_current.is_(True),
        )
    )
    sources = session.scalars(
        select(JobSource).where(JobSource.job_id == job.id).order_by(JobSource.first_seen_at)
    )
    base = _job_out(job, match)
    return JobDetailOut(
        **base.model_dump(),
        description=job.description,
        sources=[
            SourceOut(
                provider=s.company_source.provider,
                board_identifier=s.company_source.board_identifier,
                external_job_id=s.external_job_id,
                source_url=s.source_url,
                first_seen_at=s.first_seen_at,
                last_seen_at=s.last_seen_at,
            )
            for s in sources
        ],
    )


app.include_router(router)
