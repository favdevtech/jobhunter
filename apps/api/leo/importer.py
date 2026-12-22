"""Import normalized postings and keep eligibility decisions current.

The importer works on the normalized internal record from section 4 of the guide, so it
is independent of any live feed. Provider adapters (D02) will produce the same record.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from leo import eligibility
from leo.models import Candidate, Company, CompanySource, Job, JobMatch, JobSource, utcnow


class NormalizedPosting(BaseModel):
    """Validated normalized posting. Every field comes from untrusted source data."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    company: str = Field(min_length=1, max_length=300)
    company_source_id: str = Field(min_length=1, max_length=200)
    provider: str = Field(default="fixture", min_length=1, max_length=40)
    external_job_id: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=100_000)
    source_url: str = Field(max_length=2000)
    apply_url: str = Field(max_length=2000)
    location_text: str | None = Field(default=None, max_length=500)
    workplace_type: Literal["remote", "hybrid", "onsite"] | None = None
    employment_type: str | None = Field(default=None, max_length=40)
    requisition_id: str | None = Field(default=None, max_length=200)
    required_skills: list[str] = Field(default_factory=list, max_length=100)
    salary: dict[str, Any] | None = None
    published_at: datetime | None = None
    discovered_at: datetime
    status: Literal["active", "closed"] = "active"

    @field_validator("source_url", "apply_url")
    @classmethod
    def _http_url(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("must be an absolute http or https URL")
        return value

    @field_validator("published_at", "discovered_at")
    @classmethod
    def _aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("must include a time zone")
        return value


@dataclass
class ImportResult:
    company_created: bool
    source_created: bool
    job_created: bool
    job_updated: bool
    decisions_written: int
    job_id: str


def normalize_company_name(name: str) -> str:
    return re.sub(r"\s+", " ", name).strip().casefold()


def content_hash(posting: NormalizedPosting) -> str:
    material = {
        "title": posting.title,
        "description": posting.description,
        "apply_url": posting.apply_url,
        "required_skills": posting.required_skills,
        "salary": posting.salary,
        "published_at": posting.published_at.isoformat() if posting.published_at else None,
    }
    # Fields added after D01 join the hash only when set, so existing rows keep their hash.
    for key in ("location_text", "workplace_type", "employment_type", "requisition_id"):
        value = getattr(posting, key)
        if value is not None:
            material[key] = value
    return hashlib.sha256(json.dumps(material, sort_keys=True).encode()).hexdigest()


def load_fixture(path: Path) -> list[NormalizedPosting]:
    data = json.loads(path.read_text(encoding="utf-8"))
    items = data if isinstance(data, list) else [data]
    return [NormalizedPosting.model_validate(item) for item in items]


def _lock_source(session: Session, provider: str, board: str) -> None:
    """Serialize imports of the same source for the rest of the transaction."""
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"source:{provider}:{board}"},
    )


