"""D06 acceptance tests: alerts without duplicates, disabled channels, backups and the pilot."""

from __future__ import annotations

import json
import shutil
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session

from tests.conftest import DEMO_PASSWORD, run_demo
from tests.test_d03_integration import Board, gh_job, run_once

# The demo posting was discovered on 2026-12-20, so "now" is fixed just after it.
NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


def user_id(session: Session, email: str) -> uuid.UUID:
    from leo.models import User

    found = session.scalar(select(User.id).where(User.email == email))
    assert found is not None
    return found


def notes(session: Session, channel: str | None = None) -> list[Any]:
    from leo.models import Notification

    query = select(Notification)
    if channel:
        query = query.where(Notification.channel == channel)
    session.expire_all()
    return list(session.scalars(query))


def enable_telegram(session: Session, email: str, chat_id: str = "100200300") -> None:
    from leo.alerts import get_settings_row

    row = get_settings_row(session, user_id(session, email))
    row.telegram_enabled = True
    row.telegram_chat_id = chat_id
    session.commit()


@pytest.fixture
def demo(session: Session) -> Session:
    run_demo()
    return session


# ---------------------------------------------------------------- one alert per recipient


def test_alerts_go_once_to_each_member_of_the_eligible_candidate(demo: Session) -> None:
    from leo.alerts import generate_alerts

    assert generate_alerts(demo, NOW) == 2
    demo.commit()
    # Retried generation (a second run, a worker restart) adds nothing.
    assert generate_alerts(demo, NOW) == 0
    assert generate_alerts(demo, NOW + timedelta(hours=1)) == 0
    demo.commit()

    rows = notes(demo, "dashboard")
    recipients = {r.user_id for r in rows}
    assert recipients == {
        user_id(demo, "pl.recruiter@example.test"),
        user_id(demo, "lead@example.test"),
    }
    # The RO candidate is excluded for a Poland-only role, so its recruiter gets nothing.
    assert user_id(demo, "ro.recruiter@example.test") not in recipients
    payload = rows[0].payload
    assert payload["title"] == "Senior Backend Engineer"
    assert payload["age_basis"] == "discovered" and payload["age_days"] == 1
    assert payload["apply_url"].startswith("https://")


def test_old_jobs_do_not_alert(demo: Session) -> None:
    from leo.alerts import generate_alerts

    assert generate_alerts(demo, NOW + timedelta(days=30)) == 0


def test_telegram_retries_deliver_exactly_once(demo: Session) -> None:
    from leo.alerts import TestTransport, deliver_pending, generate_alerts
    from leo.models import NotificationDelivery

    enable_telegram(demo, "lead@example.test")
    generate_alerts(demo, NOW)
    demo.commit()
    [pending] = notes(demo, "telegram")
    assert pending.status == "pending"

    broken = TestTransport(fail=True)
    assert deliver_pending(demo, broken, NOW)["retrying"] == 1
    demo.commit()
    # Not due yet: backoff holds it.
    working = TestTransport()
    assert deliver_pending(demo, working, NOW)["sent"] == 0
    later = NOW + timedelta(minutes=5)
    assert deliver_pending(demo, working, later)["sent"] == 1
    demo.commit()
    # Further delivery passes and regeneration never resend.
    assert deliver_pending(demo, working, later + timedelta(hours=1)) == {
        "sent": 0,
        "failed": 0,
        "cancelled": 0,
        "retrying": 0,
    }
    generate_alerts(demo, later)
    deliver_pending(demo, working, later + timedelta(hours=2))
    demo.commit()

    assert len(working.sent) == 1
    message = working.sent[0]
    assert message["chat_id"] == "100200300"
    assert "Senior Backend Engineer" in message["text"] and "<" not in message["text"]
    assert [label for label, _ in message["buttons"]] == ["View", "Open posting"]
    [sent] = notes(demo, "telegram")
    assert sent.status == "sent" and sent.attempts == 2
    deliveries = demo.scalars(
        select(NotificationDelivery.ok).order_by(NotificationDelivery.created_at)
    )
    assert list(deliveries) == [False, True]


