# Leo Job Hunter

Finds fresh, fully remote software jobs and explains, per candidate, whether they can take
each one, quoting the original posting. Current state: task **D01** (one vacancy end to end).
See [docs/PROGRESS.md](docs/PROGRESS.md) for what is verified and what comes next.

Everything here runs locally on synthetic data. No AI key, real resume or external account is
needed. The `.invalid` and `.test` domains in fixtures are reserved and are never fetched.

## Layout

| Path | Contents |
|---|---|
| `apps/api/` | FastAPI service, SQLAlchemy models, Alembic migrations, eligibility rules, tests |
| `apps/web/` | Next.js + Tailwind dashboard and the Playwright smoke test |
| `tests/fixtures/` | Synthetic postings and profiles |
| `docs/` | Progress log and decisions |

## Requirements

Python 3.12+ with [uv](https://docs.astral.sh/uv/), Node.js 20+ with npm, and PostgreSQL 16
(Docker Compose provides one, or point `DATABASE_URL` at your own).

## Run the demo

```bash
make setup     # creates .env with a random SECRET_KEY and DEMO_PASSWORD, installs deps
make up        # starts PostgreSQL in Docker (skip if you use your own)
make demo      # migrates, seeds two synthetic profiles and the Poland-only posting
make dev       # API on http://127.0.0.1:8000, web on http://localhost:3000
```

Sign in at http://localhost:3000 with the `DEMO_PASSWORD` from `.env` as one of:

| User | Can see |
|---|---|
| `lead@example.test` | Both synthetic candidates (PL and RO) |
| `pl.recruiter@example.test` | Only the PL candidate |
| `ro.recruiter@example.test` | Only the RO candidate |

Switch the candidate to see the decision change: PL is eligible and RO is excluded, both with the
quote "Applicants must reside in Poland." API docs are at http://127.0.0.1:8000/api/v1/docs.

`make demo` is idempotent: running it again leaves one employer, one source listing, one
opening and two current decisions.

## Checks

```bash
make check     # ruff, mypy, pytest (fresh throwaway PostgreSQL database), tsc
make e2e       # seeds the demo, starts API and web, runs the Playwright smoke test
```

The integration tests create and drop their own database through `TEST_DATABASE_ADMIN_URL`, so
they never touch `leo_dev`. Browser tests use Playwright's Chromium, or an installed Chrome if
`CHROME_PATH` is set in `.env`.

## Day-to-day operations

```bash
make worker          # collection worker, scheduler and alert delivery
make alerts          # create and deliver alerts once (Telegram uses a test transport)
make backup          # pg_dump to backups/ with a row-count manifest
make restore-check   # restore the newest backup into a throwaway database and compare
make pilot           # pilot report: planned vs measured coverage ("pending" without live data)
```

See [docs/operations.md](docs/operations.md) for schedules, retries, alerts and backups.

## Stop and clean up

```bash
make down                  # stops PostgreSQL, keeps data
docker compose down -v     # also deletes the local database volume
```

Roll back the schema with `cd apps/api && uv run alembic downgrade base`.
