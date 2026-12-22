"""Employer, source and manual job routes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from leo.deps import AdminDep, SessionDep, UserDep
from leo.employers import MAX_BYTES, PreviewError, WorkbookError, apply_preview, create_preview
from leo.manual import ManualJobIn, create_manual_job
from leo.models import Company, CompanyImportPreview, CompanySource
from leo.netsafety import UnsafeURLError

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
