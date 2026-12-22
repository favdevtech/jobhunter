# Progress

Newest task first. Each section follows the handoff template in the project guide.

## V1 / Fix — Multi-location eligibility (rule version 3)

**Status:** verified (2026-12-22) on synthetic tests and by replaying the 230 live GitLab
Greenhouse postings (read-only) through the rules.

- Cause: "The base salary range ... is currently for residents of the EU" was read as a
  residency requirement, and residency overrode the listed locations, so roles listed for
  Israel, Poland and the UK became eligible for Romania (11 GitLab postings).
- Fixed: pay and benefits sentences are not residency rules; residency narrows but never widens
  the listed locations (disjoint means review); every country of a list counts; team
  descriptions are not a hiring scope; South Korea and KSA are recognised.
- Replay result for Romania: 0 eligible (none of GitLab's postings lists Romania), 20 review,
  210 excluded. Poland: 16 eligible, each listing Poland.
- Alerts whose decision is no longer eligible are hidden and never sent.
- `make e2e` now uses its own database (`leo_e2e`), so browser tests no longer add
  "E2E Review Co" or sample employers to `leo_dev`.
- New: `make reevaluate` recomputes old decisions at once and refreshes alerts.
- Checks: `make check` 196 passed; `make e2e` 11 passed on `leo_e2e`, `leo_dev` untouched.

## V1 / D06 — Alerts, backups and the pilot report

**Status:** verified (2026-12-22) on synthetic data. **Pilot: pending**, because no live source
has completed a successful run yet (this sandbox cannot reach provider hosts).

### What the user can now do

- See dashboard alerts for new eligible jobs (title, company, region, salary when known, age
  with its basis, and links) on the new **Alerts** page, with an unread count in the header.
- Mark an alert viewed (View opens the explorer filtered to it) or ignored. "Prepare
  (available in V2)" is shown but disabled; nothing is ever submitted on anyone's behalf.
- Turn dashboard alerts and Telegram on or off per user, with a Telegram chat id. Telegram uses
  a local **test transport** that records messages and sends nothing, unless the operator sets
  `TELEGRAM_TRANSPORT=live` and `TELEGRAM_BOT_TOKEN`.
- Alerts are created after each collection run, after a review is resolved as eligible, after a
  candidate profile edit, and every 2 minutes by the worker (`leo.alerts`), which also delivers
  pending Telegram alerts with retries (5 attempts, exponential backoff).
- Each alert is unique per recipient, candidate, job, event and channel (a database constraint),
  so retries, repeated runs and restarts never send twice. Disabling a channel or losing access
  to a candidate cancels anything still queued.
- `make backup` writes a `pg_dump` archive and a manifest (schema revision, row counts) to
  `backups/`; `make restore-check` restores the newest one into a throwaway database, compares
  it with the manifest, and drops it.
- Admins see a **Pilot** page (`GET /api/v1/pilot/report`, `make pilot`) with planned,
  configured and measured coverage kept apart, run success and failure, duplicate rate, stale
  links, reviewed decisions, time to discovery and resource use. It says **pending** until a
  live source completes a successful run in the window.

### Files changed and migrations added

- Migration `0006`: `notification_settings`, `notifications` (unique `uq_notifications_dedup`),
  `notification_deliveries` (delivery audit, test transport included).
- `apps/api/leo/alerts.py`, `api_alerts.py`, `backup.py`, `pilot.py`; hooks in `runs.py` and
  `api_reviews.py`; `worker.py` adds the `leo.alerts` Beat task; `demo.py` seeds demo alerts.
- Web: `app/alerts/page.tsx`, `app/pilot/page.tsx`, header unread badge and links.
- Tests: `tests/test_d06_integration.py` (17), `e2e/d06-alerts.spec.ts` (3).
- Makefile: `alerts`, `backup`, `restore-check`, `pilot`. `.env.example`: `TELEGRAM_TRANSPORT`,
  `TELEGRAM_BOT_TOKEN`, `PILOT_TARGET_EMPLOYERS`, `BACKUP_TOOL`. `.gitignore`: `backups/`.

### Commands run, exit results and test counts

| Command | Result |
|---|---|
| `make check` | exit 0. ruff, format, mypy strict clean; **pytest 187 passed**; `tsc` clean |
| `make e2e` (twice in a row) | exit 0 both times. **Playwright 11 passed** |
| `alembic upgrade head`, `downgrade 0005`, `upgrade head`, `alembic check` | all succeeded, no drift |
| `python -m leo.backup dump` then `restore-check` on the dev database | `"ok": true`, revision 0006, no mismatches |
| `make alerts`, `make pilot` | ran; pilot reports `pending` with planned 100, measured 0 |

### Fixture coverage versus live verification

- Fixture and test transport only. **No Telegram message was sent** and no bot token was used.
  The Telegram request shape is tested against `httpx.MockTransport`.
- Done-when coverage: two generation passes and a worker retry produce one alert per intended
  recipient (PL recruiter and lead, not the RO recruiter); a failed then successful delivery
  sends exactly once; disabled dashboard or Telegram channels send nothing; a backup restores
  into an isolated database that is then dropped; the pilot report keeps planned, configured
  and measured coverage apart and is `pending` without a successful live run.
- Backup used local `pg_dump` 16. The Docker fallback (`docker compose exec db pg_dump`) was
  not run here because there is no Docker daemon.

### Known limitations and unresolved decisions

- Telegram buttons must be public https links, so the "View" button is left out while
  `WEB_URL` is localhost; "Open posting" is always included.
- Alerts cover only "new eligible job" events in the last 7 days. There is no digest or quiet
  hours yet.
- The pilot cannot be measured from this sandbox. Run it on a machine with internet access:
  `make worker` for a few days, then `make pilot`.
- Backups are local files; copying them off the machine is up to the operator.

### How to start, reproduce and roll back

`make demo && make dev`, sign in as `pl.recruiter@example.test`, open Alerts. `make backup &&
make restore-check`. `make pilot`. Roll back with `cd apps/api && uv run alembic downgrade 0005`.

### Next task and its first concrete action

V1 is complete on synthetic data. Run the pilot against live boards: import the employer
workbook on a machine with internet access, start `make worker`, and after a few days run
`make pilot` to replace "pending" with measured coverage. Then start V2.

## V1 / D05 — Make daily discovery usable

**Status:** verified (2026-12-22) on synthetic data.

### What the user can now do

- The Jobs page is now a Job Explorer: views for all, new (last 7 days), eligible, needs
  review and excluded jobs, with a total count and "Load more" paging that never repeats or
  skips a job.
- Filters: search (title, employer, description), country, employer, technology, posted within
  N days, salary stated or not, minimum salary, seniority, contract and source (employer board
  or manual). The URL keeps the view and filters, so a filtered list can be bookmarked.
- Publication and discovery dates are shown separately. A job with no publication date stays
  visible through its discovery date. Missing salaries and dates show as unknown, never guessed.
- "Export to Excel" downloads exactly the filtered list (employer, position, candidate,
  eligibility, reason, evidence, direct URL, source, published, discovered) plus a Filters
  sheet. Every cell is written as text, so formulas in job data never run.
- The Employers page shows source health: failing, retrying, partial, never run or healthy,
  with the last error, last success, next run and last run counts.
- Keyboard: arrow keys switch views; j/k or the arrow keys move between jobs; a skip link jumps
  to the results; loading, empty and failed states are announced.

### Files changed and migrations added

- Migration `0005`: `jobs.countries` and `jobs.seniority` (derived at import; older rows are
  filled by `make demo` or daily maintenance).
- `leo/explorer.py` (shared filtered query, count, cursor paging, XLSX export),
  `GET /api/v1/jobs` (views, filters, `total`), `GET /api/v1/exports/jobs.xlsx`,
  `GET /api/v1/sources/health`; `remote_countries` and `seniority_from_title` in
  `leo/eligibility.py`.
- Web: `app/page.tsx` rewritten as the Job Explorer; source health on `app/employers/page.tsx`.

### Commands run, exit results and test counts

| Command | Result |
|---|---|
| `make check` | exit 0. ruff, mypy strict (32 files), tsc clean. **pytest 170 passed** |
| `make e2e` | exit 0, run twice on the same database. **Playwright 8 passed** |
| `alembic upgrade head`, `downgrade 0004`, `upgrade head` | all succeeded |

### Fixture coverage versus live verification

Tests: eligible list, API total and exported rows agree for both profiles (paging two at a
time); export header, formula-like employer and title stored as text and no formula elements
in the sheet XML; missing dates and salary not invented; a job without a publication date
visible through its discovery date while a 100-day-old job is hidden; all views; fifteen
filter cases; employer filter; empty results (list and export); export authorization (other
candidate 404, no session 401); invalid parameters rejected; a failed source reported as
failing with its jobs still listed. Browser: eligible view count, export link carrying the
filters and its row count, file download name, search in the URL, keyboard navigation, empty
state, source health table.

### Known limitations and unresolved decisions

- Country filtering uses countries named in the posting's remote scope or residency rule
  (worldwide matches every country); postings that name no place do not match a country filter.
- Seniority comes from the job title only.
- Minimum salary compares numeric `min`/`max` fields without currency conversion; Ashby's text
  summaries are shown but not compared.
- Export is capped at 10,000 rows.

### How to start, reproduce and roll back

`make demo && make dev`, open Jobs. Roll back with `cd apps/api && uv run alembic downgrade 0004`.

### Next task and its first concrete action

D06 — add `notifications` and per-channel recipient settings, then the dashboard alert list
and a Telegram adapter that uses a test transport by default.

## V1 / D04 — Apply the complete eligibility policy

**Status:** verified (2026-12-22). All twelve section 5 cases pass for both synthetic profiles.

### What the user can now do

- Every job is judged by the full policy: hybrid, on-site, travel, relocation, in-person
  interviews, residency, remote scope and exceptions, work authorization, B2B, time-zone
  overlap across daylight saving changes, unclear and conflicting statements. See
  `docs/eligibility.md`.
- A Review page lists each candidate's unclear jobs with the reason. A reviewer ticks the
  sentences that support the call and marks the job eligible or excluded; the decision is
  recorded with the reviewer, quotes and note.
- The same page edits a candidate's eligibility facts (country, time zone, B2B, verified work
  rights). Saving recomputes that candidate's decisions at once and keeps the old ones.
