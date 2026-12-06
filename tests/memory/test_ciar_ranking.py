"""Tests for opt-in subject-aware CIAR replay ranking.

Covers the subject-name example where profile facts crowd out the answering fact,
date tokens not driving order, stable ties, fallback to the overlap ranker, and
the default (env unset) ranking selection.
"""

from __future__ import annotations

import pytest

from src.memory.models import Fact
from src.memory.services import ciar_replay as replay
from src.memory.services.ciar_ranking import rank_subject_aware, replay_ranking_mode

QUERY = "What job did Tomas Berg hold as of Mar 03, 2024?"

PROFILE_CONTENTS = [
    "Tomas Berg is male",
    "Tomas Berg currently lives in Bergen",
    "Tomas Berg was born in Tromso",
    "Tomas Berg is a pescatarian",
    "Tomas Berg speaks Italian",
    "Tomas Berg keeps a parrot",
    "Tomas Berg enjoys cycling",
    "Tomas Berg owns a red bicycle",
]
JOB_CONTENT = "I run the kitchen at Northgate Bakery as Head Baker."


def _fact(fact_id: str, content: str, predicate: str | None = None) -> Fact:
    metadata: dict = {}
    if predicate is not None:
        metadata["ciar_revision"] = {"subject": "tomas", "predicate": predicate, "operation": "set"}
    return Fact(fact_id=fact_id, session_id="yaam-test:s1", content=content, metadata=metadata)


def _profile_facts() -> list[Fact]:
    predicates = ["gender", "residence", "birthplace", "diet", "language", "pets", "hobby", "vehicle"]
    return [
        _fact(f"p{i}", content, predicate)
        for i, (content, predicate) in enumerate(zip(PROFILE_CONTENTS, predicates, strict=True))
    ]


def _sam_facts() -> list[Fact]:
    return [*_profile_facts(), _fact("job", JOB_CONTENT, "current_job")]


@pytest.fixture(autouse=True)
def _clean_ranking_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("YAAM_CIAR_REPLAY_RANKING", raising=False)


@pytest.mark.unit
def test_subject_aware_ranks_job_fact_first_among_profile_facts() -> None:
    ranked = rank_subject_aware(_sam_facts(), QUERY)

    assert ranked[0].fact_id == "job"
    assert {fact.fact_id for fact in ranked} == {fact.fact_id for fact in _sam_facts()}


@pytest.mark.unit
def test_overlap_ranker_default_still_puts_profile_facts_first() -> None:
    ranked = replay.rank_replay_facts(_sam_facts(), QUERY)

    assert ranked[0].fact_id != "job"
    assert ranked[-1].fact_id == "job"


@pytest.mark.unit
def test_date_tokens_do_not_change_subject_aware_order() -> None:
    facts = _sam_facts()
    with_date = [fact.fact_id for fact in rank_subject_aware(facts, QUERY)]
    other_date = [fact.fact_id for fact in rank_subject_aware(
        facts, "What job did Tomas Berg hold as of June 2, 2016?")]
    no_date = [fact.fact_id for fact in rank_subject_aware(facts, "What is Tomas Berg's job title?")]

    assert with_date == other_date == no_date


@pytest.mark.unit
def test_date_words_in_content_do_not_drive_ranking() -> None:
    dated = _fact("dated", "Tomas Berg was seen on March 2024 in Mar 03 at the bakery")
    job = _fact("job", JOB_CONTENT, "current_job")

    ranked = rank_subject_aware([dated, job], QUERY)

    assert [fact.fact_id for fact in ranked] == ["job", "dated"]


@pytest.mark.unit
def test_ties_keep_incoming_ciar_order() -> None:
    first = _fact("first", "Tomas Berg has a dog")
    second = _fact("second", "Tomas Berg has a cat")
    third = _fact("third", "Tomas Berg has a fish")

    ranked = rank_subject_aware([first, second, third], QUERY)

    assert [fact.fact_id for fact in ranked] == ["first", "second", "third"]


@pytest.mark.unit
def test_revision_metadata_breaks_ties_in_favour_of_revisions() -> None:
    plain = _fact("plain", "Tomas Berg works as a pilot")
    revised = _fact("revised", "Tomas Berg works as a pilot", "current_job")

    ranked = rank_subject_aware([plain, revised], QUERY)

    assert [fact.fact_id for fact in ranked] == ["revised", "plain"]


@pytest.mark.unit
def test_subject_only_query_falls_back_to_overlap_ranker() -> None:
    query = "Where is Tomas Berg?"
    facts = _sam_facts()

    ranked = rank_subject_aware(facts, query)

    assert [fact.fact_id for fact in ranked] == [
        fact.fact_id for fact in replay.rank_replay_facts(facts, query)
    ]


@pytest.mark.unit
def test_default_env_selects_subject_aware_ranker(monkeypatch: pytest.MonkeyPatch) -> None:
    assert replay_ranking_mode() == "subject_aware"

    monkeypatch.setenv("YAAM_CIAR_REPLAY_RANKING", "overlap")
    assert replay_ranking_mode() == "overlap"


@pytest.mark.unit
def test_env_selects_subject_aware_ranker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("YAAM_CIAR_REPLAY_RANKING", "subject_aware")

    assert replay_ranking_mode() == "subject_aware"


@pytest.mark.unit
def test_unsupported_env_value_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("YAAM_CIAR_REPLAY_RANKING", "fuzzy")

    with pytest.raises(ValueError):
        replay_ranking_mode()
