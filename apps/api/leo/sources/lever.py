"""Lever Postings API adapter.

Endpoint: GET https://api.lever.co/v0/postings/{site}?mode=json&skip=N&limit=N
EU accounts use api.eu.lever.co. Public, no authentication. See docs/sources.md.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from leo.sources.base import AdapterResult, FetchError, JsonFetcher, SourceRef
from leo.sources.common import as_dict, build_posting, text_or_none
from leo.sources.text import html_to_text

PAGE_SIZE = 100
MAX_PAGES = 50
WORKPLACE = {"remote": "remote", "hybrid": "hybrid", "on-site": "onsite", "onsite": "onsite"}


class LeverAdapter:
    provider = "lever"
    allowed_hosts = frozenset({"api.lever.co", "api.eu.lever.co"})

    def _host(self, source: SourceRef) -> str:
        return "api.eu.lever.co" if source.config.get("region") == "eu" else "api.lever.co"

    def board_url(self, source: SourceRef) -> str:
        return f"https://{self._host(source)}/v0/postings/{source.board}"

    def fetch(
        self, source: SourceRef, fetcher: JsonFetcher, now: datetime, cursor: str | None = None
    ) -> AdapterResult:
        skip = int(cursor) if cursor and cursor.isdigit() else 0
        result = AdapterResult(postings=[], complete=False)
        for page in range(MAX_PAGES):
            try:
                payload = fetcher.get_json(
                    self.board_url(source),
                    params={"mode": "json", "skip": skip, "limit": PAGE_SIZE},
                )
            except FetchError as exc:
                if page == 0:
                    raise
                result.cursor = str(skip)
                result.warnings.append(f"stopped at offset {skip}: {exc}")
                return result
            if not isinstance(payload, list):
                if page == 0:
                    raise FetchError("invalid", "Lever response is not a list of postings")
                result.cursor = str(skip)
                result.warnings.append(f"invalid page at offset {skip}")
                return result
            result.postings.extend(self.parse_page(payload, source, now, result.warnings))
            if len(payload) < PAGE_SIZE:
                result.complete = True
                return result
            skip += PAGE_SIZE
        result.cursor = str(skip)
        result.warnings.append(f"stopped after {MAX_PAGES} pages")
        return result

    def parse_page(
        self, payload: list[Any], source: SourceRef, now: datetime, warnings: list[str]
    ) -> list[Any]:
        postings = []
        for item in payload:
            if not isinstance(item, dict):
                warnings.append("skipped a posting that is not an object")
                continue
            categories = as_dict(item.get("categories"))
            locations = [categories.get("location")]
            all_locations = categories.get("allLocations")
            if isinstance(all_locations, list):
                locations.extend(all_locations)
            location_text = "; ".join(
                dict.fromkeys(
                    loc.strip() for loc in locations if isinstance(loc, str) and loc.strip()
                )
            )
            sections = [item.get("descriptionPlain") or html_to_text(item.get("description"))]
            for block in item.get("lists") or []:
                if isinstance(block, dict):
                    sections.append(text_or_none(block.get("text")) or "")
                    sections.append(html_to_text(block.get("content")))
            sections.append(item.get("additionalPlain") or html_to_text(item.get("additional")))
            salary = item.get("salaryRange") if isinstance(item.get("salaryRange"), dict) else None
            posting = build_posting(
                source,
                now,
                {
                    "external_job_id": str(item.get("id", "")),
                    "title": item.get("text"),
                    "description": "\n".join(
                        s.strip() for s in sections if isinstance(s, str) and s.strip()
                    ),
                    "source_url": item.get("hostedUrl"),
                    "apply_url": item.get("applyUrl") or item.get("hostedUrl"),
                    "location_text": location_text[:500] or None,
                    "workplace_type": WORKPLACE.get(str(item.get("workplaceType", "")).lower()),
                    "employment_type": text_or_none(categories.get("commitment"), 40),
                    "salary": salary,
                },
                warnings,
            )
            if posting:
                postings.append(posting)
        return postings
