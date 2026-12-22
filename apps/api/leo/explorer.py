"""Job Explorer: one filtered, candidate-scoped query shared by the list API and the export."""

from __future__ import annotations

import base64
import io
import json
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from sqlalchemy import Numeric, Select, Text, and_, case, cast, exists, func, literal, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from leo.eligibility import WORLDWIDE
from leo.models import (
    Candidate,
    Company,
    CompanySource,
    Job,
    JobMatch,
    JobSource,
    utcnow,
)
from leo.sources.registry import SUPPORTED_PROVIDERS

View = Literal["all", "new", "eligible", "review", "excluded"]
NEW_WINDOW = timedelta(days=7)
EXPORT_LIMIT = 10_000
COLUMNS = [
    "Employer",
    "Position",
    "Candidate",
    "Eligibility",
    "Reason",
    "Evidence",
    "Direct URL",
    "Source",
    "Published",
    "Discovered",
]


@dataclass(frozen=True)
class JobFilters:
    view: View = "all"
    q: str | None = None
    country: str | None = None
    company_id: uuid.UUID | None = None
    technology: str | None = None
    max_age_days: int | None = None
    salary_known: bool | None = None
    min_salary: int | None = None
    seniority: str | None = None
    contract: str | None = None
    direct: bool | None = None
    include_closed: bool = False


def _like(term: str) -> str:
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _numeric(field: str) -> Any:
    raw = cast(Job.salary, JSONB)[field].astext
    return case((raw.regexp_match(r"^[0-9]+(\.[0-9]+)?$"), cast(raw, Numeric)), else_=None)


def effective_decision() -> Any:
    return func.coalesce(JobMatch.resolution, JobMatch.decision)


def base_query(
    candidate: Candidate, f: JobFilters, now: datetime | None = None
) -> Select[Job, JobMatch]:
    """Jobs with the candidate's current decision, filtered. Order is stable."""
    now = now or utcnow()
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
        .join(Company, Company.id == Job.company_id)
        .where(Job.status != "merged")
    )
    if f.view in {"eligible", "review", "excluded"}:
        query = query.where(effective_decision() == f.view)
    if f.view == "review":
        query = query.where(JobMatch.resolution.is_(None))
    if f.view == "new":
        query = query.where(Job.discovered_at >= now - NEW_WINDOW)
    if f.view == "eligible" or not f.include_closed:
        query = query.where(Job.status == "active")
    if f.q:
        term = _like(f.q.strip())
        query = query.where(
            or_(
                Job.title.ilike(term, escape="\\"),
                Company.name.ilike(term, escape="\\"),
                Job.description.ilike(term, escape="\\"),
            )
        )
    if f.country:
        code = f.country.upper()
        query = query.where(
            or_(
                Job.countries.op("@>")(cast(literal(json.dumps([code])), JSONB)),
                Job.countries.op("@>")(cast(literal(json.dumps([WORLDWIDE])), JSONB)),
            )
        )
    if f.company_id:
        query = query.where(Job.company_id == f.company_id)
    if f.technology:
        term = _like(f.technology.strip())
        query = query.where(
            or_(
                cast(cast(Job.required_skills, JSONB), Text).ilike(term, escape="\\"),
                Job.title.ilike(term, escape="\\"),
                Job.description.ilike(term, escape="\\"),
            )
        )
    if f.max_age_days is not None:
        # A job without a publication date stays visible through its discovery date.
        posted = func.coalesce(Job.published_at, Job.discovered_at)
        query = query.where(posted >= now - timedelta(days=f.max_age_days))
    if f.salary_known is True:
        query = query.where(func.jsonb_typeof(cast(Job.salary, JSONB)) == "object")
    if f.salary_known is False:
        query = query.where(
            or_(Job.salary.is_(None), func.jsonb_typeof(cast(Job.salary, JSONB)) != "object")
        )
    if f.min_salary is not None:
        query = query.where(or_(_numeric("max") >= f.min_salary, _numeric("min") >= f.min_salary))
    if f.seniority:
        query = query.where(Job.seniority == f.seniority.lower())
    if f.contract:
        term = _like(f.contract.strip())
        clauses = [Job.employment_type.ilike(term, escape="\\")]
        if f.contract.strip().lower() == "b2b":
            clauses.append(Job.description.ilike("%b2b%"))
        query = query.where(or_(*clauses))
    if f.direct is not None:
        has_board = exists(
            select(JobSource.id)
            .join(CompanySource, CompanySource.id == JobSource.company_source_id)
            .where(JobSource.job_id == Job.id, CompanySource.provider.in_(SUPPORTED_PROVIDERS))
        )
        query = query.where(has_board if f.direct else ~has_board)
    return query


