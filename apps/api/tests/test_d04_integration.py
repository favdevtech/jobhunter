"""D04 acceptance tests: stored evidence, recomputation, review queue and ready queue."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.conftest import DEMO_PASSWORD, FIXTURES, run_demo

ORACLE = json.loads((FIXTURES / "eligibility" / "section5_oracle.json").read_text())


def oracle_posting(case: dict[str, str]) -> Any:
    from leo.importer import NormalizedPosting

    return NormalizedPosting.model_validate(
        {
            "company": "Oracle Co",
            "company_source_id": "oracle-board",
            "external_job_id": case["id"],
            "title": f"Engineer {case['id']}",
            "description": case["text"],
            "source_url": f"https://example.invalid/jobs/{case['id']}",
            "apply_url": f"https://example.invalid/apply/{case['id']}",
            "discovered_at": "2026-12-22T09:00:00Z",
        }
    )


@pytest.fixture
def oracle_db(session: Session) -> Session:
    from leo.importer import import_posting

    run_demo()
    with session.begin():
        for case in ORACLE:
            import_posting(session, oracle_posting(case))
    return session


@pytest.fixture
def client(oracle_db: Session) -> Iterator[TestClient]:
    from leo.api import app

    with TestClient(app) as c:
        yield c


def login(client: TestClient, email: str = "lead@example.test") -> dict[str, str]:
    r = client.post("/api/v1/auth/login", json={"email": email, "password": DEMO_PASSWORD})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def ids(client: TestClient, h: dict[str, str]) -> dict[str, str]:
    return {c["slug"]: c["id"] for c in client.get("/api/v1/candidates", headers=h).json()}


def jobs(
    client: TestClient, h: dict[str, str], candidate: str, decision: str | None = None
) -> list[Any]:
    params: dict[str, Any] = {"candidate_id": candidate, "limit": 100}
    if decision:
        params["decision"] = decision
    return client.get("/api/v1/jobs", params=params, headers=h).json()["items"]


# ---------------------------------------------------------------- stored decisions


def test_stored_decisions_match_oracle_with_quotes_and_versions(oracle_db: Session) -> None:
    from leo.eligibility import RULE_VERSION
    from leo.importer import posting_text
    from leo.models import Candidate, Job, JobMatch

    rows = oracle_db.execute(
        select(Candidate.slug, Job, JobMatch)
        .join(JobMatch, JobMatch.candidate_id == Candidate.id)
        .join(Job, Job.id == JobMatch.job_id)
        .where(JobMatch.is_current, Job.title.like("Engineer E%"))
    ).all()
    assert len(rows) == 24
    expected = {c["id"]: c for c in ORACLE}
    for slug, job, match in rows:
        case = expected[job.title.removeprefix("Engineer ")]
        assert match.decision == case[slug.upper()], (case["id"], slug, match.reason_codes)
        assert all(q in posting_text(job) for q in match.evidence)
        assert match.rule_ids and match.rule_version == RULE_VERSION
        assert match.candidate_version >= 1 and match.job_version == job.version
        assert match.decided_at is not None


def test_ready_queue_has_no_review_or_excluded_jobs(client: TestClient) -> None:
    h = login(client)
    c = ids(client, h)
    for slug in ("pl", "ro"):
        ready = jobs(client, h, c[slug], "eligible")
        assert ready and all(j["decision"]["effective_decision"] == "eligible" for j in ready)
        titles = {j["title"] for j in ready}
        expected = {f"Engineer {o['id']}" for o in ORACLE if o[slug.upper()] == "eligible"}
        assert expected <= titles
        assert not any(
            f"Engineer {o['id']}" in titles for o in ORACLE if o[slug.upper()] != "eligible"
        )


# ---------------------------------------------------------------- review queue


def review_items(client: TestClient, h: dict[str, str], candidate: str) -> dict[str, Any]:
    items = client.get("/api/v1/reviews", params={"candidate_id": candidate}, headers=h).json()
    return {i["title"]: i for i in items}


def test_review_queue_lists_reasons_and_resolution_is_recorded(
    client: TestClient, oracle_db: Session
) -> None:
    from leo.models import ReviewResolution

    h = login(client)
    c = ids(client, h)
    queue = review_items(client, h, c["pl"])
    assert {"Engineer E04", "Engineer E09", "Engineer E11"} <= set(queue)
    item = queue["Engineer E09"]
    assert item["reason_codes"] == ["B2B_UNKNOWN"]
    assert item["evidence"] == ["International B2B contract required."]

    bad = client.post(
        f"/api/v1/reviews/{item['match_id']}/resolve",
        headers=h,
        json={"disposition": "eligible", "evidence": ["Invented text."]},
    )
    assert bad.status_code == 422

    ok = client.post(
        f"/api/v1/reviews/{item['match_id']}/resolve",
        headers=h,
        json={
            "disposition": "eligible",
            "evidence": ["EMEA remote.", "International B2B contract required."],
            "note": "Candidate confirmed B2B by phone.",
        },
    )
    assert ok.status_code == 200 and ok.json()["resolution"] == "eligible"
    assert (
        client.post(
            f"/api/v1/reviews/{item['match_id']}/resolve",
            headers=h,
            json={"disposition": "excluded", "evidence": ["EMEA remote."]},
        ).status_code
        == 409
    )

    assert "Engineer E09" not in review_items(client, h, c["pl"])
    ready = {j["title"]: j for j in jobs(client, h, c["pl"], "eligible")}
    assert ready["Engineer E09"]["decision"]["decision"] == "review"
    assert ready["Engineer E09"]["decision"]["resolution"] == "eligible"
    record = oracle_db.scalars(select(ReviewResolution)).one()
    assert record.machine_decision == "review" and record.disposition == "eligible"
    assert record.note == "Candidate confirmed B2B by phone."


def test_reviewer_needs_candidate_access(client: TestClient) -> None:
    lead = login(client)
    c = ids(client, lead)
    item = review_items(client, lead, c["ro"])["Engineer E04"]
    pl_only = login(client, "pl.recruiter@example.test")
    assert (
        client.get("/api/v1/reviews", params={"candidate_id": c["ro"]}, headers=pl_only).status_code
        == 404
    )
    r = client.post(
        f"/api/v1/reviews/{item['match_id']}/resolve",
        headers=pl_only,
        json={"disposition": "eligible", "evidence": ["Remote work available."]},
    )
    assert r.status_code == 404


def test_only_review_decisions_can_be_resolved(client: TestClient, oracle_db: Session) -> None:
    from leo.models import Candidate, Job, JobMatch

    h = login(client)
    match = oracle_db.execute(
        select(JobMatch)
        .join(Job, Job.id == JobMatch.job_id)
        .join(Candidate, Candidate.id == JobMatch.candidate_id)
        .where(Job.title == "Engineer E07", Candidate.slug == "pl", JobMatch.is_current)
    ).scalar_one()
    r = client.post(
        f"/api/v1/reviews/{match.id}/resolve",
        headers=h,
        json={
            "disposition": "eligible",
            "evidence": ["Remote worldwide with mandatory quarterly travel."],
        },
    )
    assert r.status_code == 409


def test_posting_change_after_resolution_returns_to_queue(
    client: TestClient, oracle_db: Session
) -> None:
    from leo.importer import import_posting

    h = login(client)
    c = ids(client, h)
    item = review_items(client, h, c["pl"])["Engineer E04"]
    client.post(
        f"/api/v1/reviews/{item['match_id']}/resolve",
        headers=h,
        json={"disposition": "excluded", "evidence": ["Remote work available."]},
    )
    case = next(o for o in ORACLE if o["id"] == "E04")
    changed = oracle_posting({**case, "text": case["text"] + " Team is distributed."})
    oracle_db.commit()
    with oracle_db.begin():
        import_posting(oracle_db, changed)
    again = review_items(client, h, c["pl"])
    assert "Engineer E04" in again and again["Engineer E04"]["match_id"] != item["match_id"]


# ---------------------------------------------------------------- recomputation


def test_candidate_edit_recomputes_and_keeps_history(
    client: TestClient, oracle_db: Session
) -> None:
    from leo.models import Candidate, Job, JobMatch

    h = login(client)
    c = ids(client, h)
    r = client.patch(f"/api/v1/candidates/{c['ro']}", headers=h, json={"country_code": "pl"})
    assert r.status_code == 200 and r.json()["decisions_recomputed"] >= len(ORACLE)
    assert r.json()["candidate"]["timezone"] == "Europe/Warsaw"
    ready = {j["title"] for j in jobs(client, h, c["ro"], "eligible")}
    assert "Engineer E01" in ready and "Engineer E03" not in ready

    job = oracle_db.scalars(select(Job).where(Job.title == "Engineer E01")).one()
    ro = oracle_db.scalars(select(Candidate).where(Candidate.slug == "ro")).one()
    history = oracle_db.scalars(
        select(JobMatch).where(JobMatch.job_id == job.id, JobMatch.candidate_id == ro.id)
    ).all()
    assert sorted((m.candidate_version, m.decision, m.is_current) for m in history) == [
        (1, "excluded", False),
        (2, "eligible", True),
    ]

    unchanged = client.patch(
        f"/api/v1/candidates/{c['ro']}", headers=h, json={"country_code": "PL"}
    )
    assert unchanged.json()["decisions_recomputed"] == 0


def test_candidate_b2b_answer_resolves_e09(client: TestClient) -> None:
    h = login(client)
    c = ids(client, h)
    client.patch(f"/api/v1/candidates/{c['pl']}", headers=h, json={"b2b_available": True})
    assert "Engineer E09" in {j["title"] for j in jobs(client, h, c["pl"], "eligible")}


def test_candidate_edit_validation_and_access(client: TestClient) -> None:
    h = login(client)
    c = ids(client, h)
    assert (
        client.patch(
            f"/api/v1/candidates/{c['pl']}", headers=h, json={"country_code": "XX"}
        ).status_code
        == 422
    )
    assert (
        client.patch(
            f"/api/v1/candidates/{c['pl']}", headers=h, json={"timezone": "Mars/Olympus"}
        ).status_code
        == 422
    )
    ro_only = login(client, "ro.recruiter@example.test")
    assert (
        client.patch(
            f"/api/v1/candidates/{c['pl']}", headers=ro_only, json={"b2b_available": True}
        ).status_code
        == 404
    )


def test_rule_version_change_recomputes(oracle_db: Session) -> None:
    from leo.importer import reevaluate
    from leo.models import JobMatch

    oracle_db.execute(JobMatch.__table__.update().values(rule_version="1"))
    oracle_db.commit()
    written = reevaluate(oracle_db)
    oracle_db.commit()
    assert written == 26  # 12 oracle jobs + the demo job, two candidates each
    assert reevaluate(oracle_db) == 0


# ---------------------------------------------------------------- duplicates


def test_duplicate_pair_merge_keeps_provenance(client: TestClient, oracle_db: Session) -> None:
    from leo.importer import import_posting
    from leo.models import Job, JobSource

    case = {"id": "E06", "text": next(o["text"] for o in ORACLE if o["id"] == "E06")}
    twin = oracle_posting(case).model_copy(
        update={
            "external_job_id": "E06-copy",
            "source_url": "https://example.invalid/jobs/E06-copy",
            "apply_url": "https://example.invalid/apply/E06-copy",
        }
    )
    oracle_db.commit()
    with oracle_db.begin():
        import_posting(oracle_db, twin)
    h = login(client)
    pairs = client.get("/api/v1/duplicates", headers=h).json()
    assert len(pairs) == 1 and pairs[0]["job_title"] == pairs[0]["other_job_title"]
    assert (
        client.get(
            "/api/v1/duplicates", headers=login(client, "ro.recruiter@example.test")
        ).status_code
        == 403
    )

    r = client.post(
        f"/api/v1/duplicates/{pairs[0]['id']}/resolve", headers=h, json={"same_opening": True}
    )
    assert r.json()["status"] == "merged"
    oracle_db.expire_all()
    keep = oracle_db.get(Job, pairs[0]["other_job_id"])
    merged = oracle_db.get(Job, pairs[0]["job_id"])
    assert merged.status == "merged" and merged.merged_into_id == keep.id
    sources = oracle_db.scalars(select(JobSource).where(JobSource.job_id == keep.id)).all()
    assert {s.external_job_id for s in sources} == {"E06", "E06-copy"}
    c = ids(client, h)
    titles = [j["title"] for j in jobs(client, h, c["pl"])]
    assert titles.count("Engineer E06") == 1
    assert (
        client.post(
            f"/api/v1/duplicates/{pairs[0]['id']}/resolve", headers=h, json={"same_opening": False}
        ).status_code
        == 409
    )