- Administrators see possible duplicate openings and mark them as the same opening (merged,
  listings kept) or different.
- The ready list (`decision=eligible`) never includes review or excluded jobs.

### Files changed and migrations added

- Migration `0004`: candidate `timezone`, `b2b_available`, `work_authorizations`; decision
  `resolution`, `resolved_by`, `resolved_at`; `jobs.merged_into_id`; duplicate resolution
  columns; new `review_resolutions` table.
- `leo/eligibility.py` (rule version 2), `leo/geo.py` (countries, regions, default zones),
  `leo/reviews.py`, `leo/api_reviews.py`; importer passes provider fields and candidate facts,
  `reevaluate()` for version changes (run by `make demo` and daily maintenance).
- Web: `app/review/page.tsx`; jobs page shows the effective decision and "(reviewed)".
- `tests/fixtures/eligibility/section5_oracle.json`, `docs/eligibility.md`. Added `tzdata` so
  time zones work on Windows too.

### Commands run, exit results and test counts

| Command | Result |
|---|---|
| `make check` | exit 0. ruff, mypy strict (31 files), tsc clean. **pytest 143 passed** |
| `make e2e` | exit 0. **Playwright 5 passed** (adds resolving a review item in the browser) |
| `alembic upgrade head`, `downgrade 0003`, `upgrade head` | all succeeded |

