"""Deterministic contradiction and supersession policy helpers.

This module stays above the storage layer. It marks or filters fact objects
using metadata so historical facts remain auditable.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import ClassVar

from src.memory.models import Fact

SCOPED_REVISION_MODE = "scoped_revision"
REVISION_ATTESTATION_KEY = "ciar_revision_admitted"
REVISION_SCOPE_LIMIT = 2048
CONTRADICTION_POLICY_MODES = {"off", "metadata_only", "suppress_superseded", SCOPED_REVISION_MODE}


class IncompleteRevisionScope(RuntimeError):
    """Current version selection requires every retained revision in a session."""


@dataclass(frozen=True)
class ScopedRevision:
    """A source-backed revision to one property under one exact condition."""

    subject: str
    predicate: str
    condition: str
    operation: str
    source_order: int

    @classmethod
    def from_metadata(cls, value: object) -> ScopedRevision | None:
        if not isinstance(value, dict):
            return None
        subject, predicate, condition = (value.get(k) for k in ("subject", "predicate", "condition"))
        if not all(
            isinstance(text, str)
            and text == text.strip()
            and len(text) <= 256
            and (not text or text.isprintable())
            for text in (subject, predicate, condition)
        ) or not subject or not predicate:
            return None
        operation, order = value.get("operation"), value.get("source_order")
        if operation not in ("set", "revoke") or type(order) is not int or order < 1:
            return None
        return cls(subject, predicate, condition, operation, order)


SOURCE_TIME_KEY = "ciar_source_observed_at"
_SOURCE_DATE = re.compile(r"^([A-Z][a-z]{2,8}\.? \d{1,2}, \d{4})")


def source_date(fact: Fact) -> date | None:
    """Calendar date of a fact's source turn, from ``ciar_source_observed_at`` ("Feb 07, 2024, 10:31:05")."""
    value = fact.metadata.get(SOURCE_TIME_KEY)
    if not isinstance(value, str):
        return None
    return parse_calendar_date(value)


