"""Alerts: dashboard notifications and an optional Telegram channel.

Telegram uses a test transport unless TELEGRAM_TRANSPORT=live and TELEGRAM_BOT_TOKEN are set,
so nothing leaves the machine by default. Every alert is unique per recipient, candidate,
job, event and channel, so retries and repeated runs never send twice.
"""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Protocol
from urllib.parse import urlencode, urlsplit

import httpx
from sqlalchemy import ColumnElement, and_, exists, func, or_, select, true
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from leo.models import (
    Candidate,
    CandidateMembership,
    Job,
    JobMatch,
    Notification,
    NotificationDelivery,
    NotificationSetting,
    User,
    utcnow,
)

EVENT_NEW_ELIGIBLE = "new_eligible"
ALERT_WINDOW = timedelta(days=7)
MAX_ATTEMPTS = 5


# ---------------------------------------------------------------- settings


def get_settings_row(session: Session, user_id: uuid.UUID) -> NotificationSetting:
    row = session.get(NotificationSetting, user_id)
    if row is None:
        row = NotificationSetting(user_id=user_id, dashboard_enabled=True, telegram_enabled=False)
        session.add(row)
        session.flush()
    return row


def _web_url() -> str:
    return os.environ.get("WEB_URL", "http://localhost:3000").rstrip("/")


# ---------------------------------------------------------------- payload


def build_payload(job: Job, candidate: Candidate, now: datetime) -> dict[str, Any]:
    posted = job.published_at or job.discovered_at
    region = job.location_text
    if not region and job.countries:
        region = "Worldwide" if job.countries == ["WW"] else ", ".join(job.countries[:6])
    salary = job.salary if isinstance(job.salary, dict) else None
    return {
        "title": job.title,
        "company": job.company.name,
        "region": region,
        "salary": salary,
        "age_days": max(0, (now - posted).days),
        "age_basis": "published" if job.published_at else "discovered",
        "apply_url": job.apply_url,
        "view_url": f"{_web_url()}/?"
        + urlencode({"candidate": str(candidate.id), "q": job.title[:60]}),
        "candidate": candidate.display_name,
        "job_id": str(job.id),
        "candidate_id": str(candidate.id),
    }


def _salary_text(salary: dict[str, Any] | None) -> str | None:
    if not salary:
        return None
    if isinstance(salary.get("summary"), str):
        return str(salary["summary"])
    low, high, cur = salary.get("min"), salary.get("max"), salary.get("currency") or ""
    if low is None and high is None:
        return None
    rng = f"{low}–{high}" if low is not None and high is not None else str(low or high)
    return f"{rng} {cur}".strip()


def message_text(payload: dict[str, Any]) -> str:
    """Plain text (no markup), so job text cannot inject formatting or links."""
    lines = [
        f"New eligible job for {payload['candidate']}",
        f"{payload['title']} at {payload['company']}",
    ]
    if payload.get("region"):
        lines.append(f"Region: {payload['region']}")
    salary = _salary_text(payload.get("salary"))
    if salary:
        lines.append(f"Salary: {salary}")
    age = payload["age_days"]
    lines.append(f"{payload['age_basis'].capitalize()} {age} day{'s' if age != 1 else ''} ago")
    lines.append(f"Apply: {payload['apply_url']}")
    return "\n".join(lines)


# ---------------------------------------------------------------- generation


def still_eligible() -> ColumnElement[bool]:
    """SQL condition: the alert's job is still active and still eligible for its candidate.

    Alerts are kept for the record, but one whose decision changed (a rule fix, a profile
    edit, a reviewer's call or a closed job) is no longer shown or sent.
    """
    return exists(
        select(JobMatch.id)
        .join(Job, Job.id == JobMatch.job_id)
        .where(
            JobMatch.job_id == Notification.job_id,
            JobMatch.candidate_id == Notification.candidate_id,
            JobMatch.is_current.is_(True),
            func.coalesce(JobMatch.resolution, JobMatch.decision) == "eligible",
            Job.status == "active",
        )
    )


