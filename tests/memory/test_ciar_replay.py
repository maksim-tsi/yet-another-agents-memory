"""Unit tests for the checkpointed CIAR replay service.

Covers the behaviour the P0 paired diagnostic relies on: source binding of
revision proposals, durable model-stage checkpoints, natural ranking, empty
extraction procedure fallback (``natural_source``) and source time/scope
delivery (``natural_grounded``). YAAM-REQ-0009, YAAM-REQ-0017, YAAM-REQ-0029,
YAAM-REQ-0034.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from src.llm.providers.base import LLMResponse
from src.memory.engines.topic_segmenter import REPLAY_MAX_SEGMENTS
from src.memory.models import Fact, FactType
from src.memory.namespace import project_scoped_session_id
from src.memory.services import ciar_replay as replay
from src.memory.services.ciar_replay import (
    CheckpointedExtractor,
    CiarReplayService,
    ReplayCheckpoint,
    ReplayConflict,
    ReplayUnavailable,
)

PROJECT = "yaam-test"
SOURCE_URI = "l1:yaam-test:s1:batch:b1"
QUOTE = "The warehouse in Riga uses dock 7 for reefers"

TURNS: list[dict[str, Any]] = [
    {
        "role": "user",
        "turn_id": "t1",
        "content": f"{QUOTE} now.",
        "timestamp": "2026-11-01T10:00:00Z",
    },
    {"role": "assistant", "turn_id": "t2", "content": "Noted, dock 7 for reefers."},
    {
        "role": "system",
        "turn_id": "t3",
        "content": "Procedure: always confirm the dock before dispatch.",
        "timestamp": "2026-11-01T09:00:00Z",
    },
]
SEGMENT_TEXT = "\n".join(turn["content"] for turn in TURNS)

_ENV_KEYS = (
    "YAAM_CIAR_REPLAY_PROFILE",
    "YAAM_CIAR_REPLAY_RETAIN_EVIDENCE",
    "YAAM_CIAR_REPLAY_ANSWER_TOKENS",
)


@pytest.fixture(autouse=True)
def _clean_replay_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in _ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def private_root(tmp_path: Path) -> Path:
    root = tmp_path / "journal"
    root.mkdir(mode=0o700)
    root.chmod(0o700)
    return root


def _fact(proposal: Any = None, *, fact_type: FactType | None = None, **metadata: Any) -> Fact:
    if proposal is not None:
        metadata["ciar_revision_proposal"] = proposal
    return Fact(
        fact_id="f1",
        session_id="yaam-test:s1",
        content="Riga reefers use dock 7",
        certainty=0.9,
        fact_type=fact_type,
        metadata=metadata,
    )


def _proposal(**overrides: Any) -> dict[str, Any]:
    proposal = {
        "subject": "warehouse",
        "predicate": "reefer_dock",
        "condition": "",
        "operation": "set",
        "source_quote": QUOTE,
    }
    proposal.update(overrides)
    return proposal


def _extractor(*, natural: bool = True, retain_source_time: bool = False,
               turns: list[dict[str, Any]] | None = None, sequence: int = 2) -> CheckpointedExtractor:
    return CheckpointedExtractor(
        inner=None, checkpoint=None, turns=turns or TURNS, sequence=sequence,  # type: ignore[arg-type]
        natural=natural, retain_source_time=retain_source_time,
    )


def _bind(proposal: Any, *, natural: bool = True, fact_type: FactType | None = None,
          turns: list[dict[str, Any]] | None = None, text: str | None = None,
          retain_source_time: bool = False) -> tuple[str, Fact]:
    fact = _fact(proposal, fact_type=fact_type)
    turns = turns or TURNS
    status = _extractor(natural=natural, turns=turns, retain_source_time=retain_source_time).bind_source(
        fact, text if text is not None else "\n".join(t["content"] for t in turns), SOURCE_URI
    )
    return status, fact


# --- Source binding -------------------------------------------------------


@pytest.mark.unit
def test_bind_source_binds_unique_user_quote_to_its_turn() -> None:
    status, fact = _bind(_proposal(), retain_source_time=True)

    assert status == "bound"
    assert fact.source_uri == f"{SOURCE_URI}:turn:t1"
    assert fact.metadata["ciar_revision"] == {
        "subject": "warehouse",
        "predicate": "reefer_dock",
        "condition": "",
        "operation": "set",
        "source_order": 2 * 1_000_000 + 0 + 1,
        "source_quote": QUOTE,
    }
    assert fact.metadata["ciar_source_observed_at"] == "2026-11-01T10:00:00Z"
    assert "ciar_revision_proposal" not in fact.metadata


@pytest.mark.unit
def test_bind_source_omits_source_time_unless_retained() -> None:
    status, fact = _bind(_proposal())

    assert status == "bound"
    assert "ciar_source_observed_at" not in fact.metadata


@pytest.mark.unit
def test_bind_source_clears_stale_admission_metadata() -> None:
    fact = _fact(None, ciar_revision_admitted=True, ciar_revision={"old": 1})

    status = _extractor().bind_source(fact, SEGMENT_TEXT, SOURCE_URI)

    assert status == "no_proposal"
    assert "ciar_revision_admitted" not in fact.metadata
    assert "ciar_revision" not in fact.metadata


@pytest.mark.unit
@pytest.mark.parametrize(
    ("proposal", "natural", "expected"),
    [
        (None, True, "no_proposal"),
        ("not-a-dict", True, "invalid_proposal"),
        (_proposal(operation="none"), True, "no_proposal"),
        (_proposal(operation="none"), False, "invalid_operation"),
        (_proposal(source_quote=""), True, "missing_quote"),
        (_proposal(source_quote=None), True, "missing_quote"),
        (_proposal(source_quote="dock 9 for chilled goods"), True, "quote_outside_segment"),
        (_proposal(source_quote="Noted, dock 7"), True, "unmatched_authority"),
        (_proposal(subject="Tallinn"), True, "subject_outside_quote"),
        (_proposal(subject=" "), True, "subject_outside_quote"),
        (_proposal(condition="on weekends"), True, "condition_outside_quote"),
        (_proposal(operation="delete"), True, "invalid_operation"),
        (_proposal(operation="revoke"), True, "unconfirmed_revocation"),
        (_proposal(predicate="Reefer Dock"), True, "invalid_predicate"),
        (_proposal(predicate=None), True, "invalid_predicate"),
    ],
)
def test_bind_source_rejections(proposal: Any, natural: bool, expected: str) -> None:
    status, fact = _bind(proposal, natural=natural)

    assert status == expected
    assert "ciar_revision" not in fact.metadata
    assert fact.source_uri is None


@pytest.mark.unit
def test_bind_source_rejects_quote_repeated_in_two_source_turns() -> None:
    turns = [*TURNS, {"role": "user", "turn_id": "t4", "content": f"Again: {QUOTE}."}]

    status, _ = _bind(_proposal(), turns=turns)

    assert status == "ambiguous_authority"


@pytest.mark.unit
def test_natural_subject_must_match_a_whole_word() -> None:
    natural_status, _ = _bind(_proposal(subject="ware"), natural=True)
    legacy_status, _ = _bind(_proposal(subject="ware", predicate="Any Predicate"), natural=False)

    assert natural_status == "subject_outside_quote"
    assert legacy_status == "bound"


@pytest.mark.unit
def test_natural_drops_now_condition_except_for_instructions() -> None:
    status, fact = _bind(_proposal(condition="now"))
    instruction_status, _ = _bind(_proposal(condition="now"), fact_type=FactType.INSTRUCTION)

    assert status == "bound"
    assert fact.metadata["ciar_revision"]["condition"] == ""
    assert instruction_status == "condition_outside_quote"


@pytest.mark.unit
def test_natural_condition_is_casefolded() -> None:
    turns = [{"role": "user", "turn_id": "t1", "content": "On Weekends the warehouse uses dock 9."}]
    quote = "On Weekends the warehouse uses dock 9"

    status, fact = _bind(_proposal(source_quote=quote, condition="On Weekends"), turns=turns)

    assert status == "bound"
    assert fact.metadata["ciar_revision"]["condition"] == "on weekends"


@pytest.mark.unit
def test_revoke_requires_explicit_revocation_wording() -> None:
    turns = [{"role": "user", "turn_id": "t1", "content": "The warehouse no longer uses dock 7."}]

    status, fact = _bind(
        _proposal(source_quote="The warehouse no longer uses dock 7", operation="revoke"), turns=turns
    )

    assert status == "bound"
    assert fact.metadata["ciar_revision"]["operation"] == "revoke"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("hedge", "natural", "expected"),
    [
        ("maybe", True, "bound_uncertain"),
        ("maybe", False, "bound_uncertain"),
        ("is planning to", True, "bound_uncertain"),
        ("is planning to", False, "bound"),
    ],
)
def test_tentative_quotes_lower_certainty(hedge: str, natural: bool, expected: str) -> None:
    quote = f"The warehouse {hedge} use dock 7"
    turns = [{"role": "user", "turn_id": "t1", "content": f"{quote}."}]

    status, fact = _bind(_proposal(source_quote=quote), natural=natural, turns=turns)

    assert status == expected
    assert fact.certainty == (0.5 if expected == "bound_uncertain" else 0.9)


@pytest.mark.unit
def test_natural_first_person_subject_binds_to_session_user() -> None:
    turns = [{"role": "user", "turn_id": "t1", "content": "I moved to Berlin last month."}]

    status, fact = _bind(
        _proposal(subject="I", predicate="home_city", source_quote="I moved to Berlin"), turns=turns
    )

    assert status == "bound"
    assert fact.metadata["ciar_revision"]["subject"] == "@session-user"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("role", "content", "expected"),
    [
        ("system", "I moved to Berlin last month.", "unconfirmed_speaker"),
        ("user", "Anna said I moved to Berlin last month.", "unconfirmed_speaker"),
        ("user", 'The caption reads "I moved to Berlin last month".', "quoted_speaker"),
    ],
)
def test_natural_first_person_subject_requires_the_user_speaking(
    role: str, content: str, expected: str
) -> None:
    turns = [{"role": role, "turn_id": "t1", "content": content}]

    status, _ = _bind(
        _proposal(subject="I", predicate="home_city", source_quote="I moved to Berlin"), turns=turns
    )

    assert status == expected



# YAAM-REQ-0040: speaker binding of user self-facts.


@pytest.mark.unit
@pytest.mark.parametrize(
    ("content", "quote"),
    [
        ("Jazz records from the fifties have always been a comfort to me.",
         "records from the fifties have always been a comfort to me"),
        ("According to the quiz, my learning style is visual.", "my learning style is visual"),
        ("Anna said she loves Berlin. I moved to Berlin last month.", "I moved to Berlin"),
    ],
)
def test_first_person_forms_and_sentence_scoped_attribution_bind(content: str, quote: str) -> None:
    turns = [{"role": "user", "turn_id": "t1", "content": content}]

    status, fact = _bind(_proposal(subject="I", predicate="trait", source_quote=quote), turns=turns)

    assert status == "bound"
    assert fact.metadata["ciar_revision"]["subject"] == "@session-user"
    assert "ciar_speaker_inferred" not in fact.metadata


@pytest.mark.unit
@pytest.mark.parametrize(
    "content",
    [
        "According to my sister, my learning style is visual.",
        "My boss told me my learning style is visual.",
    ],
)
def test_reported_speech_in_the_quote_sentence_stays_unconfirmed(content: str) -> None:
    turns = [{"role": "user", "turn_id": "t1", "content": content}]

    status, _ = _bind(
        _proposal(subject="I", predicate="trait", source_quote="my learning style is visual"), turns=turns
    )

    assert status == "unconfirmed_speaker"


PRONOUNLESS_TURN = ("Yes, a steady routine helps. Joining the Tuesday choir, led by a retired organist, "
                    "has been a joy. I sing every week now.")
PRONOUNLESS_QUOTE = "Joining the Tuesday choir, led by a retired organist, has been a joy."


@pytest.mark.unit
def test_pronounless_quote_is_unconfirmed_when_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(replay.PRONOUNLESS_SELF_ENV, "0")
    turns = [{"role": "user", "turn_id": "t1", "content": PRONOUNLESS_TURN}]

    status, _ = _bind(
        _proposal(subject="I", predicate="mentor", source_quote=PRONOUNLESS_QUOTE), turns=turns
    )

    assert status == "unconfirmed_speaker"


@pytest.mark.unit
def test_pronounless_quote_binds_uncertain_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(replay.PRONOUNLESS_SELF_ENV, "1")
    turns = [{"role": "user", "turn_id": "t1", "content": PRONOUNLESS_TURN}]

    status, fact = _bind(
        _proposal(subject="I", predicate="mentor", source_quote=PRONOUNLESS_QUOTE), turns=turns
    )

    assert status == "bound_uncertain"
    assert fact.certainty == 0.5
    assert fact.metadata["ciar_speaker_inferred"] is True
    assert fact.metadata["ciar_revision"]["subject"] == "@session-user"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("role", "content", "quote"),
    [
        ("user", "Regular breaks are important.", "Regular breaks are important."),
        ("user", "I agree. Her new job starts in May.", "Her new job starts in May."),
        ("user", "I agree. Marta Kalnina moved to Riga.", "Marta Kalnina moved to Riga."),
        ("user", 'I read the caption. "Promoted to shift lead."', "Promoted to shift lead."),
        ("system", "I agree. Promoted to shift lead.", "Promoted to shift lead."),
    ],
)
def test_pronounless_quote_rejections_when_enabled(
    monkeypatch: pytest.MonkeyPatch, role: str, content: str, quote: str
) -> None:
    monkeypatch.setenv(replay.PRONOUNLESS_SELF_ENV, "1")
    turns = [{"role": role, "turn_id": "t1", "content": content}]

    status, _ = _bind(_proposal(subject="I", predicate="status", source_quote=quote), turns=turns)

    assert status in {"unconfirmed_speaker", "quoted_speaker"}


@pytest.mark.unit
def test_pronounless_flag_defaults_on_and_rejects_unknown_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(replay.PRONOUNLESS_SELF_ENV, raising=False)
    assert replay.pronounless_self_binding() is True
    monkeypatch.setenv(replay.PRONOUNLESS_SELF_ENV, "yes")

    with pytest.raises(ReplayUnavailable):
        replay.pronounless_self_binding()

# --- Checkpoints and journals ---------------------------------------------


@pytest.mark.unit
def test_digest_is_key_order_independent() -> None:
    assert replay.digest({"a": 1, "b": [1, 2]}) == replay.digest({"b": [1, 2], "a": 1})
    assert replay.canonical({"é": 1}) == '{"é":1}'.encode()


@pytest.mark.unit
def test_checkpoint_round_trip_and_size_bound(private_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = private_root / "batch-1.json"
    replay.write_checkpoint(path, {"phases": {}, "request_sha256": "x"})

    assert replay.read_checkpoint(path) == {"phases": {}, "request_sha256": "x"}
    assert replay.read_checkpoint(private_root / "missing.json") is None
    assert [p.name for p in private_root.iterdir()] == ["batch-1.json"]

    monkeypatch.setattr(replay, "MAX_JOURNAL_BYTES", 10)
    with pytest.raises(ReplayUnavailable):
        replay.write_checkpoint(path, {"phases": {"too": "large"}})
    with pytest.raises(ReplayUnavailable):
        replay.read_checkpoint(path)


@pytest.mark.unit
def test_journal_requires_private_directory(tmp_path: Path) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o755)

    with pytest.raises(ReplayUnavailable), replay.session_journal(shared, "yaam-test:s1"):
        pass


@pytest.mark.unit
def test_journal_rejects_concurrent_operation_on_same_session(private_root: Path) -> None:
    with replay.session_journal(private_root, "yaam-test:s1") as journal:
        assert journal.name == replay.digest("yaam-test:s1")
        with pytest.raises(ReplayConflict), replay.session_journal(private_root, "yaam-test:s1"):
            pass
        with replay.session_journal(private_root, "yaam-test:s2"):
            pass


@pytest.mark.unit
@pytest.mark.asyncio
async def test_checkpoint_stage_runs_model_call_once(private_root: Path) -> None:
    path = private_root / "batch-1.json"
    calls: list[int] = []

    async def invoke() -> dict[str, int]:
        calls.append(1)
        return {"value": len(calls)}

    first = await ReplayCheckpoint(path, "sha").stage("extract-0", invoke)
    second = await ReplayCheckpoint(path, "sha").stage("extract-0", invoke)

    assert first == second == {"value": 1}
    assert calls == [1]


@pytest.mark.unit
def test_checkpoint_rejects_different_request(private_root: Path) -> None:
    path = private_root / "batch-1.json"
    ReplayCheckpoint(path, "sha-a")

    with pytest.raises(ReplayConflict):
        ReplayCheckpoint(path, "sha-b")


@pytest.mark.unit
@pytest.mark.asyncio
async def test_interrupted_model_stage_is_never_redispatched(private_root: Path) -> None:
    path = private_root / "batch-1.json"

    async def interrupted() -> None:
        raise RuntimeError("provider timeout")

    with pytest.raises(RuntimeError):
        await ReplayCheckpoint(path, "sha").stage("answer", interrupted)

    async def retry() -> str:  # pragma: no cover - must not run
        raise AssertionError("redispatched an ambiguous stage")

    with pytest.raises(ReplayConflict):
        await ReplayCheckpoint(path, "sha").stage("answer", retry)


# --- Windows and ranking ----------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize("sizes", [[10], [3000] * 9, [9000, 1, 9000, 1, 9000, 1, 9000], [20000] * 5])
def test_replay_windows_keep_contiguous_complete_coverage(sizes: list[int]) -> None:
    turns = [{"role": "user" if i % 2 else "assistant", "content": "x" * size} for i, size in enumerate(sizes)]

    windows = replay.replay_windows(turns)

    assert 1 <= len(windows) <= REPLAY_MAX_SEGMENTS
    assert [i for window in windows for i in window.turn_indices] == list(range(len(sizes)))
    assert all(window.turn_indices for window in windows)
    assert all(window.message_count == len(window.turn_indices) for window in windows)


@pytest.mark.unit
def test_rank_prefers_query_overlap_and_keeps_order_on_ties() -> None:
    def make(fact_id: str, content: str, predicate: str | None = None) -> Fact:
        metadata = {"ciar_revision": {"predicate": predicate}} if predicate else {}
        return Fact(fact_id=fact_id, session_id="s", content=content, metadata=metadata)

    facts = [
        make("a", "Shipment arrives on Monday"),
        make("b", "Weather was cold"),
        make("c", "The reefer container uses dock seven", "reefer_dock"),
        make("d", "Office closes early"),
    ]

    ranked = replay.rank_replay_facts(facts, "Which dock does the reefer use?")
    unchanged = replay.rank_replay_facts(facts, "What was it?")

    assert [f.fact_id for f in ranked] == ["c", "a", "b", "d"]
    assert unchanged == facts


# --- Empty extraction procedure fallback (natural_source) -------------------


def _segment_checkpoint(private_root: Path, turn_indices: list[int]) -> ReplayCheckpoint:
    checkpoint = ReplayCheckpoint(private_root / "batch-2.json", "sha")
    checkpoint.state["phases"]["segments"] = {
        "result": [{"segment_id": "seg-1", "turn_indices": turn_indices}]
    }
    return checkpoint


@pytest.mark.unit
@pytest.mark.asyncio
async def test_empty_extraction_records_system_procedures_of_its_window(
    private_root: Path, mocker
) -> None:
    inner = mocker.Mock()
    inner.extract_facts = mocker.AsyncMock(return_value=[])
    checkpoint = _segment_checkpoint(private_root, [0, 1, 2])
    metadata = {"source_uri": SOURCE_URI, "topic_segment_id": "seg-1", "session_id": "yaam-test:s1"}
    extractor = CheckpointedExtractor(inner, checkpoint, TURNS, 2, natural=True, batch_id="b1")

    facts = await extractor.extract_facts(SEGMENT_TEXT, metadata)

    assert facts == []
    assert len(extractor.procedures) == 1
    procedure = extractor.procedures[0]
    assert procedure["text"] == TURNS[2]["content"]
    assert procedure["source_role"] == "system"
    assert procedure["kind"] == "procedure_source"
    assert procedure["source_uri"] == "l1:yaam-test:s1:batch:b1:turn:t3"
    assert procedure["source_order"] == 2 * 1_000_000 + 2 + 1
    assert procedure["source_timestamp"] == "2026-11-01T09:00:00Z"
    assert procedure["source_id"].startswith("ciar-procedure-")
    replay_metadata = inner.extract_facts.call_args.args[1]
    assert replay_metadata["ciar_replay"] is True
    assert replay_metadata["ciar_natural_revision"] is True

    again = CheckpointedExtractor(inner, checkpoint, TURNS, 2, natural=True, batch_id="b1")
    await again.extract_facts(SEGMENT_TEXT, metadata)

    assert inner.extract_facts.await_count == 1
    assert again.procedures == extractor.procedures


@pytest.mark.unit
@pytest.mark.asyncio
async def test_nonempty_extraction_records_no_procedures(private_root: Path, mocker) -> None:
    inner = mocker.Mock()
    inner.extract_facts = mocker.AsyncMock(return_value=[_fact(_proposal())])
    checkpoint = _segment_checkpoint(private_root, [0, 1, 2])
    metadata = {"source_uri": SOURCE_URI, "topic_segment_id": "seg-1", "session_id": "yaam-test:s1"}
    extractor = CheckpointedExtractor(inner, checkpoint, TURNS, 2, natural=True, batch_id="b1")

    facts = await extractor.extract_facts(SEGMENT_TEXT, metadata)

    assert extractor.procedures == []
    assert facts[0].metadata["ciar_binding_status"] == "bound"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_empty_extraction_without_unique_window_fails_closed(private_root: Path, mocker) -> None:
    inner = mocker.Mock()
    inner.extract_facts = mocker.AsyncMock(return_value=[])
    checkpoint = _segment_checkpoint(private_root, [0])
    metadata = {"source_uri": SOURCE_URI, "topic_segment_id": "seg-unknown", "session_id": "yaam-test:s1"}
    extractor = CheckpointedExtractor(inner, checkpoint, TURNS, 2, natural=True, batch_id="b1")

    with pytest.raises(ReplayUnavailable):
        await extractor.extract_facts(SEGMENT_TEXT, metadata)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_extraction_count_is_bounded(private_root: Path, mocker) -> None:
    inner = mocker.Mock()
    inner.extract_facts = mocker.AsyncMock(return_value=[_fact()] * 81)
    checkpoint = _segment_checkpoint(private_root, [0])
    extractor = CheckpointedExtractor(inner, checkpoint, TURNS, 2)

    with pytest.raises(ReplayUnavailable):
        await extractor.extract_facts(SEGMENT_TEXT, {"source_uri": SOURCE_URI})


# --- Service query: evidence packing per profile ---------------------------


SESSION = project_scoped_session_id("s1", PROJECT)
PROCEDURES = [
    {
        "source_id": f"ciar-procedure-{n}",
        "source_uri": f"l1:{SESSION}:batch:b1:turn:p{n}",
        "source_role": "system",
        "kind": "procedure_source",
        "source_order": 1_000_000 + n,
        "text": f"Procedure {n}: confirm the dock before dispatch.",
    }
    for n in (1, 2)
]


def _bound_fact(fact_id: str = "f-bound", status: str = "bound") -> Fact:
    return Fact(
        fact_id=fact_id,
        session_id=SESSION,
        content="Riga reefers use dock 7",
        source_uri=f"{SOURCE_URI}:turn:t1",
        metadata={
            "ciar_replay_key": fact_id,
            "ciar_binding_status": status,
            "ciar_source_observed_at": "2026-11-01T10:00:00Z",
            "ciar_revision": {
                "subject": "warehouse", "predicate": "reefer_dock", "condition": "",
                "operation": "set", "source_order": 1_000_001, "source_quote": QUOTE,
            },
        },
    )


class _Memory:
    def __init__(self, mocker, facts: list[Fact], policy: str = "scoped_revision") -> None:
        self.promotion_engine = mocker.Mock(
            promotion_policy_mode="hybrid_gate", contradiction_policy_mode=policy
        )
        self.facts = facts
        self.read_calls: list[dict[str, Any]] = []
        self.llm_client = mocker.Mock()
        self.llm_client.generate = mocker.AsyncMock(
            return_value=LLMResponse(
                text="Dock 7.", provider="local", model="qwen",
                usage={"input_tokens": 10}, metadata={"finish_reason": "stop"},
            )
        )

    async def read_current_l2(self, session: str, limit: int, condition: Any = None,
                              min_ciar: float | None = None) -> list[Fact]:
        self.read_calls.append({"session": session, "limit": limit, "condition": condition})
        return self.facts


def _service(mocker, monkeypatch, root: Path, profile: str, facts: list[Fact],
             *, procedures: list[dict[str, Any]] | None = None,
             prior_receipt: dict[str, Any] | None = None) -> tuple[CiarReplayService, _Memory]:
    monkeypatch.setenv("YAAM_CIAR_REPLAY_PROFILE", profile)
    memory = _Memory(mocker, facts)
    service = CiarReplayService(memory, PROJECT, root)
    with replay.session_journal(root, SESSION) as journal:
        state: dict[str, Any] = {
            "request_sha256": "prior",
            "phases": {},
            "receipt": prior_receipt or {"policy": "scoped_revision", "profile": profile},
        }
        if procedures is not None:
            state["procedure_sources"] = procedures
        replay.write_checkpoint(journal / "batch-1.json", state)
    return service, memory


def _payload(top_k: int = 3, operation_id: str = "op-1") -> dict[str, Any]:
    return {"session_id": "s1", "operation_id": operation_id, "query": "Which dock for reefers?", "top_k": top_k}


def _packed(memory: _Memory) -> list[dict[str, Any]]:
    prompt = memory.llm_client.generate.call_args.kwargs["prompt"]
    evidence = prompt.split("Evidence records:\n", 1)[1].split("\n\nTask:", 1)[0]
    return json.loads(evidence)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_natural_source_packs_procedures_before_facts(private_root, mocker, monkeypatch) -> None:
    service, memory = _service(mocker, monkeypatch, private_root, "natural_source", [_bound_fact()],
                               procedures=PROCEDURES)

    receipt = await service.query(_payload(top_k=3))

    packed = _packed(memory)
    assert [item["source_id"] for item in packed] == ["ciar-procedure-1", "ciar-procedure-2", "f-bound"]
    assert packed[2]["source_quote"] == QUOTE
    assert "source_scope" not in packed[2]
    assert receipt["procedure_prompt_source_ids"] == ["ciar-procedure-1", "ciar-procedure-2"]
    assert receipt["procedure_omitted_source_ids"] == []
    assert receipt["prompt_source_ids"] == ["f-bound"]
    assert receipt["prompt_quote_source_ids"] == ["f-bound"]
    assert receipt["answer"] == "Dock 7."
    assert receipt["finish_reason"] == "stop"
    assert memory.read_calls == [{"session": SESSION, "limit": 2049, "condition": None}]
    assert memory.llm_client.generate.call_args.kwargs["max_output_tokens"] == 4096


@pytest.mark.unit
@pytest.mark.asyncio
async def test_natural_source_reports_procedures_omitted_by_top_k(private_root, mocker, monkeypatch) -> None:
    service, memory = _service(mocker, monkeypatch, private_root, "natural_source", [_bound_fact()],
                               procedures=PROCEDURES)

    receipt = await service.query(_payload(top_k=1))

    assert [item["source_id"] for item in _packed(memory)] == ["ciar-procedure-1"]
    assert receipt["procedure_omitted_source_ids"] == ["ciar-procedure-2"]
    assert receipt["prompt_source_ids"] == []


@pytest.mark.unit
@pytest.mark.asyncio
async def test_natural_grounded_delivers_source_time_and_scope(private_root, mocker, monkeypatch) -> None:
    facts = [_bound_fact("f-bound"), _bound_fact("f-uncertain", status="bound_uncertain")]
    service, memory = _service(mocker, monkeypatch, private_root, "natural_grounded", facts)

    receipt = await service.query(_payload(top_k=3))

    bound, uncertain = _packed(memory)
    assert bound["source_timestamp"] == "2026-11-01T10:00:00Z"
    assert bound["source_scope"] == {
        "subject": "warehouse", "predicate": "reefer_dock", "condition": "",
        "operation": "set", "source_order": 1_000_001,
    }
    assert set(uncertain) == {"source_id", "source_uri", "text"}
    assert "procedure_prompt_source_ids" not in receipt


@pytest.mark.unit
@pytest.mark.asyncio
async def test_legacy_profile_sends_plain_evidence(private_root, mocker, monkeypatch) -> None:
    service, memory = _service(mocker, monkeypatch, private_root, "legacy", [_bound_fact()])

    await service.query(_payload(top_k=5))

    assert _packed(memory) == [
        {"source_id": "f-bound", "source_uri": f"{SOURCE_URI}:turn:t1", "text": "Riga reefers use dock 7"}
    ]
    assert memory.read_calls[0]["limit"] == 5
    assert memory.llm_client.generate.call_args.kwargs["max_output_tokens"] == 1024


@pytest.mark.unit
@pytest.mark.asyncio
async def test_query_is_answered_once_per_operation(private_root, mocker, monkeypatch) -> None:
    service, memory = _service(mocker, monkeypatch, private_root, "natural_grounded", [_bound_fact()])

    first = await service.query(_payload())
    second = await service.query(_payload())

    assert first == second
    assert memory.llm_client.generate.await_count == 1


@pytest.mark.unit
@pytest.mark.asyncio
async def test_retained_evidence_is_journaled_before_dispatch(private_root, mocker, monkeypatch) -> None:
    monkeypatch.setenv("YAAM_CIAR_REPLAY_RETAIN_EVIDENCE", "1")
    service, memory = _service(mocker, monkeypatch, private_root, "natural_grounded", [_bound_fact()])
    memory.llm_client.generate.side_effect = RuntimeError("provider down")

    with pytest.raises(RuntimeError):
        await service.query(_payload())

    path = private_root / replay.digest(SESSION) / f"query-{replay.digest('op-1')}.json"
    answer_input = replay.read_checkpoint(path)["answer_input"]
    assert answer_input["candidate_source_ids"] == ["f-bound"]
    assert answer_input["packed"][0]["source_id"] == "f-bound"
    with pytest.raises(ReplayConflict):
        await service.query(_payload())


@pytest.mark.unit
@pytest.mark.asyncio
async def test_unsupported_answer_token_profile_is_rejected(private_root, mocker, monkeypatch) -> None:
    monkeypatch.setenv("YAAM_CIAR_REPLAY_ANSWER_TOKENS", "2048")
    service, memory = _service(mocker, monkeypatch, private_root, "natural_source", [], procedures=[])

    with pytest.raises(ReplayUnavailable):
        await service.query(_payload())
    memory.llm_client.generate.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("profile", "prior_receipt"),
    [
        ("natural_grounded", {"policy": "off", "profile": "natural_grounded"}),
        ("natural_grounded", {"policy": "scoped_revision", "profile": "natural"}),
        ("natural_source", {"policy": "scoped_revision", "profile": "natural_grounded"}),
    ],
)
async def test_query_requires_compatible_completed_batch(
    private_root, mocker, monkeypatch, profile: str, prior_receipt: dict[str, Any]
) -> None:
    service, memory = _service(mocker, monkeypatch, private_root, profile, [_bound_fact()],
                               prior_receipt=prior_receipt)

    with pytest.raises(ReplayConflict):
        await service.query(_payload())
    memory.llm_client.generate.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_query_rejects_evidence_from_another_session(private_root, mocker, monkeypatch) -> None:
    foreign = _bound_fact().model_copy(update={"session_id": "yaam-test:other"})
    service, memory = _service(mocker, monkeypatch, private_root, "natural_grounded", [foreign])

    with pytest.raises(ReplayUnavailable):
        await service.query(_payload())
    memory.llm_client.generate.assert_not_awaited()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_batch_requires_completed_previous_receipt(private_root, mocker, monkeypatch) -> None:
    monkeypatch.setenv("YAAM_CIAR_REPLAY_PROFILE", "natural_source")
    service = CiarReplayService(_Memory(mocker, []), PROJECT, private_root)

    with pytest.raises(ReplayConflict):
        await service.batch({"session_id": "s1", "sequence": 2, "batch_id": "b2", "turns": TURNS})


@pytest.mark.unit
@pytest.mark.parametrize(
    ("promotion", "contradiction", "profile"),
    [
        ("legacy", "scoped_revision", "natural_source"),
        ("hybrid_gate", "latest_wins", "natural_source"),
        ("hybrid_gate", "scoped_revision", "unknown"),
    ],
)
def test_service_rejects_unsupported_runtime(
    private_root, mocker, monkeypatch, promotion: str, contradiction: str, profile: str
) -> None:
    monkeypatch.setenv("YAAM_CIAR_REPLAY_PROFILE", profile)
    memory = _Memory(mocker, [])
    memory.promotion_engine.promotion_policy_mode = promotion
    memory.promotion_engine.contradiction_policy_mode = contradiction

    with pytest.raises(ReplayUnavailable):
        CiarReplayService(memory, PROJECT, private_root)
