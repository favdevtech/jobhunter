"""Persistence model for D01: access control, employers, openings and decisions."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

JsonType = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


def _id() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def _created() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = _id()
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(200), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_admin: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    created_at: Mapped[datetime] = _created()


class Candidate(Base):
    __tablename__ = "candidates"

    id: Mapped[uuid.UUID] = _id()
    slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    country_code: Mapped[str] = mapped_column(String(2), nullable=False)
    remote_only: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # IANA zone; None means the country's default zone.
    timezone: Mapped[str | None] = mapped_column(String(64))
    # None means unknown, which the rules never treat as yes or no.
    b2b_available: Mapped[bool | None] = mapped_column(Boolean)
    # Countries with verified work eligibility besides the home country.
    work_authorizations: Mapped[list[str]] = mapped_column(
        JsonType, default=list, server_default=text("'[]'"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = _created()


class CandidateMembership(Base):
    """Explicit per-user access to a candidate workspace."""

    __tablename__ = "candidate_memberships"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(String(32), default="member", nullable=False)
    created_at: Mapped[datetime] = _created()


class Company(Base):
    __tablename__ = "companies"

    id: Mapped[uuid.UUID] = _id()
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(300), unique=True, nullable=False)
    domain: Mapped[str | None] = mapped_column(String(253))
    careers_url: Mapped[str | None] = mapped_column(String(2000))
    headquarters: Mapped[str | None] = mapped_column(String(200))
    industry: Mapped[str | None] = mapped_column(String(200))
    size: Mapped[str | None] = mapped_column(String(50))
    remote_policy: Mapped[str | None] = mapped_column(String(200))
    # None means unknown; an empty list would mean "hires in no country".
    hiring_countries: Mapped[list[str] | None] = mapped_column(JsonType)
    b2b: Mapped[bool | None] = mapped_column(Boolean)
    priority: Mapped[str] = mapped_column(
        String(20), default="standard", server_default="standard", nullable=False
    )
    created_at: Mapped[datetime] = _created()


class CompanySource(Base):
    """One recruitment board of an employer."""

    __tablename__ = "company_sources"
    __table_args__ = (UniqueConstraint("provider", "board_identifier"),)

    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    board_identifier: Mapped[str] = mapped_column(String(200), nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(
        JsonType, default=dict, server_default=text("'{}'"), nullable=False
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true"), nullable=False
    )
    last_error: Mapped[str | None] = mapped_column(Text)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consecutive_failures: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created()

    company: Mapped[Company] = relationship()


class Job(Base):
    """One canonical opening. Several source listings may point to it."""

    __tablename__ = "jobs"

    id: Mapped[uuid.UUID] = _id()
    company_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    apply_url: Mapped[str] = mapped_column(String(2000), nullable=False)
    location_text: Mapped[str | None] = mapped_column(String(500))
    workplace_type: Mapped[str | None] = mapped_column(String(20))
    employment_type: Mapped[str | None] = mapped_column(String(40))
    requisition_id: Mapped[str | None] = mapped_column(String(200))
    # Derived at import for filtering. None means not derived yet; [] means none found.
    countries: Mapped[list[str] | None] = mapped_column(JsonType)
    seniority: Mapped[str | None] = mapped_column(String(20))
    required_skills: Mapped[list[str]] = mapped_column(JsonType, default=list, nullable=False)
    salary: Mapped[dict[str, Any] | None] = mapped_column(JsonType)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL")
    )
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    company: Mapped[Company] = relationship()
    sources: Mapped[list[JobSource]] = relationship(back_populates="job")


class JobSource(Base):
    """A listing as seen on one source, with its original identifiers and payload."""

    __tablename__ = "job_sources"
    __table_args__ = (UniqueConstraint("company_source_id", "external_job_id"),)

    id: Mapped[uuid.UUID] = _id()
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    company_source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("company_sources.id", ondelete="CASCADE"), nullable=False
    )
    external_job_id: Mapped[str] = mapped_column(String(200), nullable=False)
    source_url: Mapped[str] = mapped_column(String(2000), nullable=False)
    canonical_url: Mapped[str | None] = mapped_column(String(2000), index=True)
    missed_snapshots: Mapped[int] = mapped_column(
        Integer, default=0, server_default=text("0"), nullable=False
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    raw: Mapped[dict[str, Any]] = mapped_column(JsonType, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    job: Mapped[Job] = relationship(back_populates="sources")
    company_source: Mapped[CompanySource] = relationship()


class JobMatch(Base):
    """An eligibility decision for one candidate, job and set of input versions.

    Exactly one row per (candidate, job) is current. Older rows are the history.
    """

    __tablename__ = "job_matches"
    __table_args__ = (
        UniqueConstraint(
            "candidate_id",
            "job_id",
            "rule_version",
            "candidate_version",
            "job_version",
            name="uq_job_matches_inputs",
        ),
        Index(
            "uq_job_matches_current",
            "candidate_id",
            "job_id",
            unique=True,
            postgresql_where=text("is_current"),
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    decision: Mapped[str] = mapped_column(String(20), nullable=False)
    reason_codes: Mapped[list[str]] = mapped_column(JsonType, nullable=False)
    rule_ids: Mapped[list[str]] = mapped_column(JsonType, nullable=False)
    evidence: Mapped[list[str]] = mapped_column(JsonType, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    rule_version: Mapped[str] = mapped_column(String(20), nullable=False)
    candidate_version: Mapped[int] = mapped_column(Integer, nullable=False)
    job_version: Mapped[int] = mapped_column(Integer, nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    # A reviewer's disposition of a "review" decision. Applies to these inputs only.
    resolution: Mapped[str | None] = mapped_column(String(20))
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @property
    def effective_decision(self) -> str:
        return self.resolution or self.decision


class CompanyImportPreview(Base):
    """A parsed employer workbook awaiting confirmation by the user who uploaded it."""

    __tablename__ = "company_import_previews"

    id: Mapped[uuid.UUID] = _id()
    created_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    filename: Mapped[str] = mapped_column(String(300), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    rows: Mapped[list[dict[str, Any]]] = mapped_column(JsonType, nullable=False)
    summary: Mapped[dict[str, int]] = mapped_column(JsonType, nullable=False)
    created_at: Mapped[datetime] = _created()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CollectionRun(Base):
    """One collection attempt series for one source. Durable state lives here, not in Redis."""

    __tablename__ = "collection_runs"
    __table_args__ = (
        Index("ix_collection_runs_source_started", "company_source_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = _id()
    company_source_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("company_sources.id", ondelete="CASCADE"), nullable=False
    )
    trigger: Mapped[str] = mapped_column(String(20), nullable=False)  # manual | schedule
    requested_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    # queued | running | retrying | succeeded | partial | failed | skipped
    status: Mapped[str] = mapped_column(String(20), default="queued", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = _created()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    complete: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    records_seen: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    updated: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    unchanged: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rejected: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    deactivated: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    reactivated: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_summary: Mapped[str | None] = mapped_column(Text)
    warnings: Mapped[list[str]] = mapped_column(JsonType, default=list, nullable=False)

    source: Mapped[CompanySource] = relationship()


class JobDuplicateCandidate(Base):
    """Two openings of one employer that look alike but have different identifiers."""

    __tablename__ = "job_duplicate_candidates"
    __table_args__ = (UniqueConstraint("job_id", "other_job_id"),)

    id: Mapped[uuid.UUID] = _id()
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    other_job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    reason: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="open", nullable=False)
    created_at: Mapped[datetime] = _created()
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReviewResolution(Base):
    """Audit record of every human eligibility decision."""

    __tablename__ = "review_resolutions"

    id: Mapped[uuid.UUID] = _id()
    job_match_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("job_matches.id", ondelete="CASCADE"), nullable=False
    )
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    reviewer_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    machine_decision: Mapped[str] = mapped_column(String(20), nullable=False)
    disposition: Mapped[str] = mapped_column(String(20), nullable=False)
    evidence: Mapped[list[str]] = mapped_column(JsonType, nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created()


class NotificationSetting(Base):
    """Per-user alert channels. Channels are off unless enabled here (dashboard on by default)."""

    __tablename__ = "notification_settings"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    dashboard_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    telegram_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    telegram_chat_id: Mapped[str | None] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class Notification(Base):
    """One alert for one recipient, candidate, job, event and channel. Never duplicated."""

    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "candidate_id", "job_id", "event", "channel", name="uq_notifications_dedup"
        ),
        Index("ix_notifications_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    candidate_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    event: Mapped[str] = mapped_column(String(40), nullable=False)  # new_eligible
    channel: Mapped[str] = mapped_column(String(20), nullable=False)  # dashboard | telegram
    # pending | sent | failed ; user actions are recorded separately
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JsonType, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created()
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    action: Mapped[str | None] = mapped_column(String(20))  # viewed | ignored
    action_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class NotificationDelivery(Base):
    """Audit of every message handed to a transport (the test transport included)."""

    __tablename__ = "notification_deliveries"

    id: Mapped[uuid.UUID] = _id()
    notification_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("notifications.id", ondelete="CASCADE"), nullable=False
    )
    transport: Mapped[str] = mapped_column(String(20), nullable=False)  # test | telegram
    ok: Mapped[bool] = mapped_column(Boolean, nullable=False)
    detail: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created()
