"""D01 acceptance tests against a fresh PostgreSQL database."""

from __future__ import annotations

import threading
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.conftest import DEMO_PASSWORD, FIXTURES, run_demo

EXPECTED_COUNTS = {
    "companies": 1,
    "company_sources": 1,
    "job_sources": 1,
    "jobs": 1,
    "current_decisions": 2,
}


@pytest.fixture
def client(clean_db: None) -> Iterator[TestClient]:
    from leo.api import app

    with TestClient(app) as c:
        yield c


def login(client: TestClient, email: str) -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"email": email, "password": DEMO_PASSWORD})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def candidate_ids(client: TestClient, headers: dict[str, str]) -> dict[str, str]:
    response = client.get("/api/v1/candidates", headers=headers)
    assert response.status_code == 200
    return {c["slug"]: c["id"] for c in response.json()}


# ---------------------------------------------------------------- import and storage


def test_two_demo_runs_are_idempotent(session: Session) -> None:
    from leo.importer import counts
    from leo.models import JobMatch

    assert run_demo() == EXPECTED_COUNTS
    assert run_demo() == EXPECTED_COUNTS
    assert counts(session) == EXPECTED_COUNTS
    # No history rows either: the second run wrote nothing new.
    assert len(session.scalars(select(JobMatch)).all()) == 2


def test_polish_profile_eligible_and_romanian_excluded(session: Session) -> None:
    from leo.models import Candidate, JobMatch

    run_demo()
    rows = session.execute(
        select(Candidate.slug, JobMatch)
        .join(JobMatch, JobMatch.candidate_id == Candidate.id)
        .where(JobMatch.is_current.is_(True))
    ).all()
    by_slug = {slug: match for slug, match in rows}
    assert by_slug["pl"].decision == "eligible"
    assert by_slug["ro"].decision == "excluded"
    assert by_slug["ro"].reason_codes == ["RESIDENCY_MISMATCH"]
    assert by_slug["ro"].evidence == ["Applicants must reside in Poland."]


def test_changed_description_creates_new_current_decision_and_keeps_history(
    session: Session,
) -> None:
    from leo.importer import import_posting, load_fixture
    from leo.models import Job, JobMatch

    run_demo()
    posting = load_fixture(FIXTURES / "postings/e01_poland_only.json")[0]
    changed = posting.model_copy(
        update={"description": "Fully remote. Applicants must reside in Romania."}
    )
    with session.begin():
        result = import_posting(session, changed)
    assert result.job_updated and not result.job_created
    assert result.decisions_written == 2

    session.expire_all()
    job = session.scalars(select(Job)).one()
    assert job.version == 2
    matches = session.scalars(select(JobMatch)).all()
    assert len(matches) == 4
    current = {m.decision for m in matches if m.is_current}
    assert current == {"eligible", "excluded"}
    assert sum(m.is_current for m in matches) == 2


def test_concurrent_imports_keep_one_record(session: Session) -> None:
    from leo.db import get_sessionmaker
    from leo.importer import counts, import_posting, load_fixture

    run_demo()  # seeds profiles
    posting = load_fixture(FIXTURES / "postings/e01_poland_only.json")[0]
    posting = posting.model_copy(
        update={
            "external_job_id": "PL-002",
            "source_url": "https://example.invalid/jobs/PL-002",
            "apply_url": "https://example.invalid/apply/PL-002",
        }
    )
    errors: list[BaseException] = []
    barrier = threading.Barrier(4)

    def worker() -> None:
        try:
            barrier.wait()
            with get_sessionmaker()() as s, s.begin():
                import_posting(s, posting)
        except BaseException as exc:  # noqa: BLE001 - collected and asserted below
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert counts(session) == {
        **EXPECTED_COUNTS,
        "jobs": 2,
        "job_sources": 2,
        "current_decisions": 4,
    }


def test_invalid_posting_is_rejected() -> None:
    from pydantic import ValidationError

    from leo.importer import NormalizedPosting

    with pytest.raises(ValidationError):
        NormalizedPosting.model_validate(
            {
                "company": "Example Labs",
                "company_source_id": "board-demo",
                "external_job_id": "X",
                "title": "T",
                "description": "D",
                "source_url": "file:///etc/passwd",
                "apply_url": "javascript:alert(1)",
                "discovered_at": "2026-12-20T09:00:00",
            }
        )


# ---------------------------------------------------------------- API


def test_health_endpoints(client: TestClient) -> None:
    assert client.get("/api/v1/health/live").json() == {"status": "ok"}
    ready = client.get("/api/v1/health/ready")
    assert ready.status_code == 200
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    from tests.conftest import API_ROOT

    head = ScriptDirectory.from_config(Config(str(API_ROOT / "alembic.ini"))).get_current_head()
    assert ready.json()["schema_revision"] == head


