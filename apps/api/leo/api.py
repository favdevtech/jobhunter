"""HTTP API under /api/v1."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from leo import explorer
from leo.api_alerts import router as alerts_router
from leo.api_employers import router as employers_router
from leo.api_reviews import router as reviews_router
from leo.config import get_settings
from leo.deps import SessionDep, UserDep, accessible_candidates, authorized_candidate
from leo.explorer import JobFilters
from leo.models import Job, JobMatch, JobSource, User, utcnow
from leo.security import issue_token, verify_password

SESSION_COOKIE = "leo_session"
DecisionFilter = Literal["eligible", "excluded", "review"]
View = Literal["all", "new", "eligible", "review", "excluded"]

app = FastAPI(
    title="Leo Job Hunter API",
    version="0.1.0",
    openapi_url="/api/v1/openapi.json",
    docs_url="/api/v1/docs",
)
router = APIRouter(prefix="/api/v1")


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
    is_admin: bool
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
    resolution: str | None
    resolved_at: datetime | None
    effective_decision: str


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
    location_text: str | None
    workplace_type: str | None
    employment_type: str | None
    seniority: str | None
    countries: list[str] | None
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
    total: int


def _me(session: Session, user: User) -> MeOut:
    return MeOut(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        is_admin=user.is_admin,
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
        resolution=match.resolution,
        resolved_at=match.resolved_at,
        effective_decision=match.effective_decision,
    )


def _job_out(job: Job, match: JobMatch | None) -> JobOut:
    return JobOut(
        id=job.id,
        title=job.title,
        company=job.company.name,
        apply_url=job.apply_url,
        required_skills=job.required_skills,
        salary=job.salary if isinstance(job.salary, dict) else None,
        location_text=job.location_text,
        workplace_type=job.workplace_type,
        employment_type=job.employment_type,
        seniority=job.seniority,
        countries=job.countries,
        published_at=job.published_at,
        discovered_at=job.discovered_at,
        status=job.status,
        version=job.version,
        decision=_decision_out(match),
    )


def filters_dep(
    view: View = "all",
    decision: DecisionFilter | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    country: Annotated[str | None, Query(min_length=2, max_length=2)] = None,
    company_id: uuid.UUID | None = None,
    technology: Annotated[str | None, Query(max_length=100)] = None,
    max_age_days: Annotated[int | None, Query(ge=0, le=3650)] = None,
    salary_known: bool | None = None,
    min_salary: Annotated[int | None, Query(ge=0)] = None,
    seniority: Annotated[str | None, Query(max_length=20)] = None,
    contract: Annotated[str | None, Query(max_length=40)] = None,
    direct: bool | None = None,
    include_closed: bool = False,
) -> JobFilters:
    return JobFilters(
        view=decision or view,
        q=q or None,
        country=country,
        company_id=company_id,
        technology=technology or None,
        max_age_days=max_age_days,
        salary_known=salary_known,
        min_salary=min_salary,
        seniority=seniority or None,
        contract=contract or None,
        direct=direct,
        include_closed=include_closed,
    )


FiltersDep = Annotated[JobFilters, Depends(filters_dep)]


@router.get("/jobs")
def list_jobs(
    user: UserDep,
    session: SessionDep,
    candidate_id: uuid.UUID,
    filters: FiltersDep,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> JobPage:
    candidate = authorized_candidate(session, user, candidate_id)
    try:
        rows, next_cursor = explorer.page(session, candidate, filters, cursor, limit)
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=422, detail="Invalid cursor") from exc
    return JobPage(
        items=[_job_out(job, match) for job, match in rows],
        next_cursor=next_cursor,
        total=explorer.count(session, candidate, filters),
    )


@router.get("/exports/jobs.xlsx")
def export_jobs(
    user: UserDep, session: SessionDep, candidate_id: uuid.UUID, filters: FiltersDep
) -> Response:
    candidate = authorized_candidate(session, user, candidate_id)
    content, rows = explorer.build_workbook(session, candidate, filters)
    stamp = utcnow().strftime("%Y%m%d-%H%M")
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="jobs-{candidate.slug}-{stamp}.xlsx"',
            "X-Row-Count": str(rows),
            "Cache-Control": "no-store",
        },
    )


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
app.include_router(employers_router)
app.include_router(reviews_router)
app.include_router(alerts_router)
