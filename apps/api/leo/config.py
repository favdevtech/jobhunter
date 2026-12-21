"""Settings read from the environment. Secrets never have committed defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class Settings:
    database_url: str
    secret_key: str
    session_ttl_seconds: int
    cookie_secure: bool


@lru_cache
def get_settings() -> Settings:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL is not set. Run `make setup` and check .env.")
    secret_key = os.environ.get("SECRET_KEY", "")
    if len(secret_key) < 32:
        raise RuntimeError("SECRET_KEY must be set to at least 32 characters.")
    return Settings(
        database_url=database_url,
        secret_key=secret_key,
        session_ttl_seconds=int(os.environ.get("SESSION_TTL_SECONDS", "43200")),
        cookie_secure=os.environ.get("COOKIE_SECURE", "false").lower() == "true",
    )
