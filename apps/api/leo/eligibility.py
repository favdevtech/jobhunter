"""Deterministic eligibility rules.

D01 scope: a minimal country-of-residence rule. The full section 5 policy (hybrid,
travel, relocation, interviews, B2B, negation and exclusions) is task D04 and builds on
the same pure-function interface.

The posting text is untrusted data. Rules only match it against fixed patterns; nothing
in the text can change rule behaviour, and every evidence quote is an exact substring of
the original posting.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum

RULE_VERSION = "1"


class Decision(StrEnum):
    ELIGIBLE = "eligible"
    EXCLUDED = "excluded"
    REVIEW = "review"


# Country names and common aliases mapped to ISO 3166-1 alpha-2 codes.
COUNTRY_ALIASES: dict[str, str] = {
    "poland": "PL",
    "romania": "RO",
    "estonia": "EE",
    "bulgaria": "BG",
    "germany": "DE",
    "france": "FR",
    "spain": "ES",
    "portugal": "PT",
    "netherlands": "NL",
    "ukraine": "UA",
    "united kingdom": "GB",
    "uk": "GB",
    "united states": "US",
    "usa": "US",
    "us": "US",
    "canada": "CA",
}

COUNTRY_NAMES: dict[str, str] = {
    "PL": "Poland",
    "RO": "Romania",
    "EE": "Estonia",
    "BG": "Bulgaria",
    "DE": "Germany",
    "FR": "France",
    "ES": "Spain",
    "PT": "Portugal",
    "NL": "Netherlands",
    "UA": "Ukraine",
    "GB": "the United Kingdom",
    "US": "the United States",
    "CA": "Canada",
}

_COUNTRY = (
    "(" + "|".join(re.escape(name) for name in sorted(COUNTRY_ALIASES, key=len, reverse=True)) + ")"
)

# Each pattern captures one country that a sentence makes a residency requirement.
_RESIDENCY_PATTERNS = [
    re.compile(
        r"\b(?:must|required to|need to|should)\s+(?:reside|live|be based|be located)\s+in\s+"
        + _COUNTRY
        + r"\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b" + _COUNTRY + r"\s+(?:residency|residents?)\b", re.IGNORECASE),
    re.compile(r"\bresidents?\s+of\s+" + _COUNTRY + r"\b", re.IGNORECASE),
]

_ABBREVIATIONS = {"us", "usa", "uk"}

_SENTENCE = re.compile(r"[^.!?\n]+[.!?]?")


@dataclass(frozen=True)
class CandidateFacts:
    """The candidate inputs the D01 rule reads."""

    candidate_id: str
    country_code: str


@dataclass(frozen=True)
class EligibilityResult:
    decision: Decision
    reason_codes: list[str]
    evidence: list[str]
    explanation: str
    rule_version: str = RULE_VERSION
    rule_ids: list[str] = field(default_factory=list)


def _sentences(text: str) -> list[str]:
    return [m.group(0).strip() for m in _SENTENCE.finditer(text) if m.group(0).strip()]


def _residency_requirements(text: str) -> list[tuple[str, set[str]]]:
    """Return (exact sentence, required country codes) for each residency sentence."""
    found: list[tuple[str, set[str]]] = []
    for sentence in _sentences(text):
        codes: set[str] = set()
        for pattern in _RESIDENCY_PATTERNS:
            for match in pattern.finditer(sentence):
                name = match.group(1)
                # Abbreviations count only in capitals, so "join us" is not "US".
                if name.lower() in _ABBREVIATIONS and not name.isupper():
                    continue
                codes.add(COUNTRY_ALIASES[name.lower()])
        if codes:
            found.append((sentence, codes))
    return found


def _country_list(codes: set[str]) -> str:
    return " or ".join(COUNTRY_NAMES.get(c, c) for c in sorted(codes))


def evaluate(posting_text: str, candidate: CandidateFacts) -> EligibilityResult:
    """Decide eligibility for one candidate from the original posting text.

    Pure and deterministic: the same inputs always give the same result.
    """
    requirements = _residency_requirements(posting_text)
    home = COUNTRY_NAMES.get(candidate.country_code, candidate.country_code)

    if not requirements:
        return EligibilityResult(
            decision=Decision.REVIEW,
            reason_codes=["LOCATION_UNKNOWN"],
            evidence=[],
            explanation="The posting states no residency requirement that the rules can verify.",
            rule_ids=["R-COUNTRY-1"],
        )

    distinct = {frozenset(codes) for _, codes in requirements}
    evidence = [sentence for sentence, _ in requirements]
    if len(distinct) > 1:
        return EligibilityResult(
            decision=Decision.REVIEW,
            reason_codes=["CONFLICTING_RESIDENCY"],
            evidence=evidence,
            explanation="The posting gives conflicting residency requirements.",
            rule_ids=["R-COUNTRY-1"],
        )

    required = set(next(iter(distinct)))
    if candidate.country_code in required:
        return EligibilityResult(
            decision=Decision.ELIGIBLE,
            reason_codes=["RESIDENCY_MATCH"],
            evidence=evidence,
            explanation=(
                f"The candidate resides in {home}. "
                f"The role requires residence in {_country_list(required)}."
            ),
            rule_ids=["R-COUNTRY-1"],
        )
    return EligibilityResult(
        decision=Decision.EXCLUDED,
        reason_codes=["RESIDENCY_MISMATCH"],
        evidence=evidence,
        explanation=(
            f"The candidate resides in {home}. "
            f"The role requires residence in {_country_list(required)}."
        ),
        rule_ids=["R-COUNTRY-1"],
    )
