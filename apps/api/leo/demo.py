"""Seed synthetic profiles and import the D01 fixture. Safe to run repeatedly.

Usage: python -m leo.demo [--fixture PATH] [--profiles PATH]
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from leo.alerts import generate_alerts
from leo.db import get_sessionmaker
from leo.importer import counts, import_posting, load_fixture, reevaluate
from leo.models import Candidate, CandidateMembership, Notification, User
from leo.security import hash_password, verify_password

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_FIXTURE = REPO_ROOT / "tests/fixtures/postings/e01_poland_only.json"
DEFAULT_PROFILES = REPO_ROOT / "tests/fixtures/profiles/demo_profiles.json"


def seed_profiles(session: Session, profiles: dict[str, Any], demo_password: str) -> None:
    by_slug: dict[str, Candidate] = {}
    for item in profiles["candidates"]:
        candidate = session.scalar(select(Candidate).where(Candidate.slug == item["slug"]))
        if candidate is None:
            candidate = Candidate(slug=item["slug"])
            session.add(candidate)
        changed = (
            candidate.display_name != item["display_name"]
            or candidate.country_code != item["country_code"]
            or candidate.remote_only != item["remote_only"]
        )
        if changed and candidate.version is not None:
            candidate.version += 1
        candidate.display_name = item["display_name"]
        candidate.country_code = item["country_code"]
        candidate.remote_only = item["remote_only"]
        session.flush()
        by_slug[candidate.slug] = candidate

    for item in profiles["users"]:
        user = session.scalar(select(User).where(User.email == item["email"]))
        if user is None:
            user = User(
                email=item["email"],
                display_name=item["display_name"],
                password_hash=hash_password(demo_password),
            )
            session.add(user)
        elif not verify_password(demo_password, user.password_hash):
            user.password_hash = hash_password(demo_password)
        user.is_admin = bool(item.get("is_admin", False))
        session.flush()
        wanted = {by_slug[slug].id for slug in item["candidates"]}
        existing = set(
            session.scalars(
                select(CandidateMembership.candidate_id).where(
                    CandidateMembership.user_id == user.id
                )
            )
        )
        for candidate_id in wanted - existing:
            session.add(CandidateMembership(user_id=user.id, candidate_id=candidate_id))
    session.flush()


def run(fixture: Path, profiles_path: Path, demo_password: str) -> dict[str, int]:
    profiles = json.loads(profiles_path.read_text(encoding="utf-8"))
    with get_sessionmaker()() as session, session.begin():
        seed_profiles(session, profiles, demo_password)
        for posting in load_fixture(fixture):
            import_posting(session, posting)
        reevaluate(session)
        return counts(session)


def seed_alerts() -> int:
    """Dashboard alerts for the synthetic posting, whatever its age, with actions cleared."""
    with get_sessionmaker()() as session, session.begin():
        demo_users = select(User.id).where(User.email.like("%@example.test"))
        session.execute(
            update(Notification)
            .where(Notification.user_id.in_(demo_users))
            .values(read_at=None, action=None, action_at=None)
        )
        return generate_alerts(session, window=None)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE)
    parser.add_argument("--profiles", type=Path, default=DEFAULT_PROFILES)
    args = parser.parse_args()
    demo_password = os.environ.get("DEMO_PASSWORD", "")
    if len(demo_password) < 8:
        raise SystemExit("Set DEMO_PASSWORD (8+ characters) in .env before seeding demo users.")
    result = run(args.fixture, args.profiles, demo_password)
    result["alerts_created"] = seed_alerts()
    print(json.dumps(result, sort_keys=True))
    web = os.environ.get("WEB_URL", "http://localhost:3000")
    print(f"Demo ready. Open {web} and sign in as lead@example.test with DEMO_PASSWORD.")


if __name__ == "__main__":
    main()
