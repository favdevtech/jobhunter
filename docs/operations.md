# Operations

## Processes

| Process | Command | Purpose |
|---|---|---|
| PostgreSQL, Redis | `make up` | Durable data (PostgreSQL) and the work queue (Redis) |
| API | `make dev` (with the web app) | `/api/v1` |
| Worker + Beat | `make worker` | Executes collection runs; Beat queues due sources every minute and runs daily maintenance at 03:15 UTC |

All run state lives in PostgreSQL (`collection_runs`). Redis only carries run IDs, so losing
Redis loses no data: queued runs can be re-sent, and runs stuck in `running` for over two
hours are marked failed by daily maintenance.

## Collection schedule

Each active source has `next_run_at`. Intervals by employer priority (guide defaults):

| Priority | Interval |
|---|---|
| high | 20 minutes |
| standard | 90 minutes |
| low | 12 hours |

After consecutive failed runs the interval doubles, up to 8x. Respect any stricter limit a
provider states; lower a priority in the workbook to slow a source down.

## Runs, locks and retries

- One run per source at a time: an open run (queued, running, retrying) is reused, and the
  source row is locked while a run imports. A concurrent attempt ends as `skipped`.
- Temporary errors (timeouts, network/DNS errors, 429, 5xx) retry up to 4 attempts with
  backoff 30 s, 60 s, 120 s (max 15 min). A provider's `Retry-After` is never undercut (capped
  at 1 hour). 404 and other client errors fail at once.
- Each run records started/finished times, status, records seen, created, updated, unchanged,
  rejected, deactivated, reactivated and an error summary (`GET /api/v1/runs/{id}`).

## Listing lifecycle

- A listing that two consecutive **complete, successful** snapshots omit becomes inactive.
  Failed and partial snapshots never change listing status.
- An explicit closure on the employer's board (`status: closed`) closes the listing at once.
- An opening stays active while any of its listings is active.
- A listing that reappears is restored on the same opening, keeping its decisions and history.

## Deduplication

1. Same source and provider posting ID (or, without one, the canonical listing URL with
   tracking parameters removed).
2. Otherwise the same employer's opening with the same requisition ID, or the same specific
   application URL. A generic careers page URL never matches.
3. Same employer and same title but different identifiers: kept separate and recorded in
   `job_duplicate_candidates` for review.

## Disabling collection

- Stop scheduling: stop the Beat process (`make worker` runs both; run only
  `celery -A leo.worker worker` to keep manual runs but stop the schedule).
- Stop one source: set `company_sources.is_active = false`.
- Stop all collection: stop the worker. Queued runs wait in Redis; their state stays `queued`.

## Migrations

`cd apps/api && uv run alembic upgrade head` to upgrade, `uv run alembic downgrade -1` to roll
back one step. Every migration so far is additive and has a downgrade.
