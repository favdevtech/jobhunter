"""D02 acceptance tests: employer workbook import, source collection and manual jobs."""

from __future__ import annotations

import io
import json
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.conftest import DEMO_PASSWORD, FIXTURES, run_demo

HEADERS = [
    "company_name",
    "domain",
    "careers_url",
    "provider",
    "board_identifier",
    "headquarters",
    "hiring_countries",
    "b2b",
    "priority",
]
GOOD_ROWS = [
    [
        "Synthetic GH Co",
        "gh.example.com",
        "https://boards.greenhouse.io/synthetic-gh",
        "greenhouse",
        "synthetic-gh",
        "Warsaw",
        "Poland, RO",
        "yes",
        "high",
    ],
    [
        "Synthetic Lever Co",
        "lever.example.com",
        "https://jobs.eu.lever.co/synthetic-lever",
        "lever",
        "synthetic-lever",
        "",
        "",
        "",
        "",
    ],
    [
        "Synthetic Ashby Co",
        "ashby.example.com",
        "https://jobs.ashbyhq.com/synthetic-ashby",
        "Ashby",
        "synthetic-ashby",
        "Tallinn",
        "EE",
        "no",
        "low",
    ],
]


def workbook(rows: list[list[Any]], headers: list[str] = HEADERS) -> bytes:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


@pytest.fixture
def client(clean_db: None) -> Iterator[TestClient]:
    from leo.api import app

    run_demo()
    with TestClient(app) as c:
        yield c


def auth(client: TestClient, email: str = "lead@example.test") -> dict[str, str]:
    r = client.post("/api/v1/auth/login", json={"email": email, "password": DEMO_PASSWORD})
    assert r.status_code == 200
    return {"Authorization": f"Bearer {r.json()['token']}"}


def upload(client: TestClient, headers: dict[str, str], content: bytes) -> httpx.Response:
    return client.post(
        "/api/v1/companies/import",
        headers=headers,
        files={"file": ("employers.xlsx", content, "application/vnd.ms-excel")},
    )


def source_count(session: Session) -> int:
    from leo.models import CompanySource

    session.expire_all()
    return session.scalar(select(func.count()).select_from(CompanySource)) or 0


# ---------------------------------------------------------------- workbook import


def test_same_workbook_twice_creates_no_duplicate_sources(
    client: TestClient, session: Session
) -> None:
    h = auth(client)
    before = source_count(session)
    first = upload(client, h, workbook(GOOD_ROWS))
    assert first.status_code == 201, first.text
    assert first.json()["summary"] == {
        "valid": 3,
        "changed": 0,
        "duplicate": 0,
        "invalid": 0,
        "total": 3,
    }
    applied = client.post(f"/api/v1/companies/import/{first.json()['id']}/confirm", headers=h)
    assert applied.status_code == 200
    assert applied.json()["sources_created"] == 3
    assert source_count(session) == before + 3

    second = upload(client, h, workbook(GOOD_ROWS))
    assert second.json()["summary"]["duplicate"] == 3
    assert all("already imported" in r["reasons"][0] for r in second.json()["rows"])
    again = client.post(f"/api/v1/companies/import/{second.json()['id']}/confirm", headers=h)
    assert again.json()["sources_created"] == 0
    assert source_count(session) == before + 3


def test_imported_fields_are_normalized(client: TestClient, session: Session) -> None:
    from leo.models import Company, CompanySource

    h = auth(client)
    preview = upload(client, h, workbook(GOOD_ROWS)).json()
    client.post(f"/api/v1/companies/import/{preview['id']}/confirm", headers=h)
    session.expire_all()
    gh = session.scalars(select(Company).where(Company.name == "Synthetic GH Co")).one()
    assert gh.hiring_countries == ["PL", "RO"]
    assert gh.b2b is True and gh.priority == "high"
    lever = session.scalars(select(Company).where(Company.name == "Synthetic Lever Co")).one()
    assert lever.hiring_countries is None and lever.b2b is None and lever.priority == "standard"
    src = session.scalars(
        select(CompanySource).where(CompanySource.board_identifier == "synthetic-lever")
    ).one()
    assert src.config == {"region": "eu"}
    ashby = session.scalars(
        select(CompanySource).where(CompanySource.board_identifier == "synthetic-ashby")
    ).one()
    assert ashby.provider == "ashby"


