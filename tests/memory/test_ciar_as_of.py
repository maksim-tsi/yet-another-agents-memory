"""Tests for the as-of read of scoped revisions (YAAM-REQ-0045).

Covers source-date parsing, dropping facts dated after the as-of day before
version resolution (so an older value becomes current again), keeping facts
without a source date, the unified read path, and the replay flag that derives
the date from an "as of / by / on" question.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest

from src.llm.providers.base import LLMResponse
from src.memory.contradiction_policy import (
    REVISION_ATTESTATION_KEY,
    SCOPED_REVISION_MODE,
    facts_as_of,
    parse_calendar_date,
    select_current_revisions,
    source_date,
)
from src.memory.models import Fact
from src.memory.namespace import project_scoped_session_id
from src.memory.services import ciar_replay as replay
from src.memory.services.ciar_replay import (
    CiarReplayService,
    ReplayUnavailable,
    as_of_read,
    question_as_of,
)
from src.memory.unified_memory_system import UnifiedMemorySystem

PROJECT = "yaam-test"
SESSION = project_scoped_session_id("s1", PROJECT)


def _version(fact_id: str, content: str, order: int, observed: str | None) -> Fact:
    metadata: dict[str, Any] = {
        REVISION_ATTESTATION_KEY: {"subject": "@session-user", "predicate": "calibration_due",
                                   "condition": "", "operation": "set", "source_order": order},
    }
    if observed is not None:
        metadata["ciar_source_observed_at"] = observed
    return Fact(fact_id=fact_id, session_id=SESSION, content=content, source_uri=f"replay:{fact_id}",
                ciar_score=0.8, metadata=metadata)


def _calibration() -> list[Fact]:
    return [
        _version("old", "The spectrometer calibration is due on March 1.", 1, "Feb 02, 2024, 09:00:00"),
        _version("new", "The spectrometer calibration is due on May 15.", 2, "Apr 20, 2024, 09:00:00"),
    ]


@pytest.mark.unit
def test_parse_calendar_date_forms() -> None:
    assert parse_calendar_date("Feb 07, 2024, 10:31:05") == date(2024, 2, 7)
    assert parse_calendar_date("February 7, 2024") == date(2024, 2, 7)
    assert parse_calendar_date("Febr. 7, 2024") is None
    assert parse_calendar_date("2024-02-07") is None
    assert source_date(Fact(fact_id="x", session_id=SESSION, content="c")) is None


@pytest.mark.unit
def test_as_of_restores_the_value_current_on_that_day() -> None:
    facts = _calibration()

    assert [f.fact_id for f in select_current_revisions(facts)] == ["new"]
    assert [f.fact_id for f in select_current_revisions(facts_as_of(facts, date(2024, 3, 10)))] == ["old"]
    assert [f.fact_id for f in select_current_revisions(facts_as_of(facts, date(2024, 4, 20)))] == ["new"]


@pytest.mark.unit
def test_as_of_keeps_facts_without_a_source_date() -> None:
    undated = _version("undated", "The spectrometer calibration is due on July 1.", 3, None)

    assert [f.fact_id for f in facts_as_of([*_calibration(), undated], date(2024, 3, 10))] == ["old", "undated"]


class _Tier:
    ciar_threshold = 0.6

    def __init__(self, facts: list[Fact]) -> None:
        self.facts = facts

    async def query_by_session(self, session_id: str, min_ciar_score: float, limit: int) -> list[Fact]:
        return list(self.facts)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_scoped_read_applies_as_of_before_version_resolution() -> None:
    tier = _Tier(_calibration())

    current = await UnifiedMemorySystem._read_scoped_revision_facts(tier, SESSION, None, None, 10, None)
    past = await UnifiedMemorySystem._read_scoped_revision_facts(
        tier, SESSION, None, None, 10, None, date(2024, 3, 10)
    )

    assert [f.fact_id for f in current] == ["new"]
    assert [f.fact_id for f in past] == ["old"]
    assert SCOPED_REVISION_MODE == "scoped_revision"


@pytest.mark.unit
def test_question_as_of_reads_as_of_by_on_but_not_since() -> None:
    assert question_as_of("When is the spectrometer calibration due as of Mar 10, 2024?") == date(2024, 3, 10)
    assert question_as_of("Which lab did he use by October 8, 2023?") == date(2023, 10, 8)
    assert question_as_of("What happened on Nov 14, 2023?") == date(2023, 11, 14)
    assert question_as_of("How has the schedule changed since Feb 20, 2024?") is None
    assert question_as_of("What is her job?") is None


@pytest.mark.unit
def test_as_of_flag_defaults_off_and_rejects_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("YAAM_CIAR_AS_OF_READ", raising=False)
    assert as_of_read() is False
    monkeypatch.setenv("YAAM_CIAR_AS_OF_READ", "1")
    assert as_of_read() is True
    monkeypatch.setenv("YAAM_CIAR_AS_OF_READ", "yes")
    with pytest.raises(ReplayUnavailable):
        as_of_read()


class _Memory:
    def __init__(self, mocker) -> None:
        self.promotion_engine = mocker.Mock(
            promotion_policy_mode="hybrid_gate", contradiction_policy_mode="scoped_revision"
        )
        self.read_calls: list[dict[str, Any]] = []
        self.llm_client = mocker.Mock()
        self.llm_client.generate = mocker.AsyncMock(return_value=LLMResponse(
            text="15000.", provider="local", model="qwen", usage={"input_tokens": 1},
            metadata={"finish_reason": "stop"},
        ))

    async def read_current_l2(self, session: str, limit: int, condition: Any = None, **kwargs: Any) -> list[Fact]:
        self.read_calls.append(kwargs)
        return _calibration()[:1]


def _service(mocker, monkeypatch, root: Path) -> tuple[CiarReplayService, _Memory]:
    monkeypatch.setenv("YAAM_CIAR_REPLAY_PROFILE", "natural_grounded")
    memory = _Memory(mocker)
    root.mkdir(mode=0o700, exist_ok=True)
    service = CiarReplayService(memory, PROJECT, root)
    with replay.session_journal(root, SESSION) as journal:
        replay.write_checkpoint(journal / "batch-1.json", {
            "request_sha256": "prior", "phases": {},
            "receipt": {"policy": "scoped_revision", "profile": "natural_grounded"},
        })
    return service, memory


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("flag", ["0", "1"])
async def test_replay_passes_the_question_date_only_with_the_flag(tmp_path, mocker, monkeypatch, flag: str) -> None:
    monkeypatch.setenv("YAAM_CIAR_AS_OF_READ", flag)
    service, memory = _service(mocker, monkeypatch, tmp_path / "replay")

    receipt = await service.query({"session_id": "s1", "operation_id": "op-1", "top_k": 4,
                                   "query": "When is the spectrometer calibration due as of Mar 10, 2024?"})

    if flag == "1":
        assert memory.read_calls[0]["as_of"] == date(2024, 3, 10)
        assert receipt["as_of"] == "2024-03-10"
    else:
        assert "as_of" not in memory.read_calls[0]
        assert "as_of" not in receipt