### Fixture coverage versus live verification

Parameterized oracle E01–E12 for PL and RO, evidence checked as exact substrings. Extra cases:
unknown location, remote not confirmed, failed parsing, explicit visa requirement (home,
foreign, verified), B2B yes and no, optional office invitation, mandatory on-site, negated
hybrid with a relocation offer, a score of 96 with a hard exclusion, time-zone overlap that
holds all year, only in March, or never, custom working hours, provider workplace type,
location line plus description, lowercase "us", embedded instructions. Integration: stored
decisions for all 24 oracle pairs, ready queue, review resolution (quote check, access check,
single use, only review items), a changed posting returning to the queue, candidate edits
recomputing with history, rule version recomputation and duplicate merging. Everything runs on
synthetic text; no live postings were evaluated.

### Known limitations and unresolved decisions

- Rules are pattern-based English. Postings in other languages will mostly land in review.
- The candidate's working hours default to 09:00–17:00 local time; there is no field for them yet.
- Region membership (for example EMEA, CEE) is a fixed list in `leo/geo.py`.
- Excluded decisions cannot be overridden by a reviewer; only review items can be resolved.

### How to start, reproduce and roll back

`make demo && make dev`, then open Review. Roll back with
`cd apps/api && uv run alembic downgrade 0003` (decisions made by rule version 2 stay, and are
recomputed by version 1 code on the next import).

