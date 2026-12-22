"""Employer workbook import: parse, preview, then apply in one transaction."""

from __future__ import annotations

import io
import re
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from leo.eligibility import COUNTRY_ALIASES, COUNTRY_NAMES
from leo.importer import normalize_company_name
from leo.models import Company, CompanyImportPreview, CompanySource, utcnow
from leo.sources.registry import SUPPORTED_PROVIDERS

REQUIRED_COLUMNS = ("company_name", "domain", "careers_url", "provider", "board_identifier")
OPTIONAL_COLUMNS = (
    "headquarters",
    "industry",
    "size",
    "remote_policy",
    "hiring_countries",
    "b2b",
    "priority",
)
COMPANY_FIELDS = (
    "domain",
    "careers_url",
    "headquarters",
    "industry",
    "size",
    "remote_policy",
    "hiring_countries",
    "b2b",
    "priority",
)
PRIORITIES = {"high", "standard", "low"}
MAX_ROWS = 5000
MAX_BYTES = 5 * 1024 * 1024
PREVIEW_TTL = timedelta(hours=1)

_DOMAIN = re.compile(r"^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
_BOARD = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$")
_TRUE = {"yes", "y", "true", "1"}
_FALSE = {"no", "n", "false", "0"}


class WorkbookError(ValueError):
    """The file cannot be read as an employer workbook."""


@dataclass
class RowResult:
    row: int
    status: str  # valid | changed | duplicate | invalid
    reasons: list[str] = field(default_factory=list)
    changes: list[str] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "row": self.row,
            "status": self.status,
            "reasons": self.reasons,
            "changes": self.changes,
            "data": self.data,
        }


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def read_rows(content: bytes) -> list[tuple[int, dict[str, str]]]:
    """Return (row number, {column: text}) for each non-empty data row."""
    if len(content) > MAX_BYTES:
        raise WorkbookError("The workbook is larger than 5 MB.")
    try:
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except (zipfile.BadZipFile, KeyError, ValueError, OSError) as exc:
        raise WorkbookError("The file is not a valid .xlsx workbook.") from exc
    try:
        sheet = workbook.worksheets[0]
        rows = sheet.iter_rows(values_only=True)
        header_row = next(rows, None)
        if header_row is None:
            raise WorkbookError("The first sheet is empty.")
        headers = [_cell(h).lower().replace(" ", "_") for h in header_row]
        missing = [c for c in REQUIRED_COLUMNS if c not in headers]
        if missing:
            raise WorkbookError("Missing required column(s): " + ", ".join(missing) + ".")
        out: list[tuple[int, dict[str, str]]] = []
        for number, values in enumerate(rows, start=2):
            record = {
                headers[i]: _cell(v)
                for i, v in enumerate(values)
                if i < len(headers) and headers[i] in REQUIRED_COLUMNS + OPTIONAL_COLUMNS
            }
            if not any(record.values()):
                continue
            out.append((number, record))
            if len(out) > MAX_ROWS:
                raise WorkbookError(f"The workbook has more than {MAX_ROWS} rows.")
        return out
    finally:
        workbook.close()


def _countries(value: str, reasons: list[str]) -> list[str] | None:
    if not value:
        return None
    codes: list[str] = []
    for part in re.split(r"[,;]", value):
        name = part.strip()
        if not name:
            continue
        code = name.upper() if name.upper() in COUNTRY_NAMES else COUNTRY_ALIASES.get(name.lower())
        if code is None:
            reasons.append(f"hiring_countries: unknown country {name!r}")
        elif code not in codes:
            codes.append(code)
    return codes


def validate_row(number: int, raw: dict[str, str]) -> RowResult:
    reasons: list[str] = []
    for column in REQUIRED_COLUMNS:
        if not raw.get(column):
            reasons.append(f"{column}: required")

    name = raw.get("company_name", "")
    if len(name) > 300:
        reasons.append("company_name: longer than 300 characters")

    domain = raw.get("domain", "").lower().removeprefix("www.")
    if domain and not _DOMAIN.match(domain):
        reasons.append("domain: not a valid domain name")

    careers_url = raw.get("careers_url", "")
    parts = urlsplit(careers_url)
    if careers_url and (parts.scheme not in {"http", "https"} or not parts.hostname):
        reasons.append("careers_url: must be an absolute http or https URL")

    provider = raw.get("provider", "").lower()
    if provider and provider not in SUPPORTED_PROVIDERS:
        supported = ", ".join(sorted(SUPPORTED_PROVIDERS))
        reasons.append(f"provider: {provider!r} is not supported (use {supported})")

    board = raw.get("board_identifier", "")
    if board and not _BOARD.match(board):
        reasons.append("board_identifier: use letters, digits, dot, dash or underscore only")

    b2b_raw = raw.get("b2b", "").lower()
    b2b: bool | None = None
    if b2b_raw in _TRUE:
        b2b = True
    elif b2b_raw in _FALSE:
        b2b = False
    elif b2b_raw:
        reasons.append("b2b: use yes or no")

    priority = raw.get("priority", "").lower() or "standard"
    if priority not in PRIORITIES:
        reasons.append("priority: use high, standard or low")

    hiring = _countries(raw.get("hiring_countries", ""), reasons)
    for column, limit in (
        ("headquarters", 200),
        ("industry", 200),
        ("size", 50),
        ("remote_policy", 200),
    ):
        if len(raw.get(column, "")) > limit:
            reasons.append(f"{column}: longer than {limit} characters")

    config: dict[str, Any] = {}
    if provider == "lever" and (parts.hostname or "").lower() == "jobs.eu.lever.co":
        config["region"] = "eu"

    data = {
        "company_name": name,
        "domain": domain or None,
        "careers_url": careers_url or None,
        "provider": provider,
        "board_identifier": board,
        "headquarters": raw.get("headquarters") or None,
        "industry": raw.get("industry") or None,
        "size": raw.get("size") or None,
        "remote_policy": raw.get("remote_policy") or None,
        "hiring_countries": hiring,
        "b2b": b2b,
        "priority": priority,
        "config": config,
    }
    return RowResult(
        row=number, status="invalid" if reasons else "valid", reasons=reasons, data=data
    )


