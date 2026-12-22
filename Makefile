# Leo Job Hunter task runner. Run `make help` for the list.
SHELL := /bin/bash
ifneq (,$(wildcard .env))
include .env
export
endif

API := apps/api
WEB := apps/web

.PHONY: help setup up migrate demo dev worker check collect e2e down

help:
	@grep -hE '^[a-z0-9]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-8s %s\n", $$1, $$2}'

setup: ## Check tools, create .env without overwriting secrets, install dependencies
	@command -v uv >/dev/null || { echo "uv is required: https://docs.astral.sh/uv/"; exit 1; }
	@command -v npm >/dev/null || { echo "Node.js 20+ and npm are required"; exit 1; }
	@command -v docker >/dev/null || echo "Note: docker not found. Point DATABASE_URL at your own PostgreSQL 16."
	@if [ ! -f .env ]; then \
		cp .env.example .env; \
		python3 -c "import secrets,re,pathlib; p=pathlib.Path('.env'); t=p.read_text(); \
t=t.replace('SECRET_KEY=replace-me','SECRET_KEY='+secrets.token_urlsafe(48)); \
t=t.replace('DEMO_PASSWORD=replace-me','DEMO_PASSWORD='+secrets.token_urlsafe(12)); p.write_text(t)"; \
		echo "Created .env with generated SECRET_KEY and DEMO_PASSWORD."; \
	else echo ".env exists; left unchanged."; fi
	cd $(API) && uv sync
	cd $(WEB) && npm ci
	@if [ -z "$$CHROME_PATH" ]; then cd $(WEB) && npx playwright install chromium; fi

up: ## Start PostgreSQL and Redis and wait until they are healthy
	docker compose up -d --wait db redis

migrate: ## Upgrade the development schema
	cd $(API) && uv run alembic upgrade head

demo: migrate ## Seed synthetic profiles and the D01 posting (idempotent)
	cd $(API) && uv run python -m leo.demo

dev: ## Run the API on :8000 and the web app on :3000
	@trap 'kill 0' EXIT; \
	(cd $(API) && uv run uvicorn leo.api:app --reload --host 127.0.0.1 --port 8000) & \
	(cd $(WEB) && npm run dev) & \
	wait

worker: ## Run the collection worker and the Beat scheduler
	@trap 'kill 0' EXIT; \
	(cd $(API) && uv run celery -A leo.worker worker --loglevel=info --concurrency=2) & \
	(cd $(API) && uv run celery -A leo.worker beat --loglevel=info --schedule=/tmp/leo-celerybeat) & \
	wait

check: ## Lint, type-check and run isolated automated tests
	cd $(API) && uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest -q
	cd $(WEB) && npx tsc --noEmit

collect: ## Collect one source now: make collect SOURCE=greenhouse/board (or ALL=1)
	cd $(API) && uv run python -m leo.collect $(if $(ALL),--all,--source $(SOURCE))

e2e: demo ## Browser smoke test against the seeded demo
	cd $(WEB) && npx playwright test

down: ## Stop services, keeping stored data
	docker compose stop
