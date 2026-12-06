"""Tests for opt-in CIAR replay packing: embedding ranking (YAAM-REQ-0041), the
session-user anchor (YAAM-REQ-0042), the unbound first-person exclusion (YAAM-REQ-0043) and
the dated answer instruction (YAAM-REQ-0044).

Covers ranking by meaning when the answering fact shares no word with the
question, stable ties, reciprocal-rank fusion with the lexical order, the text
embedded per fact, input validation, flag values, and the replay query path:
refusal without an embedder and the recorded ranking mode.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from src.llm.providers.base import LLMResponse
from src.memory.models import Fact
from src.memory.services import ciar_replay as replay
from src.memory.services.ciar_ranking import (
    EMBEDDING_QUERY_INSTRUCTION,
    embedding_text,
    mask_subjects,
    rank_by_embedding,
    rank_subject_aware,
    replay_ranking_mode,
)
from src.memory.services.ciar_replay import (
    DATED_ANSWER_INSTRUCTION,
    CiarReplayService,
    ReplayUnavailable,
    dated_answer,
    exclude_unbound_self,
    project_scoped_session_id,
    session_user_anchor,
    session_user_identity,
    unbound_first_person,
)

PROJECT = "yaam-test"
SESSION = project_scoped_session_id("s1", PROJECT)
QUERY = "How has Tomas Berg's fitness changed?"
CONCEPTS = (("fitness", "run", "kilometres"), ("job", "work", "baker"), ("dog", "pets"))


def _fact(fact_id: str, content: str, predicate: str | None = None) -> Fact:
    metadata: dict = {}
    if predicate is not None:
        metadata["ciar_revision"] = {"subject": "tomas", "predicate": predicate, "operation": "set"}
    return Fact(fact_id=fact_id, session_id=SESSION, content=content, metadata=metadata)


def _profile() -> list[Fact]:
    return [_fact(f"p{i}", f"Tomas Berg profile item {i}", f"item_{i}") for i in range(6)]


def _facts() -> list[Fact]:
    return [
        *_profile(),
        _fact("health-words", "Tomas Berg asked about fitness tracker prices", "shopping"),
        _fact("diagnosis", "I can now run ten kilometres without stopping"),
    ]


def _embedder(calls: list[list[str]]):
    """Embed by concept words, so meaning shows without shared query words."""

    async def embed(texts: list[str]) -> list[list[float]]:
        calls.append(texts)
        return [[float(any(w in t.casefold() for w in words)) for words in CONCEPTS] + [0.1] for t in texts]

    embed.model = "concept-test"
    return embed


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("YAAM_CIAR_REPLAY_RANKING", raising=False)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_semantic_ranks_by_meaning_and_embeds_query_with_instruction() -> None:
    calls: list[list[str]] = []
    facts = _facts()

    ranked = await rank_by_embedding(facts, QUERY, "semantic", _embedder(calls))

    assert {f.fact_id for f in ranked[:2]} == {"health-words", "diagnosis"}
    assert {f.fact_id for f in ranked} == {f.fact_id for f in facts}
    assert calls[0][0] == EMBEDDING_QUERY_INSTRUCTION + "How has the person's fitness changed?"
    assert calls[0][1] == "item 0: the person profile item 0"
    assert calls[0][-1] == "I can now run ten kilometres without stopping"


@pytest.mark.unit
def test_mask_subjects_replaces_name_runs_and_keeps_possessive() -> None:
    subjects = {"ines", "duarte"}

    assert mask_subjects("How has Ines Duarte's fitness changed?", subjects) == (
        "How has the person's fitness changed?"
    )
    assert mask_subjects("Ines Duarte was born in 1979; ines sings", subjects) == (
        "the person was born in 1979; the person sings"
    )
    assert mask_subjects("No names here", set()) == "No names here"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_semantic_ties_keep_incoming_order() -> None:
    facts = _profile()

    ranked = await rank_by_embedding(facts, QUERY, "semantic", _embedder([]))

    assert [f.fact_id for f in ranked] == [f.fact_id for f in facts]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_hybrid_lifts_the_meaning_match_above_lexical_noise() -> None:
    facts = _facts()
    lexical = [f.fact_id for f in rank_subject_aware(facts, QUERY)]
    assert lexical[0] == "health-words"
    assert lexical.index("diagnosis") > 2

    ranked = await rank_by_embedding(facts, QUERY, "hybrid", _embedder([]))

    assert [f.fact_id for f in ranked[:2]] == ["health-words", "diagnosis"]


@pytest.mark.unit
def test_embedding_text_prefixes_bound_predicate() -> None:
    assert embedding_text(_fact("j", "I bake at Northgate", "current_job")) == "current job: I bake at Northgate"
    assert embedding_text(_fact("u", "Unbound text")) == "Unbound text"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_embedding_ranking_rejects_bad_mode_and_vector_count() -> None:
    async def short(texts: list[str]) -> list[list[float]]:
        return [[1.0]]

    with pytest.raises(ValueError):
        await rank_by_embedding(_profile(), QUERY, "subject_aware", _embedder([]))
    with pytest.raises(ValueError):
        await rank_by_embedding(_profile(), QUERY, "semantic", short)
    assert await rank_by_embedding([], QUERY, "semantic", short) == []


@pytest.mark.unit
@pytest.mark.parametrize("mode", ["semantic", "hybrid"])
def test_env_accepts_embedding_modes(monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    monkeypatch.setenv("YAAM_CIAR_REPLAY_RANKING", mode)

    assert replay_ranking_mode() == mode


# --- Replay query path -------------------------------------------------------------------------


class _Memory:
    def __init__(self, mocker, facts: list[Fact]) -> None:
        self.promotion_engine = mocker.Mock(
            promotion_policy_mode="hybrid_gate", contradiction_policy_mode="scoped_revision"
        )
        self.facts = facts
        self.llm_client = mocker.Mock()
        self.llm_client.generate = mocker.AsyncMock(return_value=LLMResponse(
            text="Diagnosed.", provider="local", model="qwen", usage={"input_tokens": 1},
            metadata={"finish_reason": "stop"},
        ))

    async def read_current_l2(self, session: str, limit: int, condition: Any = None,
                              min_ciar: float | None = None) -> list[Fact]:
        return self.facts


def _service(mocker, monkeypatch, root: Path, embedder=None) -> tuple[CiarReplayService, _Memory]:
    monkeypatch.setenv("YAAM_CIAR_REPLAY_PROFILE", "natural_grounded")
    monkeypatch.setenv("YAAM_CIAR_REPLAY_RETAIN_EVIDENCE", "1")
    memory = _Memory(mocker, _facts())
    root.mkdir(mode=0o700, exist_ok=True)
    service = CiarReplayService(memory, PROJECT, root, embedder=embedder)
    with replay.session_journal(root, SESSION) as journal:
        replay.write_checkpoint(journal / "batch-1.json", {
            "request_sha256": "prior", "phases": {},
            "receipt": {"policy": "scoped_revision", "profile": "natural_grounded"},
        })
    return service, memory


def _payload() -> dict[str, Any]:
    return {"session_id": "s1", "operation_id": "op-1", "query": QUERY, "top_k": 2}


@pytest.mark.unit
@pytest.mark.asyncio
async def test_query_packs_the_semantic_order_and_records_the_mode(tmp_path, mocker, monkeypatch) -> None:
    monkeypatch.setenv("YAAM_CIAR_REPLAY_RANKING", "semantic")
    root = tmp_path / "replay"
    service, _memory = _service(mocker, monkeypatch, root, _embedder([]))

    receipt = await service.query(_payload())

    assert set(receipt["prompt_source_ids"]) == {"health-words", "diagnosis"}
    with replay.session_journal(root, SESSION) as journal:
        state = json.loads(next(journal.glob("query-*.json")).read_text())
    assert state["ranking"] == {"mode": "semantic", "embedding_model": "concept-test"}


@pytest.mark.unit
@pytest.mark.asyncio
async def test_query_refuses_semantic_mode_without_embedder(tmp_path, mocker, monkeypatch) -> None:
    monkeypatch.setenv("YAAM_CIAR_REPLAY_RANKING", "hybrid")
    service, memory = _service(mocker, monkeypatch, tmp_path / "replay")

    with pytest.raises(ReplayUnavailable):
        await service.query(_payload())
    memory.llm_client.generate.assert_not_called()


# --- Session-user anchor (YAAM-REQ-0042) -------------------------------------------------------



def _name_fact(fact_id: str, subject: str, order: int, status: str = "bound", name: str = "Tomas Berg") -> Fact:
    return Fact(fact_id=fact_id, session_id=SESSION, content=f"{name}'s name is {name}.", metadata={
        "ciar_binding_status": status,
        "ciar_revision": {"subject": subject, "predicate": "name", "operation": "set",
                          "source_order": order, "source_quote": f"My name is {name}"},
    })


@pytest.mark.unit
def test_identity_takes_latest_certain_session_user_name() -> None:
    facts = [
        _name_fact("old", "@session-user", 1, name="Sam B"),
        _name_fact("new", "@session-user", 5),
        _name_fact("uncertain", "@session-user", 9, status="bound_uncertain"),
        _name_fact("other-subject", "Tomas Berg", 10),
        *_facts(),
    ]

    assert session_user_identity(facts).fact_id == "new"
    assert session_user_identity(_facts()) is None


@pytest.mark.unit
def test_anchor_flag_defaults_on_and_rejects_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("YAAM_CIAR_SESSION_USER_ANCHOR", raising=False)
    assert session_user_anchor() is True
    monkeypatch.setenv("YAAM_CIAR_SESSION_USER_ANCHOR", "0")
    assert session_user_anchor() is False
    monkeypatch.setenv("YAAM_CIAR_SESSION_USER_ANCHOR", "yes")
    with pytest.raises(ReplayUnavailable):
        session_user_anchor()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_anchor_names_the_user_outside_the_evidence_slots(tmp_path, mocker, monkeypatch) -> None:
    monkeypatch.setenv("YAAM_CIAR_SESSION_USER_ANCHOR", "1")
    service, memory = _service(mocker, monkeypatch, tmp_path / "replay")
    memory.facts = [*_facts(), _name_fact("me", "@session-user", 3)]

    receipt = await service.query(_payload())

    kwargs = memory.llm_client.generate.call_args.kwargs
    assert kwargs["prompt"].startswith("Session user (the person this memory belongs to):\n")
    assert '"source_id":"me"' in kwargs["prompt"].split("Evidence records:", 1)[0]
    assert "source_scope subject is @session-user" in kwargs["system_instruction"]
    assert "Other first-person records have no confirmed speaker." in kwargs["system_instruction"]
    assert receipt["session_user_source_id"] == "me"
    assert len(receipt["prompt_source_ids"]) == 2


@pytest.mark.unit
@pytest.mark.asyncio
async def test_anchor_leaves_prompt_unchanged_without_a_user_name(tmp_path, mocker, monkeypatch) -> None:
    monkeypatch.setenv("YAAM_CIAR_SESSION_USER_ANCHOR", "1")
    service, memory = _service(mocker, monkeypatch, tmp_path / "replay")
    memory.facts = [*_facts(), _name_fact("assistant-said", "Tomas Berg", 3)]

    receipt = await service.query(_payload())

    kwargs = memory.llm_client.generate.call_args.kwargs
    assert kwargs["prompt"].startswith("Evidence records:\n")
    assert "@session-user" not in kwargs["system_instruction"]
    assert "session_user_source_id" not in receipt


# --- Unbound first-person exclusion (YAAM-REQ-0043) --------------------------------------------


def _status_fact(fact_id: str, content: str, status: str | None) -> Fact:
    metadata = {} if status is None else {"ciar_binding_status": status}
    return Fact(fact_id=fact_id, session_id=SESSION, content=content, metadata=metadata)


@pytest.mark.unit
def test_unbound_first_person_rule() -> None:
    assert unbound_first_person(_status_fact("a", "My running pace dropped to slow.", "unconfirmed_speaker"))
    assert unbound_first_person(_status_fact("b", "I moved to Berlin.", "no_proposal"))
    assert not unbound_first_person(_status_fact("c", "I moved to Berlin.", "bound"))
    assert not unbound_first_person(_status_fact("d", "I moved to Berlin.", "bound_uncertain"))
    assert not unbound_first_person(_status_fact("e", "Tomas Berg lives in Berlin.", "no_proposal"))
    assert not unbound_first_person(_status_fact("f", "I moved to Berlin.", None))


@pytest.mark.unit
def test_exclusion_flag_defaults_on_and_rejects_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("YAAM_CIAR_EXCLUDE_UNBOUND_SELF", raising=False)
    assert exclude_unbound_self() is True
    monkeypatch.setenv("YAAM_CIAR_EXCLUDE_UNBOUND_SELF", "0")
    assert exclude_unbound_self() is False
    monkeypatch.setenv("YAAM_CIAR_EXCLUDE_UNBOUND_SELF", "true")
    with pytest.raises(ReplayUnavailable):
        exclude_unbound_self()


def _exclusion_facts() -> list[Fact]:
    return [
        _status_fact("copied", "My running pace has dropped to slow.", "unconfirmed_speaker"),
        _status_fact("own", "I can now run ten kilometres without stopping.", "bound_uncertain"),
        _status_fact("third", "Tomas Berg asked about fitness tracker prices.", "no_proposal"),
    ]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_exclusion_drops_unbound_first_person_and_refills(tmp_path, mocker, monkeypatch) -> None:
    monkeypatch.setenv("YAAM_CIAR_EXCLUDE_UNBOUND_SELF", "1")
    service, memory = _service(mocker, monkeypatch, tmp_path / "replay")
    memory.facts = _exclusion_facts()

    receipt = await service.query(_payload())

    assert set(receipt["prompt_source_ids"]) == {"own", "third"}
    assert receipt["excluded_unbound_first_person"] == 1
    assert "copied" not in memory.llm_client.generate.call_args.kwargs["prompt"]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_exclusion_off_keeps_unbound_first_person(tmp_path, mocker, monkeypatch) -> None:
    monkeypatch.setenv("YAAM_CIAR_EXCLUDE_UNBOUND_SELF", "0")
    service, memory = _service(mocker, monkeypatch, tmp_path / "replay")
    memory.facts = _exclusion_facts()

    receipt = await service.query({**_payload(), "top_k": 3})

    assert "copied" in receipt["prompt_source_ids"]
    assert "excluded_unbound_first_person" not in receipt


# --- Dated answer instruction (YAAM-REQ-0044) --------------------------------------------------


@pytest.mark.unit
def test_dated_answer_flag_defaults_off_and_rejects_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("YAAM_CIAR_DATED_ANSWER", raising=False)
    assert dated_answer() is False
    monkeypatch.setenv("YAAM_CIAR_DATED_ANSWER", "1")
    assert dated_answer() is True
    monkeypatch.setenv("YAAM_CIAR_DATED_ANSWER", "on")
    with pytest.raises(ReplayUnavailable):
        dated_answer()


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("flag", ["0", "1"])
async def test_dated_answer_instruction_follows_the_flag(tmp_path, mocker, monkeypatch, flag: str) -> None:
    monkeypatch.setenv("YAAM_CIAR_DATED_ANSWER", flag)
    service, memory = _service(mocker, monkeypatch, tmp_path / "replay")

    await service.query(_payload())

    kwargs = memory.llm_client.generate.call_args.kwargs
    assert (DATED_ANSWER_INSTRUCTION in kwargs["system_instruction"]) is (flag == "1")
    assert "Evidence records:" in kwargs["prompt"]


# --- Unmatched-authority exclusion (YAAM-REQ-0046) --------------------------------------------


@pytest.mark.unit
def test_unmatched_authority_rule() -> None:
    assert replay.unmatched_authority(_status_fact("a", "Ines's running pace dropped to slow.", "unmatched_authority"))
    assert not replay.unmatched_authority(_status_fact("b", "Ines Duarte was born in 1977.", "subject_outside_quote"))
    assert not replay.unmatched_authority(_status_fact("c", "Ines moved to Porto.", "bound"))
    assert not replay.unmatched_authority(_status_fact("d", "Ines moved to Porto.", None))


@pytest.mark.unit
def test_unmatched_authority_flag_defaults_off_and_rejects_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("YAAM_CIAR_EXCLUDE_UNMATCHED_AUTHORITY", raising=False)
    assert replay.exclude_unmatched_authority() is False
    monkeypatch.setenv("YAAM_CIAR_EXCLUDE_UNMATCHED_AUTHORITY", "1")
    assert replay.exclude_unmatched_authority() is True
    monkeypatch.setenv("YAAM_CIAR_EXCLUDE_UNMATCHED_AUTHORITY", "on")
    with pytest.raises(ReplayUnavailable):
        replay.exclude_unmatched_authority()


def _authority_facts() -> list[Fact]:
    return [
        _status_fact("copied", "Ines's running pace has dropped to slow.", "unmatched_authority"),
        _status_fact("profile", "Ines Duarte was born in 1977.", "subject_outside_quote"),
        _status_fact("own", "Ines moved to Porto.", "bound"),
    ]


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("flag", ["0", "1"])
async def test_unmatched_authority_exclusion_only_with_the_flag(tmp_path, mocker, monkeypatch, flag: str) -> None:
    monkeypatch.setenv("YAAM_CIAR_EXCLUDE_UNMATCHED_AUTHORITY", flag)
    service, memory = _service(mocker, monkeypatch, tmp_path / "replay")
    memory.facts = _authority_facts()

    receipt = await service.query(_payload())

    if flag == "1":
        assert set(receipt["prompt_source_ids"]) == {"profile", "own"}
        assert receipt["excluded_unmatched_authority"] == 1
        assert "copied" not in memory.llm_client.generate.call_args.kwargs["prompt"]
    else:
        assert "copied" in receipt["prompt_source_ids"]
        assert "excluded_unmatched_authority" not in receipt