def test_telegram_gives_up_after_max_attempts(demo: Session) -> None:
    from leo.alerts import MAX_ATTEMPTS, TestTransport, deliver_pending, generate_alerts

    enable_telegram(demo, "lead@example.test")
    generate_alerts(demo, NOW)
    broken = TestTransport(fail=True)
    when = NOW
    for _ in range(MAX_ATTEMPTS):
        deliver_pending(demo, broken, when)
        when += timedelta(hours=1)
    demo.commit()
    [note] = notes(demo, "telegram")
    assert note.status == "failed" and note.attempts == MAX_ATTEMPTS
    assert deliver_pending(demo, broken, when)["failed"] == 0


# ---------------------------------------------------------------- disabled channels


def test_disabled_channels_send_nothing(demo: Session) -> None:
    from leo.alerts import TestTransport, deliver_pending, generate_alerts, get_settings_row

    # Telegram is off by default; dashboard is turned off for one user.
    get_settings_row(demo, user_id(demo, "pl.recruiter@example.test")).dashboard_enabled = False
    demo.commit()
    generate_alerts(demo, NOW)
    demo.commit()
    transport = TestTransport()
    assert deliver_pending(demo, transport, NOW)["sent"] == 0
    assert transport.sent == []
    assert notes(demo, "telegram") == []
    assert {n.user_id for n in notes(demo, "dashboard")} == {user_id(demo, "lead@example.test")}


def test_disabling_telegram_cancels_queued_messages(demo: Session) -> None:
    from leo.alerts import TestTransport, deliver_pending, generate_alerts
    from leo.api import app

    enable_telegram(demo, "lead@example.test")
    generate_alerts(demo, NOW)
    demo.commit()
    with TestClient(app) as client:
        h = login(client, "lead@example.test")
        r = client.put(
            "/api/v1/me/notification-settings",
            json={"dashboard_enabled": True, "telegram_enabled": False, "telegram_chat_id": None},
            headers=h,
        )
        assert r.status_code == 200 and r.json()["telegram_transport"] == "test"
    transport = TestTransport()
    deliver_pending(demo, transport, NOW + timedelta(hours=1))
    demo.commit()
    assert transport.sent == []
    assert [n.status for n in notes(demo, "telegram")] == ["cancelled"]


def test_removed_access_cancels_delivery(demo: Session) -> None:
    from leo.alerts import TestTransport, deliver_pending, generate_alerts
    from leo.models import CandidateMembership

    enable_telegram(demo, "pl.recruiter@example.test")
    generate_alerts(demo, NOW)
    demo.commit()
    member = demo.scalar(
        select(CandidateMembership).where(
            CandidateMembership.user_id == user_id(demo, "pl.recruiter@example.test")
        )
    )
    demo.delete(member)
    demo.commit()
    transport = TestTransport()
    assert deliver_pending(demo, transport, NOW)["cancelled"] == 1
    assert transport.sent == []


def test_collection_run_creates_alerts_once(demo: Session) -> None:
    from leo.models import Company, CompanySource, Notification

    company = Company(name="Synthetic GH Co", normalized_name="synthetic gh co")
    demo.add(company)
    demo.flush()
    source = CompanySource(
        company_id=company.id, provider="greenhouse", board_identifier="synthetic-gh"
    )
    demo.add(source)
    demo.commit()
    board = Board()
    board.jobs = [gh_job(7001)]
    run_once(demo, source.id, board)
    run_once(demo, source.id, board)
    count = demo.scalar(
        select(func.count())
        .select_from(Notification)
        .where(Notification.payload["title"].as_string() == "Senior Python Engineer")
    )
    assert count == 2  # PL recruiter and the lead, once each, despite two runs


# ---------------------------------------------------------------- transports


def test_default_transport_is_test(monkeypatch: pytest.MonkeyPatch) -> None:
    from leo.alerts import TestTransport, configured_transport

    monkeypatch.delenv("TELEGRAM_TRANSPORT", raising=False)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "should-not-be-used")
    assert isinstance(configured_transport(), TestTransport)
    monkeypatch.setenv("TELEGRAM_TRANSPORT", "live")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    with pytest.raises(RuntimeError, match="needs TELEGRAM_BOT_TOKEN"):
        configured_transport()


