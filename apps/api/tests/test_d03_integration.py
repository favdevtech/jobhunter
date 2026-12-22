"""D03 acceptance tests: runs, locking, retries, deduplication and expiry."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.conftest import DEMO_PASSWORD, run_demo

BOARD = "synthetic-gh"


def gh_job(job_id: int, title: str = "Senior Python Engineer", **extra: Any) -> dict[str, Any]:
    return {
        "id": job_id,
        "title": title,
        "absolute_url": f"https://boards.greenhouse.io/{BOARD}/jobs/{job_id}",
        "location": {"name": "Remote - Poland"},
        "content": "&lt;p&gt;Applicants must reside in Poland.&lt;/p&gt;",
        **extra,
    }


class Board:
    """A mutable fake Greenhouse board served through httpx.MockTransport."""

    def __init__(self) -> None:
        self.jobs: list[dict[str, Any]] = []
        self.status = 200
        self.headers: dict[str, str] = {}
        self.delay = 0.0
        self.calls = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        if self.delay:
            time.sleep(self.delay)
        if self.status != 200:
            return httpx.Response(self.status, headers=self.headers)
        return httpx.Response(200, json={"jobs": self.jobs, "meta": {"total": len(self.jobs)}})

    def factory(self) -> Callable[[frozenset[str]], Any]:
        from leo.sources.http import SafeFetcher

        def make(allowed: frozenset[str]) -> SafeFetcher:
            return SafeFetcher(
                allowed,
                transport=httpx.MockTransport(self.handler),
                resolver=lambda h: ["93.184.216.34"],
            )

        return make


@pytest.fixture
def board() -> Board:
    return Board()


@pytest.fixture
def source_id(session: Session) -> uuid.UUID:
    from leo.models import Company, CompanySource

    run_demo()
    company = Company(
        name="Synthetic GH Co",
        normalized_name="synthetic gh co",
        priority="high",
        careers_url="https://gh.example.com/careers",
    )
    session.add(company)
    session.flush()
    source = CompanySource(company_id=company.id, provider="greenhouse", board_identifier=BOARD)
    session.add(source)
    session.commit()
    return source.id


def run_once(session: Session, source_id: uuid.UUID, board: Board) -> Any:
    from leo.models import CollectionRun
    from leo.runs import enqueue_run, execute_run

    run, _ = enqueue_run(session, source_id, "manual")
    session.commit()
    decision = execute_run(session, run.id, board.factory())
    session.expire_all()
    return decision, session.get(CollectionRun, run.id)


def listings(session: Session) -> dict[str, Any]:
    from leo.models import JobSource

    session.expire_all()
    return {s.external_job_id: s for s in session.scalars(select(JobSource))}


# ---------------------------------------------------------------- runs and counts


def test_run_records_counts_and_repeat_preserves_one_record(
    session: Session, source_id: uuid.UUID, board: Board
) -> None:
    board.jobs = [gh_job(1), gh_job(2, "Backend Engineer")]
    decision, run = run_once(session, source_id, board)
    assert decision.status == "succeeded"
    assert (run.records_seen, run.created, run.updated, run.rejected) == (2, 2, 0, 0)
    assert run.started_at and run.finished_at and run.complete

    decision, run = run_once(session, source_id, board)
    assert (run.created, run.unchanged) == (0, 2)
    assert {k for k in listings(session) if k in {"1", "2"}} == {"1", "2"}


def test_updated_description_triggers_reevaluation(
    session: Session, source_id: uuid.UUID, board: Board
) -> None:
    from leo.models import Candidate, Job, JobMatch

    board.jobs = [gh_job(1)]
    run_once(session, source_id, board)
    board.jobs = [gh_job(1, content="&lt;p&gt;Applicants must reside in Romania.&lt;/p&gt;")]
    _, run = run_once(session, source_id, board)
    assert run.updated == 1
    job = session.scalars(select(Job).where(Job.title == "Senior Python Engineer")).one()
    assert job.version == 2
    current = dict(
        session.execute(
            select(Candidate.slug, JobMatch.decision)
            .join(JobMatch, JobMatch.candidate_id == Candidate.id)
            .where(JobMatch.job_id == job.id, JobMatch.is_current)
        ).all()
    )
    # The location field says Poland but the text says Romania: a person decides.
    assert current == {"pl": "review", "ro": "review"}


def test_concurrent_runs_for_one_source_do_not_overlap(
    session: Session, source_id: uuid.UUID, board: Board
) -> None:
    from leo.db import get_sessionmaker
    from leo.models import CollectionRun
    from leo.runs import execute_run

    board.jobs = [gh_job(1)]
    board.delay = 0.5
    runs = [
        CollectionRun(company_source_id=source_id, trigger="manual", warnings=[]) for _ in range(2)
    ]
    session.add_all(runs)
    session.commit()
    results: list[str] = []
    barrier = threading.Barrier(2)

    def worker(run_id: uuid.UUID) -> None:
        barrier.wait()
        with get_sessionmaker()() as s:
            results.append(execute_run(s, run_id, board.factory()).status)

    threads = [threading.Thread(target=worker, args=(r.id,)) for r in runs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["skipped", "succeeded"]
    assert len([k for k in listings(session) if k == "1"]) == 1


def test_finished_run_is_not_executed_again(
    session: Session, source_id: uuid.UUID, board: Board
) -> None:
    from leo.runs import execute_run

    board.jobs = [gh_job(1)]
    _, run = run_once(session, source_id, board)
    calls = board.calls
    assert execute_run(session, run.id, board.factory()).status == "succeeded"
    assert board.calls == calls


# ---------------------------------------------------------------- retries


def test_retry_delay_is_bounded_and_respects_retry_after() -> None:
    from leo.runs import MAX_BACKOFF, MAX_RETRY_AFTER, retry_delay

    assert [retry_delay(a, None) for a in (1, 2, 3)] == [30.0, 60.0, 120.0]
    assert retry_delay(20, None) == MAX_BACKOFF
    assert retry_delay(1, 300.0) == 300.0
    assert retry_delay(3, 10.0) == 120.0
    assert retry_delay(1, 10**6) == MAX_RETRY_AFTER


def test_temporary_errors_retry_then_fail(
    session: Session, source_id: uuid.UUID, board: Board
) -> None:
    from leo.models import CollectionRun, CompanySource
    from leo.runs import MAX_ATTEMPTS, execute_run

    board.status = 429
    board.headers = {"Retry-After": "90"}
    decision, run = run_once(session, source_id, board)
    assert decision.status == "retrying" and decision.retry_in == 90.0
    assert run.next_attempt_at is not None and "throttled" in run.error_summary
    for _ in range(MAX_ATTEMPTS - 1):
        decision = execute_run(session, run.id, board.factory())
    session.expire_all()
    run = session.get(CollectionRun, run.id)
    assert decision.status == "failed" and run.attempts == MAX_ATTEMPTS
    source = session.get(CompanySource, source_id)
    assert source.consecutive_failures == 1
    assert source.next_run_at is not None


def test_permanent_error_fails_without_retry(
    session: Session, source_id: uuid.UUID, board: Board
) -> None:
    board.status = 404
    decision, run = run_once(session, source_id, board)
    assert decision.status == "failed" and decision.retry_in is None and run.attempts == 1


def test_worker_reenqueues_retrying_run(
    session: Session, source_id: uuid.UUID, board: Board, monkeypatch: pytest.MonkeyPatch
) -> None:
    import leo.worker as worker
    from leo.runs import enqueue_run, execute_run

    board.status = 503
    sent: list[tuple[Any, ...]] = []
    monkeypatch.setattr(worker, "execute_run", lambda s, rid: execute_run(s, rid, board.factory()))
    monkeypatch.setattr(
        worker.run_collection, "apply_async", lambda args, countdown: sent.append((args, countdown))
    )
    run, _ = enqueue_run(session, source_id, "schedule")
    session.commit()
    assert worker.run_collection(str(run.id)) == "retrying"
    assert sent == [([str(run.id)], 30.0)]


# ---------------------------------------------------------------- expiry


def test_failed_and_partial_snapshots_close_nothing(
    session: Session, source_id: uuid.UUID, board: Board
) -> None:
    board.jobs = [gh_job(1), gh_job(2, "Backend Engineer")]
    run_once(session, source_id, board)
    board.status = 404
    for _ in range(3):
        run_once(session, source_id, board)
    board.status = 200
    board.jobs = [gh_job(1)]

    def short(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"jobs": board.jobs, "meta": {"total": 2}})

    board.handler = short  # type: ignore[method-assign]
    for _ in range(3):
        decision, _ = run_once(session, source_id, board)
        assert decision.status == "partial"
    assert {k: v.status for k, v in listings(session).items() if k in {"1", "2"}} == {
        "1": "active",
        "2": "active",
    }
    assert listings(session)["2"].missed_snapshots == 0


def test_two_complete_snapshots_deactivate_and_reappearance_restores(
    session: Session, source_id: uuid.UUID, board: Board
) -> None:
    from leo.models import Job, JobMatch

    board.jobs = [gh_job(1), gh_job(2, "Backend Engineer")]
    run_once(session, source_id, board)
    job_id = listings(session)["2"].job_id
    decisions_before = session.scalars(select(JobMatch).where(JobMatch.job_id == job_id)).all()

    board.jobs = [gh_job(1)]
    _, run = run_once(session, source_id, board)
    assert run.deactivated == 0 and listings(session)["2"].missed_snapshots == 1
    _, run = run_once(session, source_id, board)
    assert run.deactivated == 1
    assert listings(session)["2"].status == "inactive"
    assert session.get(Job, job_id).status == "closed"

    board.jobs = [gh_job(1), gh_job(2, "Backend Engineer")]
    _, run = run_once(session, source_id, board)
    assert run.reactivated == 1 and run.created == 0
    assert listings(session)["2"].status == "active"
    assert listings(session)["2"].job_id == job_id
    assert session.get(Job, job_id).status == "active"
    decisions_after = session.scalars(select(JobMatch).where(JobMatch.job_id == job_id)).all()
    assert {d.id for d in decisions_before} <= {d.id for d in decisions_after}


def test_job_stays_active_while_another_source_lists_it(session: Session) -> None:
    from leo.importer import import_posting, load_fixture
    from leo.models import Job, JobSource
    from tests.conftest import FIXTURES

    run_demo()
    base = load_fixture(FIXTURES / "postings/e01_poland_only.json")[0]
    a = base.model_copy(update={"requisition_id": "REQ-9"})
    b = base.model_copy(
        update={
            "company_source_id": "board-two",
            "external_job_id": "X-1",
            "source_url": "https://example.invalid/b/1",
            "requisition_id": "REQ-9",
        }
    )
    with session.begin():
        import_posting(session, a)
        merged = import_posting(session, b)
    assert merged.merged_by == "requisition_id"
    with session.begin():
        closed = import_posting(session, b.model_copy(update={"status": "closed"}))
    job = session.get(Job, uuid.UUID(closed.job_id))
    statuses = sorted(
        s.status for s in session.scalars(select(JobSource).where(JobSource.job_id == job.id))
    )
    assert statuses == ["active", "closed"]
    assert job.status == "active"
    session.commit()
    with session.begin():
        import_posting(session, a.model_copy(update={"status": "closed"}))
    session.refresh(job)
    assert job.status == "closed"


# ---------------------------------------------------------------- deduplication


def test_identical_titles_with_different_requisitions_stay_separate(
    session: Session, source_id: uuid.UUID, board: Board
) -> None:
    from leo.models import Job, JobDuplicateCandidate

    board.jobs = [gh_job(1, requisition_id="REQ-1"), gh_job(2, requisition_id="REQ-2")]
    run_once(session, source_id, board)
    jobs = session.scalars(select(Job).where(Job.title == "Senior Python Engineer")).all()
    assert len(jobs) == 2
    flags = session.scalars(select(JobDuplicateCandidate)).all()
    assert len(flags) == 1 and flags[0].status == "open"
    assert "different identifiers" in flags[0].reason


def test_same_requisition_on_two_boards_is_one_opening_with_provenance(
    session: Session, source_id: uuid.UUID, board: Board
) -> None:
    from leo.models import CompanySource, Job, JobSource

    board.jobs = [gh_job(1, requisition_id="REQ-7")]
    run_once(session, source_id, board)
    company_id = session.get(CompanySource, source_id).company_id
    second = CompanySource(
        company_id=company_id, provider="greenhouse", board_identifier="synthetic-gh-eu"
    )
    session.add(second)
    session.commit()
    run_once(session, second.id, board)
    jobs = session.scalars(select(Job).where(Job.requisition_id == "REQ-7")).all()
    assert len(jobs) == 1
    sources = session.scalars(select(JobSource).where(JobSource.job_id == jobs[0].id)).all()
    assert {s.company_source_id for s in sources} == {source_id, second.id}


def test_generic_careers_url_never_merges(session: Session) -> None:
    from leo.importer import import_posting, load_fixture
    from leo.models import Company, Job
    from tests.conftest import FIXTURES

    run_demo()
    company = session.scalars(select(Company)).one()
    company.careers_url = "https://example.invalid/careers"
    session.commit()
    base = load_fixture(FIXTURES / "postings/e01_poland_only.json")[0]
    with session.begin():
        for n, title in ((1, "Data Engineer"), (2, "Frontend Engineer")):
            import_posting(
                session,
                base.model_copy(
                    update={
                        "external_job_id": f"G-{n}",
                        "title": title,
                        "source_url": f"https://example.invalid/jobs/G-{n}",
                        "apply_url": "https://example.invalid/careers/?utm_source=x",
                    }
                ),
            )
    titles = sorted(j.title for j in session.scalars(select(Job)))
    assert titles == ["Data Engineer", "Frontend Engineer", "Senior Backend Engineer"]


def test_missing_posting_id_uses_stable_canonical_url_key() -> None:
    from leo.importer import NormalizedPosting

    def make(url: str) -> NormalizedPosting:
        return NormalizedPosting.model_validate(
            {
                "company": "C",
                "company_source_id": "b",
                "title": "T",
                "source_url": url,
                "apply_url": url,
                "discovered_at": "2026-12-22T00:00:00Z",
            }
        )

    a = make("https://jobs.example.com/role/42?utm_source=x&team=core")
    b = make("https://JOBS.example.com/role/42/?team=core&gclid=abc")
    c = make("https://jobs.example.com/role/42?team=data")
    assert a.external_job_id == b.external_job_id != c.external_job_id
    assert a.external_job_id.startswith("url:")


# ---------------------------------------------------------------- scheduling and API


def test_schedule_due_queues_each_source_once(session: Session, source_id: uuid.UUID) -> None:
    from leo.models import CompanySource, utcnow
    from leo.runs import INTERVALS, schedule_due

    now = utcnow()
    first = schedule_due(session, now)
    session.commit()
    assert len(first) >= 1
    source = session.get(CompanySource, source_id)
    assert source.next_run_at == now + INTERVALS["high"]
    assert schedule_due(session, now + timedelta(minutes=1)) == []


def test_daily_maintenance_fails_stuck_runs(session: Session, source_id: uuid.UUID) -> None:
    from leo.models import CollectionRun, utcnow
    from leo.runs import daily_maintenance

    run = CollectionRun(
        company_source_id=source_id,
        trigger="schedule",
        status="running",
        started_at=utcnow() - timedelta(hours=3),
        warnings=[],
    )
    session.add(run)
    session.commit()
    assert daily_maintenance(session)["stuck_runs_failed"] == 1
    assert run.status == "failed" and "interrupted" in run.error_summary


@pytest.fixture
def client(source_id: uuid.UUID, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    import leo.api_employers as routes
    from leo.api import app

    self_sent: list[uuid.UUID] = []
    monkeypatch.setattr(routes, "dispatch", self_sent.append)
    with TestClient(app) as c:
        c.sent = self_sent  # type: ignore[attr-defined]
        yield c


def login(client: TestClient, email: str) -> dict[str, str]:
    r = client.post("/api/v1/auth/login", json={"email": email, "password": DEMO_PASSWORD})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_run_api_enqueues_once_and_reports(client: TestClient, source_id: uuid.UUID) -> None:
    h = login(client, "lead@example.test")
    first = client.post(f"/api/v1/sources/{source_id}/runs", headers=h)
    assert first.status_code == 202 and first.json()["status"] == "queued"
    replay = client.post(f"/api/v1/sources/{source_id}/runs", headers=h)
    assert replay.json()["id"] == first.json()["id"]
    assert client.sent == [uuid.UUID(first.json()["id"])]  # type: ignore[attr-defined]
    got = client.get(f"/api/v1/runs/{first.json()['id']}", headers=h).json()
    assert got["provider"] == "greenhouse" and got["records_seen"] == 0
    listed = client.get(f"/api/v1/sources/{source_id}/runs", headers=h).json()
    assert [r["id"] for r in listed] == [first.json()["id"]]


def test_run_api_requires_admin_and_reports_queue_outage(
    client: TestClient, source_id: uuid.UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    import leo.api_employers as routes

    member = login(client, "ro.recruiter@example.test")
    assert client.post(f"/api/v1/sources/{source_id}/runs", headers=member).status_code == 403

    def broken(run_id: uuid.UUID) -> None:
        raise ConnectionError("redis down")

    monkeypatch.setattr(routes, "dispatch", broken)
    admin = login(client, "lead@example.test")
    r = client.post(f"/api/v1/sources/{source_id}/runs", headers=admin)
    assert r.status_code == 503
    runs = client.get(f"/api/v1/sources/{source_id}/runs", headers=admin).json()
    assert runs[0]["status"] == "failed" and "queue unavailable" in runs[0]["error_summary"]
