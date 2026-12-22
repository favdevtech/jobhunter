"""Notification, alert settings and pilot report routes."""

from __future__ import annotations

import os
import uuid
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from leo import pilot
from leo.alerts import get_settings_row, visible_notifications
from leo.deps import AdminDep, SessionDep, UserDep
from leo.models import Notification, utcnow

router = APIRouter(prefix="/api/v1")


class NotificationOut(BaseModel):
    id: uuid.UUID
    event: str
    job_id: uuid.UUID
    candidate_id: uuid.UUID
    payload: dict[str, Any]
    created_at: datetime
    read_at: datetime | None
    action: str | None


class NotificationList(BaseModel):
    items: list[NotificationOut]
    unread: int


class ActionIn(BaseModel):
    action: Literal["viewed", "ignored"]


class SettingsOut(BaseModel):
    dashboard_enabled: bool
    telegram_enabled: bool
    telegram_chat_id: str | None
    telegram_transport: str


class SettingsIn(BaseModel):
    dashboard_enabled: bool
    telegram_enabled: bool
    telegram_chat_id: str | None = Field(default=None, max_length=64, pattern=r"^-?\d{1,20}$")


def _out(note: Notification) -> NotificationOut:
    return NotificationOut(
        id=note.id,
        event=note.event,
        job_id=note.job_id,
        candidate_id=note.candidate_id,
        payload=note.payload,
        created_at=note.created_at,
        read_at=note.read_at,
        action=note.action,
    )


@router.get("/notifications")
def list_notifications(
    user: UserDep, session: SessionDep, unread_only: bool = False
) -> NotificationList:
    notes = visible_notifications(session, user, unread_only=unread_only)
    unread = len(visible_notifications(session, user, unread_only=True, limit=1000))
    return NotificationList(items=[_out(n) for n in notes], unread=unread)


@router.post("/notifications/{notification_id}/action")
def act_on_notification(
    notification_id: uuid.UUID, body: ActionIn, user: UserDep, session: SessionDep
) -> NotificationOut:
    visible = {n.id: n for n in visible_notifications(session, user, limit=1000)}
    note = visible.get(notification_id)
    if note is None:
        raise HTTPException(status_code=404, detail="Notification not found")
    now = utcnow()
    note.read_at = note.read_at or now
    note.action = body.action
    note.action_at = now
    session.commit()
    return _out(note)


def _settings_out(session: SessionDep, user: UserDep) -> SettingsOut:
    row = get_settings_row(session, user.id)
    return SettingsOut(
        dashboard_enabled=row.dashboard_enabled,
        telegram_enabled=row.telegram_enabled,
        telegram_chat_id=row.telegram_chat_id,
        telegram_transport="live" if os.environ.get("TELEGRAM_TRANSPORT") == "live" else "test",
    )


@router.get("/me/notification-settings")
def get_notification_settings(user: UserDep, session: SessionDep) -> SettingsOut:
    out = _settings_out(session, user)
    session.commit()
    return out


@router.put("/me/notification-settings")
def put_notification_settings(body: SettingsIn, user: UserDep, session: SessionDep) -> SettingsOut:
    if body.telegram_enabled and not body.telegram_chat_id:
        raise HTTPException(status_code=422, detail="Telegram needs a chat id")
    row = get_settings_row(session, user.id)
    row.dashboard_enabled = body.dashboard_enabled
    row.telegram_enabled = body.telegram_enabled
    row.telegram_chat_id = body.telegram_chat_id
    if not body.telegram_enabled:
        # Anything still queued for Telegram is cancelled, so a disabled channel sends nothing.
        for note in session.scalars(
            select(Notification).where(
                Notification.user_id == user.id,
                Notification.channel == "telegram",
                Notification.status == "pending",
            )
        ):
            note.status = "cancelled"
            note.last_error = "channel disabled"
    session.flush()
    out = _settings_out(session, user)
    session.commit()
    return out


@router.get("/pilot/report")
def pilot_report(_: AdminDep, session: SessionDep, days: int = 7) -> dict[str, Any]:
    if not 1 <= days <= 90:
        raise HTTPException(status_code=422, detail="days must be between 1 and 90")
    return pilot.build_report(session, days)