def test_telegram_transport_request_shape_without_network() -> None:
    from leo.alerts import TelegramTransport

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    transport = TelegramTransport("123:SECRET", client)
    transport.send(
        "42",
        "hello",
        [("View", "http://localhost:3000/?q=x"), ("Open posting", "https://jobs.example.com/1")],
    )
    body = json.loads(seen[0].content)
    assert body["chat_id"] == "42" and body["text"] == "hello"
    assert "parse_mode" not in body  # plain text only
    assert body["reply_markup"]["inline_keyboard"] == [
        [{"text": "Open posting", "url": "https://jobs.example.com/1"}]
    ]

    failing = TelegramTransport(
        "123:SECRET", httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(401)))
    )
    with pytest.raises(RuntimeError) as exc:
        failing.send("42", "hello", [])
    assert "SECRET" not in str(exc.value)


# ---------------------------------------------------------------- API


def login(client: TestClient, email: str) -> dict[str, str]:
    r = client.post("/api/v1/auth/login", json={"email": email, "password": DEMO_PASSWORD})
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture
def client(demo: Session) -> Iterator[TestClient]:
    from leo.alerts import generate_alerts
    from leo.api import app

    generate_alerts(demo, NOW)
    demo.commit()
    with TestClient(app) as c:
        yield c


def test_notifications_api_is_scoped_and_records_actions(client: TestClient) -> None:
    ro = client.get("/api/v1/notifications", headers=login(client, "ro.recruiter@example.test"))
    assert ro.json() == {"items": [], "unread": 0}

    pl_h = login(client, "pl.recruiter@example.test")
    body = client.get("/api/v1/notifications", headers=pl_h).json()
    assert body["unread"] == 1
    [item] = body["items"]
    assert item["payload"]["company"] and item["action"] is None

    lead_h = login(client, "lead@example.test")
    # Someone else's alert is not found, even for an admin.
    r = client.post(
        f"/api/v1/notifications/{item['id']}/action", json={"action": "ignored"}, headers=lead_h
    )
    assert r.status_code == 404

    r = client.post(
        f"/api/v1/notifications/{item['id']}/action", json={"action": "ignored"}, headers=pl_h
    )
    assert r.status_code == 200 and r.json()["action"] == "ignored"
    assert client.get("/api/v1/notifications", headers=pl_h).json()["unread"] == 0
    bad = client.post(
        f"/api/v1/notifications/{item['id']}/action", json={"action": "apply"}, headers=pl_h
    )
    assert bad.status_code == 422  # applying is never an action here


def test_notification_settings_validation(client: TestClient) -> None:
    h = login(client, "pl.recruiter@example.test")
    assert client.get("/api/v1/me/notification-settings", headers=h).json() == {
        "dashboard_enabled": True,
        "telegram_enabled": False,
        "telegram_chat_id": None,
        "telegram_transport": "test",
    }
    no_chat = {"dashboard_enabled": True, "telegram_enabled": True, "telegram_chat_id": None}
    assert (
        client.put("/api/v1/me/notification-settings", json=no_chat, headers=h).status_code == 422
    )
    bad_chat = {**no_chat, "telegram_chat_id": "@channel; drop"}
    assert (
        client.put("/api/v1/me/notification-settings", json=bad_chat, headers=h).status_code == 422
    )
    ok = {**no_chat, "telegram_chat_id": "-100123"}
    r = client.put("/api/v1/me/notification-settings", json=ok, headers=h)
    assert r.status_code == 200 and r.json()["telegram_enabled"] is True


# ---------------------------------------------------------------- backup and restore


@pytest.mark.skipif(shutil.which("pg_dump") is None, reason="pg_dump is not installed")
def test_backup_restores_into_isolated_database(
    demo: Session, database_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    from leo.alerts import generate_alerts
    from leo.backup import dump, restore_check, snapshot

    monkeypatch.setenv("BACKUP_TOOL", "local")
    generate_alerts(demo, NOW)
    demo.commit()
    before = snapshot(database_url)
    assert before["counts"]["notifications"] == 2

    path = dump(database_url, tmp_path, now=NOW)
    manifest = json.loads(path.with_suffix(".json").read_text())
    assert manifest["revision"] == before["revision"] and manifest["counts"] == before["counts"]

    admin_url = os.environ.get(
        "TEST_DATABASE_ADMIN_URL", "postgresql://leo:leo@localhost:5432/postgres"
    )
    report = restore_check(path, admin_url)
    assert report.ok, report.as_dict()
    assert report.database not in database_url
    # The restored copy was dropped and the source database is untouched.
    engine = create_engine(admin_url.replace("postgresql://", "postgresql+psycopg://", 1))
    with engine.connect() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": report.database}
        ).scalar()
    engine.dispose()
    assert exists is None
    assert snapshot(database_url)["counts"] == before["counts"]


