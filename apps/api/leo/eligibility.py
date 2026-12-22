"""Deterministic eligibility policy (guide section 5), version 2.

`evaluate` is a pure function of the posting and the candidate facts. It reads the whole
posting sentence by sentence, resolves negation and optional wording, and decides:

* excluded - a confirmed hard conflict or an unmet mandatory condition
* review   - unclear or conflicting evidence, or a condition whose facts are unknown
* eligible - every applicable mandatory condition is satisfied

The posting is untrusted data. It is only matched against fixed patterns, so text inside it
cannot change rule behaviour. Every evidence quote is an exact substring of the posting text,
except provider fields, which are quoted as "<field>: <value>".
A model score never influences the decision.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time
from enum import StrEnum
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from leo.geo import (
    CASE_SENSITIVE_ALIASES,
    CASE_SENSITIVE_REGIONS,
    COUNTRY_ALIASES,
    COUNTRY_NAMES,
    REGION_ALIASES,
    country_name,
    default_timezone,
    place_codes,
)

RULE_VERSION = "3"

__all__ = [
    "COUNTRY_ALIASES",
    "COUNTRY_NAMES",
    "RULE_VERSION",
    "CandidateFacts",
    "Decision",
    "EligibilityResult",
    "PostingFacts",
    "evaluate",
    "evaluate_posting",
]


class Decision(StrEnum):
    ELIGIBLE = "eligible"
    EXCLUDED = "excluded"
    REVIEW = "review"


@dataclass(frozen=True)
class CandidateFacts:
    """Candidate inputs. None means unknown, which is never treated as yes or no."""

    candidate_id: str
    country_code: str
    remote_only: bool = True
    # Countries where work eligibility is verified. The home country is always included.
    work_authorizations: frozenset[str] = frozenset()
    b2b_available: bool | None = None
    timezone: str | None = None
    work_start: time = time(9, 0)
    work_end: time = time(17, 0)

    @property
    def authorized(self) -> frozenset[str]:
        return self.work_authorizations | {self.country_code}

    @property
    def zone(self) -> str:
        return self.timezone or default_timezone(self.country_code)


@dataclass(frozen=True)
class PostingFacts:
    text: str
    workplace_type: str | None = None  # remote | hybrid | onsite, from the provider


@dataclass(frozen=True)
class EligibilityResult:
    decision: Decision
    reason_codes: list[str]
    evidence: list[str]
    explanation: str
    rule_version: str = RULE_VERSION
    rule_ids: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- text patterns

_SENTENCE = re.compile(r"[^.!?\n]+[.!?]?")
_NEGATION = re.compile(
    r"\b(no|not|non|without|never|zero|isn't|is not|aren't|don't|doesn't)\b", re.I
)
_OPTIONAL = re.compile(
    r"\b(optional(?:ly)?|voluntary|if you (?:wish|want|like|prefer)|welcome to|are welcome|"
    r"invit(?:e|ed|ation)|can choose|may choose|not required|not mandatory|encouraged|"
    r"(?:office|offices) (?:is|are) available|available if)\b",
    re.I,
)
_MANDATORY = re.compile(
    r"\b(mandatory|required|requires?|must|expected|obligatory|need to|needs to|have to|"
    r"regular(?:ly)?|quarterly|monthly|weekly|frequent(?:ly)?|annual(?:ly)?|\d+\s?%)\b",
    re.I,
)
_REMOTE = re.compile(
    r"\b(fully[- ]remote|100% remote|remote|work from home|wfh|distributed)\b", re.I
)
_HYBRID = re.compile(r"\bhybrid\b", re.I)
_OFFICE_DAYS = re.compile(
    r"\b(\d+|one|two|three|four|five)\s+days?\s+(?:a|per|each|every)\s+week\s+(?:in|at)\s+"
    r"(?:the|our)\s+office\b",
    re.I,
)
_ONSITE = re.compile(
    r"\b(on[- ]?site|in[- ]office|office[- ]based|in the office|at our office|from our office)\b",
    re.I,
)
_TRAVEL = re.compile(r"\btravel(?:l?ing)?\b", re.I)
_RELOCATION = re.compile(r"\brelocat(?:e|ion|ing)\b", re.I)
_RELOCATION_OFFER = re.compile(r"\brelocation (?:assistance|support|package|bonus|budget)\b", re.I)
_INTERVIEW = re.compile(r"\binterviews?\b", re.I)
_IN_PERSON = re.compile(r"\b(in[- ]person|on[- ]?site|face[- ]to[- ]face|at our office)\b", re.I)
_B2B = re.compile(r"\b(b2b|contractor only|as a contractor|self-employed|own company)\b", re.I)
_TBC = re.compile(r"\b(to be confirmed|tbc|to be determined|tbd|pending confirmation)\b", re.I)
# Pay and benefits sentences ("the salary range is for residents of the EU") describe where a
# pay band applies, not who may be hired, so they never set a residency requirement.
_PAY_CONTEXT = re.compile(
    r"\b(salary|salaries|pay range|pay band|base pay|compensation|wage|bonus|equity|"
    r"incentive pay|benefits?)\b",
    re.I,
)
# "Our team is distributed across EMEA and APAC" describes colleagues, not where the hire may
# work, unless the same sentence also talks about hiring.
_TEAM_CONTEXT = re.compile(
    r"\b(team|teams|group|colleagues|engineers|customers|clients|offices)\b", re.I
)
_SPREAD = re.compile(r"\b(distributed|across|spread|around the (?:world|globe))\b", re.I)
_HIRING_CONTEXT = re.compile(
    r"\b(hire|hiring|candidates?|applicants?|open to|you can work|work from|based in|"
    r"located in|this role|this position)\b",
    re.I,
)
_LOCATION_WORDS = re.compile(r"\b(countr(?:y|ies)|location|locations|region|hiring)\b", re.I)
_WORK_AUTH = re.compile(
    r"\b(right to work|work(?:ing)? (?:permit|authori[sz]ation|visa)|authori[sz]ed to work|"
    r"visa sponsorship|eligible to work)\b",
    re.I,
)

_place_terms = sorted(set(COUNTRY_ALIASES) | set(REGION_ALIASES), key=len, reverse=True)
_PLACE = r"(?:the\s+)?(" + "|".join(re.escape(t) for t in _place_terms) + r")"
_PLACE_LIST = _PLACE + r"(?:\s*(?:,|/|\bor\b|\band\b)\s*" + _PLACE + r")*"
_PLACE_ANY = re.compile(r"\b" + _PLACE + r"\b", re.I)

_RESIDENCY = [
    re.compile(
        r"\b(?:must|required to|need to|needs to|should|have to)\s+(?:currently\s+)?"
        r"(?:reside|live|be based|be located|be resident)\s+(?:in|within)\s+" + _PLACE_LIST,
        re.I,
    ),
    re.compile(r"\b" + _PLACE + r"\s+(?:residency|residents?|based candidates)\b", re.I),
    re.compile(r"\bresidents?\s+of\s+" + _PLACE_LIST, re.I),
    re.compile(
        r"\bonly\s+(?:open|available)\s+to\s+(?:candidates|applicants|people|residents)\s+"
        r"(?:in|from|of|based in|located in)\s+" + _PLACE_LIST,
        re.I,
    ),
    re.compile(
        r"\b(?:currently\s+)?(?:residing|located|based)\s+in\s+"
        + _PLACE_LIST
        + r"\s+(?:is\s+)?(?:required|only)\b",
        re.I,
    ),
]
_EXCEPTION = re.compile(
    r"\b(?:except(?:\s+for|\s+in)?|excluding|other than|apart from|not available in|"
    r"not open to (?:candidates|applicants) (?:in|from))\s+" + _PLACE_LIST,
    re.I,
)
_AUTH_PLACE = re.compile(
    r"\b(?:right to work|work(?:ing)? (?:permit|authori[sz]ation|visa)|authori[sz]ed to work|"
    r"eligible to work)\s+(?:in|for)\s+" + _PLACE_LIST,
    re.I,
)
_AUTH_PLACE_PREFIX = re.compile(
    r"\b" + _PLACE + r"\s+(?:work(?:ing)? (?:permit|authori[sz]ation|visa)|right to work)\b", re.I
)
_TZ_OVERLAP = re.compile(
    r"\b(\d{1,2})\+?\s+hours?\s+(?:of\s+)?overlap\s+with\s+([A-Za-z/_ +\-0-9]+?)"
    r"(?:\s+(?:time|hours|business hours|working hours))?(?=[.,;)]|$)",
    re.I,
)
_TZ_NAMES = {
    "cet": "Europe/Berlin",
    "cest": "Europe/Berlin",
    "central european": "Europe/Berlin",
    "eet": "Europe/Bucharest",
    "eastern european": "Europe/Bucharest",
    "uk": "Europe/London",
    "gmt": "Europe/London",
    "london": "Europe/London",
    "utc": "UTC",
    "us eastern": "America/New_York",
    "eastern": "America/New_York",
    "est": "America/New_York",
    "et": "America/New_York",
    "edt": "America/New_York",
    "new york": "America/New_York",
    "us central": "America/Chicago",
    "central": "America/Chicago",
    "cst": "America/Chicago",
    "us pacific": "America/Los_Angeles",
    "pacific": "America/Los_Angeles",
    "pst": "America/Los_Angeles",
    "pt": "America/Los_Angeles",
}
# Dates spread over the year, including the weeks when only one of the US and the EU has
# switched to daylight saving time.
_TZ_REFERENCE_DATES = [
    date(2027, 1, 15),
    date(2027, 3, 20),
    date(2027, 7, 15),
    date(2027, 11, 3),
]


def _sentences(text: str) -> list[str]:
    return [m.group(0).strip() for m in _SENTENCE.finditer(text) if m.group(0).strip()]


def _codes(match: re.Match[str]) -> frozenset[str]:
    """All countries named in the place list of a match (case rules applied).

    A repeated regex group keeps only its last capture, so "Israel, Poland, Romania or the
    United Kingdom" would lose Poland and Romania. The list is rescanned instead, starting at
    the first place group so words before it ("reside in") are never read as places.
    """
    starts = [match.start(i) for i in range(1, (match.re.groups or 0) + 1) if match.start(i) >= 0]
    if not starts:
        return frozenset()
    span = match.string[min(starts) : match.end()]
    out: set[str] = set()
    for found in _PLACE_ANY.finditer(span):
        codes = place_codes(found.group(1))
        if codes:
            out |= codes
    return frozenset(out)


def _places_in(sentence: str) -> frozenset[str]:
    out: set[str] = set()
    for m in _PLACE_ANY.finditer(sentence):
        word = m.group(1)
        if word.lower() in CASE_SENSITIVE_ALIASES | CASE_SENSITIVE_REGIONS and not word.isupper():
            continue
        codes = place_codes(word)
        if codes:
            out |= codes
    return frozenset(out)


def _negated_near(sentence: str, keyword: re.Match[str], window: int = 4) -> bool:
    """True if a negation word appears within a few words of the keyword."""
    before = sentence[: keyword.start()].split()[-window:]
    after = sentence[keyword.end() :].split()[:window]
    return bool(_NEGATION.search(" ".join(before + after)))


def _strip_exceptions(sentence: str) -> str:
    return _EXCEPTION.sub(" ", sentence)


@dataclass
class _Finding:
    rule_id: str
    code: str
    outcome: Decision  # EXCLUDED, REVIEW or ELIGIBLE (a satisfied condition)
    evidence: str
    explanation: str


def _hard_conflicts(sentences: list[str], posting: PostingFacts) -> list[_Finding]:
    found: list[_Finding] = []
    for s in sentences:
        optional = bool(_OPTIONAL.search(s))
        if (m := _HYBRID.search(s)) and not _negated_near(s, m) and not optional:
            found.append(
                _Finding("R-HYBRID-1", "HYBRID", Decision.EXCLUDED, s, "The role is hybrid.")
            )
        elif (m := _OFFICE_DAYS.search(s)) and not optional:
            found.append(
                _Finding(
                    "R-ONSITE-1",
                    "OFFICE_ATTENDANCE",
                    Decision.EXCLUDED,
                    s,
                    "The role requires regular office attendance.",
                )
            )
        elif (m := _ONSITE.search(s)) and not optional and not _INTERVIEW.search(s):
            if _MANDATORY.search(s) and not _negated_near(s, m):
                found.append(
                    _Finding(
                        "R-ONSITE-1",
                        "ONSITE",
                        Decision.EXCLUDED,
                        s,
                        "The role requires on-site work.",
                    )
                )
        if (m := _TRAVEL.search(s)) and not _negated_near(s, m) and not optional:
            if _MANDATORY.search(s):
                found.append(
                    _Finding(
                        "R-TRAVEL-1",
                        "TRAVEL_REQUIRED",
                        Decision.EXCLUDED,
                        s,
                        "The role requires travel.",
                    )
                )
        if (m := _RELOCATION.search(s)) and not _negated_near(s, m) and not optional:
            if _MANDATORY.search(s) and not _RELOCATION_OFFER.search(s):
                found.append(
                    _Finding(
                        "R-RELOC-1",
                        "RELOCATION_REQUIRED",
                        Decision.EXCLUDED,
                        s,
                        "The role requires relocation.",
                    )
                )
        if _INTERVIEW.search(s) and (m := _IN_PERSON.search(s)) and not optional:
            if not _negated_near(s, m) and not re.search(
                r"\bor (?:remote|video|online)\b", s, re.I
            ):
                found.append(
                    _Finding(
                        "R-INTERVIEW-1",
                        "IN_PERSON_INTERVIEW",
                        Decision.EXCLUDED,
                        s,
                        "The hiring process requires an in-person interview.",
                    )
                )
    if posting.workplace_type in {"hybrid", "onsite"}:
        found.append(
            _Finding(
                "R-HYBRID-1" if posting.workplace_type == "hybrid" else "R-ONSITE-1",
                "HYBRID" if posting.workplace_type == "hybrid" else "ONSITE",
                Decision.EXCLUDED,
                f"workplace_type: {posting.workplace_type}",
                f"The provider lists the role as {posting.workplace_type}.",
            )
        )
    return found


def _describes_team(sentence: str) -> bool:
    return bool(
        _TEAM_CONTEXT.search(sentence)
        and _SPREAD.search(sentence)
        and not _HIRING_CONTEXT.search(sentence)
    )


def _remote_confirmed(sentences: list[str], posting: PostingFacts) -> str | None:
    if posting.workplace_type == "remote":
        return "workplace_type: remote"
    for s in sentences:
        m = _REMOTE.search(s)
        if m and not _negated_near(s, m, window=2):
            return s
    return None


def _location(sentences: list[str], candidate: CandidateFacts) -> list[_Finding]:
    home = candidate.country_code
    home_name = country_name(home)
    findings: list[_Finding] = []

    requirements: list[tuple[str, frozenset[str]]] = []
    scopes: list[tuple[str, frozenset[str]]] = []
    exceptions: list[tuple[str, frozenset[str]]] = []
    unconfirmed: list[str] = []

    for s in sentences:
        for m in _EXCEPTION.finditer(s):
            exceptions.append((s, _codes(m)))
        core = _strip_exceptions(s)
        req: set[str] = set()
        if not _PAY_CONTEXT.search(core):
            for pattern in _RESIDENCY:
                for m in pattern.finditer(core):
                    req |= _codes(m)
        if req:
            requirements.append((s, frozenset(req)))
            continue
        if _WORK_AUTH.search(s):
            continue  # work authorization is handled separately
        if _describes_team(core):
            continue
        if _REMOTE.search(core):
            places = _places_in(core)
            if places:
                scopes.append((s, places))
        if _TBC.search(s) and (_LOCATION_WORDS.search(s) or _places_in(s)):
            unconfirmed.append(s)

    for s, excluded in exceptions:
        if home in excluded:
            findings.append(
                _Finding(
                    "R-EXCEPT-1",
                    "COUNTRY_EXCLUDED",
                    Decision.EXCLUDED,
                    s,
                    f"The posting excludes {home_name}.",
                )
            )

    distinct = {codes for _, codes in requirements}
    if len(distinct) > 1:
        findings.append(
            _Finding(
                "R-RESIDENCY-1",
                "CONFLICTING_RESIDENCY",
                Decision.REVIEW,
                " | ".join(s for s, _ in requirements),
                "The posting gives conflicting residency requirements.",
            )
        )
        return findings
    if requirements:
        # A specific residency rule narrows any general remote label.
        required = next(iter(distinct))
        evidence = requirements[0][0]
        names = (
            " or ".join(country_name(c) for c in sorted(required))
            if len(required) <= 3
            else "the listed region"
        )
        listed = frozenset().union(*(codes for _, codes in scopes)) if scopes else None
        if listed is not None and WORLDWIDE not in listed and not (required & listed):
            # "Remote, Poland" but "must reside in Romania": the posting contradicts itself.
            findings.append(
                _Finding(
                    "R-RESIDENCY-1",
                    "CONFLICTING_LOCATION",
                    Decision.REVIEW,
                    f"{scopes[0][0]} | {evidence}",
                    "The listed locations and the residency requirement do not overlap.",
                )
            )
        elif home in required and listed is not None and home not in listed:
            # A residency rule narrows the listed locations; it never widens them.
            findings.append(
                _Finding(
                    "R-SCOPE-1",
                    "LOCATION_MISMATCH",
                    Decision.EXCLUDED,
                    scopes[0][0],
                    f"Remote work is limited to locations that do not include {home_name}.",
                )
            )
        elif home in required:
            findings.append(
                _Finding(
                    "R-RESIDENCY-1",
                    "RESIDENCY_MATCH",
                    Decision.ELIGIBLE,
                    evidence,
                    f"The candidate resides in {home_name}. "
                    f"The role requires residence in {names}.",
                )
            )
        else:
            findings.append(
                _Finding(
                    "R-RESIDENCY-1",
                    "RESIDENCY_MISMATCH",
                    Decision.EXCLUDED,
                    evidence,
                    f"The candidate resides in {home_name}. "
                    f"The role requires residence in {names}.",
                )
            )
        return findings

    if scopes:
        inside = [s for s, codes in scopes if home in codes]
        outside = [s for s, codes in scopes if home not in codes]
        if inside and outside:
            findings.append(
                _Finding(
                    "R-SCOPE-1",
                    "CONFLICTING_LOCATION",
                    Decision.REVIEW,
                    " | ".join(inside[:1] + outside[:1]),
                    "The posting names remote locations that disagree about "
                    "the candidate's country.",
                )
            )
        elif inside:
            findings.append(
                _Finding(
                    "R-SCOPE-1",
                    "LOCATION_MATCH",
                    Decision.ELIGIBLE,
                    inside[0],
                    f"Remote work is open in a region that includes {home_name}.",
                )
            )
        else:
            findings.append(
                _Finding(
                    "R-SCOPE-1",
                    "LOCATION_MISMATCH",
                    Decision.EXCLUDED,
                    outside[0],
                    f"Remote work is limited to locations that do not include {home_name}.",
                )
            )
        return findings

    if unconfirmed:
        findings.append(
            _Finding(
                "R-TBC-1",
                "HIRING_COUNTRIES_UNCONFIRMED",
                Decision.REVIEW,
                unconfirmed[0],
                "The hiring countries are not confirmed yet.",
            )
        )
    return findings


def _work_authorization(sentences: list[str], candidate: CandidateFacts) -> list[_Finding]:
    findings: list[_Finding] = []
    for s in sentences:
        required: set[str] = set()
        for m in _AUTH_PLACE.finditer(s):
            required |= _codes(m)
        for m in _AUTH_PLACE_PREFIX.finditer(s):
            required |= _codes(m)
        if not required:
            continue
        if candidate.authorized & required:
            findings.append(
                _Finding(
                    "R-WORKAUTH-1",
                    "WORK_AUTHORIZATION_MATCH",
                    Decision.ELIGIBLE,
                    s,
                    "The candidate has verified work eligibility there.",
                )
            )
        else:
            names = (
                " or ".join(country_name(c) for c in sorted(required))
                if len(required) <= 3
                else "the listed region"
            )
            findings.append(
                _Finding(
                    "R-WORKAUTH-1",
                    "WORK_AUTHORIZATION_UNVERIFIED",
                    Decision.REVIEW,
                    s,
                    f"The role needs work authorization in {names}, which is not verified.",
                )
            )
    return findings


def _b2b(sentences: list[str], candidate: CandidateFacts) -> list[_Finding]:
    for s in sentences:
        m = _B2B.search(s)
        if not m or _negated_near(s, m) or _OPTIONAL.search(s):
            continue
        if not (_MANDATORY.search(s) or re.search(r"\bonly\b", s, re.I)):
            continue
        if candidate.b2b_available is True:
            return [
                _Finding(
                    "R-B2B-1",
                    "B2B_MATCH",
                    Decision.ELIGIBLE,
                    s,
                    "The candidate can work on a B2B contract.",
                )
            ]
        if candidate.b2b_available is False:
            return [
                _Finding(
                    "R-B2B-1",
                    "B2B_UNAVAILABLE",
                    Decision.EXCLUDED,
                    s,
                    "The role requires a B2B contract, which the candidate does not take.",
                )
            ]
        return [
            _Finding(
                "R-B2B-1",
                "B2B_UNKNOWN",
                Decision.REVIEW,
                s,
                "The role requires a B2B contract; the candidate's availability is unknown.",
            )
        ]
    return []


def _overlap_hours(candidate: CandidateFacts, zone: str, day: date) -> float:
    cand_tz = ZoneInfo(candidate.zone)
    other = ZoneInfo(zone)
    c_start = datetime.combine(day, candidate.work_start, cand_tz)
    c_end = datetime.combine(day, candidate.work_end, cand_tz)
    o_start = datetime.combine(day, time(9, 0), other)
    o_end = datetime.combine(day, time(17, 0), other)
    seconds = (min(c_end, o_end) - max(c_start, o_start)).total_seconds()
    return max(0.0, seconds / 3600)


def _timezone(sentences: list[str], candidate: CandidateFacts) -> list[_Finding]:
    for s in sentences:
        m = _TZ_OVERLAP.search(s)
        if not m:
            continue
        hours = int(m.group(1))
        name = m.group(2).strip().lower()
        zone = _TZ_NAMES.get(name)
        if zone is None:
            offset = re.fullmatch(r"(?:utc|gmt)\s*([+-])\s*(\d{1,2})", name)
            if offset:
                sign = "-" if offset.group(1) == "+" else "+"  # Etc/GMT signs are inverted
                zone = f"Etc/GMT{sign}{int(offset.group(2))}"
        if zone is None:
            return [
                _Finding(
                    "R-TZ-1",
                    "TIMEZONE_UNCLEAR",
                    Decision.REVIEW,
                    s,
                    "The required time-zone overlap could not be interpreted.",
                )
            ]
        try:
            overlaps = [_overlap_hours(candidate, zone, d) for d in _TZ_REFERENCE_DATES]
        except ZoneInfoNotFoundError:
            return [
                _Finding(
                    "R-TZ-1",
                    "TIMEZONE_UNCLEAR",
                    Decision.REVIEW,
                    s,
                    "The candidate's time zone is not recognized.",
                )
            ]
        if min(overlaps) >= hours:
            return [
                _Finding(
                    "R-TZ-1",
                    "TIMEZONE_MATCH",
                    Decision.ELIGIBLE,
                    s,
                    f"Working hours overlap at least {hours} hours all year.",
                )
            ]
        if max(overlaps) < hours:
            return [
                _Finding(
                    "R-TZ-1",
                    "TIMEZONE_MISMATCH",
                    Decision.EXCLUDED,
                    s,
                    f"Working hours overlap at most {max(overlaps):g} of the "
                    f"{hours} required hours.",
                )
            ]
        return [
            _Finding(
                "R-TZ-1",
                "TIMEZONE_DST_DEPENDENT",
                Decision.REVIEW,
                s,
                f"The {hours}-hour overlap holds only part of the year because of "
                "daylight saving time changes.",
            )
        ]
    return []


def evaluate_posting(
    posting: PostingFacts, candidate: CandidateFacts, *, match_score: int | None = None
) -> EligibilityResult:
    """Decide eligibility. `match_score` is accepted and deliberately ignored."""
    del match_score  # a ranking score must never change the eligibility enum
    sentences = _sentences(posting.text)
    if not sentences and posting.workplace_type is None:
        return EligibilityResult(
            decision=Decision.REVIEW,
            reason_codes=["PARSE_FAILED"],
            evidence=[],
            explanation="The posting text is empty or could not be read.",
            rule_ids=["R-PARSE-1"],
        )

    findings = _hard_conflicts(sentences, posting)
    findings += _location(sentences, candidate)
    findings += _work_authorization(sentences, candidate)
    findings += _b2b(sentences, candidate)
    findings += _timezone(sentences, candidate)

    remote_evidence = _remote_confirmed(sentences, posting)
    if candidate.remote_only and remote_evidence is None:
        findings.append(
            _Finding(
                "R-REMOTE-1",
                "REMOTE_UNCONFIRMED",
                Decision.REVIEW,
                "",
                "The posting does not confirm that the role is remote.",
            )
        )
    if not any(
        f.code.startswith(("RESIDENCY", "LOCATION", "CONFLICTING", "COUNTRY", "HIRING"))
        for f in findings
    ):
        findings.append(
            _Finding(
                "R-SCOPE-1",
                "LOCATION_UNKNOWN",
                Decision.REVIEW,
                "",
                "The posting does not say where the role can be done.",
            )
        )

    excluded = [f for f in findings if f.outcome is Decision.EXCLUDED]
    review = [f for f in findings if f.outcome is Decision.REVIEW]
    if excluded:
        chosen, decision = excluded, Decision.EXCLUDED
    elif review:
        chosen, decision = review, Decision.REVIEW
    else:
        chosen = [f for f in findings if f.outcome is Decision.ELIGIBLE]
        decision = Decision.ELIGIBLE

    evidence: list[str] = []
    for f in chosen:
        for part in f.evidence.split(" | ") if f.evidence else []:
            if part and part not in evidence:
                evidence.append(part)
    return EligibilityResult(
        decision=decision,
        reason_codes=list(dict.fromkeys(f.code for f in chosen)),
        evidence=evidence,
        explanation=" ".join(dict.fromkeys(f.explanation for f in chosen)),
        rule_ids=list(dict.fromkeys(f.rule_id for f in chosen)),
    )


def evaluate(
    posting_text: str, candidate: CandidateFacts, *, match_score: int | None = None
) -> EligibilityResult:
    """Evaluate plain posting text (no provider fields)."""
    return evaluate_posting(PostingFacts(text=posting_text), candidate, match_score=match_score)


_SENIORITY = [
    ("intern", re.compile(r"\b(intern|internship|trainee)\b", re.I)),
    ("junior", re.compile(r"\b(junior|jr\.?|entry[- ]level|graduate)\b", re.I)),
    ("principal", re.compile(r"\b(principal|distinguished)\b", re.I)),
    ("staff", re.compile(r"\bstaff\b", re.I)),
    ("lead", re.compile(r"\b(lead|head of|tech lead|team lead|engineering manager)\b", re.I)),
    ("senior", re.compile(r"\b(senior|sr\.?)\b", re.I)),
    ("mid", re.compile(r"\b(mid|intermediate|regular)\b", re.I)),
]
WORLDWIDE = "WW"


def seniority_from_title(title: str) -> str | None:
    """A coarse seniority label from the job title, or None when the title gives none."""
    for label, pattern in _SENIORITY:
        if pattern.search(title):
            return label
    return None


def remote_countries(text: str) -> list[str]:
    """Countries where the posting says the remote work can be done, for filtering only.

    "WW" marks worldwide. Residency requirements and exceptions are applied. An empty list
    means the posting names no location.
    """
    from leo.geo import ALL_COUNTRIES

    found: set[str] = set()
    excluded: set[str] = set()
    residency: set[str] = set()
    for s in _sentences(text):
        for m in _EXCEPTION.finditer(s):
            excluded |= _codes(m)
        core = _strip_exceptions(s)
        for pattern in _RESIDENCY:
            for m in pattern.finditer(core):
                residency |= _codes(m)
        if _REMOTE.search(core):
            found |= _places_in(core)
    places = residency or found
    if places >= ALL_COUNTRIES and not excluded:
        return [WORLDWIDE]
    return sorted(places - excluded)