def parse_calendar_date(text: str) -> date | None:
    """Parse a leading "Sep 04, 2025" or "September 4, 2025" date; None when absent or invalid."""
    match = _SOURCE_DATE.match(text.strip())
    if not match:
        return None
    raw = match.group(1).replace(".", "")
    for pattern in ("%b %d, %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(raw, pattern).date()
        except ValueError:
            continue
    return None


def facts_as_of(facts: list[Fact], as_of: date) -> list[Fact]:
    """Drop facts whose source turn is dated after ``as_of`` (YAAM-REQ-0045).

    Applied to a complete revision scope before :func:`select_current_revisions`, so a value
    superseded only after ``as_of`` becomes current again. Facts without a source date are kept:
    their time cannot be judged.
    """
    return [fact for fact in facts if (observed := source_date(fact)) is None or observed <= as_of]


def select_current_revisions(facts: list[Fact], *, condition: str | None = None) -> list[Fact]:
    """Resolve explicitly admitted versions over a complete scope before ranking.

    Keep legacy/unversioned records and return an active revocation as its
    own evidence. Conflicting observations with the same source order do
    not supersede a previously settled version.
    """
    selected: set[int] = set()
    groups: dict[tuple[str, str, str, str, str], dict[int, list[tuple[int, ScopedRevision]]]] = {}
    for index, fact in enumerate(facts):
        revision = ScopedRevision.from_metadata(fact.metadata.get(REVISION_ATTESTATION_KEY))
        if revision is None or not fact.source_uri:
            selected.add(index)
            continue
        if condition is not None and revision.condition not in ("", condition):
            continue
        key = (
            fact.session_id, str(fact.fact_type), revision.subject, revision.predicate,
            revision.condition,
        )
        groups.setdefault(key, defaultdict(list))[revision.source_order].append((index, revision))

    for versions in groups.values():
        for order in sorted(versions, reverse=True):
            entries = versions[order]
            signatures = {(r.operation, facts[i].content) for i, r in entries}
            if len(signatures) == 1:
                selected.add(entries[0][0])
                break

    return [fact for index, fact in enumerate(facts) if index in selected]


@dataclass
class ContradictionAssessment:
    """Policy decision for one fact in a contradiction/supersession group."""

    mode: str
    decision: str = "STORE"
    contradiction_candidate: bool = False
    conflict_group_id: str | None = None
    supersedes_fact_ids: list[str] = field(default_factory=list)
    superseded_by_fact_id: str | None = None
    detector_confidence: float = 0.0
    reason: str = "no_contradiction_signal"
    negated_terms: list[str] = field(default_factory=list)
    replacement_terms: list[str] = field(default_factory=list)

    def to_metadata(self) -> dict[str, object]:
        return {
            "mode": self.mode,
            "decision": self.decision,
            "contradiction_candidate": self.contradiction_candidate,
            "conflict_group_id": self.conflict_group_id,
            "supersedes_fact_ids": self.supersedes_fact_ids,
            "superseded_by_fact_id": self.superseded_by_fact_id,
            "detector_confidence": round(self.detector_confidence, 4),
            "reason": self.reason,
            "negated_terms": self.negated_terms,
            "replacement_terms": self.replacement_terms,
        }


class ContradictionPolicy:
    """Conservative explicit-correction detector for L2 fact promotion."""

    UPDATE_TERMS: ClassVar[set[str]] = {
        "actually",
        "correction",
        "corrected",
        "changed",
        "instead",
        "latest",
        "no longer",
        "revised",
        "updated",
        "reroute",
        "rerouted",
    }
    TEMPORAL_UPDATE_TERMS: ClassVar[set[str]] = {
        "current",
        "currently",
        "latest",
        "now",
        "revised",
        "updated",
    }
    NEGATED_TERM_PATTERNS: ClassVar[tuple[re.Pattern[str], ...]] = (
        re.compile(r"\bnot\s+([a-z0-9][a-z0-9 -]*?)(?:[.,;]|$)"),
        re.compile(r"\binstead of\s+([a-z0-9][a-z0-9 -]*?)(?:[.,;]|$)"),
        re.compile(r"\bno longer\s+(?:uses?|goes to|scheduled for|routed to|at)?\s*([a-z0-9][a-z0-9 -]*?)(?:[.,;]|$)"),
    )
    REPLACEMENT_TERM_PATTERNS: ClassVar[tuple[re.Pattern[str], ...]] = (
        re.compile(r"\b(?:rerouted|routed|changed|updated)\s+to\s+([a-z0-9][a-z0-9 -]*?)(?:[.,;]|\s+not\b|\s+instead\b|$)"),
        re.compile(r"\binstead\s+to\s+([a-z0-9][a-z0-9 -]*?)(?:[.,;]|$)"),
        re.compile(r"\b(?:current|updated|corrected|latest|revised)\s+(?:route|destination|port|terminal|delivery location)\s+(?:is|to|for|=)\s+([a-z0-9][a-z0-9 -]*?)(?:[.,;]|$)"),
        re.compile(r"\b(?:now|currently)\s+(?:routed|scheduled|bound|headed|going|goes|sent|shipping|delivered)\s+(?:to|for)\s+([a-z0-9][a-z0-9 -]*?)(?:[.,;]|$)"),
        re.compile(r"\b(?:use|using)\s+([a-z0-9][a-z0-9 -]*?)\s+as\s+(?:the\s+)?(?:current|updated|corrected|latest|revised)\s+(?:route|destination|port|terminal)(?:[.,;]|$)"),
    )
    ROUTE_TERM_PATTERNS: ClassVar[tuple[re.Pattern[str], ...]] = (
        re.compile(r"\b(?:scheduled|routed|rerouted|bound|headed|going|goes|sent|shipping|delivered)\s+(?:to|for)\s+([a-z0-9][a-z0-9 -]*?)(?:[.,;]|$)"),
        re.compile(r"\b(?:route|destination|port|terminal|delivery location)\s+(?:is|was|to|for|=)\s+([a-z0-9][a-z0-9 -]*?)(?:[.,;]|$)"),
    )
    ANCHOR_TERMS: ClassVar[set[str]] = {
        "booking",
        "cargo",
        "container",
        "customer",
        "delivery",
        "destination",
        "order",
        "port",
        "route",
        "shipment",
        "supplier",
        "terminal",
        "vessel",
    }
    STOPWORDS: ClassVar[set[str]] = {
        "a",
        "an",
        "as",
        "at",
        "for",
        "from",
        "is",
        "it",
        "now",
        "of",
        "on",
        "the",
        "this",
        "to",
    }

    def __init__(self, mode: str = "off") -> None:
        if mode not in CONTRADICTION_POLICY_MODES:
            raise ValueError(
                "contradiction_policy_mode must be one of "
                f"{sorted(CONTRADICTION_POLICY_MODES)}, got {mode!r}"
            )
        self.mode = mode

    def assess(
        self,
        facts: list[Fact],
        *,
        existing_facts: list[Fact] | None = None,
    ) -> dict[str, ContradictionAssessment]:
        """Assess a batch of candidate facts against earlier/session facts."""
        if self.mode in ("off", SCOPED_REVISION_MODE):
            return {}

        assessments = {
            fact.fact_id: ContradictionAssessment(mode=self.mode) for fact in facts
        }
        existing = existing_facts or []
        all_prior: list[Fact] = [*existing]

        for fact in facts:
            assessment = assessments[fact.fact_id]
            content = self._normalize(fact.content)
            negated_terms = self._extract_terms(content, self.NEGATED_TERM_PATTERNS)
            replacement_terms = self._extract_terms(content, self.REPLACEMENT_TERM_PATTERNS)
            update_candidate = any(term in content for term in self.UPDATE_TERMS) or (
                bool(replacement_terms)
                and any(term in content for term in self.TEMPORAL_UPDATE_TERMS)
            )

            if update_candidate:
                assessment.contradiction_candidate = True
                assessment.negated_terms = negated_terms
                assessment.replacement_terms = replacement_terms
                assessment.detector_confidence = 0.55
                assessment.reason = "explicit_update_no_match"

            explicit_superseded = [
                prior
                for prior in all_prior
                if negated_terms and self._matches_any_term(prior.content, negated_terms)
            ]
            paraphrased_superseded = []
            if not explicit_superseded and update_candidate and replacement_terms:
                paraphrased_superseded = [
                    prior
                    for prior in all_prior
                    if self._has_shared_anchor(fact.content, prior.content)
                    and self._has_different_route_term(
                        prior.content,
                        replacement_terms,
                    )
                ]
            superseded = explicit_superseded or paraphrased_superseded
            if superseded:
                group_id = self._group_id(fact, negated_terms, replacement_terms)
                assessment.conflict_group_id = group_id
                assessment.supersedes_fact_ids = [prior.fact_id for prior in superseded]
                assessment.detector_confidence = 0.9
                assessment.reason = (
                    "explicit_update_supersedes_prior_fact"
                    if explicit_superseded
                    else "paraphrased_update_supersedes_prior_fact"
                )

                for prior in superseded:
                    if prior.fact_id in assessments:
                        prior_assessment = assessments[prior.fact_id]
                        prior_assessment.decision = (
                            "SUPPRESS" if self.mode == "suppress_superseded" else "ANNOTATE"
                        )
                        prior_assessment.contradiction_candidate = True
                        prior_assessment.conflict_group_id = group_id
                        prior_assessment.superseded_by_fact_id = fact.fact_id
                        prior_assessment.detector_confidence = 0.9
                        prior_assessment.reason = (
                            "superseded_by_explicit_update"
                            if explicit_superseded
                            else "superseded_by_paraphrased_update"
                        )
                        prior_assessment.negated_terms = negated_terms
                        prior_assessment.replacement_terms = replacement_terms

            all_prior.append(fact)

        return {
            fact_id: assessment
            for fact_id, assessment in assessments.items()
            if assessment.contradiction_candidate
            or assessment.supersedes_fact_ids
            or assessment.superseded_by_fact_id
        }

    @classmethod
    def filter_superseded(cls, facts: list[Fact], *, mode: str) -> list[Fact]:
        """Omit facts superseded under the active suppression policy."""
        if mode != "suppress_superseded":
            return facts

        suppressed_ids: set[str] = set()
        for fact in facts:
            metadata = cls._metadata_for_fact(fact)
            if metadata.get("mode") != "suppress_superseded":
                continue
            if metadata.get("decision") == "SUPPRESS":
                suppressed_ids.add(fact.fact_id)
            for superseded_id in metadata.get("supersedes_fact_ids") or []:
                suppressed_ids.add(str(superseded_id))

        return [fact for fact in facts if fact.fact_id not in suppressed_ids]

    @classmethod
    def _metadata_for_fact(cls, fact: Fact) -> dict[str, object]:
        metadata = fact.metadata or {}
        value = metadata.get("contradiction_policy")
        return value if isinstance(value, dict) else {}

    @classmethod
    def _normalize(cls, value: str) -> str:
        return " ".join(value.lower().split())

    @classmethod
    def _extract_terms(
        cls, content: str, patterns: tuple[re.Pattern[str], ...]
    ) -> list[str]:
        terms: list[str] = []
        for pattern in patterns:
            for match in pattern.finditer(content):
                term = cls._clean_term(match.group(1))
                if term:
                    terms.append(term)
        return sorted(set(terms))

    @classmethod
    def _clean_term(cls, value: str) -> str:
        words = [
            word
            for word in re.split(r"\s+", value.strip(" .,:;"))
            if word and word not in cls.STOPWORDS
        ]
        return " ".join(words[:3])

    @classmethod
    def _matches_any_term(cls, content: str, terms: list[str]) -> bool:
        normalized = cls._normalize(content)
        return any(cls._term_in_content(term, normalized) for term in terms)

    @classmethod
    def _has_different_route_term(cls, prior_content: str, replacement_terms: list[str]) -> bool:
        prior_terms = cls._extract_terms(
            cls._normalize(prior_content),
            cls.ROUTE_TERM_PATTERNS,
        )
        return any(
            not cls._terms_overlap(prior_term, replacement_term)
            for prior_term in prior_terms
            for replacement_term in replacement_terms
        )

    @classmethod
    def _has_shared_anchor(cls, new_content: str, prior_content: str) -> bool:
        new_normalized = cls._normalize(new_content)
        prior_normalized = cls._normalize(prior_content)
        new_entities = cls._entity_tokens(new_normalized)
        prior_entities = cls._entity_tokens(prior_normalized)
        if new_entities & prior_entities:
            return True
        return any(
            cls._term_in_content(anchor, new_normalized)
            and cls._term_in_content(anchor, prior_normalized)
            for anchor in cls.ANCHOR_TERMS
        )

    @staticmethod
    def _terms_overlap(left: str, right: str) -> bool:
        left_tokens = set(left.split())
        right_tokens = set(right.split())
        if not left_tokens or not right_tokens:
            return False
        return bool(left_tokens & right_tokens)

    @staticmethod
    def _entity_tokens(content: str) -> set[str]:
        return set(re.findall(r"\b[a-z]{2,6}\d{3,}\b|\b\d{4,}\b", content))

    @classmethod
    def _term_in_content(cls, term: str, normalized_content: str) -> bool:
        if not term:
            return False
        return re.search(rf"(?<!\w){re.escape(term)}(?!\w)", normalized_content) is not None

    @staticmethod
    def _group_id(fact: Fact, negated_terms: list[str], replacement_terms: list[str]) -> str:
        seed = "|".join([fact.session_id, *negated_terms, *replacement_terms])
        digest = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:12]
        return f"contradiction-{digest}"