### Next task and its first concrete action

D05 — add the Job Explorer views (new, eligible, review, excluded) with filters and stable
pagination, then the XLSX export that uses the same query.

## V1 / D03 — Schedule, normalize and deduplicate

**Status:** verified (2026-12-22) on synthetic fixtures and a local Celery worker with Redis.

### What the user can now do

- Collection runs on a schedule (`make worker`: Celery worker plus Beat). High-priority
  employers are checked every 20 minutes, standard every 90, low every 12 hours.
- An administrator starts a run from the Employers page ("Run now") or
  `POST /api/v1/sources/{id}/runs` (202 with the run). `GET /api/v1/runs/{id}` shows status
  and counts.
- The same opening found on two boards, or found again later, stays one record with full
  provenance. Lookalike openings with different identifiers are flagged, not merged.
- Listings close only after two complete snapshots omit them, or when the employer marks them
  closed, and come back with their history if they reappear.

### Files changed and migrations added

- Migration `0003`: `collection_runs`, `job_duplicate_candidates`;
  `company_sources.next_run_at`, `consecutive_failures`; `job_sources.canonical_url`,
  `missed_snapshots`, `closed_at`.
- `leo/runs.py` (queueing, locking, retries, reconciliation, scheduling, maintenance),
  `leo/worker.py` (Celery app, Beat schedule), importer matching and lifecycle in
  `leo/importer.py`, run routes in `leo/api_employers.py`, DNS failures now temporary.
- Web: "Run now" and next run time on the Employers page.
- `compose.yaml` adds Redis; `make worker`; `docs/operations.md`.

### Commands run, exit results and test counts

| Command | Result |
|---|---|
| `make check` | exit 0. ruff, mypy strict (28 files), tsc clean. **pytest 111 passed** |
| `make e2e` | exit 0. **Playwright 4 passed** |
| Celery worker against local Redis, run dispatched from Python | task received and finished; the run row moved from queued to a final status |
| `alembic upgrade head`, `downgrade 0002`, `upgrade head` | all succeeded |

### Fixture coverage versus live verification

Tests cover: repeated and concurrent runs keeping one record (concurrent runs: one succeeds,
one is skipped), updated descriptions re-evaluating candidates, identical titles with
different requisitions kept separate and flagged, the same requisition on two boards merged
with both listings kept, generic careers URLs never merging, stable URL keys without posting
IDs, failed and partial snapshots closing nothing, two complete misses deactivating and
reappearance restoring, an opening staying active while another listing remains, explicit
closures, bounded retries respecting Retry-After, permanent errors failing at once, worker
re-enqueueing, scheduling once per due source, stuck-run maintenance and the run API
(202, reuse, admin only, 503 when the queue is down). Live provider runs: pending (see D02).

### Known limitations and unresolved decisions

- The two-snapshot inactivity rule is the guide's proposed default pending pilot data.
- Duplicate candidates are recorded but there is no review screen yet (D04 adds the review queue).
- Beat keeps its schedule file in `/tmp`; the schedule itself is fixed in code.

### How to start, reproduce and roll back

`make up && make demo`, then `make worker` in one terminal and `make dev` in another. Roll back
with `cd apps/api && uv run alembic downgrade 0002`.

### Next task and its first concrete action

D04 — turn `leo/eligibility.py` into the full section 5 policy and run all twelve oracle cases
as parameterized tests.

## V1 / D02 — Import employers and connect recruitment feeds

**Status:** verified (2026-12-22) on synthetic fixtures. Live provider access: **pending**
(the build sandbox cannot reach the provider hosts).

### What the user can now do

- An administrator uploads an employer workbook (.xlsx) on the Employers page, sees every row
  as valid, changed, duplicate or invalid with row numbers and reasons, then applies it in one
  transaction. Re-uploading the same workbook creates no duplicate boards.
