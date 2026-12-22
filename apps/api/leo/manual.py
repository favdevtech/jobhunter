"""Manual job entry: a pasted description for a URL the user found themselves.

Nothing is fetched. The URL is validated as a public http(s) destination so it is safe to
show as a link and to fetch later if it becomes a configured source.
"""

from __future__ import annotations

import hashlib
from typing import Any

from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from leo.importer import ImportResult, NormalizedPosting, import_posting, normalize_company_name
from leo.models import utcnow
from leo.netsafety import Resolver, check_public_destination, system_resolver
from leo.urls import canonical_url


class ManualJobIn(BaseModel):
    company: str = Field(min_length=1, max_length=300)
    title: str = Field(min_length=1, max_length=300)
    url: str = Field(min_length=1, max_length=2000)
    apply_url: str | None = Field(default=None, max_length=2000)
    location_text: str | None = Field(default=None, max_length=500)
    description: str = Field(min_length=1, max_length=100_000)

    @field_validator("company", "title", "description")
    @classmethod
    def _strip(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value


def create_manual_job(
    session: Session, body: ManualJobIn, resolver: Resolver = system_resolver
) -> ImportResult:
    """Validate destinations, then import through the normal path. Raises UnsafeURLError."""
    check_public_destination(body.url, resolver)
    if body.apply_url:
        check_public_destination(body.apply_url, resolver)
    canonical = canonical_url(body.url)
    company_key = hashlib.sha256(normalize_company_name(body.company).encode()).hexdigest()[:16]
    data: dict[str, Any] = {
        "company": body.company,
        # One manual board per employer, so manual listings never cross employers.
        "company_source_id": f"manual-{company_key}",
        "provider": "manual",
        "external_job_id": "url:" + hashlib.sha256(canonical.encode()).hexdigest()[:32],
        "title": body.title,
        "description": body.description,
        "source_url": body.url,
        "apply_url": body.apply_url or body.url,
        "location_text": body.location_text,
        "discovered_at": utcnow(),
    }
    return import_posting(session, NormalizedPosting.model_validate(data))
