"""Tests for opt-in retention of bound REVIEW_ONLY facts in CIAR replay batches.

Drives the real PromotionEngine with fake segmenter, extractor, L1 and L2 tiers.
Covers the ``retain_review_only_bound`` flag: off (default), on for bound and
bound_uncertain facts, unbound facts, and SUPPRESS decisions.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from scripts.experiments.ciar_local_runtime import engine_config
from src.memory.ciar_scorer import CIARScorer
from src.memory.contradiction_policy import REVISION_ATTESTATION_KEY
from src.memory.engines.promotion_engine import PromotionEngine
from src.memory.engines.topic_segmenter import TopicSegment
from src.memory.models import Fact
from src.memory.namespace import project_scoped_session_id
from src.memory.services.ciar_replay import (
    CiarReplayService,
    ReplayUnavailable,
    digest,
    write_checkpoint,
)

SESSION = "s1"
TURNS = [
    {"role": "user", "turn_id": "t1", "content": "I dislike crowded trains.",
     "timestamp": "2026-11-01T10:00:00Z"},
    {"role": "assistant", "turn_id": "t2", "content": "Noted.",
     "timestamp": "2026-11-01T10:00:05Z"},
]
REVIEW_CONTENT = "The user dislikes crowded trains"
SUPPRESS_CONTENT = "The user works at Acme"

# Certainty 0.6 x impact 0.7 = 0.42, below the 0.6 gate: REVIEW_ONLY.
ReviewSpec = tuple[str, str, float, float]


class FakeL1:
    async def store(self, session_id: str, turn: dict[str, Any]) -> str:
        return turn["turn_id"]

    async def retrieve(self, session_id: str) -> list[dict[str, Any]]:
        return []


class FakeL2:
    def __init__(self) -> None:
        self.rows: dict[str, Fact] = {}

    async def store(self, fact: Fact) -> str:
        self.rows[fact.fact_id] = fact.model_copy(deep=True)
        return fact.fact_id

    async def query_by_session(self, session_id: str, min_ciar_score: float = 0.0,
                               limit: int = 100) -> list[Fact]:
        return [f for f in self.rows.values() if f.session_id == session_id][:limit]


class FakeSegmenter:
    async def segment_turns(self, turns: list[dict[str, Any]], metadata: dict[str, Any]) -> list[TopicSegment]:
        return [
            TopicSegment(
                topic="Food preferences",
                summary="The user states food preferences.",
                turn_indices=list(range(len(turns))),
                certainty=0.9,
                impact=0.9,
                participant_count=2,
                message_count=len(turns),
            )
        ]


class FakeExtractor:
    """Returns one fact per (content, binding_status, certainty, impact) spec."""

    def __init__(self, specs: list[ReviewSpec]) -> None:
        self.specs = specs

    async def extract_facts(self, text: str, metadata: dict[str, Any]) -> list[Fact]:
        return [
            Fact(
                fact_id=f"llm-{index}",
                session_id=metadata["session_id"],
                content=content,
                certainty=certainty,
                impact=impact,
                metadata={"ciar_binding_status": binding},
            )
            for index, (content, binding, certainty, impact) in enumerate(self.specs)
        ]


def _engine(l2: FakeL2, specs: list[ReviewSpec], *, retain: bool | None) -> PromotionEngine:
    config: dict[str, Any] = {
        "promotion_policy_mode": "hybrid_gate",
        "contradiction_policy_mode": "off",
        # Keep the final fallback fact from masking the outcome under test.
        "enable_final_fallback": False,
        "enable_segment_fallback": False,
    }
    if retain is not None:
        config["retain_review_only_bound"] = retain
    return PromotionEngine(
        l1_tier=FakeL1(),
        l2_tier=l2,
        topic_segmenter=FakeSegmenter(),
        fact_extractor=FakeExtractor(specs),
        ciar_scorer=CIARScorer(),
        config=config,
    )


async def _replay(engine: PromotionEngine) -> dict[str, Any]:
    return await engine.replay_batch(SESSION, "b1", 1, TURNS)


def _stored_by_content(l2: FakeL2, content: str) -> list[Fact]:
    return [fact for fact in l2.rows.values() if fact.content == content]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_flag_off_review_only_bound_fact_is_not_stored() -> None:
    l2 = FakeL2()
    engine = _engine(l2, [(REVIEW_CONTENT, "bound", 0.6, 0.7)], retain=None)

    stats = await _replay(engine)

    assert _stored_by_content(l2, REVIEW_CONTENT) == []
    assert stats["facts_review_only"] == 1
    assert stats["facts_review_retained"] == 0
    assert stats["stored_fact_ids"] == []


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("binding", ["bound", "bound_uncertain"])
async def test_flag_on_bound_review_only_fact_is_retained_low_priority(binding: str) -> None:
    l2 = FakeL2()
    engine = _engine(l2, [(REVIEW_CONTENT, binding, 0.6, 0.7)], retain=True)

    stats = await _replay(engine)

    stored = _stored_by_content(l2, REVIEW_CONTENT)
    assert len(stored) == 1
    fact = stored[0]
    assert fact.metadata["ciar_low_priority"] is True
    assert REVISION_ATTESTATION_KEY not in fact.metadata
    assert fact.source_uri
    assert stats["facts_review_retained"] == 1
    assert stats["facts_review_only"] == 0
    assert stats["facts_promoted"] == 0
    assert stats["stored_fact_ids"] == [fact.fact_id]
    assert stats["facts_revision_admitted"] == 0


@pytest.mark.unit
@pytest.mark.asyncio
async def test_flag_on_unbound_review_only_fact_is_not_stored() -> None:
    l2 = FakeL2()
    engine = _engine(l2, [(REVIEW_CONTENT, "no_proposal", 0.6, 0.7)], retain=True)

    stats = await _replay(engine)

    assert _stored_by_content(l2, REVIEW_CONTENT) == []
    assert stats["facts_review_only"] == 1
    assert stats["facts_review_retained"] == 0
    assert stats["stored_fact_ids"] == []


@pytest.mark.unit
@pytest.mark.asyncio
async def test_flag_on_suppressed_fact_is_not_stored(mocker) -> None:
    l2 = FakeL2()
    engine = _engine(l2, [(SUPPRESS_CONTENT, "bound", 0.6, 0.7)], retain=True)
    original = engine._apply_promotion_policy

    def force_suppress(**kwargs: Any) -> dict[str, Any]:
        # Contradiction SUPPRESS is normally decided upstream; force it for this fact only.
        result = original(**kwargs)
        if kwargs["fact"].content == SUPPRESS_CONTENT:
            result["decision"] = "SUPPRESS"
        return result

    mocker.patch.object(engine, "_apply_promotion_policy", side_effect=force_suppress)

    stats = await _replay(engine)

    assert _stored_by_content(l2, SUPPRESS_CONTENT) == []
    assert stats["facts_suppressed"] == 1
    assert stats["facts_review_retained"] == 0
    assert stats["stored_fact_ids"] == []


# ---- Read path (CiarReplayService.query) and runtime config ----

READ_PROJECT = "yaam-test"
QUERY = {"session_id": "s1", "operation_id": "op-1", "query": "Which dock for reefers?", "top_k": 5}


def _private_root(tmp_path: Path) -> Path:
    root = tmp_path / "journal"
    root.mkdir(mode=0o700)
    root.chmod(0o700)
    return root


def _seed_completed_batch(root: Path) -> None:
    """Write a completed replay receipt so query() treats the session as replayed."""
    journal = root / digest(project_scoped_session_id("s1", READ_PROJECT))
    journal.mkdir(mode=0o700)
    write_checkpoint(journal / "batch-1.json", {"request_sha256": "seed", "phases": {}, "receipt": {"policy": "off"}})


def _read_fact(fact_id: str, content: str, *, low: bool = False, ciar: float = 0.7) -> Fact:
    return Fact(
        fact_id=fact_id,
        session_id=project_scoped_session_id("s1", READ_PROJECT),
        content=content,
        ciar_score=ciar,
        metadata={"ciar_low_priority": True} if low else {},
    )


def _read_service(mocker, root: Path, facts: list[Fact]) -> tuple[CiarReplayService, SimpleNamespace]:
    engine = _engine(FakeL2(), [], retain=None)
    llm = mocker.AsyncMock(return_value=SimpleNamespace(text="ok", metadata={}, model="m", usage={}))
    memory = SimpleNamespace(
        promotion_engine=engine,
        read_current_l2=mocker.AsyncMock(return_value=facts),
        llm_client=SimpleNamespace(generate=llm),
    )
    return CiarReplayService(memory, READ_PROJECT, root), memory


def _evidence_ids(memory: SimpleNamespace) -> list[str]:
    prompt = memory.llm_client.generate.call_args.kwargs["prompt"]
    evidence = json.loads(prompt.split("Evidence records:\n", 1)[1].split("\n\nTask:", 1)[0])
    return [item["source_id"] for item in evidence]


@pytest.fixture
def replay_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    monkeypatch.delenv("YAAM_CIAR_REPLAY_PROFILE", raising=False)
    monkeypatch.delenv("YAAM_CIAR_REPLAY_RETAIN_EVIDENCE", raising=False)
    monkeypatch.delenv("YAAM_CIAR_RETAIN_REVIEW_ONLY", raising=False)
    return monkeypatch


@pytest.mark.unit
@pytest.mark.asyncio
async def test_read_retention_on_passes_zero_floor_and_sorts_low_priority_last(
    mocker, tmp_path: Path, replay_env: pytest.MonkeyPatch,
) -> None:
    replay_env.setenv("YAAM_CIAR_RETAIN_REVIEW_ONLY", "1")
    root = _private_root(tmp_path)
    _seed_completed_batch(root)
    facts = [
        _read_fact("a", "A"),
        _read_fact("b", "B low", low=True, ciar=0.45),
        _read_fact("c", "C"),
    ]
    service, memory = _read_service(mocker, root, facts)

    await service.query(QUERY)

    assert memory.read_current_l2.call_args.kwargs["min_ciar"] == 0.0
    assert _evidence_ids(memory) == ["a", "c", "b"]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_read_retention_unset_reads_zero_floor(
    mocker, tmp_path: Path, replay_env: pytest.MonkeyPatch,
) -> None:
    root = _private_root(tmp_path)
    _seed_completed_batch(root)
    service, memory = _read_service(mocker, root, [_read_fact("a", "A")])

    await service.query(QUERY)

    assert memory.read_current_l2.call_args.kwargs["min_ciar"] == 0.0


@pytest.mark.unit
@pytest.mark.asyncio
async def test_read_retention_zero_keeps_default_read_and_order(
    mocker, tmp_path: Path, replay_env: pytest.MonkeyPatch,
) -> None:
    replay_env.setenv("YAAM_CIAR_RETAIN_REVIEW_ONLY", "0")
    root = _private_root(tmp_path)
    _seed_completed_batch(root)
    service, memory = _read_service(mocker, root, [_read_fact("c", "C"), _read_fact("a", "A")])

    await service.query(QUERY)

    assert "min_ciar" not in memory.read_current_l2.call_args.kwargs
    assert _evidence_ids(memory) == ["c", "a"]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_read_retention_unsupported_value_is_rejected(
    mocker, tmp_path: Path, replay_env: pytest.MonkeyPatch,
) -> None:
    replay_env.setenv("YAAM_CIAR_RETAIN_REVIEW_ONLY", "yes")
    root = _private_root(tmp_path)
    _seed_completed_batch(root)
    service, memory = _read_service(mocker, root, [_read_fact("a", "A")])

    with pytest.raises(ReplayUnavailable, match="unsupported review-only retention"):
        await service.query(QUERY)
    memory.read_current_l2.assert_not_called()


@pytest.mark.unit
def test_engine_config_retains_by_default_and_disables_with_env_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("YAAM_CIAR_RETAIN_REVIEW_ONLY", raising=False)
    assert engine_config("off") == {"contradiction_policy_mode": "off", "retain_review_only_bound": True}

    monkeypatch.setenv("YAAM_CIAR_RETAIN_REVIEW_ONLY", "0")
    assert engine_config("off")["retain_review_only_bound"] is False

    monkeypatch.setenv("YAAM_CIAR_RETAIN_REVIEW_ONLY", "1")
    assert engine_config("scoped_revision") == {
        "contradiction_policy_mode": "scoped_revision", "retain_review_only_bound": True,
    }

    monkeypatch.setenv("YAAM_CIAR_RETAIN_REVIEW_ONLY", "2")
    with pytest.raises(ReplayUnavailable, match="unsupported review-only retention"):
        engine_config("off")


class ThresholdL2(FakeL2):
    """Mirrors WorkingMemoryTier.store, which rejects facts below its CIAR threshold."""

    ciar_threshold = 0.6

    async def store(self, fact: Fact) -> str:
        if fact.ciar_score < self.ciar_threshold:
            raise ValueError("Fact CIAR score below threshold")
        return await super().store(fact)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_retained_fact_is_lifted_to_the_l2_floor_and_keeps_raw_score() -> None:
    l2 = ThresholdL2()
    engine = _engine(l2, [(REVIEW_CONTENT, "bound", 0.6, 0.7)], retain=True)

    stats = await _replay(engine)

    assert stats["errors"] == 0
    stored = _stored_by_content(l2, REVIEW_CONTENT)
    assert len(stored) == 1
    fact = stored[0]
    assert fact.ciar_score == pytest.approx(0.6)
    assert fact.metadata["ciar_raw_score"] < 0.6
    assert fact.metadata["ciar_low_priority"] is True