def generate_alerts(
    session: Session, now: datetime | None = None, window: timedelta | None = ALERT_WINDOW
) -> int:
    """Create alerts for current eligible decisions on fresh, active jobs. The caller commits.

    `window=None` ignores job age; only the demo seed uses that.
    """
    now = now or utcnow()
    fresh = Job.discovered_at >= now - window if window is not None else true()
    rows = session.execute(
        select(JobMatch, Job, Candidate, User, NotificationSetting)
        .join(Job, Job.id == JobMatch.job_id)
        .join(Candidate, Candidate.id == JobMatch.candidate_id)
        .join(CandidateMembership, CandidateMembership.candidate_id == Candidate.id)
        .join(User, User.id == CandidateMembership.user_id)
        .outerjoin(NotificationSetting, NotificationSetting.user_id == User.id)
        .where(
            JobMatch.is_current.is_(True),
            func.coalesce(JobMatch.resolution, JobMatch.decision) == "eligible",
            Job.status == "active",
            fresh,
            User.is_active.is_(True),
        )
    ).all()
    created = 0
    for _match, job, candidate, user, settings in rows:
        dashboard = settings.dashboard_enabled if settings else True
        telegram = bool(settings and settings.telegram_enabled and settings.telegram_chat_id)
        payload = build_payload(job, candidate, now)
        for channel, enabled in (("dashboard", dashboard), ("telegram", telegram)):
            if not enabled:
                continue
            stmt = (
                insert(Notification)
                .values(
                    id=uuid.uuid4(),
                    user_id=user.id,
                    candidate_id=candidate.id,
                    job_id=job.id,
                    event=EVENT_NEW_ELIGIBLE,
                    channel=channel,
                    status="sent" if channel == "dashboard" else "pending",
                    sent_at=now if channel == "dashboard" else None,
                    payload=payload,
                    attempts=0,
                    created_at=now,
                )
                .on_conflict_do_nothing(constraint="uq_notifications_dedup")
                .returning(Notification.id)
            )
            if session.execute(stmt).scalar() is not None:
                created += 1
    session.flush()
    return created


# ---------------------------------------------------------------- delivery


class Transport(Protocol):
    name: str

    def send(self, chat_id: str, text: str, buttons: list[tuple[str, str]]) -> None: ...


@dataclass
class TestTransport:
    """Records messages instead of sending them. The default."""

    name: str = "test"
    sent: list[dict[str, Any]] = field(default_factory=list)
    fail: bool = False

    def send(self, chat_id: str, text: str, buttons: list[tuple[str, str]]) -> None:
        if self.fail:
            raise RuntimeError("test transport failure")
        self.sent.append({"chat_id": chat_id, "text": text, "buttons": buttons})


class TelegramTransport:
    """Telegram Bot API sendMessage. Used only when explicitly configured."""

    name = "telegram"

    def __init__(self, token: str, client: httpx.Client | None = None) -> None:
        self.token = token
        self.client = client or httpx.Client(timeout=15.0)

    def send(self, chat_id: str, text: str, buttons: list[tuple[str, str]]) -> None:
        # Telegram accepts only public https button links; a localhost "View" link is dropped.
        links = [(label, url) for label, url in buttons if _public_https(url)]
        markup = {"inline_keyboard": [[{"text": label, "url": url} for label, url in links]]}
        response = self.client.post(
            f"https://api.telegram.org/bot{self.token}/sendMessage",
            json={
                "chat_id": chat_id,
                "text": text,
                "disable_web_page_preview": True,
                **({"reply_markup": markup} if links else {}),
            },
        )
        if response.status_code != 200 or not response.json().get("ok"):
            # Never log the token; report only the status.
            raise RuntimeError(f"Telegram returned HTTP {response.status_code}")