def classify(session: Session, rows: list[tuple[int, dict[str, str]]]) -> list[RowResult]:
    results: list[RowResult] = []
    seen: dict[tuple[str, str], int] = {}
    for number, raw in rows:
        result = validate_row(number, raw)
        results.append(result)
        if result.status == "invalid":
            continue
        data = result.data
        key = (data["provider"], data["board_identifier"].lower())
        if key in seen:
            result.status = "duplicate"
            result.reasons.append(f"same provider and board as row {seen[key]}")
            continue
        seen[key] = number

        company = session.scalar(
            select(Company).where(
                Company.normalized_name == normalize_company_name(data["company_name"])
            )
        )
        source = session.scalar(
            select(CompanySource).where(
                CompanySource.provider == data["provider"],
                CompanySource.board_identifier == data["board_identifier"],
            )
        )
        if source is not None and (company is None or source.company_id != company.id):
            result.status = "invalid"
            result.reasons.append(
                f"board already belongs to {source.company.name!r}; fix the company name"
            )
            continue
        changes = []
        if company is not None:
            changes = [f for f in COMPANY_FIELDS if getattr(company, f) != data[f]]
        if source is not None and source.config != data["config"]:
            changes.append("config")
        if source is not None and not changes:
            result.status = "duplicate"
            result.reasons.append("already imported with the same values")
        elif changes:
            result.status = "changed"
            result.changes = changes
    return results


def summarize(results: list[RowResult]) -> dict[str, int]:
    summary = {"valid": 0, "changed": 0, "duplicate": 0, "invalid": 0}
    for r in results:
        summary[r.status] += 1
    summary["total"] = len(results)
    return summary


def create_preview(
    session: Session, user_id: uuid.UUID, filename: str, content: bytes
) -> CompanyImportPreview:
    results = classify(session, read_rows(content))
    preview = CompanyImportPreview(
        created_by=user_id,
        filename=filename[:300] or "workbook.xlsx",
        status="pending",
        rows=[r.as_dict() for r in results],
        summary=summarize(results),
        expires_at=utcnow() + PREVIEW_TTL,
    )
    session.add(preview)
    session.flush()
    return preview


class PreviewError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def apply_preview(session: Session, preview_id: uuid.UUID, user_id: uuid.UUID) -> dict[str, int]:
    """Apply the valid and changed rows of a preview. The caller commits."""
    preview = session.scalar(
        select(CompanyImportPreview).where(CompanyImportPreview.id == preview_id).with_for_update()
    )
    if preview is None or preview.created_by != user_id:
        raise PreviewError(404, "Preview not found")
    if preview.status == "applied":
        raise PreviewError(409, "This preview was already applied")
    if preview.expires_at < utcnow():
        preview.status = "expired"
        raise PreviewError(410, "This preview has expired; upload the workbook again")

    created_companies = created_sources = updated = 0
    for row in preview.rows:
        if row["status"] not in {"valid", "changed"}:
            continue
        data = row["data"]
        normalized = normalize_company_name(data["company_name"])
        company = session.scalar(select(Company).where(Company.normalized_name == normalized))
        if company is None:
            company = Company(name=data["company_name"], normalized_name=normalized)
            session.add(company)
            created_companies += 1
        elif row["status"] == "changed":
            updated += 1
        for f in COMPANY_FIELDS:
            setattr(company, f, data[f])
        session.flush()
        source = session.scalar(
            select(CompanySource).where(
                CompanySource.provider == data["provider"],
                CompanySource.board_identifier == data["board_identifier"],
            )
        )
        if source is None:
            source = CompanySource(
                company_id=company.id,
                provider=data["provider"],
                board_identifier=data["board_identifier"],
                config=data["config"],
            )
            session.add(source)
            created_sources += 1
        else:
            source.config = data["config"]
        session.flush()
    preview.status = "applied"
    preview.applied_at = utcnow()
    return {
        "companies_created": created_companies,
        "sources_created": created_sources,
        "companies_updated": updated,
    }
