"""Ashby public job posting API adapter.

Endpoint: GET https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true
Public, no authentication, no documented pagination. See docs/sources.md.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from leo.sources.base import AdapterResult, FetchError, JsonFetcher, SourceRef
from leo.sources.common import as_dict, build_posting, parse_iso, text_or_none
from leo.sources.text import html_to_text

WORKPLACE = {"remote": "remote", "hybrid": "hybrid", "onsite": "onsite"}


class AshbyAdapter:
    provider = "ashby"
    allowed_hosts = frozenset({"api.ashbyhq.com"})

    def board_url(self, source: SourceRef) -> str:
        return f"https://api.ashbyhq.com/posting-api/job-board/{source.board}"

    def fetch(
        self, source: SourceRef, fetcher: JsonFetcher, now: datetime, cursor: str | None = None
    ) -> AdapterResult:
        payload = fetcher.get_json(self.board_url(source), params={"includeCompensation": "true"})
        return self.parse(payload, source, now)

    def parse(self, payload: Any, source: SourceRef, now: datetime) -> AdapterResult:
        if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
            raise FetchError("invalid", "Ashby response has no jobs list")
        warnings: list[str] = []
        postings = []
        unlisted = 0
        for job in payload["jobs"]:
            if not isinstance(job, dict):
                warnings.append("skipped a job entry that is not an object")
                continue
            if job.get("isListed") is False:
                unlisted += 1
                continue
            job_url = job.get("jobUrl")
            external_id = job.get("id")
            if not external_id and isinstance(job_url, str):
                external_id = urlsplit(job_url).path.rstrip("/").rsplit("/", 1)[-1]
            locations = [job.get("location")]
            for extra in job.get("secondaryLocations") or []:
                if isinstance(extra, dict):
                    locations.append(extra.get("location"))
            location_text = "; ".join(
                dict.fromkeys(
                    loc.strip() for loc in locations if isinstance(loc, str) and loc.strip()
                )
            )
            compensation = as_dict(job.get("compensation"))
            summary = text_or_none(compensation.get("compensationTierSummary"))
            posting = build_posting(
                source,
                now,
                {
                    "external_job_id": str(external_id or ""),
                    "title": job.get("title"),
                    "description": job.get("descriptionPlain")
                    or html_to_text(job.get("descriptionHtml")),
                    "source_url": job_url,
                    "apply_url": job.get("applyUrl") or job_url,
                    "location_text": location_text[:500] or None,
                    "workplace_type": WORKPLACE.get(str(job.get("workplaceType", "")).lower()),
                    "employment_type": text_or_none(job.get("employmentType"), 40),
                    "salary": {"summary": summary} if summary else None,
                    "published_at": parse_iso(job.get("publishedAt")),
                },
                warnings,
            )
            if posting:
                postings.append(posting)
        if unlisted:
            warnings.append(f"ignored {unlisted} unlisted job(s)")
        return AdapterResult(postings=postings, complete=True, warnings=warnings)