- Collect a Greenhouse, Lever or Ashby board from the command line
  (`make collect SOURCE=greenhouse/acme` or `ALL=1`). Postings are normalized, stored and
  evaluated for every candidate.
- Add a job manually with a pasted description. The URL is validated, never fetched.
- Everyone signed in sees employers, their boards and each board's last success and last error.

### Files changed and migrations added

- Migration `0002`: `users.is_admin`; employer attributes on `companies` (careers_url,
  headquarters, industry, size, remote_policy, hiring_countries, b2b, priority);
  `company_sources.config`, `is_active`, `last_error`; posting fields on `jobs` (location_text,
  workplace_type, employment_type, requisition_id); new `company_import_previews` table.
- `leo/employers.py` workbook parsing, validation, preview and apply. `leo/api_employers.py`
  routes: `POST /companies/import`, `GET /companies/import/{id}`,
  `POST /companies/import/{id}/confirm`, `GET /companies`, `POST /jobs/manual`.
- `leo/sources/`: adapter contract (`base.py`), `SafeFetcher` (`http.py`), Greenhouse, Lever and
  Ashby adapters, HTML-to-text. `leo/netsafety.py` URL/IP checks, `leo/urls.py` canonical URLs,
  `leo/collection.py` source run service, `leo/collect.py` CLI, `leo/manual.py`.
- `leo/deps.py` (shared auth dependencies moved out of `api.py`).
- Web: `app/employers/page.tsx`, `components/AppHeader.tsx`, `lib/useMe.ts`.
- Fixtures: `tests/fixtures/providers/*.json`, `tests/fixtures/workbooks/employers_sample.xlsx`
  (+ `build_sample.py`). Docs: `docs/sources.md`.

### Commands run, exit results and test counts

| Command | Result |
|---|---|
| `make check` | exit 0. ruff, mypy strict (26 files), tsc clean. **pytest 91 passed** |
| `make e2e` | exit 0. **Playwright 4 passed** (D01 smoke + employer import, non-admin view) |
| `alembic upgrade head`, `downgrade 0001`, `upgrade head` | all succeeded |

### Fixture coverage versus live verification

| Provider | Fixture tests | Live |
|---|---|---|
| Greenhouse | valid listing, missing optional fields, invalid job skipped, empty board, 5xx, 404, timeout, 429 with Retry-After, invalid JSON, short board marked incomplete | pending |
| Lever | same set plus EU host, pagination stopping mid-way (partial with cursor) | pending |
| Ashby | same set plus unlisted jobs skipped, id derived from job URL | pending |

Fetcher safety tests: unconfigured host, redirect to metadata address, allowed host
resolving to a private address, same-host redirect allowed, and private, loopback,
link-local, CGNAT and IPv4-mapped addresses rejected.

### Known limitations and unresolved decisions

- Live collection is untested. Run `make collect` against a board you may collect and record
  the result in `docs/sources.md`.
- Collection is manual (CLI). Scheduling, run history, locking and retries are D03.
- Lever `createdAt` is not used as a publication date (not documented as one).
- Only administrators import employers or add manual jobs; `lead@example.test` is the demo admin.

### How to start, reproduce and roll back

`make demo && make dev`, sign in as `lead@example.test`, open Employers and upload
`tests/fixtures/workbooks/employers_sample.xlsx`. Roll back with
`cd apps/api && uv run alembic downgrade 0001`.

### Next task and its first concrete action

D03 — add `collection_runs`, a per-source lock and a Celery worker with Beat, then
`POST /sources/{id}/runs` returning 202.

## V1 / D01 — Demonstrate one vacancy end to end

**Status:** verified (2026-12-21), locally, against synthetic fixtures only.

### What the user can now do

- Sign in locally as a synthetic team member and see only the candidates they are a member of.
- Pick a candidate and see the job title, employer, direct application link, the decision
  (eligible / excluded / review), the exact quote from the posting and the reason.
- Switch candidates: the Poland-only posting (case E01) is eligible for the PL profile and
  excluded for the RO profile with reason `RESIDENCY_MISMATCH`.
- Run `make demo` repeatedly: always one employer, one source listing, one opening and two
  current decisions.
- A user without membership of a candidate gets 404 from the API (list and detail) and a
  "not available" message in the web view when opening that candidate's URL.

### Files changed and migrations added

New repository. Main pieces:

- `apps/api/leo/models.py`: users, candidates, candidate_memberships, companies,
  company_sources, jobs, job_sources, job_matches (one current decision per candidate and job,
  history kept, unique per input versions).
- `apps/api/migrations/versions/0001_d01_initial_schema.py`: initial migration (additive; has a
  downgrade).
- `apps/api/leo/eligibility.py`: pure deterministic country-of-residence rule, `rule_version` 1.
- `apps/api/leo/importer.py`: validated normalized-record importer with a per-source advisory
  lock, content-hash versioning and decision refresh.
- `apps/api/leo/api.py`: `/api/v1` health (live, ready), auth (login, logout, me),
  candidates, jobs list (cursor-paginated, candidate-scoped) and job detail with provenance.
- `apps/api/leo/security.py`: scrypt password hashes and HMAC-signed session tokens (bearer or
  httpOnly cookie).
- `apps/api/leo/demo.py`: idempotent seeding of synthetic profiles and the E01 fixture.
- `apps/web/`: Next.js 16 + Tailwind 4 login page and candidate dashboard; API is proxied
  through Next rewrites so the session cookie stays first-party.
- `tests/fixtures/`: `postings/e01_poland_only.json`, `profiles/demo_profiles.json`.
- Root: `Makefile`, `compose.yaml`, `.env.example`, `README.md`.

### Commands run, exit results and test counts

| Command | Result |
|---|---|
| `make setup` | exit 0 up to dependency install; `npx playwright install chromium` failed because this sandbox blocks `cdn.playwright.dev`. Used `CHROME_PATH=/usr/bin/google-chrome` instead. |
| `make check` | exit 0. ruff and ruff format clean, mypy strict clean (9 files), **pytest 21 passed** (8 unit, 13 integration on a fresh PostgreSQL 16 database), `tsc --noEmit` clean |
| `make e2e` | exit 0. **Playwright 2 passed** (Chrome for Testing 158) |
| `python -m leo.demo` twice | both print `{"companies": 1, "company_sources": 1, "current_decisions": 2, "job_sources": 1, "jobs": 1}` |
| `alembic upgrade head`, `downgrade base`, `upgrade head` on a scratch DB | all succeeded |

### Fixture coverage versus live verification

- Fixture only. No live source was contacted; there are no provider adapters yet (D02).
- Eligibility unit tests cover section 5 cases E01, E02 and E11, unknown location, evidence
  as exact substrings, lowercase "us", an embedded instruction, and determinism.
- Integration tests cover idempotent demo runs, PL eligible / RO excluded, a changed
  description creating a new current decision while keeping history, four concurrent imports
  of the same posting producing one record, URL validation, health endpoints, login failure,
  missing or forged session, profile switching, cross-profile denial (list and detail), cookie
  sessions and cursor pagination.

### Known limitations and unresolved decisions

- `make up` and `compose.yaml` were not run here: Docker has no daemon in this sandbox. Tests
  ran against a local PostgreSQL 16 with the same credentials as the compose service.
- The eligibility rule is the minimal D01 country rule. Hybrid, travel, relocation, in-person
  interviews, B2B and "except" clauses are D04; for example E03 and E05–E10, E12 are not yet
  decided correctly and are not in the test suite.
- The web uses plain Tailwind; shadcn/ui from the guide's defaults is not added yet.
- No Celery/Redis yet: D01 imports run synchronously from the demo command. Workers arrive
  with scheduled collection (D02/D03).
- Unauthorized candidate access returns 404 rather than 403 so candidate ids cannot be probed.
- Users are created only by the demo seeder; there is no user administration.

### How to start, reproduce and roll back

See README.md. In short: `make setup && make up && make demo && make dev`, then sign in at
http://localhost:3000 as `lead@example.test` with `DEMO_PASSWORD` from `.env`. Reproduce the
checks with `make check` and `make e2e`. Roll back the schema with
`cd apps/api && uv run alembic downgrade base`; delete local data with
`docker compose down -v`.

### Next task and its first concrete action

D02 — Import employers and connect recruitment feeds. First action: add an `openpyxl`
workbook parser with a preview endpoint (`POST /api/v1/companies/import`) that reports valid,
invalid, duplicate and changed rows with row numbers, tested against a synthetic workbook in
`tests/fixtures/workbooks/`.