def _public_https(url: str) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    return (
        parts.scheme == "https"
        and "." in host
        and host not in {"localhost"}
        and not host.endswith((".localhost", ".invalid", ".test", ".local"))
    )


def configured_transport() -> Transport:
    mode = os.environ.get("TELEGRAM_TRANSPORT", "test").lower()
    if mode != "live":
        return TestTransport()
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    if not token:
        raise RuntimeError("TELEGRAM_TRANSPORT=live needs TELEGRAM_BOT_TOKEN")
    return TelegramTransport(token)


def _still_allowed(session: Session, note: Notification) -> NotificationSetting | None:
    settings = session.get(NotificationSetting, note.user_id)
    if settings is None or not settings.telegram_enabled or not settings.telegram_chat_id:
        return None
    member = session.get(CandidateMembership, (note.user_id, note.candidate_id))
    user = session.get(User, note.user_id)
    if member is None or user is None or not user.is_active:
        return None
    return settings


def deliver_pending(
    session: Session, transport: Transport, now: datetime | None = None, limit: int = 100
) -> dict[str, int]:
    """Send pending Telegram alerts once each. The caller commits."""
    now = now or utcnow()
    notes = session.scalars(
        select(Notification)
        .where(
            Notification.channel == "telegram",
            Notification.status == "pending",
            or_(Notification.next_attempt_at.is_(None), Notification.next_attempt_at <= now),
        )
        .order_by(Notification.created_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).all()
    result = {"sent": 0, "failed": 0, "cancelled": 0, "retrying": 0}
    current = set(
        session.scalars(
            select(Notification.id).where(
                Notification.id.in_([n.id for n in notes]), still_eligible()
            )
        )
    )
    for note in notes:
        if note.id not in current:
            note.status = "cancelled"
            note.last_error = "job no longer eligible for this candidate"
            result["cancelled"] += 1
            continue
        settings = _still_allowed(session, note)
        if settings is None or settings.telegram_chat_id is None:
            note.status = "cancelled"
            note.last_error = "channel disabled or candidate access removed"
            result["cancelled"] += 1
            continue
        note.attempts += 1
        buttons = [("View", note.payload["view_url"]), ("Open posting", note.payload["apply_url"])]
        try:
            transport.send(settings.telegram_chat_id, message_text(note.payload), buttons)
        except Exception as exc:  # noqa: BLE001 - any transport error is recorded and retried
            note.last_error = str(exc)[:500]
            session.add(
                NotificationDelivery(
                    notification_id=note.id,
                    transport=transport.name,
                    ok=False,
                    detail=note.last_error,
                )
            )
            if note.attempts >= MAX_ATTEMPTS:
                note.status = "failed"
                result["failed"] += 1
            else:
                note.next_attempt_at = now + timedelta(minutes=2**note.attempts)
                result["retrying"] += 1
            continue
        note.status = "sent"
        note.sent_at = now
        note.last_error = None
        session.add(
            NotificationDelivery(notification_id=note.id, transport=transport.name, ok=True)
        )
        result["sent"] += 1
    session.flush()
    return result


# ---------------------------------------------------------------- reading


def visible_notifications(
    session: Session, user: User, unread_only: bool = False, limit: int = 50
) -> list[Notification]:
    """Dashboard alerts for this user, limited to candidates they can still access."""
    query = (
        select(Notification)
        .join(
            CandidateMembership,
            and_(
                CandidateMembership.candidate_id == Notification.candidate_id,
                CandidateMembership.user_id == user.id,
            ),
        )
        .where(
            Notification.user_id == user.id,
            Notification.channel == "dashboard",
            still_eligible(),
        )
        .order_by(Notification.created_at.desc())
        .limit(limit)
    )
    if unread_only:
        query = query.where(Notification.read_at.is_(None), Notification.action.is_(None))
    return list(session.scalars(query))
