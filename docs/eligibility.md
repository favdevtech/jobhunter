# Eligibility policy (rule version 3)

`apps/api/leo/eligibility.py` is a pure function: posting text and provider fields plus
candidate facts in, decision out. Same inputs, same result. Every decision stores the rule IDs,
the exact supporting quotes, the rule version, the candidate and job versions and a timestamp.

## Outcomes

1. **excluded** if any hard conflict or unmet mandatory condition is found.
2. Otherwise **review** if anything is unclear, conflicting or depends on an unknown fact.
3. Otherwise **eligible**: remote work is confirmed and the candidate's country is inside the
   stated location, and every other stated condition is satisfied.

Unknown is never treated as yes or no. A ranking score is accepted by the function and ignored.

## Rules

| Rule | Codes | Meaning |
|---|---|---|
| R-HYBRID-1 | HYBRID | "Hybrid" not negated or optional; or provider `workplace_type: hybrid` |
| R-ONSITE-1 | OFFICE_ATTENDANCE, ONSITE | "N days a week in the office"; mandatory on-site work; provider `onsite` |
| R-TRAVEL-1 | TRAVEL_REQUIRED | Travel with mandatory wording (mandatory, required, quarterly, 25%) and not negated |
| R-RELOC-1 | RELOCATION_REQUIRED | Relocation required (an offered relocation package is not a conflict) |
| R-INTERVIEW-1 | IN_PERSON_INTERVIEW | An interview that must be in person |
| R-RESIDENCY-1 | RESIDENCY_MATCH / MISMATCH, CONFLICTING_RESIDENCY | "Must reside in", "X residents only", "US residency required". A specific residency rule narrows a general remote label but never widens the listed locations: a candidate must be in both. If the listed locations and the residency requirement do not overlap, the posting goes to review (CONFLICTING_LOCATION). Every country in a list counts ("Israel, Poland, Romania or the UK"). Pay and benefits sentences ("the salary range is for residents of the EU") are not residency rules. Different requirements in separate sentences go to review |
| R-SCOPE-1 | LOCATION_MATCH / MISMATCH, CONFLICTING_LOCATION, LOCATION_UNKNOWN | Remote scope such as "Remote across Europe", "EMEA remote", "Remote - Poland" (location line). Regions: EU, EEA, Europe, CEE, EMEA, North America, worldwide. Sentences that describe the team ("our team is distributed across EMEA and APAC") are not a hiring scope |
| R-EXCEPT-1 | COUNTRY_EXCLUDED | "except Poland", "excluding", "other than" |
| R-TBC-1 | HIRING_COUNTRIES_UNCONFIRMED | "Hiring countries to be confirmed" |
| R-WORKAUTH-1 | WORK_AUTHORIZATION_MATCH / UNVERIFIED | "Right to work in X", "UK work visa required". Satisfied only by the home country or verified work rights |
| R-B2B-1 | B2B_MATCH / UNAVAILABLE / UNKNOWN | A required B2B contract against the candidate's yes, no or unknown |
| R-TZ-1 | TIMEZONE_MATCH / MISMATCH / DST_DEPENDENT / UNCLEAR | "N hours overlap with US Eastern". Checked on four dates across the year (including the weeks when only the US or only the EU is on summer time) using the candidate's zone and 09:00–17:00 hours |
| R-REMOTE-1 | REMOTE_UNCONFIRMED | For remote-only candidates, the posting must say the role is remote |
| R-PARSE-1 | PARSE_FAILED | The posting has no readable text |

Negation ("no travel required", "not hybrid") and optional wording ("optional", "welcome to",
"if you wish", "invitation") are resolved per sentence. Text that tries to instruct the system
is just text: it matches no rule.

## Inputs

- Posting: the location line from the provider, then the description, plus the provider's
  `workplace_type`. Evidence quotes are exact substrings of that text, or `workplace_type: …`.
- Candidate: country of residence, optional time zone (defaults by country), remote-only flag,
  B2B availability (yes, no, unknown) and verified work rights besides the home country.

## Recomputation

A new decision is written whenever the rule version, the candidate version or the job version
changes; the previous one is kept as history. Editing a candidate's facts bumps its version and
recomputes its decisions immediately. Rule version upgrades are applied by `make reevaluate` (immediately), by `make demo` and by
the worker's daily maintenance. Alerts whose decision is no longer eligible are hidden from
the Alerts page and are not sent; they stay in the database as history.

Rule version 3 (2026-12-22) fixed decisions found on live GitLab postings: a salary sentence
mentioning "residents of the EU" had made three-country roles (Israel, Poland, UK) eligible
for Romania; middle countries of long lists were dropped; team-description sentences widened
the location; South Korea and Saudi Arabia (KSA) were not recognised.

## Review queue

Current decisions of type review, on active jobs, form the queue (`GET /api/v1/reviews`). A
reviewer with access to the candidate resolves an item as eligible or excluded, quoting one or
more sentences from the posting (`POST /api/v1/reviews/{id}/resolve`). The machine decision is
kept; the disposition is stored on it and in `review_resolutions`. If the posting or profile
changes later, the new decision goes through the rules again. The ready queue
(`GET /api/v1/jobs?decision=eligible`) holds only active jobs that are eligible by rule or by
review.