def test_preview_reports_invalid_duplicate_and_changed_rows(client: TestClient) -> None:
    h = auth(client)
    preview = upload(client, h, workbook(GOOD_ROWS[:1])).json()
    client.post(f"/api/v1/companies/import/{preview['id']}/confirm", headers=h)

    rows = [
        # row 2: changed (headquarters differs)
        [
            "Synthetic GH Co",
            "gh.example.com",
            "https://boards.greenhouse.io/synthetic-gh",
            "greenhouse",
            "synthetic-gh",
            "Krakow",
            "Poland, RO",
            "yes",
            "high",
        ],
        # row 3: invalid on several fields
        [
            "",
            "not a domain",
            "ftp://x",
            "workday",
            "../etc/passwd",
            "",
            "Atlantis",
            "maybe",
            "urgent",
        ],
        # row 4: new
        [
            "New Co",
            "new.example.com",
            "https://jobs.ashbyhq.com/new",
            "ashby",
            "new-co",
            "",
            "",
            "",
            "",
        ],
        # row 5: duplicate of row 4 inside the file
        [
            "New Co",
            "new.example.com",
            "https://jobs.ashbyhq.com/new",
            "ashby",
            "NEW-CO",
            "",
            "",
            "",
            "",
        ],
    ]
    result = upload(client, h, workbook(rows)).json()
    by_row = {r["row"]: r for r in result["rows"]}
    assert result["summary"] == {
        "valid": 1,
        "changed": 1,
        "duplicate": 1,
        "invalid": 1,
        "total": 4,
    }
    assert by_row[2]["status"] == "changed" and by_row[2]["changes"] == ["headquarters"]
    reasons = " | ".join(by_row[3]["reasons"])
    for expected in (
        "company_name: required",
        "domain:",
        "careers_url:",
        "provider: 'workday'",
        "board_identifier:",
        "Atlantis",
        "b2b:",
        "priority:",
    ):
        assert expected in reasons
    assert by_row[4]["status"] == "valid"
    assert by_row[5]["status"] == "duplicate"
    assert by_row[5]["reasons"] == ["same provider and board as row 4"]


def test_board_owned_by_another_company_is_invalid(client: TestClient) -> None:
    h = auth(client)
    preview = upload(client, h, workbook(GOOD_ROWS[:1])).json()
    client.post(f"/api/v1/companies/import/{preview['id']}/confirm", headers=h)
    row = [
        "Other Name",
        "gh.example.com",
        "https://x.example.com",
        "greenhouse",
        "synthetic-gh",
        "",
        "",
        "",
        "",
    ]
    result = upload(client, h, workbook([row])).json()
    assert result["rows"][0]["status"] == "invalid"
    assert "already belongs to 'Synthetic GH Co'" in result["rows"][0]["reasons"][0]


def test_confirm_is_scoped_single_use_and_expires(client: TestClient, session: Session) -> None:
    from leo.models import CompanyImportPreview, User

    h = auth(client)
    preview_id = upload(client, h, workbook(GOOD_ROWS)).json()["id"]

    # Another admin cannot confirm someone else's preview.
    session.execute(
        User.__table__.update()
        .where(User.email == "pl.recruiter@example.test")
        .values(is_admin=True)
    )
    session.commit()
    other = auth(client, "pl.recruiter@example.test")
    assert (
        client.post(f"/api/v1/companies/import/{preview_id}/confirm", headers=other).status_code
        == 404
    )

    assert (
        client.post(f"/api/v1/companies/import/{preview_id}/confirm", headers=h).status_code == 200
    )
    replay = client.post(f"/api/v1/companies/import/{preview_id}/confirm", headers=h)
    assert replay.status_code == 409

    stale_id = upload(client, h, workbook(GOOD_ROWS)).json()["id"]
    stale = session.get(CompanyImportPreview, stale_id)
    assert stale is not None
    stale.expires_at = stale.expires_at - timedelta(hours=2)
    session.commit()
    assert client.post(f"/api/v1/companies/import/{stale_id}/confirm", headers=h).status_code == 410


def test_non_admin_cannot_import(client: TestClient) -> None:
    h = auth(client, "ro.recruiter@example.test")
    assert upload(client, h, workbook(GOOD_ROWS)).status_code == 403
    assert client.get("/api/v1/companies", headers=h).status_code == 200


def test_unreadable_workbooks_are_rejected(client: TestClient) -> None:
    h = auth(client)
    bad = upload(client, h, b"not a zip file")
    assert bad.status_code == 422 and "not a valid .xlsx" in bad.json()["detail"]
    missing = upload(client, h, workbook([["A"]], headers=["company_name"]))
    assert missing.status_code == 422
    assert "domain, careers_url, provider, board_identifier" in missing.json()["detail"]


def test_formula_cells_are_not_executed(client: TestClient) -> None:
    h = auth(client)
    row = list(GOOD_ROWS[0])
    row[5] = '=HYPERLINK("http://evil.example","x")'
    result = upload(client, h, workbook([row])).json()
    # openpyxl reads stored values only; an unevaluated formula has no cached value.
    assert result["rows"][0]["data"]["headquarters"] in (None, row[5])


# ---------------------------------------------------------------- collection


def _import_sources(client: TestClient) -> None:
    h = auth(client)
    preview = upload(client, h, workbook(GOOD_ROWS)).json()
    client.post(f"/api/v1/companies/import/{preview['id']}/confirm", headers=h)


