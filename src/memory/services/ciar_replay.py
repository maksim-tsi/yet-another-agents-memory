"""Scoped, checkpointed CIAR replay over the ordinary promotion engine."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import stat
from collections import Counter
from contextlib import contextmanager
from copy import copy
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from src.memory.contradiction_policy import IncompleteRevisionScope
from src.memory.engines.promotion_engine import PromotionEngine
from src.memory.engines.topic_segmenter import REPLAY_MAX_SEGMENTS, TopicSegment, TopicSegmenter
from src.memory.models import Fact, FactType
from src.memory.namespace import project_scoped_session_id

MAX_EVIDENCE_BYTES = 16384
MAX_OUTPUT_TOKENS = 1024
MAX_JOURNAL_BYTES = 8 * 1024 * 1024
WINDOW_TARGET_BYTES = 8_000
NATURAL_PROFILES = frozenset({"natural", "natural_source", "natural_grounded"})
QUERY_STOP_WORDS = frozenset({
    "about", "and", "are", "can", "current", "did", "does", "for", "from", "has", "have",
    "how", "now", "that", "the", "this", "was", "were", "what", "when", "where", "which",
    "with", "would", "you", "your",
})


class ReplayConflict(Exception):
    """The supplied replay is out of order, conflicts, or has an ambiguous stage."""


class ReplayUnavailable(Exception):
    """The requested runtime or checkpoint is unavailable."""


# Recall fixes default on since the 2026-12-03 confirmation; "0" restores the pre-confirmation
# behaviour (docs/plan/2026-12-02-ciar-confirm-preregistration.md).
RETAIN_REVIEW_ONLY_ENV = "YAAM_CIAR_RETAIN_REVIEW_ONLY"
PREDICATE_CANON_ENV = "YAAM_CIAR_PREDICATE_CANON"
PRONOUNLESS_SELF_ENV = "YAAM_CIAR_PRONOUNLESS_SELF"
SESSION_USER_ANCHOR_ENV = "YAAM_CIAR_SESSION_USER_ANCHOR"
EXCLUDE_UNBOUND_SELF_ENV = "YAAM_CIAR_EXCLUDE_UNBOUND_SELF"
EXCLUDE_UNMATCHED_AUTHORITY_ENV = "YAAM_CIAR_EXCLUDE_UNMATCHED_AUTHORITY"
DATED_ANSWER_ENV = "YAAM_CIAR_DATED_ANSWER"
AS_OF_READ_ENV = "YAAM_CIAR_AS_OF_READ"
QUESTION_AS_OF = re.compile(r"\b(?:as of|by|on)\s+([A-Z][a-z]{2,8}\.? \d{1,2}, \d{4})")
DATED_ANSWER_INSTRUCTION = (
    " Records need not carry the task's exact date. For the state as of or by a date, answer from"
    " the latest applicable record at or before that date; if no applicable record is that early,"
    " answer from the earliest applicable record and give its date. For a change since a date, use"
    " the records after it. Do not say the information is missing only because no record carries"
    " the task's date."
)
BOUND_STATUSES = frozenset({"bound", "bound_uncertain"})
IDENTITY_PREDICATES = frozenset({"name", "full_name"})


def _binary_flag(name: str, error: str, default: str = "1") -> bool:
    value = os.environ.get(name, default)
    if value not in {"0", "1"}:
        raise ReplayUnavailable(error)
    return value == "1"


def review_only_retention() -> bool:
    """Whether bound REVIEW_ONLY replay facts are kept in L2 and read back (default on)."""
    return _binary_flag(RETAIN_REVIEW_ONLY_ENV, "unsupported review-only retention")


def predicate_canonicalization() -> bool:
    """Whether natural-profile predicates are canonicalized (default on)."""
    return _binary_flag(PREDICATE_CANON_ENV, "unsupported predicate canonicalization")


def pronounless_self_binding() -> bool:
    """Whether a pronoun-less quote from a first-person user turn may bind as uncertain (default on).

    YAAM-REQ-0040. On by default since the confirmation-cohort check of 2026-12-05; set 0 to turn off.
    """
    return _binary_flag(PRONOUNLESS_SELF_ENV, "unsupported pronoun-less self binding", default="1")


def session_user_anchor() -> bool:
    """Whether the answer prompt names the session user from their own bound name fact (default on).

    YAAM-REQ-0042. On by default since the confirmation-cohort check of 2026-12-05; set 0 to turn off.
    """
    return _binary_flag(SESSION_USER_ANCHOR_ENV, "unsupported session-user anchor", default="1")


def exclude_unbound_self() -> bool:
    """Whether first-person facts without a confirmed speaker are kept out of the prompt (default on).

    YAAM-REQ-0043. On by default since the confirmation-cohort check of 2026-12-05; set 0 to turn off.
    """
    return _binary_flag(EXCLUDE_UNBOUND_SELF_ENV, "unsupported unbound first-person exclusion", default="1")


def exclude_unmatched_authority() -> bool:
    """Whether facts whose quote matches no user or system turn are kept out of the prompt (default off).

    YAAM-REQ-0046. Experimental: measure on a cohort before changing the default.
    """
    return _binary_flag(EXCLUDE_UNMATCHED_AUTHORITY_ENV, "unsupported unmatched-authority exclusion", default="0")


def dated_answer() -> bool:
    """Whether the answer instruction tells the generator how to use record dates (default off).

    YAAM-REQ-0044. Experimental: measure on a cohort before changing the default.
    """
    return _binary_flag(DATED_ANSWER_ENV, "unsupported dated answer instruction", default="0")


def as_of_read() -> bool:
    """Whether a dated question reads memory as of its date (default off).

    YAAM-REQ-0045. Experimental: measure on a cohort before changing the default.
    """
    return _binary_flag(AS_OF_READ_ENV, "unsupported as-of read", default="0")


def question_as_of(query: str) -> date | None:
    """The date of an "as of / by / on <date>" question; None for "since" or undated questions."""
    from src.memory.contradiction_policy import parse_calendar_date

    match = QUESTION_AS_OF.search(query)
    return parse_calendar_date(match.group(1)) if match else None


def unmatched_authority(fact: Fact) -> bool:
    """A fact whose source quote matched no user or system turn when it was bound (YAAM-REQ-0046).

    Such quotes come from assistant turns or are misquoted; facts with no recorded status are kept.
    """
    return fact.metadata.get("ciar_binding_status") == "unmatched_authority"


def unbound_first_person(fact: Fact) -> bool:
    """A first-person fact whose recorded binding did not confirm a speaker (YAAM-REQ-0043).

    Facts with no recorded status (legacy or non-replay writes) are never treated as unbound.
    """
    status = fact.metadata.get("ciar_binding_status")
    return (isinstance(status, str) and status not in BOUND_STATUSES
            and FIRST_PERSON_SOURCE.search(fact.content) is not None)


def session_user_identity(facts: list[Fact]) -> Fact | None:
    """The latest certain name fact bound to ``@session-user``, i.e. stated by the user.

    Only the ``@session-user`` subject qualifies: binding gives it only to quotes from the
    user's own turns (YAAM-REQ-0040), so an assistant's "my name is" never anchors the user.
    """
    best: tuple[int, Fact] | None = None
    for fact in facts:
        revision = fact.metadata.get("ciar_revision")
        if (fact.metadata.get("ciar_binding_status") != "bound" or not isinstance(revision, dict)
                or revision.get("subject") != "@session-user"
                or revision.get("predicate") not in IDENTITY_PREDICATES
                or revision.get("operation") != "set"):
            continue
        order = revision.get("source_order") if isinstance(revision.get("source_order"), int) else -1
        if best is None or order > best[0]:
            best = (order, fact)
    return best[1] if best else None


def canonical(payload: Any) -> bytes:
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                      allow_nan=False).encode()


def digest(payload: Any) -> str:
    return hashlib.sha256(canonical(payload)).hexdigest()


def write_checkpoint(path: Path, data: dict[str, Any]) -> None:
    raw = canonical(data)
    if len(raw) > MAX_JOURNAL_BYTES:
        raise ReplayUnavailable("replay checkpoint exceeds the runtime bound")
    with NamedTemporaryFile(dir=path.parent, prefix=".phase-", delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write(raw)
            output.flush()
            os.fsync(output.fileno())
            os.replace(temporary, path)
            parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(parent)
            finally:
                os.close(parent)
        finally:
            temporary.unlink(missing_ok=True)


def read_checkpoint(path: Path) -> dict[str, Any] | None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_JOURNAL_BYTES:
            raise ReplayUnavailable("invalid replay checkpoint file")
        return json.load(source)


def require_private_dir(path: Path) -> None:
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ReplayUnavailable("replay checkpoint directory must be private and runtime-owned")


@contextmanager
def session_journal(root: Path, session: str):
    require_private_dir(root)
    path = root / digest(session)
    path.mkdir(mode=0o700, exist_ok=True)
    require_private_dir(path)
    with os.fdopen(os.open(path / "lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), "rb") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ReplayConflict("session already has an active replay operation") from exc
        yield path


class ReplayCheckpoint:
    def __init__(self, path: Path, request_sha: str) -> None:
        self.path = path
        prior = read_checkpoint(path)
        self.state = prior if prior is not None else {"request_sha256": request_sha, "phases": {}}
        if self.state["request_sha256"] != request_sha:
            raise ReplayConflict("operation key is already bound to a different request or policy")
        if prior is None:
            write_checkpoint(path, self.state)

    async def stage(self, key: str, invoke) -> Any:
        phases = self.state["phases"]
        if key in phases:
            if "result" not in phases[key]:
                raise ReplayConflict("model stage dispatched without a durable result")
            return phases[key]["result"]
        phases[key] = {}
        write_checkpoint(self.path, self.state)
        phases[key]["result"] = await invoke()
        write_checkpoint(self.path, self.state)
        return phases[key]["result"]

    def complete(self, result: dict[str, Any]) -> dict[str, Any]:
        self.state["receipt"] = result
        write_checkpoint(self.path, self.state)
        return result


def replay_windows(turns: list[dict[str, Any]]) -> list[TopicSegment]:
    """Preserve contiguous verbatim turn coverage on the opted-in replay route."""
    sizes = [len(turn["content"].encode()) for turn in turns]
    target = max(WINDOW_TARGET_BYTES, (sum(sizes) + REPLAY_MAX_SEGMENTS - 1) // REPLAY_MAX_SEGMENTS)
    windows: list[list[int]] = [[]]
    window_bytes = 0
    for index, size in enumerate(sizes):
        if windows[-1] and window_bytes + size > target and len(windows) < REPLAY_MAX_SEGMENTS:
            windows.append([])
            window_bytes = 0
        windows[-1].append(index)
        window_bytes += size
    return [
        TopicSegment(
            topic="Ordered conversation",
            summary="Verbatim source turns in chronological order.",
            turn_indices=indices,
            certainty=0.9,
            impact=0.9,
            participant_count=len({turns[index]["role"] for index in indices}),
            message_count=len(indices),
        )
        for indices in windows
    ]


class CheckpointedSegmenter:
    def __init__(self, inner: Any, checkpoint: ReplayCheckpoint, windows: bool = False) -> None:
        self.windows = windows
        self.inner = copy(inner) if isinstance(inner, TopicSegmenter) else inner
        if isinstance(self.inner, TopicSegmenter):
            self.inner.min_turns = 1  # Explicit history batches include their natural tail.
            self.inner.max_turns = 80
        self.checkpoint = checkpoint

    async def segment_turns(self, turns: list[dict[str, Any]], metadata: dict[str, Any]) -> list[TopicSegment]:
        async def record() -> list[dict[str, Any]]:
            if self.windows:
                segments = replay_windows(turns)
            else:
                segments = await self.inner.segment_turns(turns, metadata | {"ciar_replay": True})
            if len(segments) > REPLAY_MAX_SEGMENTS:
                raise ReplayUnavailable("replay segment count exceeds runtime bound")
            return [segment.model_dump(mode="json") for segment in segments]

        cached = await self.checkpoint.stage("segments", record)
        return [TopicSegment.model_validate(row) for row in cached]


FIRST_PERSON_SOURCE = re.compile(r"\b(?:i|me|my|mine|myself)\b", re.I)
# "According to" a test, report or record is not third-party speech; "according to" a person is.
THIRD_PARTY_ATTRIBUTION = re.compile(
    r"\b(?:said|says|wrote|told me|asked)\b|\baccording to\b(?!\s+(?:(?:the|a|an|my|our)\s+)?"
    r"(?:[\w-]+\s+)?(?:tests?|quiz(?:zes)?|assessments?|results?|reports?|records?|surveys?|data|"
    r"documents?|scans?)\b)", re.I
)
THIRD_PERSON_PRONOUN = re.compile(r"\b(?:he|she|they|him|her|hers|his|them|their|theirs)\b", re.I)
LEADING_PROPER_NAME = re.compile(r"^(?![A-Z][a-z]+ing\b)[A-Z][a-z]+\s+[A-Z][a-z]+\b")
SENTENCE_END = re.compile(r"[.!?](?:\s|$)")


def quote_sentence(content: str, quote: str) -> str:
    """The sentence(s) of a turn that hold the first occurrence of quote."""
    start = content.find(quote)
    end = start + len(quote)
    before = [m.end() for m in SENTENCE_END.finditer(content, 0, start)]
    after = SENTENCE_END.search(content, end)
    return content[before[-1] if before else 0:after.end() if after else len(content)]


TENTATIVE_SOURCE = re.compile(
    r"\b(?:maybe|might|possibly|likely|unconfirmed|tentative|suspected|not sure|thinking about|"
    r"considering|plan(?:ning)? to|hope to)\b", re.I
)


class CheckpointedExtractor:
    def __init__(self, inner: Any, checkpoint: ReplayCheckpoint, turns: list[dict], sequence: int,
                 *, natural: bool = False, batch_id: str | None = None,
                 retain_source_time: bool = False) -> None:
        self.inner = inner
        self.checkpoint = checkpoint
        self.turns = turns
        self.sequence = sequence
        self.natural = natural
        self.batch_id = batch_id
        self.retain_source_time = retain_source_time
        self.procedures: list[dict[str, Any]] = []
        self.index = 0

    async def extract_facts(self, text: str, metadata: dict[str, Any]) -> list[Fact]:
        key = f"extract-{self.index}"
        self.index += 1

        async def record() -> list[dict[str, Any]]:
            replay_metadata = metadata | {"ciar_replay": True, "ciar_natural_revision": self.natural}
            facts = await self.inner.extract_facts(text, replay_metadata)
            if len(facts) > 80:
                raise ReplayUnavailable("replay extraction count exceeds runtime bound")
            for fact in facts:
                fact.metadata["ciar_binding_status"] = self.bind_source(fact, text, metadata["source_uri"])
            return [fact.model_dump(mode="json") for fact in facts]

        cached = await self.checkpoint.stage(key, record)
        if self.batch_id is not None and not cached:
            self._record_empty_window_sources(metadata)
        return [Fact.model_validate(row) for row in cached]

    def _record_empty_window_sources(self, metadata: dict[str, Any]) -> None:
        segment_id = metadata["topic_segment_id"]
        segments = self.checkpoint.state["phases"]["segments"]["result"]
        matches = [segment for segment in segments if segment["segment_id"] == segment_id]
        if len(matches) != 1:
            raise ReplayUnavailable("empty extraction has no unique source window")
        session = metadata["session_id"]
        for index in matches[0]["turn_indices"]:
            turn = self.turns[index]
            if turn["role"] != "system":
                continue
            ref = digest([session, self.batch_id, self.sequence, index, turn["turn_id"]])
            source = {
                "source_id": f"ciar-procedure-{ref}",
                "source_uri": f"l1:{session}:batch:{self.batch_id}:turn:{turn['turn_id']}",
                "source_role": "system",
                "kind": "procedure_source",
                "source_order": self.sequence * 1_000_000 + index + 1,
                "text": turn["content"],
            }
            if turn.get("timestamp"):
                source["source_timestamp"] = turn["timestamp"]
            self.procedures.append(source)

    def bind_source(self, fact: Fact, text: str, source_uri: str) -> str:
        fact.metadata.pop("ciar_revision_admitted", None)
        fact.metadata.pop("ciar_revision", None)
        fact.metadata.pop("ciar_speaker_inferred", None)
        if self.retain_source_time:
            fact.metadata.pop("ciar_source_observed_at", None)
        proposal = fact.metadata.pop("ciar_revision_proposal", None)
        if not isinstance(proposal, dict):
            return "no_proposal" if proposal is None else "invalid_proposal"
        if self.natural and proposal.get("operation") == "none":
            return "no_proposal"
        quote = proposal.get("source_quote")
        if not isinstance(quote, str) or not quote:
            return "missing_quote"
        if quote not in text:
            return "quote_outside_segment"
        # Version order is assigned from the first unique native source match.
        matches = [(index, turn) for index, turn in enumerate(self.turns)
                   if turn["role"] in {"user", "system"} and quote in turn["content"]]
        if len(matches) != 1:
            return "unmatched_authority" if not matches else "ambiguous_authority"
        index, turn = matches[0]
        subject = proposal.get("subject")
        is_self = isinstance(subject, str) and subject.casefold() in {"i", "my"}
        speaker_inferred = False
        if self.natural and is_self:
            # YAAM-REQ-0040: the user must be the speaker of the quote's own sentence.
            pronoun = FIRST_PERSON_SOURCE.search(quote)
            prefix = turn["content"].partition(quote)[0]
            if turn["role"] != "user" or THIRD_PARTY_ATTRIBUTION.search(quote_sentence(turn["content"], quote)):
                return "unconfirmed_speaker"
            if pronoun is None:
                if not (pronounless_self_binding() and FIRST_PERSON_SOURCE.search(turn["content"])
                        and not THIRD_PERSON_PRONOUN.search(quote)
                        and not LEADING_PROPER_NAME.search(quote.strip())):
                    return "unconfirmed_speaker"
                speaker_inferred = True
            else:
                prefix += quote[:pronoun.start()]
            if prefix.count('"') % 2 or prefix.count("“") > prefix.count("”"):
                return "quoted_speaker"
            subject = "@session-user"
        elif not isinstance(subject, str) or not subject.strip() or subject.casefold() not in quote.casefold() or (self.natural and not re.search(rf"(?<!\w){re.escape(subject)}(?!\w)", quote, re.I)):
            return "subject_outside_quote"
        condition = proposal.get("condition")
        operation = proposal.get("operation")
        if (self.natural and fact.fact_type != FactType.INSTRUCTION
                and isinstance(condition, str) and condition.casefold() in {"now", "currently", "nowadays"}):
            condition = ""
        if not isinstance(condition, str) or (condition and condition.casefold() not in quote.casefold()):
            return "condition_outside_quote"
        if operation not in {"set", "revoke"}:
            return "invalid_operation"
        if operation == "revoke" and not re.search(
            r"\b(revoke[ds]?|withdraw[n]?|retire[ds]?|rescind[eds]*|no longer|do not)\b", quote, re.I
        ):
            return "unconfirmed_revocation"
        uncertain = bool(TENTATIVE_SOURCE.search(quote)) if self.natural else bool(
            re.search(r"\b(maybe|might|possibly|likely|unconfirmed|tentative|suspected)\b", quote, re.I)
        )
        if speaker_inferred:
            fact.metadata["ciar_speaker_inferred"] = True
            uncertain = True
        if uncertain:
            fact.certainty = min(fact.certainty, 0.5)
        predicate = proposal.get("predicate")
        if self.natural:
            if not isinstance(predicate, str) or not re.fullmatch(r"[a-z][a-z0-9_]{1,47}", predicate):
                return "invalid_predicate"
            from src.memory.services.ciar_predicates import canonical_predicate
            if predicate_canonicalization():
                canonical = canonical_predicate(predicate)
                if canonical != predicate:
                    fact.metadata["ciar_predicate_raw"] = predicate
                    predicate = canonical
            condition = condition.casefold()
        fact.source_uri = f"{source_uri}:turn:{turn['turn_id']}"
        fact.metadata["ciar_revision"] = {
            "subject": subject, "predicate": predicate, "condition": condition, "operation": operation,
            "source_order": self.sequence * 1_000_000 + index + 1, "source_quote": quote,
        }
        if self.retain_source_time and turn.get("timestamp"):
            fact.metadata["ciar_source_observed_at"] = turn["timestamp"]
        return "bound_uncertain" if uncertain else "bound"



def rank_replay_facts(facts: list[Fact], query: str) -> list[Fact]:
    """Order applicable evidence by query overlap, preserving CIAR order on ties."""
    terms = set(re.findall(r"[^\W_]{3,}", query.casefold())) - QUERY_STOP_WORDS
    if not terms:
        return facts

    def overlap(fact: Fact) -> tuple[int, int]:
        revision = fact.metadata.get("ciar_revision")
        predicate = revision.get("predicate", "") if isinstance(revision, dict) else ""
        predicate_words = set(re.findall(r"[^\W_]{3,}", str(predicate or "").casefold()))
        content_words = set(re.findall(r"[^\W_]{3,}", fact.content.casefold()))
        return len(terms & (content_words | predicate_words)), len(terms & predicate_words)

    return sorted(facts, key=overlap, reverse=True)


class CiarReplayService:
    def __init__(self, memory: Any, project: str, root: Path, embedder: Any = None) -> None:
        engine = getattr(memory, "promotion_engine", None)
        if engine is None or engine.promotion_policy_mode != "hybrid_gate":
            raise ReplayUnavailable("CIAR hybrid promotion engine unavailable")
        if engine.contradiction_policy_mode not in {"off", "scoped_revision"}:
            raise ReplayUnavailable("runtime is not configured for the paired CIAR replay")
        self.memory = memory
        self.engine = engine
        # Optional async callable list[str] -> list[list[float]] for semantic ranking (YAAM-REQ-0041).
        self.embedder = embedder
        self.project = project
        self.root = root
        self.profile = os.environ.get("YAAM_CIAR_REPLAY_PROFILE", "legacy")
        if self.profile not in {"legacy", "windows", *NATURAL_PROFILES}:
            raise ReplayUnavailable("unsupported CIAR replay profile")
        self.policy = engine.contradiction_policy_mode
        self.natural = self.profile in NATURAL_PROFILES
        self.retain_evidence = os.environ.get("YAAM_CIAR_REPLAY_RETAIN_EVIDENCE") == "1"

    def _compatible_batch(self, checkpoint: dict[str, Any] | None) -> bool:
        receipt = checkpoint.get("receipt", {}) if checkpoint else {}
        return receipt.get("policy") == self.policy and (
            self.profile not in {"natural_source", "natural_grounded"}
            or receipt.get("profile") == self.profile
        )

    async def batch(self, payload: dict[str, Any]) -> dict[str, Any]:
        session = project_scoped_session_id(payload["session_id"], self.project)
        sequence = payload["sequence"]
        turns = payload["turns"]
        request_sha = digest([self.policy, payload] if self.profile == "legacy" else [self.policy, self.profile, payload])
        with session_journal(self.root, session) as journal:
            previous = read_checkpoint(journal / f"batch-{sequence - 1}.json") if sequence > 1 else None
            if sequence > 1 and not self._compatible_batch(previous):
                raise ReplayConflict("previous replay batch has no compatible completed receipt")
            checkpoint = ReplayCheckpoint(journal / f"batch-{sequence}.json", request_sha)
            if "receipt" in checkpoint.state:
                return checkpoint.state["receipt"]
            extractor = CheckpointedExtractor(
                self.engine.extractor, checkpoint, turns, sequence, natural=self.natural,
                batch_id=payload["batch_id"] if self.profile == "natural_source" else None,
                retain_source_time=self.profile == "natural_grounded",
            )
            engine = PromotionEngine(
                l1_tier=self.engine.l1, l2_tier=self.engine.l2,
                topic_segmenter=CheckpointedSegmenter(self.engine.segmenter, checkpoint, self.profile != "legacy"),
                fact_extractor=extractor,
                ciar_scorer=self.engine.scorer,
                # One flag governs both the store and the read path of review-only retention.
                config={**self.engine.config, "retain_review_only_bound": review_only_retention()},
                telemetry_stream=self.engine.telemetry_stream,
            )
            stats = await engine.replay_batch(session, payload["batch_id"], sequence, turns)
            if stats.get("errors") or stats.get("error"):
                if any("result" not in phase for phase in checkpoint.state["phases"].values()):
                    raise ReplayConflict("replay has an ambiguous model stage")
                raise ReplayUnavailable("replay writeback did not complete")
            fact_ids = set(stats["stored_fact_ids"])
            version_source_ids = []
            if fact_ids:
                # Confirm every write regardless of CIAR: retained low-priority facts are stored at
                # the L2 floor but read back with their recomputed (lower) score.
                facts = await engine.l2.query_by_session(session, min_ciar_score=0.0, limit=2049)
                confirmed = {f.fact_id for f in facts if f.session_id == session and f.source_uri}
                version_source_ids = sorted(
                    f.fact_id for f in facts
                    if f.fact_id in fact_ids and f.session_id == session and f.source_uri
                    and f.metadata.get("ciar_revision_admitted")
                )
                if not fact_ids <= confirmed or len(version_source_ids) != stats["facts_revision_admitted"]:
                    raise ReplayUnavailable("replay scoped source readback did not confirm all writes")
            binding = Counter(
                fact["metadata"].get("ciar_binding_status", "unrecorded")
                for key, phase in checkpoint.state["phases"].items() if key.startswith("extract-")
                for fact in phase["result"]
            )
            source_receipt = {}
            if self.profile == "natural_source":
                prior_sources = previous.get("procedure_sources", []) if previous else []
                checkpoint.state["procedure_sources"] = [*prior_sources, *extractor.procedures]
                source_receipt["procedure_source_ids"] = [
                    source["source_id"] for source in extractor.procedures
                ]
            return checkpoint.complete({
                "status": "success", "batch_sha256": digest(turns), "policy": self.policy,
                **source_receipt,
                "binding_outcomes": dict(binding), "versions_stored": stats["facts_revision_admitted"],
                "segments_extracted": stats["segments_promoted"], "profile": self.profile,
                "version_source_ids": version_source_ids,
                "promotion_calls": stats["promotion_calls"], "facts_extracted": stats["facts_extracted"],
                "facts_promoted": stats["facts_promoted"], "scored_facts": stats["scored_facts"],
                "source_ids": sorted(fact_ids), "model_stages": len(checkpoint.state["phases"]),
                "extraction_sha256": digest([
                    [tuple(f.get(name) for name in ("content", "fact_type", "fact_category", "certainty", "impact"))
                     for f in phase["result"]]
                    for key, phase in sorted(checkpoint.state["phases"].items()) if key.startswith("extract-")
                ]),
            })

    def batch_receipt(self, session_id: str, sequence: int) -> dict[str, Any] | None:
        session = project_scoped_session_id(session_id, self.project)
        with session_journal(self.root, session) as journal:
            checkpoint = read_checkpoint(journal / f"batch-{sequence}.json")
            receipt = checkpoint.get("receipt") if checkpoint else None
            if receipt and receipt["policy"] == self.policy:
                return receipt
            return None

    async def query(self, payload: dict[str, Any]) -> dict[str, Any]:
        session = project_scoped_session_id(payload["session_id"], self.project)
        request_sha = digest([self.policy, payload] if self.profile == "legacy" else [self.policy, self.profile, payload])
        with session_journal(self.root, session) as journal:
            batches = sorted(journal.glob("batch-*.json"), key=lambda file: int(file.stem.split("-")[-1]))
            last = read_checkpoint(batches[-1]) if batches else None
            if not self._compatible_batch(last):
                raise ReplayConflict("no compatible completed replay available for this session")
            checkpoint = ReplayCheckpoint(journal / f"query-{digest(payload['operation_id'])}.json", request_sha)
            if "receipt" in checkpoint.state:
                return checkpoint.state["receipt"]
            try:
                read_kwargs: dict[str, Any] = {"min_ciar": 0.0} if review_only_retention() else {}
                as_of = question_as_of(payload["query"]) if self.natural and as_of_read() else None
                if as_of is not None:
                    read_kwargs["as_of"] = as_of
                    checkpoint.state["as_of"] = as_of.isoformat()
                facts = await self.memory.read_current_l2(
                    session, limit=2049 if self.natural else payload["top_k"],
                    condition=payload.get("condition"), **read_kwargs,
                )
                # Retained low-priority facts sort after all others; stable within each group.
                facts = sorted(facts, key=lambda fact: bool(fact.metadata.get("ciar_low_priority")))
            except IncompleteRevisionScope as exc:
                raise ReplayUnavailable("current revision scope is incomplete") from exc
            if any(fact.session_id != session for fact in facts):
                raise ReplayUnavailable("unexpected scope in CIAR readback")
            candidates = [fact.fact_id for fact in facts] if self.retain_evidence else []
            identity = None
            if self.natural and session_user_anchor():
                identity = session_user_identity(facts)
            excluded_unbound = 0
            if self.natural and exclude_unbound_self():
                # YAAM-REQ-0043: first-person text with no confirmed speaker may be an assistant's
                # sentence copied by the extractor; drop it before ranking so its slot is refilled.
                kept = [fact for fact in facts if not unbound_first_person(fact)]
                excluded_unbound = len(facts) - len(kept)
                facts = kept
            excluded_unmatched = 0
            if self.natural and exclude_unmatched_authority():
                # YAAM-REQ-0046: a quote found in no user or system turn is not the user's word,
                # whatever its grammatical person; drop it before ranking so its slot is refilled.
                kept = [fact for fact in facts if not unmatched_authority(fact)]
                excluded_unmatched = len(facts) - len(kept)
                facts = kept
            if self.natural:
                if len(facts) > 2048:
                    raise ReplayUnavailable("natural ranking scope exceeds runtime bound")
                from src.memory.services.ciar_ranking import (
                    EMBEDDING_RANKING_MODES,
                    rank_by_embedding,
                    rank_subject_aware,
                    replay_ranking_mode,
                )
                try:
                    ranking = replay_ranking_mode()
                except ValueError as exc:
                    raise ReplayUnavailable("unsupported replay ranking") from exc
                if ranking in EMBEDDING_RANKING_MODES:
                    if self.embedder is None:
                        raise ReplayUnavailable("semantic ranking requires an embedding provider")
                    try:
                        facts = await rank_by_embedding(facts, payload["query"], ranking, self.embedder)
                    except (ValueError, OSError) as exc:
                        raise ReplayUnavailable("semantic ranking failed") from exc
                else:
                    ranker = rank_subject_aware if ranking == "subject_aware" else rank_replay_facts
                    facts = ranker(facts, payload["query"])
                facts = facts[:payload["top_k"]]
                checkpoint.state["ranking"] = {
                    "mode": ranking, "embedding_model": getattr(self.embedder, "model", None)
                    if ranking in EMBEDDING_RANKING_MODES else None,
                }
            normalized = []
            for fact in facts:
                evidence = {"source_id": fact.fact_id, "source_uri": fact.source_uri, "text": fact.content}
                if (self.natural and fact.metadata.get("ciar_replay_key") == fact.fact_id
                        and fact.metadata.get("ciar_binding_status") == "bound"):
                    revision = fact.metadata.get("ciar_revision", {})
                    quote = revision.get("source_quote") if isinstance(revision, dict) else None
                    if isinstance(quote, str) and len(quote.encode()) <= 2048:
                        evidence["source_quote"] = quote
                    if self.profile == "natural_grounded" and isinstance(revision, dict):
                        evidence["source_scope"] = {
                            key: revision[key] for key in ("subject", "predicate", "condition", "operation", "source_order")
                            if key in revision
                        }
                        if observed := fact.metadata.get("ciar_source_observed_at"):
                            evidence["source_timestamp"] = observed
                normalized.append(evidence)
            procedures = last.get("procedure_sources", []) if self.profile == "natural_source" else []
            packed: list[dict[str, Any]] = []
            packed_procedure_ids: list[str] = []
            omitted_procedure_ids: list[str] = []
            for item in procedures:
                if len(packed) == payload["top_k"] or len(canonical([*packed, item])) > MAX_EVIDENCE_BYTES:
                    omitted_procedure_ids.append(item["source_id"])
                    continue
                packed.append(item)
                packed_procedure_ids.append(item["source_id"])
            for item in normalized:
                if len(packed) == payload["top_k"] or len(canonical([*packed, item])) > MAX_EVIDENCE_BYTES:
                    break
                packed.append(item)
            prompt = f"Evidence records:\n{canonical(packed).decode()}\n\nTask: {payload['query']}"
            anchor_item = None
            if identity is not None:
                # YAAM-REQ-0042: the user's own name fact, outside the evidence slots.
                revision = identity.metadata["ciar_revision"]
                anchor_item = {"source_id": identity.fact_id, "text": identity.content,
                               "source_quote": revision.get("source_quote")}
                prompt = f"Session user (the person this memory belongs to):\n{canonical(anchor_item).decode()}\n\n{prompt}"

            async def answer() -> dict[str, Any]:
                instruction = ("Answer the task using applicable supplied evidence. "
                               "When the evidence is insufficient, say what is missing.")
                max_tokens = MAX_OUTPUT_TOKENS
                if self.natural:
                    max_tokens = int(os.environ.get("YAAM_CIAR_REPLAY_ANSWER_TOKENS", "4096"))
                    if max_tokens not in {1024, 4096}:
                        raise ReplayUnavailable("unsupported natural answer profile")
                    instruction += (" Give the exact value or instruction stated in the applicable evidence. "
                                    "Use the source quote to confirm the wording when present. "
                                    "Follow the task's output format and avoid repetition.")
                    if dated_answer():
                        instruction += DATED_ANSWER_INSTRUCTION
                if anchor_item is not None:
                    # Only bound records carry the user as subject; first-person text alone may be
                    # copied from an assistant turn and must not become the user's statement.
                    instruction += (" Records whose source_scope subject is @session-user are the session "
                                    "user's own statements about themselves. Other first-person records "
                                    "have no confirmed speaker.")
                if self.retain_evidence:
                    checkpoint.state["answer_input"] = {
                        "candidate_source_ids": candidates,
                        "packed": packed, "prompt": prompt, "system_instruction": instruction,
                        "temperature": 0.0, "max_output_tokens": max_tokens,
                    }
                    write_checkpoint(checkpoint.path, checkpoint.state)
                result = await self.memory.llm_client.generate(
                    prompt=prompt, system_instruction=instruction, temperature=0.0,
                    max_output_tokens=max_tokens,
                )
                observation = {}
                if self.retain_evidence and (attempt := result.metadata.get("ciar_provider_attempt_id")):
                    observation["provider_attempt_id"] = attempt
                return {"answer": result.text, "finish_reason": result.metadata.get("finish_reason"),
                        "answer_model": result.model, "usage": result.usage, **observation}

            outcome = await checkpoint.stage("answer", answer)
            procedure_receipt = {}
            if self.profile == "natural_source":
                procedure_receipt = {
                    "procedure_prompt_source_ids": packed_procedure_ids,
                    "procedure_omitted_source_ids": omitted_procedure_ids,
                }
            return checkpoint.complete({
                "status": "success", "policy": self.policy, "prompt_sha256": digest(prompt),
                **procedure_receipt,
                "source_ids": [item["source_id"] for item in normalized],
                "prompt_source_ids": [
                    item["source_id"] for item in packed if item.get("kind") != "procedure_source"
                ],
                "prompt_quote_source_ids": [item["source_id"] for item in packed if "source_quote" in item],
                **({"session_user_source_id": anchor_item["source_id"]} if anchor_item else {}),
                **({"excluded_unbound_first_person": excluded_unbound} if exclude_unbound_self() else {}),
                **({"excluded_unmatched_authority": excluded_unmatched} if exclude_unmatched_authority() else {}),
                **({"as_of": checkpoint.state["as_of"]} if "as_of" in checkpoint.state else {}),
                **outcome,
            })
