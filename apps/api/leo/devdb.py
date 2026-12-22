"""Small database helpers for local tooling.

    python -m leo.devdb e2e-url [name]   create the browser-test database if needed, print its URL
    python -m leo.devdb reevaluate       recompute decisions made by an older rule version

The browser tests use their own database (default leo_e2e) so they never add test employers
or jobs to the database the app uses.
"""

from __future__ import annotations

import os
import re
import sys

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from leo.db import normalize_url


def ensure_database(name: str) -> str:
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", name):
        raise SystemExit("database name: lowercase letters, digits and underscores only")
    base = make_url(normalize_url(os.environ["DATABASE_URL"]))
    if base.database == name:
        raise SystemExit("the browser-test database must differ from DATABASE_URL")
    admin_url = os.environ.get("TEST_DATABASE_ADMIN_URL") or base.set(
        database="postgres"
    ).render_as_string(hide_password=False)
    admin = create_engine(normalize_url(admin_url), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            found = conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name}
            ).scalar()
            if not found:
                conn.execute(text(f'CREATE DATABASE "{name}"'))
    finally:
        admin.dispose()
    # Plain libpq form, as in .env.
    url = make_url(admin_url).set(database=name, drivername="postgresql")
    return url.render_as_string(hide_password=False)


def reevaluate_all() -> int:
    from leo.alerts import generate_alerts
    from leo.db import get_sessionmaker
    from leo.importer import reevaluate

    with get_sessionmaker()() as session, session.begin():
        written = reevaluate(session)
        generate_alerts(session)
    return written


def main() -> None:
    args = sys.argv[1:]
    if args[:1] == ["e2e-url"]:
        print(ensure_database(args[1] if len(args) > 1 else "leo_e2e"))
    elif args[:1] == ["reevaluate"]:
        print(f"{reevaluate_all()} decisions recomputed")
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