def import_posting(session: Session, posting: NormalizedPosting) -> ImportResult:
    """Upsert one posting and its decisions. The caller commits."""
    if session.get_bind().dialect.name == "postgresql":
        _lock_source(session, posting.provider, posting.company_source_id)
    now = utcnow()

    normalized = normalize_company_name(posting.company)
    company = session.scalar(select(Company).where(Company.normalized_name == normalized))
    company_created = company is None
    if company is None:
        company = Company(name=posting.company, normalized_name=normalized)
        session.add(company)
        session.flush()

    source = session.scalar(
        select(CompanySource).where(
            CompanySource.provider == posting.provider,
            CompanySource.board_identifier == posting.company_source_id,
        )
    )
    source_created = source is None
    if source is None:
        source = CompanySource(
            company_id=company.id,
            provider=posting.provider,
            board_identifier=posting.company_source_id,
        )
        session.add(source)
        session.flush()
    source.last_attempt_at = now
    source.last_success_at = now

    listing = session.scalar(
        select(JobSource).where(
            JobSource.company_source_id == source.id,
            JobSource.external_job_id == posting.external_job_id,
        )
    )
    digest = content_hash(posting)
    raw = posting.model_dump(mode="json")
    job_created = job_updated = False

    if listing is None:
        job = Job(
            company_id=company.id,
            title=posting.title,
            description=posting.description,
            apply_url=posting.apply_url,
            location_text=posting.location_text,
            workplace_type=posting.workplace_type,
            employment_type=posting.employment_type,
            requisition_id=posting.requisition_id,
            required_skills=posting.required_skills,
            salary=posting.salary,
            published_at=posting.published_at,
            discovered_at=posting.discovered_at,
            status=posting.status,
            content_hash=digest,
            version=1,
        )
        session.add(job)
        session.flush()
        session.add(
            JobSource(
                job_id=job.id,
                company_source_id=source.id,
                external_job_id=posting.external_job_id,
                source_url=posting.source_url,
                raw=raw,
                status=posting.status,
                first_seen_at=now,
                last_seen_at=now,
            )
        )
        job_created = True
    else:
        job = listing.job
        listing.last_seen_at = now
        listing.source_url = posting.source_url
        listing.status = posting.status
        listing.raw = raw
        if job.content_hash != digest:
            job.title = posting.title
            job.description = posting.description
            job.apply_url = posting.apply_url
            job.location_text = posting.location_text
            job.workplace_type = posting.workplace_type
            job.employment_type = posting.employment_type
            job.requisition_id = posting.requisition_id
            job.required_skills = posting.required_skills
            job.salary = posting.salary
            job.published_at = posting.published_at
            job.content_hash = digest
            job.version += 1
            job_updated = True
        job.status = posting.status
    session.flush()

    written = refresh_decisions(session, job)
    return ImportResult(
        company_created=company_created,
        source_created=source_created,
        job_created=job_created,
        job_updated=job_updated,
        decisions_written=written,
        job_id=str(job.id),
    )


def posting_text(job: Job) -> str:
    """The original posting text the rules read: the location line, then the description."""
    parts = [job.location_text, job.description]
    return "\n".join(p for p in parts if p)


def refresh_decisions(session: Session, job: Job) -> int:
    """Write a new current decision for each candidate whose inputs changed."""
    written = 0
    for candidate in session.scalars(select(Candidate).order_by(Candidate.slug)):
        current = session.scalar(
            select(JobMatch).where(
                JobMatch.candidate_id == candidate.id,
                JobMatch.job_id == job.id,
                JobMatch.is_current.is_(True),
            )
        )
        if (
            current is not None
            and current.rule_version == eligibility.RULE_VERSION
            and current.candidate_version == candidate.version
            and current.job_version == job.version
        ):
            continue
        result = eligibility.evaluate(
            posting_text(job),
            eligibility.CandidateFacts(
                candidate_id=str(candidate.id), country_code=candidate.country_code
            ),
        )
        session.execute(
            update(JobMatch)
            .where(JobMatch.candidate_id == candidate.id, JobMatch.job_id == job.id)
            .values(is_current=False)
        )
        session.add(
            JobMatch(
                candidate_id=candidate.id,
                job_id=job.id,
                decision=result.decision.value,
                reason_codes=result.reason_codes,
                rule_ids=result.rule_ids,
                evidence=result.evidence,
                explanation=result.explanation,
                rule_version=result.rule_version,
                candidate_version=candidate.version,
                job_version=job.version,
                is_current=True,
                decided_at=utcnow(),
            )
        )
        session.flush()
        written += 1
    return written


def counts(session: Session) -> dict[str, int]:
    """Row counts used by the demo and its tests."""
    return {
        "companies": session.scalar(select(func.count()).select_from(Company)) or 0,
        "company_sources": session.scalar(select(func.count()).select_from(CompanySource)) or 0,
        "job_sources": session.scalar(select(func.count()).select_from(JobSource)) or 0,
        "jobs": session.scalar(select(func.count()).select_from(Job)) or 0,
        "current_decisions": session.scalar(
            select(func.count()).select_from(JobMatch).where(JobMatch.is_current.is_(True))
        )
        or 0,
    }
