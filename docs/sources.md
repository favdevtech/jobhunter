# Source permissions and provider notes

Each provider below is a public, unauthenticated job board API that employers publish for
listing their own openings. Collect only boards listed in the employer workbook, no more often than the
guide's suggested intervals, and stop if a provider asks you to. Live access was
**not** verified from the build sandbox (its network blocks these hosts); all adapter tests run
on synthetic fixtures in `tests/fixtures/providers/`.

| Provider | Endpoint used | Docs checked | Supported fields | Pagination | Limits |
|---|---|---|---|---|---|
| Greenhouse | `GET https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs?content=true` | [Job Board API](https://developers.greenhouse.io/job-board.html), checked 2026-12-22 | id, title, absolute_url, location.name, requisition_id, content (HTML, escaped), first_published (detail only) | None documented; `meta.total` compared with returned count | "May be rate limited"; no numbers published |
| Lever | `GET https://api.lever.co/v0/postings/{site}?mode=json&skip=N&limit=100` (EU: `api.eu.lever.co`) | [Lever postings API](https://github.com/lever/postings-api), via a [summary](https://dev.to/zsevic/integration-with-lever-public-jobs-api-2mnn), checked 2026-12-22 | id, text, hostedUrl, applyUrl, categories (location, allLocations, commitment), workplaceType, descriptionPlain, lists, additionalPlain, salaryRange | `skip` / `limit` | None published |
| Ashby | `GET https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true` | [Public job posting API](https://developers.ashbyhq.com/docs/public-job-posting-api), checked 2026-12-22 | id, title, location, secondaryLocations, workplaceType, employmentType, descriptionPlain/Html, publishedAt, jobUrl, applyUrl, isListed, compensation.compensationTierSummary | None documented | None published |

Mapping decisions

- Publication date: Greenhouse `first_published` and Ashby `publishedAt` are used. Lever's
  `createdAt` is not documented as a publication date, so it is left empty and the discovery
  date is shown instead. No date is ever invented.
- Ashby jobs with `isListed: false` are skipped (they are meant for direct links only).
- Lever EU boards are detected from a `jobs.eu.lever.co` careers URL in the workbook.
- A job that fails validation (missing title, invalid URL) becomes a warning; the rest of the
  board is still imported. A failed or partial fetch never closes listings.

Fetch safety

- Only the hosts named above are fetched (`SafeFetcher` allowlist). Every redirect hop is
  re-checked, and each host must resolve only to public addresses. Responses over 10 MB are
  rejected.
- Manual job entry never fetches: the URL is only validated (http/https, no credentials, no
  loopback, private, link-local or metadata destinations).

Last successful run per source is stored on `company_sources.last_success_at`, separate from
`last_attempt_at` and `last_error`, and shown on the Employers page.

Live verification checklist (to do on a machine with internet access, for a board you may
collect): import the board in a workbook, run `make collect SOURCE=provider/board`, and record
the date, record count and any warnings here.
