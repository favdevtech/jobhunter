"""Employer, source and manual job routes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import selectinload

from leo.deps import AdminDep, SessionDep, UserDep
from leo.employers import MAX_BYTES, PreviewError, WorkbookError, apply_preview, create_preview
from leo.manual import ManualJobIn, create_manual_job
from leo.models import CollectionRun, Company, CompanyImportPreview, CompanySource, utcnow
from leo.netsafety import UnsafeURLError
from leo.runs import enqueue_run
from leo.sources.registry import SUPPORTED_PROVIDERS

router = APIRouter(prefix="/api/v1")


class PreviewOut(BaseModel):
    id: uuid.UUID
    filename: str
    status: str
    summary: dict[str, int]
    rows: list[dict[str, Any]]
    expires_at: datetime


class ApplyOut(BaseModel):
    preview_id: uuid.UUID
    companies_created: int
    sources_created: int
    companies_updated: int


class SourceSummary(BaseModel):
    id: uuid.UUID
    provider: str
    board_identifier: str
    is_active: bool
    last_attempt_at: datetime | None
    last_success_at: datetime | None
    last_error: str | None
    next_run_at: datetime | None
    consecutive_failures: int


class CompanyOut(BaseModel):
    id: uuid.UUID
    name: str
    domain: str | None
    careers_url: str | None
    headquarters: str | None
    industry: str | None
    size: str | None
    remote_policy: str | None
    hiring_countries: list[str] | None
    b2b: bool | None
    priority: str
    sources: list[SourceSummary]


class ManualJobOut(BaseModel):
    job_id: uuid.UUID
    created: bool
    decisions_written: int


def _preview_out(p: CompanyImportPreview) -> PreviewOut:
    return PreviewOut(
        id=p.id,
        filename=p.filename,
        status=p.status,
        summary=p.summary,
        rows=p.rows,
        expires_at=p.expires_at,
    )


@router.post("/companies/import", status_code=201)
async def import_preview(file: UploadFile, user: AdminDep, session: SessionDep) -> PreviewOut:
    content = await file.read(MAX_BYTES + 1)
    try:
        preview = create_preview(session, user.id, file.filename or "workbook.xlsx", content)
    except WorkbookError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    session.commit()
    return _preview_out(preview)


@router.get("/companies/import/{preview_id}")
def get_preview(preview_id: uuid.UUID, user: AdminDep, session: SessionDep) -> PreviewOut:
    preview = session.get(CompanyImportPreview, preview_id)
    if preview is None or preview.created_by != user.id:
        raise HTTPException(status_code=404, detail="Preview not found")
    return _preview_out(preview)


@router.post("/companies/import/{preview_id}/confirm")
def confirm_preview(preview_id: uuid.UUID, user: AdminDep, session: SessionDep) -> ApplyOut:
    try:
        counts = apply_preview(session, preview_id, user.id)
    except PreviewError as exc:
        session.commit()  # persist an "expired" status
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    session.commit()
    return ApplyOut(preview_id=preview_id, **counts)


@router.get("/companies")
def list_companies(user: UserDep, session: SessionDep) -> list[CompanyOut]:
    companies = session.scalars(select(Company).order_by(Company.normalized_name)).all()
    sources = session.scalars(
        select(CompanySource).options(selectinload(CompanySource.company))
    ).all()
    by_company: dict[uuid.UUID, list[CompanySource]] = {}
    for s in sources:
        by_company.setdefault(s.company_id, []).append(s)
    return [
        CompanyOut(
            id=c.id,
            name=c.name,
            domain=c.domain,
            careers_url=c.careers_url,
            headquarters=c.headquarters,
            industry=c.industry,
            size=c.size,
            remote_policy=c.remote_policy,
            hiring_countries=c.hiring_countries,
            b2b=c.b2b,
            priority=c.priority,
            sources=[
                SourceSummary(
                    id=s.id,
                    provider=s.provider,
                    board_identifier=s.board_identifier,
                    is_active=s.is_active,
                    last_attempt_at=s.last_attempt_at,
                    last_success_at=s.last_success_at,
                    last_error=s.last_error,
                    next_run_at=s.next_run_at,
                    consecutive_failures=s.consecutive_failures,
                )
                for s in sorted(
                    by_company.get(c.id, []), key=lambda s: (s.provider, s.board_identifier)
                )
            ],
        )
        for c in companies
    ]


@router.post("/jobs/manual", status_code=201)
def manual_job(body: ManualJobIn, user: AdminDep, session: SessionDep) -> ManualJobOut:
    try:
        result = create_manual_job(session, body)
    except UnsafeURLError as exc:
        raise HTTPException(
            status_code=422,
            detail=[{"loc": ["body", "url"], "msg": str(exc), "type": "unsafe_url"}],
        ) from exc
    session.commit()
    return ManualJobOut(
        job_id=uuid.UUID(result.job_id),
        created=result.job_created,
        decisions_written=result.decisions_written,
    )


# ---------------------------------------------------------------- collection runs


class RunOut(BaseModel):
    id: uuid.UUID
    source_id: uuid.UUID
    provider: str
    board_identifier: str
    trigger: str
    status: str
    attempts: int
    complete: bool
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    next_attempt_at: datetime | None
    records_seen: int
    created: int
    updated: int
    unchanged: int
    rejected: int
    deactivated: int
    reactivated: int
    error_summary: str | None
    warnings: list[str]


def _run_out(run: CollectionRun) -> RunOut:
    return RunOut(
        id=run.id,
        source_id=run.company_source_id,
        provider=run.source.provider,
        board_identifier=run.source.board_identifier,
        trigger=run.trigger,
        status=run.status,
        attempts=run.attempts,
        complete=run.complete,
        created_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
        next_attempt_at=run.next_attempt_at,
        records_seen=run.records_seen,
        created=run.created,
        updated=run.updated,
        unchanged=run.unchanged,
        rejected=run.rejected,
        deactivated=run.deactivated,
        reactivated=run.reactivated,
        error_summary=run.error_summary,
        warnings=run.warnings,
    )


def dispatch(run_id: uuid.UUID) -> None:
    """Indirection so tests can replace the queue."""
    from leo.worker import dispatch_run

    dispatch_run(run_id)


@router.post("/sources/{source_id}/runs", status_code=202)
def start_run(source_id: uuid.UUID, user: AdminDep, session: SessionDep) -> RunOut:
    source = session.get(CompanySource, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Source not found")
    if source.provider not in SUPPORTED_PROVIDERS:
        raise HTTPException(status_code=422, detail="This source has no collector")
    run, created = enqueue_run(session, source.id, "manual", user.id)
    session.commit()
    if created:
        try:
            dispatch(run.id)
        except Exception as exc:  # noqa: BLE001 - broker errors vary by transport
            run.status = "failed"
            run.finished_at = utcnow()
            run.error_summary = "queue unavailable: the run was not started"
            session.commit()
            raise HTTPException(status_code=503, detail="The work queue is unavailable") from exc
    return _run_out(run)


@router.get("/runs/{run_id}")
def get_run(run_id: uuid.UUID, user: UserDep, session: SessionDep) -> RunOut:
    run = session.get(CollectionRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return _run_out(run)


@router.get("/sources/{source_id}/runs")
def list_runs(source_id: uuid.UUID, user: UserDep, session: SessionDep) -> list[RunOut]:
    runs = session.scalars(
        select(CollectionRun)
        .where(CollectionRun.company_source_id == source_id)
        .order_by(CollectionRun.created_at.desc())
        .limit(20)
    ).all()
    return [_run_out(r) for r in runs]


class SourceHealthOut(BaseModel):
    source_id: uuid.UUID
    company: str
    provider: str
    board_identifier: str
    is_active: bool
    health: str  # healthy | partial | failing | retrying | never_run | inactive
    last_attempt_at: datetime | None
    last_success_at: datetime | None
    next_run_at: datetime | None
    consecutive_failures: int
    last_error: str | None
    last_run: RunOut | None


def _health(source: CompanySource, run: CollectionRun | None) -> str:
    if not source.is_active:
        return "inactive"
    if run is None:
        return "never_run"
    if run.status in {"failed", "skipped"} and source.consecutive_failures > 0:
        return "failing"
    if run.status == "retrying":
        return "retrying"
    if run.status == "partial":
        return "partial"
    if run.status == "failed":
        return "failing"
    return "healthy"


@router.get("/sources/health")
def source_health(user: UserDep, session: SessionDep) -> list[SourceHealthOut]:
    sources = session.scalars(
        select(CompanySource)
        .options(selectinload(CompanySource.company))
        .where(CompanySource.provider.in_(SUPPORTED_PROVIDERS))
    ).all()
    latest: dict[uuid.UUID, CollectionRun] = {}
    for run in session.scalars(
        select(CollectionRun)
        .ext(distinct_on(CollectionRun.company_source_id))
        .order_by(CollectionRun.company_source_id, CollectionRun.created_at.desc())
    ):
        latest[run.company_source_id] = run
    out = [
        SourceHealthOut(
            source_id=s.id,
            company=s.company.name,
            provider=s.provider,
            board_identifier=s.board_identifier,
            is_active=s.is_active,
            health=_health(s, latest.get(s.id)),
            last_attempt_at=s.last_attempt_at,
            last_success_at=s.last_success_at,
            next_run_at=s.next_run_at,
            consecutive_failures=s.consecutive_failures,
            last_error=s.last_error,
            last_run=_run_out(latest[s.id]) if s.id in latest else None,
        )
        for s in sources
    ]
    order = {"failing": 0, "retrying": 1, "partial": 2, "never_run": 3, "healthy": 4, "inactive": 5}
    return sorted(out, key=lambda h: (order.get(h.health, 9), h.company.lower()))
