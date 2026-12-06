"""Tests for opt-in CIAR predicate canonicalization (YAAM_CIAR_PREDICATE_CANON).

Covers the exact-synonym lookup in ``ciar_predicates`` and its wiring into
``CheckpointedExtractor.bind_source`` for natural profiles. Default behaviour
(env unset or "0") must leave predicates untouched.
"""

from __future__ import annotations

from typing import Any

import pytest

from src.memory.models import Fact
from src.memory.services.ciar_predicates import canonical_predicate
from src.memory.services.ciar_replay import CheckpointedExtractor, ReplayUnavailable

QUOTE = "The warehouse in Riga pays a salary of 4000 euros"
TURNS: list[dict[str, Any]] = [
    {"role": "user", "turn_id": "t1", "content": f"{QUOTE}.", "timestamp": "2026-11-01T10:00:00Z"},
    {"role": "assistant", "turn_id": "t2", "content": "Noted."},
]
SOURCE_URI = "l1:yaam-test:s1:batch:b1"


@pytest.fixture(autouse=True)
def _clean_canon_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("YAAM_CIAR_PREDICATE_CANON", raising=False)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("raw", "canonical"),
    [
        ("salary", "monthly_income"),
        ("income", "monthly_income"),
        ("monthly_salary", "monthly_income"),
        ("earnings", "monthly_income"),
        ("company", "employer"),
        ("workplace", "employer"),
        ("job_title", "current_job"),
        ("position", "current_job"),
        ("work_status", "employment_status"),
        ("health", "physical_health"),
        ("mental_health_status", "mental_health"),
        ("current_city", "residence"),
        ("marital_status", "relationship_status"),
        ("current_job", "current_job"),
    ],
)
def test_canonical_predicate_maps_synonyms(raw: str, canonical: str) -> None:
    assert canonical_predicate(raw) == canonical


@pytest.mark.unit
def test_canonical_predicate_is_case_insensitive() -> None:
    assert canonical_predicate("Salary") == "monthly_income"
    assert canonical_predicate("JOB_TITLE") == "current_job"


@pytest.mark.unit
def test_canonical_predicate_passes_unknown_names_through_unchanged() -> None:
    assert canonical_predicate("reefer_dock") == "reefer_dock"
    # No fuzzy matching: near-misses are not mapped.
    assert canonical_predicate("salaries") == "salaries"


@pytest.mark.unit
def test_job_and_employer_stay_separate() -> None:
    assert canonical_predicate("employer") == "employer"
    assert canonical_predicate("current_job") != canonical_predicate("employer")


def _bind_salary(natural: bool = True) -> Fact:
    fact = Fact(
        fact_id="f1",
        session_id="yaam-test:s1",
        content="Riga warehouse salary is 4000 euros",
        certainty=0.9,
        metadata={
            "ciar_revision_proposal": {
                "subject": "warehouse",
                "predicate": "salary",
                "condition": "",
                "operation": "set",
                "source_quote": QUOTE,
            }
        },
    )
    extractor = CheckpointedExtractor(
        inner=None, checkpoint=None, turns=TURNS, sequence=2,  # type: ignore[arg-type]
        natural=natural,
    )
    status = extractor.bind_source(fact, f"{QUOTE}.\nNoted.", SOURCE_URI)
    assert status == "bound"
    return fact


@pytest.mark.unit
def test_bind_source_canonicalizes_predicate_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("YAAM_CIAR_PREDICATE_CANON", "1")

    fact = _bind_salary()

    revision = fact.metadata["ciar_revision"]
    assert revision["predicate"] == "monthly_income"
    assert revision["subject"] == "warehouse"
    assert fact.metadata["ciar_predicate_raw"] == "salary"


@pytest.mark.unit
def test_bind_source_canonicalizes_predicate_when_env_unset() -> None:
    fact = _bind_salary()

    assert fact.metadata["ciar_revision"]["predicate"] == "monthly_income"
    assert fact.metadata["ciar_predicate_raw"] == "salary"


@pytest.mark.unit
def test_bind_source_keeps_predicate_when_env_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("YAAM_CIAR_PREDICATE_CANON", "0")

    fact = _bind_salary()

    assert fact.metadata["ciar_revision"]["predicate"] == "salary"
    assert "ciar_predicate_raw" not in fact.metadata


@pytest.mark.unit
def test_bind_source_does_not_record_raw_when_predicate_already_canonical(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("YAAM_CIAR_PREDICATE_CANON", "1")
    fact = Fact(
        fact_id="f2",
        session_id="yaam-test:s1",
        content="Riga warehouse pays 4000 euros",
        certainty=0.9,
        metadata={
            "ciar_revision_proposal": {
                "subject": "warehouse",
                "predicate": "monthly_income",
                "condition": "",
                "operation": "set",
                "source_quote": QUOTE,
            }
        },
    )
    extractor = CheckpointedExtractor(
        inner=None, checkpoint=None, turns=TURNS, sequence=2,  # type: ignore[arg-type]
        natural=True,
    )

    assert extractor.bind_source(fact, f"{QUOTE}.", SOURCE_URI) == "bound"
    assert fact.metadata["ciar_revision"]["predicate"] == "monthly_income"
    assert "ciar_predicate_raw" not in fact.metadata


@pytest.mark.unit
@pytest.mark.parametrize("value", ["true", "yes", "2", " 1"])
def test_bind_source_rejects_unsupported_canonicalization_flag(
    monkeypatch: pytest.MonkeyPatch, value: str,
) -> None:
    monkeypatch.setenv("YAAM_CIAR_PREDICATE_CANON", value)

    with pytest.raises(ReplayUnavailable, match="unsupported predicate canonicalization"):
        _bind_salary()