def mock_factory(routes: dict[str, httpx.Response]) -> Any:
    from leo.sources.http import SafeFetcher

    def handler(request: httpx.Request) -> httpx.Response:
        return routes.get(request.url.host, httpx.Response(404))

    def factory(allowed: frozenset[str]) -> SafeFetcher:
        return SafeFetcher(
            allowed, transport=httpx.MockTransport(handler), resolver=lambda h: ["93.184.216.34"]
        )

    return factory


def provider_payload(name: str) -> Any:
    return json.loads((FIXTURES / "providers" / name).read_text(encoding="utf-8"))


def test_collect_sources_imports_and_evaluates(client: TestClient, session: Session) -> None:
    from leo.collection import collect_source
    from leo.models import CompanySource, Job, JobMatch

    _import_sources(client)
    factory = mock_factory(
        {
            "boards-api.greenhouse.io": httpx.Response(
                200, json=provider_payload("greenhouse_valid.json")
            ),
            "api.eu.lever.co": httpx.Response(200, json=provider_payload("lever_valid.json")),
            "api.ashbyhq.com": httpx.Response(200, json=provider_payload("ashby_valid.json")),
        }
    )
    sources = session.scalars(
        select(CompanySource).where(CompanySource.provider != "fixture")
    ).all()
    with session.begin_nested():
        outcomes = {s.provider: collect_source(session, s.id, factory) for s in sources}
    session.commit()
    assert {p: o.status for p, o in outcomes.items()} == {
        "greenhouse": "succeeded",
        "lever": "succeeded",
        "ashby": "succeeded",
    }
    assert all(o.created == 1 for o in outcomes.values())

    gh_job = session.scalars(select(Job).where(Job.title == "Senior Python Engineer")).one()
    decisions = session.scalars(
        select(JobMatch.decision).where(JobMatch.job_id == gh_job.id, JobMatch.is_current)
    ).all()
    assert sorted(decisions) == ["eligible", "excluded"]

    # Second run: nothing new.
    with session.begin_nested():
        again = [collect_source(session, s.id, factory) for s in sources]
    session.commit()
    assert all(o.created == 0 and o.unchanged == 1 for o in again)


def test_failed_fetch_records_error_and_imports_nothing(
    client: TestClient, session: Session
) -> None:
    from leo.collection import collect_source
    from leo.importer import counts
    from leo.models import CompanySource

    _import_sources(client)
    before = counts(session)["jobs"]
    factory = mock_factory({"boards-api.greenhouse.io": httpx.Response(500)})
    source = session.scalars(
        select(CompanySource).where(CompanySource.provider == "greenhouse")
    ).one()
    outcome = collect_source(session, source.id, factory)
    session.commit()
    assert outcome.status == "failed" and outcome.error is not None
    session.refresh(source)
    assert source.last_error == "http: provider returned HTTP 500"
    assert source.last_success_at is None
    assert counts(session)["jobs"] == before


# ---------------------------------------------------------------- manual entry


def test_manual_job_with_public_url(client: TestClient, session: Session) -> None:
    from leo.manual import ManualJobIn, create_manual_job

    body = ManualJobIn(
        company="Manual Co",
        title="Staff Engineer",
        url="https://careers.example.com/jobs/77?utm_source=newsletter",
        description="Fully remote. Applicants must reside in Romania.",
    )
    first = create_manual_job(session, body, resolver=lambda h: ["93.184.216.34"])
    second = create_manual_job(
        session,
        body.model_copy(update={"url": "https://careers.example.com/jobs/77"}),
        resolver=lambda h: ["93.184.216.34"],
    )
    session.commit()
    assert first.job_created and not second.job_created
    assert first.job_id == second.job_id
    assert first.decisions_written == 2


def test_manual_job_api_rejects_private_destinations(client: TestClient) -> None:
    h = auth(client)
    for url in (
        "http://127.0.0.1:8000/admin",
        "http://169.254.169.254/latest/meta-data",
        "file:///etc/passwd",
        "http://localhost/x",
    ):
        r = client.post(
            "/api/v1/jobs/manual",
            headers=h,
            json={"company": "X", "title": "Y", "url": url, "description": "Remote."},
        )
        assert r.status_code == 422, url
        assert r.json()["detail"][0]["type"] == "unsafe_url"


def test_manual_job_api_accepts_public_ip_and_requires_admin(client: TestClient) -> None:
    body = {
        "company": "IP Co",
        "title": "Engineer",
        "url": "https://93.184.216.34/jobs/1",
        "description": "Applicants must reside in Poland.",
    }
    assert (
        client.post(
            "/api/v1/jobs/manual", headers=auth(client, "ro.recruiter@example.test"), json=body
        ).status_code
        == 403
    )
    r = client.post("/api/v1/jobs/manual", headers=auth(client), json=body)
    assert r.status_code == 201, r.text
    assert r.json()["created"] is True