@pytest.mark.skipif(shutil.which("pg_dump") is None, reason="pg_dump is not installed")
def test_restore_check_reports_a_mismatch(
    demo: Session, database_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    from leo.backup import dump, restore_check

    monkeypatch.setenv("BACKUP_TOOL", "local")
    path = dump(database_url, tmp_path, now=NOW)
    manifest_path = path.with_suffix(".json")
    manifest = json.loads(manifest_path.read_text())
    manifest["counts"]["jobs"] += 1
    manifest_path.write_text(json.dumps(manifest))
    admin_url = os.environ.get(
        "TEST_DATABASE_ADMIN_URL", "postgresql://leo:leo@localhost:5432/postgres"
    )
    report = restore_check(path, admin_url)
    assert not report.ok and "jobs" in report.mismatches


# ---------------------------------------------------------------- pilot report


def test_pilot_is_pending_without_live_data(demo: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from leo.pilot import build_report, to_markdown

    monkeypatch.setenv("PILOT_TARGET_EMPLOYERS", "40")
    report = build_report(demo, now=NOW)
    assert report["status"] == "pending"
    assert report["coverage"]["planned_employers"] == 40
    assert report["coverage"]["measured_employers"] == 0
    # The demo fixture company exists but is not live coverage.
    assert report["coverage"]["all_employers"] >= 1
    assert report["coverage"]["configured_employers"] == 0
    md = to_markdown(report)
    assert "Status: pending" in md and "| Planned | 40 |" in md


def test_pilot_separates_measured_from_planned(demo: Session) -> None:
    from leo.models import CollectionRun, Company, CompanySource
    from leo.pilot import build_report

    sources = []
    for i in range(3):
        company = Company(name=f"Pilot Co {i}", normalized_name=f"pilot co {i}")
        demo.add(company)
        demo.flush()
        source = CompanySource(
            company_id=company.id, provider="greenhouse", board_identifier=f"pilot-{i}"
        )
        demo.add(source)
        sources.append(source)
    demo.flush()
    started = NOW - timedelta(hours=1)
    demo.add_all(
        [
            CollectionRun(
                company_source_id=sources[0].id,
                trigger="schedule",
                status="succeeded",
                complete=True,
                created_at=started,
                started_at=started,
                finished_at=started + timedelta(seconds=4),
            ),
            CollectionRun(
                company_source_id=sources[1].id,
                trigger="schedule",
                status="failed",
                created_at=started,
                started_at=started,
                finished_at=started + timedelta(seconds=2),
            ),
        ]
    )
    demo.commit()
    report = build_report(demo, now=NOW)
    assert report["status"] == "measured"
    assert report["coverage"] == {
        "planned_employers": 100,
        "configured_employers": 3,
        "measured_employers": 1,
        "all_employers": report["coverage"]["all_employers"],
    }
    assert report["collections"]["succeeded"] == 1 and report["collections"]["failed"] == 1
    assert report["resources"]["run_seconds_max"] == 4.0


def test_pilot_report_api_is_admin_only(client: TestClient) -> None:
    member = client.get("/api/v1/pilot/report", headers=login(client, "pl.recruiter@example.test"))
    assert member.status_code == 403
    lead = client.get("/api/v1/pilot/report", headers=login(client, "lead@example.test"))
    assert lead.status_code == 200 and lead.json()["status"] == "pending"


def test_alerts_whose_decision_changed_are_hidden_and_not_sent(demo: Session) -> None:
    from leo.alerts import TestTransport, deliver_pending, generate_alerts, visible_notifications
    from leo.models import Candidate, User
    from leo.reviews import update_candidate

    enable_telegram(demo, "pl.recruiter@example.test")
    generate_alerts(demo, NOW)
    demo.commit()
    user = demo.scalar(select(User).where(User.email == "pl.recruiter@example.test"))
    assert user is not None and len(visible_notifications(demo, user)) == 1

    # A corrected decision (here: the profile moves to Germany) withdraws the alert.
    pl = demo.scalar(select(Candidate).where(Candidate.slug == "pl"))
    assert pl is not None
    update_candidate(demo, pl, {"country_code": "DE"})
    demo.commit()
    assert visible_notifications(demo, user) == []
    transport = TestTransport()
    assert deliver_pending(demo, transport, NOW)["cancelled"] == 1
    assert transport.sent == []
