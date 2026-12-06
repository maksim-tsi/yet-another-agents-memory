"""Batch-level CIAR replay tests that drive the real PromotionEngine.

Only the model-facing pieces (topic segmenter and fact extractor) and the L1/L2
tiers are faked. ``PromotionEngine``, ``CIARScorer`` and ``CiarReplayService``
are the production classes. Covers scoped revision admission, the ``off``
policy, idempotent receipts, sequencing and policy conflicts, and L2 readback.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.memory.ciar_scorer import CIARScorer
from src.memory.engines.promotion_engine import PromotionEngine
from src.memory.engines.topic_segmenter import TopicSegment
from src.memory.models import Fact, FactType
from src.memory.services.ciar_replay import CiarReplayService, ReplayConflict, ReplayUnavailable

PROJECT = "yaam-test"

# Quote the user says verbatim, and the employer it names.
EMPLOYER_STATEMENTS = [
    ("I work at Acme", "Acme"),
    ("I now work at Globex", "Globex"),
]

BATCH_1 = [
    {"role": "user", "turn_id": "t1", "content": "I work at Acme.", "timestamp": "2026-11-01T10:00:00Z"},
    {"role": "assistant", "turn_id": "t2", "content": "Got it, Acme is on file.",
     "timestamp": "2026-11-01T10:00:05Z"},
]
BATCH_2 = [
    {"role": "user", "turn_id": "t3", "content": "I now work at Globex.", "timestamp": "2026-11-02T10:00:00Z"},
    {"role": "assistant", "turn_id": "t4", "content": "Got it, Globex is on file.",
     "timestamp": "2026-11-02T10:00:05Z"},
]


@pytest.fixture(autouse=True)
def _natural_grounded_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("YAAM_CIAR_REPLAY_PROFILE", "natural_grounded")
    monkeypatch.delenv("YAAM_CIAR_REPLAY_RETAIN_EVIDENCE", raising=False)


@pytest.fixture
def private_root(tmp_path: Path) -> Path:
    root = tmp_path / "journal"
    root.mkdir(mode=0o700)
    root.chmod(0o700)
    return root


def _payload(sequence: int, turns: list[dict[str, Any]]) -> dict[str, Any]:
    return {"session_id": "s1", "sequence": sequence, "batch_id": f"b{sequence}", "turns": turns}


class FakeL1:
    """In-memory L1. The replay path reads its turns from the payload, not from here."""

    def __init__(self) -> None:
        self.turns: dict[str, list[dict[str, Any]]] = defaultdict(list)

    async def store(self, session_id: str, turn: dict[str, Any]) -> str:
        self.turns[session_id].append(turn)
        return turn["turn_id"]

    async def retrieve(self, session_id: str) -> list[dict[str, Any]]:
        return list(reversed(self.turns[session_id]))

    async def health_check(self) -> dict[str, str]:
        return {"status": "healthy"}


class FakeL2:
    """In-memory L2 keyed by fact_id.

    ``hide_first_on_readback`` simulates a query_by_session that omits a stored fact.
    """

    def __init__(self, *, hide_first_on_readback: bool = False) -> None:
        self.rows: dict[str, Fact] = {}
        self.hide_first_on_readback = hide_first_on_readback

    async def store(self, fact: Fact) -> str:
        self.rows[fact.fact_id] = fact.model_copy(deep=True)
        return fact.fact_id

    async def query_by_session(self, session_id: str, min_ciar_score: float = 0.0, limit: int = 100) -> list[Fact]:
        rows = [
            fact for fact in self.rows.values()
            if fact.session_id == session_id and fact.ciar_score >= min_ciar_score
        ]
        if self.hide_first_on_readback and rows:
            rows = rows[1:]
        return rows[:limit]

    async def health_check(self) -> dict[str, str]:
        return {"status": "healthy"}


class FakeSegmenter:
    """Stands in for the LLM topic segmenter: one confident segment over the batch."""

    def __init__(self, mocker) -> None:
        self.segment_turns = mocker.AsyncMock(side_effect=self._segment)

    async def _segment(self, turns: list[dict[str, Any]], metadata: dict[str, Any]) -> list[TopicSegment]:
        return [
            TopicSegment(
                topic="Employment updates",
                summary="The user states where they work.",
                turn_indices=list(range(len(turns))),
                certainty=0.9,
                impact=0.9,
                participant_count=2,
                message_count=len(turns),
            )
        ]


class FakeExtractor:
    """Stands in for the LLM fact extractor.

    Emits one employer fact per employer statement found in the segment text,
    with a revision proposal quoting that statement.
    """

    def __init__(self, mocker) -> None:
        self.extract_facts = mocker.AsyncMock(side_effect=self._extract)

    async def _extract(self, text: str, metadata: dict[str, Any]) -> list[Fact]:
        facts = []
        for quote, company in EMPLOYER_STATEMENTS:
            if quote not in text:
                continue
            facts.append(Fact(
                fact_id=f"llm-{company.lower()}",
                session_id=metadata["session_id"],
                content=f"The user works at {company}",
                certainty=0.9,
                impact=0.9,
                fact_type=FactType.RELATIONSHIP,
                metadata={"ciar_revision_proposal": {
                    "subject": "I",
                    "predicate": "employer",
                    "condition": "",
                    "operation": "set",
                    "source_quote": quote,
                }},
            ))
        return facts


def _runtime(mocker, policy: str, *, hide_first_on_readback: bool = False) -> SimpleNamespace:
    l1 = FakeL1()
    l2 = FakeL2(hide_first_on_readback=hide_first_on_readback)
    segmenter = FakeSegmenter(mocker)
    extractor = FakeExtractor(mocker)
    engine = _engine(policy, l1, l2, segmenter, extractor)
    return SimpleNamespace(
        l1=l1, l2=l2, segmenter=segmenter, extractor=extractor,
        engine=engine, memory=SimpleNamespace(promotion_engine=engine),
    )


def _engine(policy: str, l1: FakeL1, l2: FakeL2, segmenter: FakeSegmenter,
            extractor: FakeExtractor) -> PromotionEngine:
    return PromotionEngine(
        l1_tier=l1,
        l2_tier=l2,
        topic_segmenter=segmenter,
        fact_extractor=extractor,
        ciar_scorer=CIARScorer(),
        config={"promotion_policy_mode": "hybrid_gate", "contradiction_policy_mode": policy},
    )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_scoped_revision_admits_contradicting_batch_as_version(mocker, private_root: Path) -> None:
    rt = _runtime(mocker, "scoped_revision")
    service = CiarReplayService(rt.memory, PROJECT, private_root)

    await service.batch(_payload(1, BATCH_1))
    receipt = await service.batch(_payload(2, BATCH_2))

    assert receipt["status"] == "success"
    assert receipt["policy"] == "scoped_revision"
    assert receipt["binding_outcomes"] == {"bound": 1}
    assert receipt["promotion_calls"] >= 1
    assert receipt["versions_stored"] >= 1
    assert len(receipt["version_source_ids"]) == receipt["versions_stored"]
    revised = [fact for fact in rt.l2.rows.values() if fact.content == "The user works at Globex"]
    assert len(revised) == 1
    assert revised[0].metadata.get("ciar_revision_admitted")
    assert revised[0].fact_id in receipt["version_source_ids"]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_off_policy_promotes_facts_without_admitting_versions(mocker, private_root: Path) -> None:
    rt = _runtime(mocker, "off")
    service = CiarReplayService(rt.memory, PROJECT, private_root)

    await service.batch(_payload(1, BATCH_1))
    receipt = await service.batch(_payload(2, BATCH_2))

    assert receipt["status"] == "success"
    assert receipt["policy"] == "off"
    assert receipt["versions_stored"] == 0
    assert receipt["version_source_ids"] == []
    assert receipt["facts_promoted"] >= 1
    globex = [fact for fact in rt.l2.rows.values() if fact.content == "The user works at Globex"]
    assert len(globex) == 1
    assert not globex[0].metadata.get("ciar_revision_admitted")


@pytest.mark.unit
@pytest.mark.asyncio
async def test_identical_replay_returns_stored_receipt_without_model_calls(mocker, private_root: Path) -> None:
    rt = _runtime(mocker, "scoped_revision")
    service = CiarReplayService(rt.memory, PROJECT, private_root)
    await service.batch(_payload(1, BATCH_1))
    first = await service.batch(_payload(2, BATCH_2))
    extractor_calls = rt.extractor.extract_facts.await_count
    segmenter_calls = rt.segmenter.segment_turns.await_count
    assert extractor_calls > 0

    # Natural profiles segment with replay_windows and never call the inner segmenter.
    assert segmenter_calls == 0

    second = await service.batch(_payload(2, BATCH_2))

    assert second == first
    assert rt.extractor.extract_facts.await_count == extractor_calls
    assert rt.segmenter.segment_turns.await_count == segmenter_calls


@pytest.mark.unit
@pytest.mark.asyncio
async def test_batch_during_in_flight_batch_on_same_session_conflicts(mocker, private_root: Path) -> None:
    rt = _runtime(mocker, "scoped_revision")
    entered = asyncio.Event()
    release = asyncio.Event()
    original = rt.extractor._extract

    async def gated(text: str, metadata: dict[str, Any]) -> list[Fact]:
        entered.set()
        await release.wait()
        return await original(text, metadata)

    rt.extractor.extract_facts.side_effect = gated
    service = CiarReplayService(rt.memory, PROJECT, private_root)

    first = asyncio.create_task(service.batch(_payload(1, BATCH_1)))
    await entered.wait()
    with pytest.raises(ReplayConflict):
        await service.batch(_payload(2, BATCH_2))

    release.set()
    assert (await first)["status"] == "success"
    receipt = await service.batch(_payload(2, BATCH_2))
    assert receipt["status"] == "success"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_batch_two_under_a_different_policy_conflicts(mocker, private_root: Path) -> None:
    rt = _runtime(mocker, "scoped_revision")
    await CiarReplayService(rt.memory, PROJECT, private_root).batch(_payload(1, BATCH_1))
    calls_before = rt.extractor.extract_facts.await_count

    off_engine = _engine("off", rt.l1, rt.l2, rt.segmenter, rt.extractor)
    off_service = CiarReplayService(SimpleNamespace(promotion_engine=off_engine), PROJECT, private_root)

    with pytest.raises(ReplayConflict):
        await off_service.batch(_payload(2, BATCH_2))
    assert rt.extractor.extract_facts.await_count == calls_before


@pytest.mark.unit
@pytest.mark.asyncio
async def test_readback_omitting_a_stored_fact_is_unavailable(mocker, private_root: Path) -> None:
    rt = _runtime(mocker, "scoped_revision", hide_first_on_readback=True)
    service = CiarReplayService(rt.memory, PROJECT, private_root)

    with pytest.raises(ReplayUnavailable):
        await service.batch(_payload(1, BATCH_1))
