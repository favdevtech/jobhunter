"""D05 acceptance tests: Job Explorer views, filters, pagination, export and source health."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy.orm import Session

from tests.conftest import DEMO_PASSWORD, run_demo


def posting(n: str, **fields: Any) -> Any:
    from leo.importer import NormalizedPosting
    from leo.models import utcnow

    data = {
        "company": "Explorer Co",
        "company_source_id": "explorer-board",
        "provider": "greenhouse",
        "external_job_id": n,
        "title": f"Engineer {n}",
        "description": "Remote worldwide.",
        "source_url": f"https://example.invalid/jobs/{n}",
        "apply_url": f"https://example.invalid/apply/{n}",
        "discovered_at": utcnow(),
        **fields,
    }
    return NormalizedPosting.model_validate(data)


@pytest.fixture
def explorer_db(session: Session) -> Session:
    from leo.importer import import_posting
    from leo.models import utcnow

    run_demo()
    now = utcnow()
    with session.begin():
        import_posting(
            session,
            posting(
                "J1",
                title="Senior Python Engineer",
                required_skills=["Python", "PostgreSQL"],
                description="Remote worldwide. No travel required.",
                salary={"min": 5000, "max": 8000, "currency": "EUR"},
                published_at=now - timedelta(days=2),
                employment_type="Full-time",
            ),
        )
        import_posting(
            session,
            posting(
                "J2",
                title="Staff Frontend Engineer",
                required_skills=["React"],
                description="Remote throughout the EU except Poland.",
                discovered_at=now - timedelta(days=1),
            ),
        )
        import_posting(
            session,
            posting(
                "J3",
                title="AI Engineer",
                description="Remote worldwide.",
                published_at=now - timedelta(days=100),
                discovered_at=now - timedelta(days=100),
            ),
        )
        import_posting(
            session,
            posting(
                "J4",
                title="Backend Developer",
                description="EMEA remote. International B2B contract required.",
            ),
        )
        import_posting(
            session,
            posting(
                "J5",
                title="Platform Engineer",
                description="Hybrid. Two days each week in the office.",
            ),
        )
        import_posting(
            session,
            posting(
                "J6",
                company="+cmd|' /C calc'!A0",
                company_source_id="evil-board",
                title='=HYPERLINK("http://evil.example","click")',
                description="Remote worldwide. @SUM(1+1)",
            ),
        )
    return session


@pytest.fixture
def client(explorer_db: Session) -> Iterator[TestClient]:
    from leo.api import app

    with TestClient(app) as c:
        yield c


def login(client: TestClient, email: str = "lead@example.test") -> dict[str, str]:
    r = client.post("/api/v1/auth/login", json={"email": email, "password": DEMO_PASSWORD})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def cand(client: TestClient, h: dict[str, str]) -> dict[str, str]:
    return {c["slug"]: c["id"] for c in client.get("/api/v1/candidates", headers=h).json()}


def all_pages(
    client: TestClient, h: dict[str, str], params: dict[str, Any]
) -> tuple[list[Any], int]:
    items: list[Any] = []
    cursor = None
    total = -1
    while True:
        p = {**params, "limit": 2, **({"cursor": cursor} if cursor else {})}
        body = client.get("/api/v1/jobs", params=p, headers=h).json()
        items += body["items"]
        total = body["total"]
        cursor = body["next_cursor"]
        if not cursor:
            return items, total


def export(client: TestClient, h: dict[str, str], params: dict[str, Any]) -> Any:
    r = client.get("/api/v1/exports/jobs.xlsx", params=params, headers=h)
    assert r.status_code == 200, r.text
    wb = load_workbook(io.BytesIO(r.content))
    return r, wb


def titles(items: list[Any]) -> set[str]:
    return {i["title"] for i in items}


# ---------------------------------------------------------------- agreement


@pytest.mark.parametrize("slug", ["pl", "ro"])
def test_eligible_list_total_and_export_agree(client: TestClient, slug: str) -> None:
    h = login(client)
    params = {"candidate_id": cand(client, h)[slug], "view": "eligible"}
    items, total = all_pages(client, h, params)
    response, wb = export(client, h, params)
    sheet = wb["Jobs"]
    exported = [row for row in sheet.iter_rows(min_row=2, values_only=True)]
    assert len(items) == total == len(exported) == int(response.headers["X-Row-Count"])
    assert {row[1] for row in exported} == titles(items)
    assert len({i["id"] for i in items}) == total  # stable pagination, no repeats
    assert all(i["decision"]["effective_decision"] == "eligible" for i in items)


def test_export_columns_and_untrusted_text(client: TestClient) -> None:
    h = login(client)
    _, wb = export(client, h, {"candidate_id": cand(client, h)["pl"]})
    sheet = wb["Jobs"]
    header = [c.value for c in sheet[1]]
    assert header == [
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
    evil = [r for r in sheet.iter_rows(min_row=2) if str(r[1].value).startswith("=HYPERLINK")]
    assert len(evil) == 1
    assert evil[0][0].value == "+cmd|' /C calc'!A0" and evil[0][0].data_type == "s"
    assert evil[0][1].data_type == "s"


def test_export_contains_no_formulas(client: TestClient) -> None:
    h = login(client)
    r = client.get(
        "/api/v1/exports/jobs.xlsx", params={"candidate_id": cand(client, h)["pl"]}, headers=h
    )
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        sheet_xml = z.read("xl/worksheets/sheet1.xml").decode()
    assert "<f>" not in sheet_xml and "<f " not in sheet_xml


def test_missing_dates_and_salary_are_not_invented(client: TestClient) -> None:
    h = login(client)
    params = {"candidate_id": cand(client, h)["ro"], "q": "Staff Frontend"}
    [item] = client.get("/api/v1/jobs", params=params, headers=h).json()["items"]
    assert item["published_at"] is None and item["salary"] is None
    _, wb = export(client, h, params)
    row = next(wb["Jobs"].iter_rows(min_row=2, values_only=True))
    assert row[8] in (None, "")  # Published
    assert row[9]  # Discovered


# ---------------------------------------------------------------- views and filters


def test_job_without_publication_date_stays_visible_by_discovery_date(client: TestClient) -> None:
    h = login(client)
    params = {"candidate_id": cand(client, h)["ro"], "max_age_days": 7}
    found = titles(all_pages(client, h, params)[0])
    assert "Staff Frontend Engineer" in found  # no published_at, discovered yesterday
    assert "AI Engineer" not in found  # published and discovered 100 days ago


def test_views(client: TestClient) -> None:
    h = login(client)
    pl = cand(client, h)["pl"]
    view = lambda v: titles(all_pages(client, h, {"candidate_id": pl, "view": v})[0])  # noqa: E731
    assert "AI Engineer" not in view("new")
    assert "Senior Python Engineer" in view("new")
    assert view("review") >= {"Backend Developer"}
    assert view("excluded") >= {"Platform Engineer", "Staff Frontend Engineer"}
    assert not view("eligible") & view("review")
    assert not view("eligible") & view("excluded")


@pytest.mark.parametrize(
    ("params", "expected_in", "expected_out"),
    [
        ({"q": "python"}, {"Senior Python Engineer"}, {"AI Engineer"}),
        ({"q": "100%_"}, set(), {"Senior Python Engineer"}),
        ({"technology": "react"}, {"Staff Frontend Engineer"}, {"Senior Python Engineer"}),
        ({"technology": "PostgreSQL"}, {"Senior Python Engineer"}, {"Staff Frontend Engineer"}),
        ({"salary_known": True}, {"Senior Python Engineer"}, {"AI Engineer"}),
        ({"salary_known": False}, {"AI Engineer"}, {"Senior Python Engineer"}),
        ({"min_salary": 6000}, {"Senior Python Engineer"}, {"AI Engineer"}),
        ({"min_salary": 9000}, set(), {"Senior Python Engineer"}),
        ({"seniority": "staff"}, {"Staff Frontend Engineer"}, {"Senior Python Engineer"}),
        ({"contract": "b2b"}, {"Backend Developer"}, {"Senior Python Engineer"}),
        ({"contract": "full-time"}, {"Senior Python Engineer"}, {"Backend Developer"}),
        ({"country": "PL"}, {"Senior Python Engineer"}, {"Staff Frontend Engineer"}),
        ({"country": "RO"}, {"Staff Frontend Engineer", "Senior Python Engineer"}, set()),
        ({"direct": True}, {"Senior Python Engineer"}, {"Senior Backend Engineer"}),
        ({"direct": False}, {"Senior Backend Engineer"}, {"Senior Python Engineer"}),
    ],
)
def test_filters(
    client: TestClient, params: dict[str, Any], expected_in: set[str], expected_out: set[str]
) -> None:
    h = login(client)
    found = titles(all_pages(client, h, {"candidate_id": cand(client, h)["ro"], **params})[0])
    assert expected_in <= found, found
    assert not (expected_out & found), found


def test_company_filter(client: TestClient, explorer_db: Session) -> None:
    from sqlalchemy import select

    from leo.models import Company

    h = login(client)
    company = explorer_db.scalars(select(Company).where(Company.name == "Example Labs")).one()
    found = titles(
        all_pages(
            client, h, {"candidate_id": cand(client, h)["pl"], "company_id": str(company.id)}
        )[0]
    )
    assert found == {"Senior Backend Engineer"}


def test_empty_results(client: TestClient) -> None:
    h = login(client)
    params = {"candidate_id": cand(client, h)["pl"], "q": "no-such-job-anywhere"}
    body = client.get("/api/v1/jobs", params=params, headers=h).json()
    assert body == {"items": [], "next_cursor": None, "total": 0}
    response, wb = export(client, h, params)
    assert response.headers["X-Row-Count"] == "0" and wb["Jobs"].max_row == 1


def test_export_uses_the_same_authorization(client: TestClient) -> None:
    lead = login(client)
    ro = cand(client, lead)["ro"]
    pl_only = login(client, "pl.recruiter@example.test")
    r = client.get("/api/v1/exports/jobs.xlsx", params={"candidate_id": ro}, headers=pl_only)
    assert r.status_code == 404
    client.cookies.clear()
    assert client.get("/api/v1/exports/jobs.xlsx", params={"candidate_id": ro}).status_code == 401


def test_invalid_filter_values_are_rejected(client: TestClient) -> None:
    h = login(client)
    pl = cand(client, h)["pl"]
    assert (
        client.get(
            "/api/v1/jobs", params={"candidate_id": pl, "view": "bogus"}, headers=h
        ).status_code
        == 422
    )
    assert (
        client.get(
            "/api/v1/jobs", params={"candidate_id": pl, "max_age_days": -1}, headers=h
        ).status_code
        == 422
    )
    assert (
        client.get(
            "/api/v1/jobs", params={"candidate_id": pl, "cursor": "!!!"}, headers=h
        ).status_code
        == 422
    )


# ---------------------------------------------------------------- source health


def test_failed_source_is_reported(client: TestClient, explorer_db: Session) -> None:
    import httpx
    from sqlalchemy import select

    from leo.models import CollectionRun, CompanySource
    from leo.runs import enqueue_run, execute_run
    from leo.sources.http import SafeFetcher

    source = explorer_db.scalars(
        select(CompanySource).where(CompanySource.board_identifier == "explorer-board")
    ).one()
    run, _ = enqueue_run(explorer_db, source.id, "manual")
    explorer_db.commit()

    def factory(allowed: frozenset[str]) -> SafeFetcher:
        return SafeFetcher(
            allowed,
            transport=httpx.MockTransport(lambda r: httpx.Response(404)),
            resolver=lambda h: ["93.184.216.34"],
        )

    assert execute_run(explorer_db, run.id, factory).status == "failed"
    h = login(client)
    health = {
        s["board_identifier"]: s for s in client.get("/api/v1/sources/health", headers=h).json()
    }
    item = health["explorer-board"]
    assert item["health"] == "failing" and item["consecutive_failures"] == 1
    assert "404" in item["last_error"] and item["last_run"]["status"] == "failed"
    assert health["evil-board"]["health"] == "never_run"
    # Jobs from a failed source stay listed: a failed fetch closes nothing.
    pl = cand(client, h)["pl"]
    assert "Senior Python Engineer" in titles(all_pages(client, h, {"candidate_id": pl})[0])
    assert explorer_db.get(CollectionRun, run.id) is not None
