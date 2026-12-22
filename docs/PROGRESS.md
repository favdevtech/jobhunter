# Progress

Newest task first. Each section follows the handoff template in the project guide.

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
