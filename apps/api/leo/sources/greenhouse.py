"""Greenhouse Job Board API adapter.

Endpoint: GET https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs?content=true
Public, no authentication, no documented pagination. See docs/sources.md.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from leo.sources.base import AdapterResult, FetchError, JsonFetcher, SourceRef
from leo.sources.common import as_dict, build_posting, parse_iso, text_or_none
from leo.sources.text import html_to_text


class GreenhouseAdapter:
    provider = "greenhouse"
    allowed_hosts = frozenset({"boards-api.greenhouse.io"})

    def board_url(self, source: SourceRef) -> str:
        return f"https://boards-api.greenhouse.io/v1/boards/{source.board}/jobs"

    def fetch(
        self, source: SourceRef, fetcher: JsonFetcher, now: datetime, cursor: str | None = None
    ) -> AdapterResult:
        payload = fetcher.get_json(self.board_url(source), params={"content": "true"})
        return self.parse(payload, source, now)

    def parse(self, payload: Any, source: SourceRef, now: datetime) -> AdapterResult:
        if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
            raise FetchError("invalid", "Greenhouse response has no jobs list")
        warnings: list[str] = []
        postings = []
        for job in payload["jobs"]:
            if not isinstance(job, dict):
                warnings.append("skipped a job entry that is not an object")
                continue
            location = as_dict(job.get("location"))
            url = job.get("absolute_url")
            posting = build_posting(
                source,
                now,
                {
                    "external_job_id": str(job.get("id", "")),
                    "title": job.get("title"),
                    "description": html_to_text(job.get("content"), escaped=True),
                    "source_url": url,
                    "apply_url": url,
                    "location_text": text_or_none(location.get("name"), 500),
                    "requisition_id": text_or_none(job.get("requisition_id"), 200),
                    "published_at": parse_iso(job.get("first_published")),
                },
                warnings,
            )
            if posting:
                postings.append(posting)
        complete = True
        total = (
            payload.get("meta", {}).get("total") if isinstance(payload.get("meta"), dict) else None
        )
        if isinstance(total, int) and total > len(payload["jobs"]):
            complete = False
            warnings.append(f"board reports {total} jobs but returned {len(payload['jobs'])}")
        return AdapterResult(postings=postings, complete=complete, warnings=warnings)