def test_login_rejects_bad_password(client: TestClient) -> None:
    run_demo()
    response = client.post(
        "/api/v1/auth/login", json={"email": "lead@example.test", "password": "wrong"}
    )
    assert response.status_code == 401


def test_requests_without_session_are_rejected(client: TestClient) -> None:
    run_demo()
    assert client.get("/api/v1/candidates").status_code == 401
    bad = {"Authorization": "Bearer forged.token"}
    assert client.get("/api/v1/candidates", headers=bad).status_code == 401


def test_switching_profile_changes_decision(client: TestClient) -> None:
    run_demo()
    headers = login(client, "lead@example.test")
    ids = candidate_ids(client, headers)
    assert set(ids) == {"pl", "ro"}

    pl = client.get("/api/v1/jobs", params={"candidate_id": ids["pl"]}, headers=headers).json()
    ro = client.get("/api/v1/jobs", params={"candidate_id": ids["ro"]}, headers=headers).json()
    assert len(pl["items"]) == len(ro["items"]) == 1
    job = pl["items"][0]
    assert job["title"] == "Senior Backend Engineer"
    assert job["company"] == "Example Labs"
    assert job["apply_url"] == "https://example.invalid/apply/PL-001"
    assert job["decision"]["decision"] == "eligible"
    assert ro["items"][0]["decision"]["decision"] == "excluded"
    assert ro["items"][0]["decision"]["evidence"] == ["Applicants must reside in Poland."]

    eligible_ro = client.get(
        "/api/v1/jobs",
        params={"candidate_id": ids["ro"], "decision": "eligible"},
        headers=headers,
    ).json()
    assert eligible_ro["items"] == []

    detail = client.get(
        f"/api/v1/jobs/{job['id']}", params={"candidate_id": ids["ro"]}, headers=headers
    ).json()
    assert detail["decision"]["decision"] == "excluded"
    assert detail["description"].startswith("Fully remote.")
    assert detail["sources"][0]["external_job_id"] == "PL-001"


def test_user_cannot_read_other_profile_decision(client: TestClient) -> None:
    run_demo()
    lead = login(client, "lead@example.test")
    ids = candidate_ids(client, lead)
    job_id = client.get("/api/v1/jobs", params={"candidate_id": ids["ro"]}, headers=lead).json()[
        "items"
    ][0]["id"]

    pl_only = login(client, "pl.recruiter@example.test")
    assert set(candidate_ids(client, pl_only)) == {"pl"}
    listing = client.get("/api/v1/jobs", params={"candidate_id": ids["ro"]}, headers=pl_only)
    detail = client.get(
        f"/api/v1/jobs/{job_id}", params={"candidate_id": ids["ro"]}, headers=pl_only
    )
    assert listing.status_code == 404
    assert detail.status_code == 404
    assert "excluded" not in listing.text + detail.text

    own = client.get(f"/api/v1/jobs/{job_id}", params={"candidate_id": ids["pl"]}, headers=pl_only)
    assert own.status_code == 200
    assert own.json()["decision"]["decision"] == "eligible"


def test_cookie_session_works(client: TestClient) -> None:
    run_demo()
    response = client.post(
        "/api/v1/auth/login",
        json={"email": "ro.recruiter@example.test", "password": DEMO_PASSWORD},
    )
    assert "leo_session" in response.cookies
    me = client.get("/api/v1/me")
    assert me.status_code == 200
    assert [c["slug"] for c in me.json()["candidates"]] == ["ro"]
    client.post("/api/v1/auth/logout")
    client.cookies.clear()
    assert client.get("/api/v1/me").status_code == 401


def test_cursor_pagination(client: TestClient, session: Session) -> None:
    from leo.importer import import_posting, load_fixture

    run_demo()
    base = load_fixture(FIXTURES / "postings/e01_poland_only.json")[0]
    with session.begin():
        for n in range(2, 6):
            import_posting(
                session,
                base.model_copy(
                    update={
                        "external_job_id": f"PL-00{n}",
                        "source_url": f"https://example.invalid/jobs/PL-00{n}",
                        "apply_url": f"https://example.invalid/apply/PL-00{n}",
                    }
                ),
            )
    headers = login(client, "lead@example.test")
    ids = candidate_ids(client, headers)
    seen: list[str] = []
    cursor = None
    while True:
        params = {"candidate_id": ids["pl"], "limit": 2}
        if cursor:
            params["cursor"] = cursor
        page = client.get("/api/v1/jobs", params=params, headers=headers).json()
        seen.extend(item["id"] for item in page["items"])
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert len(seen) == len(set(seen)) == 5