def count(session: Session, candidate: Candidate, f: JobFilters) -> int:
    sub = base_query(candidate, f).with_only_columns(Job.id).subquery()
    return session.scalar(select(func.count()).select_from(sub)) or 0


def encode_cursor(job: Job) -> str:
    return base64.urlsafe_b64encode(f"{job.discovered_at.isoformat()}|{job.id}".encode()).decode()


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    stamp, job_id = base64.urlsafe_b64decode(cursor.encode()).decode().split("|")
    return datetime.fromisoformat(stamp), uuid.UUID(job_id)


def page(
    session: Session, candidate: Candidate, f: JobFilters, cursor: str | None, limit: int
) -> tuple[list[tuple[Job, JobMatch]], str | None]:
    query = base_query(candidate, f).order_by(Job.discovered_at.desc(), Job.id.desc())
    if cursor:
        stamp, last_id = decode_cursor(cursor)
        query = query.where(
            or_(Job.discovered_at < stamp, and_(Job.discovered_at == stamp, Job.id < last_id))
        )
    rows = [(j, m) for j, m in session.execute(query.limit(limit + 1)).all()]
    next_cursor = encode_cursor(rows[limit - 1][0]) if len(rows) > limit else None
    return rows[:limit], next_cursor


# ---------------------------------------------------------------- export


def _text_cell(ws: Any, row: int, col: int, value: str | None) -> None:
    """Write untrusted text as a literal string so spreadsheets never evaluate it."""
    cell = ws.cell(row=row, column=col)
    cell.value = value or ""
    cell.data_type = "s"


def build_workbook(session: Session, candidate: Candidate, f: JobFilters) -> tuple[bytes, int]:
    query = base_query(candidate, f).order_by(Job.discovered_at.desc(), Job.id.desc())
    rows = session.execute(query.limit(EXPORT_LIMIT)).all()
    job_ids = [job.id for job, _ in rows]
    sources: dict[uuid.UUID, list[str]] = {}
    if job_ids:
        for job_id, provider, board in session.execute(
            select(JobSource.job_id, CompanySource.provider, CompanySource.board_identifier)
            .join(CompanySource, CompanySource.id == JobSource.company_source_id)
            .where(JobSource.job_id.in_(job_ids))
            .order_by(JobSource.first_seen_at)
        ):
            sources.setdefault(job_id, []).append(f"{provider}/{board}")

    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Jobs"
    for col, name in enumerate(COLUMNS, start=1):
        _text_cell(ws, 1, col, name)
        ws.cell(row=1, column=col).font = Font(bold=True)
    for r, (job, match) in enumerate(rows, start=2):
        decision = match.effective_decision + (" (reviewed)" if match.resolution else "")
        reason = f"{match.explanation} ({', '.join(match.reason_codes)})"
        values = [
            job.company.name,
            job.title,
            candidate.display_name,
            decision,
            reason,
            "\n".join(match.evidence),
            job.apply_url,
            ", ".join(sources.get(job.id, [])),
            job.published_at.isoformat() if job.published_at else "",
            job.discovered_at.isoformat(),
        ]
        for c, value in enumerate(values, start=1):
            _text_cell(ws, r, c, value)
        ws.cell(row=r, column=6).alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A2"
    for letter, width in zip("ABCDEFGHIJ", (24, 32, 22, 14, 50, 50, 40, 26, 22, 22), strict=True):
        ws.column_dimensions[letter].width = width

    meta = wb.create_sheet("Filters")
    _text_cell(meta, 1, 1, "Generated (UTC)")
    _text_cell(meta, 1, 2, utcnow().isoformat())
    _text_cell(meta, 2, 1, "Candidate")
    _text_cell(meta, 2, 2, candidate.display_name)
    _text_cell(meta, 3, 1, "Rows")
    _text_cell(meta, 3, 2, str(len(rows)))
    for i, (key, value) in enumerate(asdict(f).items(), start=4):
        _text_cell(meta, i, 1, key)
        _text_cell(meta, i, 2, "" if value is None else str(value))

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue(), len(rows)
