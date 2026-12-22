"""Helpers shared by provider adapters."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from leo.importer import NormalizedPosting
from leo.sources.base import SourceRef


def build_posting(
    source: SourceRef, now: datetime, fields: dict[str, Any], warnings: list[str]
) -> NormalizedPosting | None:
    """Validate one mapped job. Invalid jobs become a warning and are skipped."""
    data = {
        "company": source.company,
        "company_source_id": source.board,
        "provider": source.provider,
        "discovered_at": now,
        **fields,
    }
    try:
        return NormalizedPosting.model_validate(data)
    except ValidationError as exc:
        problems = ", ".join(
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()
        )
        warnings.append(f"skipped job {fields.get('external_job_id')!r}: {problems}")
        return None


def as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def text_or_none(value: Any, limit: int | None = None) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    return text[:limit] if limit else text


def parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
