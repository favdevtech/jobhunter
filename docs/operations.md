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

## Alerts

- The worker's `leo.alerts` task (every 2 minutes) creates missing alerts and delivers pending
  Telegram ones. `make alerts` runs it once.
- Telegram stays on the test transport unless `TELEGRAM_TRANSPORT=live` and
  `TELEGRAM_BOT_TOKEN` are set in `.env`. The token is never logged. Each user still has to
  enable Telegram and give a chat id on the Alerts page.
- To stop all external messages, set `TELEGRAM_TRANSPORT=test` and restart the worker. Pending
  Telegram alerts stay queued and are delivered to the test transport.
- `notification_deliveries` records every hand-off to a transport, successful or not.

## Backups

- `make backup` writes `backups/leo-<db>-<UTC time>.dump` and a `.json` manifest.
- `make restore-check` (or `FILE=backups/....dump`) restores into a new `leo_restore_*`
  database, compares the revision and every table's row count with the manifest, then drops it.
  It never touches the live database.
- `BACKUP_TOOL=auto` uses local `pg_dump` when its major version is at least the server's,
  otherwise `docker compose exec db`. On Windows with WSL, either install
  `postgresql-client-16` in Ubuntu or leave Docker Desktop running.
- To restore for real, stop the API and worker, then
  `pg_restore --clean --if-exists --no-owner -d leo_dev <file>`.

## Pilot report

`make pilot` (or the Pilot page, admins only) reports the last 7 days (`DAYS=14` to change).
Planned coverage comes from `PILOT_TARGET_EMPLOYERS` (default 100). "Measured" counts only
employers with a complete, successful live run in the window; until there is one, the report
says **pending**.

## Browser tests

`make e2e` creates and uses a separate `leo_e2e` database (`E2E_DB=` to change it), seeds the
demo there and runs Playwright against it. Your `leo_dev` data is never touched.
