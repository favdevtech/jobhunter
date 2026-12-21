"""Integration fixtures: each test session runs against a fresh PostgreSQL database.

Set TEST_DATABASE_ADMIN_URL to a role that may create databases. The default matches the
compose.yaml development service.
"""

from __future__ import annotations

import os
import secrets
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

API_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = API_ROOT.parents[1]
FIXTURES = REPO_ROOT / "tests" / "fixtures"
DEMO_PASSWORD = "synthetic-demo-password"
TABLES = (
    "job_matches, job_sources, jobs, company_sources, companies, "
    "candidate_memberships, candidates, users"
)


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    from leo.db import normalize_url

    admin_url = normalize_url(
        os.environ.get("TEST_DATABASE_ADMIN_URL", "postgresql://leo:leo@localhost:5432/postgres")
    )
    name = f"leo_test_{secrets.token_hex(6)}"
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    url = make_url(admin_url).set(database=name).render_as_string(hide_password=False)

    os.environ["DATABASE_URL"] = url
    os.environ.setdefault("SECRET_KEY", secrets.token_urlsafe(48))
    from leo.config import get_settings
    from leo.db import get_engine, get_sessionmaker

    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()

    from alembic import command
    from alembic.config import Config

    cfg = Config(str(API_ROOT / "alembic.ini"))
    cfg.attributes["database_url"] = url
    command.upgrade(cfg, "head")
    try:
        yield url
    finally:
        get_engine().dispose()
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


@pytest.fixture
def clean_db(database_url: str) -> Iterator[None]:
    from leo.db import get_engine

    with get_engine().begin() as conn:
        conn.execute(text(f"TRUNCATE {TABLES} CASCADE"))
    yield


@pytest.fixture
def session(clean_db: None) -> Iterator[Session]:
    from leo.db import get_sessionmaker

    with get_sessionmaker()() as s:
        yield s


def run_demo() -> dict[str, int]:
    from leo.demo import DEFAULT_FIXTURE, DEFAULT_PROFILES, run

    return run(DEFAULT_FIXTURE, DEFAULT_PROFILES, DEMO_PASSWORD)
