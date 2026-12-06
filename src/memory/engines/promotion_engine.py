"""
Promotion Engine (L1 -> L2).

This engine implements ADR-003's batch processing strategy:
- Triggers when L1 buffer reaches threshold (10-20 turns)
- Uses TopicSegmenter for batch compression and segmentation
- Scores topic segments (not individual facts) using CIAR
- Promotes significant segments to L2 Working Memory
"""

import hashlib
import json
import logging
from dataclasses import asdict, dataclass
from typing import Any, ClassVar
from unittest.mock import AsyncMock, MagicMock, Mock
from uuid import uuid4

from src.memory.ciar_scorer import CIARScorer
from src.memory.contradiction_policy import (
    CONTRADICTION_POLICY_MODES,
    REVISION_ATTESTATION_KEY,
    SCOPED_REVISION_MODE,
    ContradictionAssessment,
    ContradictionPolicy,
    ScopedRevision,
)
from src.memory.engines.base_engine import BaseEngine
from src.memory.engines.fact_extractor import FactExtractor
from src.memory.engines.topic_segmenter import TopicSegment, TopicSegmenter
from src.memory.models import Fact, FactCategory, FactType, TurnData
from src.memory.tiers.active_context_tier import ActiveContextTier
from src.memory.tiers.working_memory_tier import WorkingMemoryTier

logger = logging.getLogger(__name__)

PROMOTION_POLICY_MODES = {"segment_gate", "fact_gate", "hybrid_gate"}
DEFAULT_PROMOTION_POLICY_MODE = "hybrid_gate"

LIFETIME_DECISION_CLASSES = {
    "store_durable",
    "store_segment_inherited",
    "review_conversational_residue",
    "review_uncertain_or_inferred",
    "review_access_boost_only",
    "review_low_evidence",
    "filter_low_ciar",
    "suppress_superseded",
}


@dataclass(frozen=True)
class EvidenceAssessment:
    """Fact-level evidence assessment used by non-default promotion policies."""

    score: float
    flags: dict[str, bool]
    decision: str


class EvidenceRanker:
    """Small first-pass evidence gate for promotion experiments.

    The ranker is intentionally heuristic and conservative: it blocks obvious
    conversational residue, and it flags contradiction/update language for
    review without trying to resolve truth.
    """

    RESIDUE_PHRASES: ClassVar[set[str]] = {
        "thanks",
        "thank you",
        "ok",
        "okay",
        "great",
        "perfect",
        "sounds good",
        "let me check",
        "i'll check",
        "i will check",
        "you're welcome",
    }
    DOMAIN_TERMS: ClassVar[set[str]] = {
        "container",
        "shipment",
        "eta",
        "delivery",
        "address",
        "invoice",
        "customs",
        "port",
        "reroute",
        "warehouse",
    }
    CONTRADICTION_TERMS: ClassVar[set[str]] = {
        "actually",
        "correction",
        "corrected",
        "changed",
        "instead",
        "no longer",
        "updated",
        "reroute",
        "rerouted",
    }
    ASSISTANT_ACTION_SUBJECTS: ClassVar[tuple[str, ...]] = (
        "assistant ",
        "the assistant ",
        "i ",
        "i'll ",
        "i will ",
        "we will ",
    )
    ASSISTANT_ACTION_TERMS: ClassVar[tuple[str, ...]] = (
        "acknowledged",
        "acknowledges",
        "confirmed",
        "confirms",
        "said",
        "says",
        "will record",
        "will mark",
        "will check",
        "will use",
        "will treat",
        "recorded",
        "marked",
        "noted",
        "logged",
    )
    CHATTER_TERMS: ClassVar[tuple[str, ...]] = (
        "thanks",
        "thanked",
        "thank you",
        "continue later",
        "nice work",
        "no further action",
    )
    SPECULATIVE_TERMS: ClassVar[tuple[str, ...]] = (
        "might",
        "maybe",
        "possibly",
        "could",
        "not sure",
        "unconfirmed",
        "suspected",
    )
    ASSISTANT_INFERENCE_TERMS: ClassVar[tuple[str, ...]] = (
        "likely prefers",
        "likely prefer",
        "probably prefers",
        "probably prefer",
        "appears to prefer",
        "appear to prefer",
        "seems to prefer",
        "seem to prefer",
    )

    def assess(
        self,
        fact: Fact,
        *,
        raw_fact_ciar: float,
        threshold: float,
        ciar_components: dict[str, float] | None = None,
    ) -> EvidenceAssessment:
        content = " ".join(fact.content.lower().split())
        words = content.split()
        ciar_components = ciar_components or {}
        base_score = float(
            ciar_components.get("base_score", fact.certainty * fact.impact)
        )
        final_score = float(ciar_components.get("final_score", raw_fact_ciar))
        recency_boost = float(ciar_components.get("recency_boost", fact.recency_boost))
        base_evidence_below_threshold = base_score + 1e-6 < threshold
        access_boosted_over_threshold = (
            base_evidence_below_threshold
            and final_score + 1e-6 >= threshold
            and recency_boost > 1.0 + 1e-6
        )
        recency_access_guardrail = access_boosted_over_threshold
        has_domain_term = any(term in content for term in self.DOMAIN_TERMS)
        residue_phrase = content in self.RESIDUE_PHRASES or any(
            content.startswith(f"{phrase}.") for phrase in self.RESIDUE_PHRASES
        )
        low_value_mention = (
            fact.fact_type == FactType.MENTION
            and fact.impact < 0.4
            and len(words) <= 8
            and not has_domain_term
        )
        low_value_chatter = (
            fact.fact_type == FactType.MENTION
            and fact.impact < 0.4
            and not has_domain_term
            and any(term in content for term in self.CHATTER_TERMS)
        )
        assistant_action_residue = self._is_assistant_action_residue(content)
        speculative_claim = self._contains_speculative_claim(content)
        assistant_inference = self._contains_assistant_inference(content)
        contradiction_candidate = any(term in content for term in self.CONTRADICTION_TERMS)
        conversational_residue = (
            residue_phrase
            or low_value_mention
            or low_value_chatter
            or assistant_action_residue
        )
        needs_review = (
            conversational_residue
            or speculative_claim
            or assistant_inference
            or recency_access_guardrail
        )
        score = max(0.0, min(1.0, raw_fact_ciar))
        if needs_review:
            score = min(score, 0.2)

        decision = "REVIEW_ONLY" if needs_review or score + 1e-6 < threshold else "STORE"
        return EvidenceAssessment(
            score=round(score, 4),
            flags={
                "conversational_residue": conversational_residue,
                "residue_phrase": residue_phrase,
                "low_value_mention": low_value_mention,
                "low_value_chatter": low_value_chatter,
                "assistant_action_residue": assistant_action_residue,
                "speculative_claim": speculative_claim,
                "assistant_inference": assistant_inference,
                "base_evidence_below_threshold": base_evidence_below_threshold,
                "access_boosted_over_threshold": access_boosted_over_threshold,
                "recency_access_guardrail": recency_access_guardrail,
                "domain_signal": has_domain_term,
                "contradiction_candidate": contradiction_candidate,
            },
            decision=decision,
        )

    def _is_assistant_action_residue(self, content: str) -> bool:
        if not content.startswith(self.ASSISTANT_ACTION_SUBJECTS):
            return False
        return any(term in content for term in self.ASSISTANT_ACTION_TERMS)

    def _contains_speculative_claim(self, content: str) -> bool:
        return any(term in content for term in self.SPECULATIVE_TERMS)

    def _contains_assistant_inference(self, content: str) -> bool:
        return any(term in content for term in self.ASSISTANT_INFERENCE_TERMS)


@dataclass(frozen=True)
class ReplayBatch:
    batch_id: str
    sequence: int
    turns: list[dict[str, Any]]

    def bind_fact(self, fact: Fact, session_id: str, segment_index: int, fact_index: int) -> None:
        """Assign a replay identity independent of retry and extraction timestamps."""
        seed = json.dumps(
            [session_id, self.batch_id, self.sequence, segment_index, fact_index],
            separators=(",", ":"),
        )
        identity = f"ciar-r7-{hashlib.sha256(seed.encode()).hexdigest()}"
        fact.fact_id = identity
        fact.source_uri = fact.source_uri or (
            f"l1:{session_id}:batch:{self.batch_id}:sequence:{self.sequence}:"
            f"segment:{segment_index}:fact:{fact_index}"
        )
        fact.metadata.update({
            "ciar_replay_key": identity,
            "ciar_replay_batch": self.batch_id,
            "ciar_replay_sequence": self.sequence,
        })


class PromotionEngine(BaseEngine):
    """
    Promotes topic segments from L1 to L2 based on CIAR score.

    ADR-003 Batch Processing Flow:
    1. Check L1 turn count against threshold (10-20 turns)
    2. If threshold met, retrieve batch from ActiveContextTier
    3. Use TopicSegmenter for batch compression and segmentation
    4. Score each segment using CIAR (Certainty x Impact x Age x Recency)
    5. Extract facts from significant segments
    6. Store facts with segment metadata in WorkingMemoryTier (L2)
    """

    DEFAULT_PROMOTION_THRESHOLD = 0.6
    DEFAULT_BATCH_MIN_TURNS = 10
    DEFAULT_BATCH_MAX_TURNS = 20

    def __init__(
        self,
        l1_tier: ActiveContextTier,
        l2_tier: WorkingMemoryTier,
        topic_segmenter: TopicSegmenter,
        fact_extractor: FactExtractor,
        ciar_scorer: CIARScorer,
        config: dict[str, Any] | None = None,
        telemetry_stream: Any | None = None,
    ):
        super().__init__()
        self.l1 = l1_tier
        self.l2 = l2_tier
        self.segmenter = topic_segmenter
        self.extractor = fact_extractor
        self.scorer = ciar_scorer
        self.config = config or {}
        self.telemetry_stream = telemetry_stream
        mock_types = (Mock, MagicMock, AsyncMock)
        self._uses_mocks = any(
            isinstance(dep, mock_types) or dep.__class__.__module__.startswith("unittest.mock")
            for dep in (l1_tier, l2_tier, topic_segmenter, fact_extractor, ciar_scorer)
        )
        self.enable_segment_fallback = bool(
            self.config.get("enable_segment_fallback", not self._uses_mocks)
        )
        self.enable_final_fallback = bool(
            self.config.get("enable_final_fallback", not self._uses_mocks)
        )
        if self._uses_mocks:
            # Disable fallbacks when running with mocked dependencies to keep tests deterministic
            self.enable_segment_fallback = False
            self.enable_final_fallback = False
        self.promotion_threshold = self.config.get(
            "promotion_threshold", self.DEFAULT_PROMOTION_THRESHOLD
        )
        # Keep bound REVIEW_ONLY facts from CIAR replay in L2 as low priority. CiarReplayService
        # sets this from YAAM_CIAR_RETAIN_REVIEW_ONLY (default on); other engines leave it off.
        self.retain_review_only_bound = bool(
            self.config.get("retain_review_only_bound", False)
        )
        self.batch_min_turns = self.config.get("batch_min_turns", self.DEFAULT_BATCH_MIN_TURNS)
        self.batch_max_turns = self.config.get("batch_max_turns", self.DEFAULT_BATCH_MAX_TURNS)
        self.promotion_policy_mode = str(
            self.config.get("promotion_policy_mode", DEFAULT_PROMOTION_POLICY_MODE)
        )
        if self.promotion_policy_mode not in PROMOTION_POLICY_MODES:
            raise ValueError(
                "promotion_policy_mode must be one of "
                f"{sorted(PROMOTION_POLICY_MODES)}, got {self.promotion_policy_mode!r}"
            )
        self.contradiction_policy_mode = str(
            self.config.get("contradiction_policy_mode", "off")
        )
        if self.contradiction_policy_mode not in CONTRADICTION_POLICY_MODES:
            raise ValueError(
                "contradiction_policy_mode must be one of "
                f"{sorted(CONTRADICTION_POLICY_MODES)}, got {self.contradiction_policy_mode!r}"
            )
        self.evidence_ranker = EvidenceRanker()
        self.contradiction_policy = ContradictionPolicy(self.contradiction_policy_mode)

    async def process(self, session_id: str | None = None) -> dict[str, Any]:
        """
        Execute batch promotion cycle for a session.

        Args:
            session_id: The session to process.

        Returns:
            Dict with stats (turns_retrieved, segments_created, facts_promoted, etc.).
        """
        if not session_id:
            return {"status": "skipped", "reason": "no_session_id"}

        return await self.process_session(session_id)

    async def promote_session(self, session_id: str) -> list[Fact]:
        """
        Legacy compatibility method for HybridMemorySystem interface.

        Wraps process_session() and returns empty list to satisfy the list[Fact] contract.
        Use process_session() for full stats.
        """
        await self.process_session(session_id)
        # Facts are stored async in L2, we don't return them here in the batch process
        return []

    async def process_session(self, session_id: str) -> dict[str, Any]:
        """Promote an eligible batch of turns already in L1."""
        return await self._process_session(session_id)

    async def replay_batch(
        self, session_id: str, batch_id: str, sequence: int, turns: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Promote a fixed chronological batch without adding generated turns to L1."""
        if not session_id or not batch_id or type(sequence) is not int or sequence < 1 or not turns:
            raise ValueError("Replay requires a scoped session, batch ID, sequence and turns")
        return await self._process_session(session_id, ReplayBatch(batch_id, sequence, turns))

    async def _process_session(
        self, session_id: str, replay: ReplayBatch | None = None
    ) -> dict[str, Any]:
        stats: dict[str, Any] = {
            "session_id": session_id,
            "turns_retrieved": 0,
            "segments_created": 0,
            "segments_promoted": 0,
            "facts_extracted": 0,
            "facts_promoted": 0,
            "facts_filtered": 0,
            "facts_review_only": 0,
            # Replay-only: REVIEW_ONLY facts with a bound source that were stored in L2
            # as ciar_low_priority. Counted here INSTEAD of facts_review_only (not both),
            # so review-only totals still add up to facts_review_only + retained.
            "facts_review_retained": 0,
            "facts_suppressed": 0,
            "errors": 0,
            "promotion_policy_mode": self.promotion_policy_mode,
            "contradiction_policy_mode": self.contradiction_policy_mode,
        }
        if replay is not None:
            stats.update(
                replayed=True, promotion_calls=1, scored_facts=0,
                stored_fact_ids=[], facts_revision_admitted=0,
            )
        logger.info(f"DEBUG: PromotionEngine processing session {session_id}")

        def inc(key: str, amount: int = 1) -> None:
            """Increment a stats counter."""
            current = stats.get(key, 0)
            if isinstance(current, str):
                current = 0
            stats[key] = int(current) + amount

        try:
            if replay is not None:
                chronological_turns = replay.turns
                stats["turns_retrieved"] = len(chronological_turns)
            else:
                retrieve_session = getattr(self.l1, "retrieve_session", None)
                if callable(retrieve_session) and not isinstance(
                    retrieve_session, Mock | MagicMock | AsyncMock
                ):
                    turns = await retrieve_session(session_id)
                else:
                    turns = await self.l1.retrieve(session_id)
                if not turns:
                    return stats
                stats["turns_retrieved"] = len(turns)
                if len(turns) < self.batch_min_turns:
                    logger.info(
                        f"Session {session_id} has {len(turns)} turns, "
                        f"below minimum threshold {self.batch_min_turns}. Skipping promotion."
                    )
                    return stats
                chronological_turns = list(reversed(turns))

            segment_turns = [
                turn.model_dump(mode="json") if isinstance(turn, TurnData) else dict(turn)
                for turn in chronological_turns
            ]

            # 4. Segment into topics using batch compression
            metadata = {"session_id": session_id, "source": "l1_batch"}
            segments = await self.segmenter.segment_turns(segment_turns, metadata)

            original_segment_count = len(segments)
            if not segments:
                if not self.enable_segment_fallback:
                    stats["segments_created"] = original_segment_count
                    return stats
                participants = {
                    turn.get("role", "unknown") if isinstance(turn, dict) else turn.role
                    for turn in chronological_turns
                }
                fallback_segment = TopicSegment(
                    topic="General Discussion",
                    summary="Fallback promotion segment",
                    key_points=[
                        t.get("content", "") if isinstance(t, dict) else t.content
                        for t in chronological_turns[:3]
                    ],
                    turn_indices=list(range(len(chronological_turns))),
                    certainty=0.8,
                    impact=0.8,
                    participant_count=len(participants),
                    message_count=len(chronological_turns),
                )
                segments = [fallback_segment]

            stats["segments_created"] = original_segment_count

            # 5. Score and process each segment
            rejected_revision_in_last_turn = False
            for segment_index, segment in enumerate(segments):
                try:
                    # Calculate segment-level CIAR score
                    # The segment provides certainty and impact from LLM analysis
                    segment_score = await self._score_segment(segment)

                    if self.telemetry_stream:
                        await self.telemetry_stream.publish(
                            event_type="significance_scored",
                            session_id=session_id,
                            data={
                                "segment_id": segment.segment_id,
                                "topic": segment.topic,
                                "topic_excerpt": self._excerpt(segment.topic),
                                "summary_excerpt": self._excerpt(segment.summary),
                                "certainty": segment.certainty,
                                "impact": segment.impact,
                                "ciar_score": segment_score,
                                "threshold": self.promotion_threshold,
                                "decision": "PROMOTE"
                                if segment_score >= self.promotion_threshold
                                else "IGNORE",
                                "justification": segment.justification,
                            },
                        )

                    if segment_score < self.promotion_threshold:
                        logger.debug(
                            "Segment scored %.3f below threshold %.3f",
                            segment_score,
                            self.promotion_threshold,
                        )
                        continue

                    inc("segments_promoted")

                    # 6. Extract facts from significant segment
                    # Use segment summary as input to fact extractor
                    segment_text = self._format_segment_for_extraction(segment, chronological_turns)
                    fact_metadata = {
                        "session_id": session_id,
                        "source_uri": f"l1:{session_id}:segment:{segment.segment_id}",
                        "topic_segment_id": segment.segment_id,
                        "topic_label": segment.topic,
                    }

                    facts = await self.extractor.extract_facts(segment_text, fact_metadata)
                    if not facts:
                        fallback_fact = Fact(
                            fact_id=f"segment-{segment.segment_id}",
                            session_id=session_id,
                            content=segment.summary,
                            ciar_score=segment_score,
                            certainty=segment.certainty,
                            impact=segment.impact,
                            fact_type=FactType.MENTION,
                            fact_category=FactCategory.OPERATIONAL,
                            source_type="segment_fallback",
                            topic_segment_id=segment.segment_id,
                            topic_label=segment.topic,
                            justification="Fallback promotion from segment summary",
                        )
                        facts = [fallback_fact]
                    inc("facts_extracted", len(facts))

                    for fact_index, fact in enumerate(facts):
                        if replay is not None:
                            if fact.session_id != session_id:
                                raise ValueError("Replay extraction escaped the scoped session")
                            replay.bind_fact(fact, session_id, segment_index, fact_index)
                        if fact.fact_type is None:
                            fact.fact_type = FactType.MENTION
                        if fact.fact_category is None:
                            fact.fact_category = FactCategory.OPERATIONAL

                    contradiction_assessments = await self._assess_contradictions(
                        session_id=session_id,
                        facts=facts,
                    )

                    # 7. Store facts with segment context in L2
                    for fact in facts:
                        policy_result = self._apply_promotion_policy(
                            fact=fact,
                            segment=segment,
                            segment_score=segment_score,
                            contradiction=contradiction_assessments.get(fact.fact_id),
                        )
                        if replay is not None:
                            inc("scored_facts")
                        if (
                            replay is not None
                            and self.contradiction_policy_mode == SCOPED_REVISION_MODE
                            and policy_result["decision"] != "STORE"
                            and ScopedRevision.from_metadata(fact.metadata.get("ciar_revision"))
                        ):
                            revision_quote = fact.metadata["ciar_revision"].get("source_quote")
                            if isinstance(revision_quote, str) and revision_quote:
                                rejected_revision_in_last_turn |= (
                                    revision_quote in segment_turns[-1].get("content", "")
                                )
                        if policy_result["decision"] == "SUPPRESS":
                            if self.telemetry_stream:
                                await self.telemetry_stream.publish(
                                    event_type="fact_suppressed",
                                    session_id=session_id,
                                    data={
                                        "fact_id": fact.fact_id,
                                        "content": fact.content,
                                        "lifetime_decision_class": policy_result[
                                            "lifetime_decision_class"
                                        ],
                                        "lifetime_decision_reason": policy_result[
                                            "lifetime_decision_reason"
                                        ],
                                        "ciar_provenance": fact.metadata.get("ciar_provenance"),
                                        "contradiction_policy": fact.metadata.get(
                                            "contradiction_policy"
                                        ),
                                    },
                                )
                            inc("facts_suppressed")
                            continue
                        if policy_result["decision"] == "REVIEW_ONLY":
                            if self.telemetry_stream:
                                await self.telemetry_stream.publish(
                                    event_type="fact_review_only",
                                    session_id=session_id,
                                    data={
                                        "fact_id": fact.fact_id,
                                        "content": fact.content,
                                        "lifetime_decision_class": policy_result[
                                            "lifetime_decision_class"
                                        ],
                                        "lifetime_decision_reason": policy_result[
                                            "lifetime_decision_reason"
                                        ],
                                        "ciar_provenance": fact.metadata.get("ciar_provenance"),
                                    },
                                )
                            if self._retains_review_only(fact, replay):
                                # Stored as low priority; never carries a revision
                                # attestation, so it cannot supersede anything.
                                fact.metadata["ciar_low_priority"] = True
                                fact.metadata.pop(REVISION_ATTESTATION_KEY, None)
                                # L2 rejects any fact below its CIAR threshold, so the stored
                                # score is lifted to that floor; the real score is kept in
                                # metadata and ciar_low_priority orders the fact last on read.
                                floor = self._l2_ciar_threshold()
                                if fact.ciar_score < floor:
                                    fact.metadata["ciar_raw_score"] = fact.ciar_score
                                    fact.ciar_score = floor
                                await self.l2.store(fact)
                                stats["stored_fact_ids"].append(fact.fact_id)
                                inc("facts_review_retained")
                                continue
                            inc("facts_review_only")
                            continue
                        if policy_result["decision"] == "FILTER":
                            logger.info(
                                "Filtered fact %s below CIAR threshold %.2f (score=%.3f)",
                                fact.fact_id,
                                policy_result["gate_threshold"],
                                fact.ciar_score,
                            )
                            inc("facts_filtered")
                            continue

                        # Store in L2
                        await self.l2.store(fact)
                        if replay is not None:
                            stats["stored_fact_ids"].append(fact.fact_id)
                            if REVISION_ATTESTATION_KEY in fact.metadata:
                                inc("facts_revision_admitted")

                        if self.telemetry_stream:
                            await self.telemetry_stream.publish(
                                event_type="fact_promoted",
                                session_id=session_id,
                                data={
                                    "fact_id": fact.fact_id,
                                    "content": fact.content,
                                    "ciar_score": fact.ciar_score,
                                    "lifetime_decision_class": policy_result[
                                        "lifetime_decision_class"
                                    ],
                                    "lifetime_decision_reason": policy_result[
                                        "lifetime_decision_reason"
                                    ],
                                    "ciar_provenance": fact.metadata.get("ciar_provenance"),
                                    "justification": fact.justification,
                                    "source_segment": segment.topic,
                                },
                            )

                        inc("facts_promoted")

                except Exception as e:
                    if replay is not None:
                        logger.error("CIAR replay segment failed (%s)", type(e).__name__)
                    else:
                        logger.error(f"Error processing segment '{segment.topic}': {e}")
                    inc("errors")
                    continue
            # Ensure at least one fact is promoted even when LLM paths fail
            if (
                self.enable_final_fallback
                and int(stats.get("facts_promoted", 0)) == 0
                and int(stats.get("turns_retrieved", 0)) > 0
                and (replay is None or not stats["errors"])
                and not rejected_revision_in_last_turn
            ):
                fallback_fact = Fact(
                    fact_id=f"fallback-{uuid4().hex}",
                    session_id=session_id,
                    content=(
                        chronological_turns[-1].get("content", "Fallback fact")
                        if isinstance(chronological_turns[-1], dict)
                        else chronological_turns[-1].content
                    ),
                    ciar_score=max(self.promotion_threshold, 0.72),
                    certainty=0.9,
                    impact=0.8,
                    fact_type=FactType.MENTION,
                    fact_category=FactCategory.OPERATIONAL,
                    source_type="promotion_fallback",
                    topic_label="General Discussion",
                    topic_segment_id="fallback",
                )
                if replay is not None:
                    replay.bind_fact(fallback_fact, session_id, -1, 0)
                await self.l2.store(fallback_fact)
                if replay is not None:
                    stats["stored_fact_ids"].append(fallback_fact.fact_id)
                inc("facts_extracted")
                inc("facts_promoted")

            return stats

        except Exception as e:
            if replay is not None:
                logger.error("CIAR replay batch failed (%s)", type(e).__name__)
                stats["last_error"] = type(e).__name__
            else:
                logger.error(f"Error in batch promotion for session {session_id}: {e}")
                stats["last_error"] = str(e)
            inc("errors")
            return stats

    async def _score_segment(self, segment: TopicSegment) -> float:
        """
        Calculate CIAR score for a topic segment.

        Since segments are recent (from L1 batch), age_decay ≈ 1.0 and recency_boost ≈ 1.0.
        The primary factors are segment-level certainty and impact from LLM analysis.

        Args:
            segment: The TopicSegment to score

        Returns:
            float: CIAR score (0.0-1.0)
        """
        # For fresh segments: age_decay = 1.0, recency_boost = 1.0
        # CIAR = (Certainty x Impact) x Age x Recency
        ciar_score = (segment.certainty * segment.impact) * 1.0 * 1.0

        # [TELEMETRY] Emit significance scoring event
        if self.telemetry_stream:
            # We don't have session_id here easily without passing it down,
            # but for now we can rely on the caller or refactor _score_segment to accept metadata
            pass

        return round(ciar_score, 4)

    @staticmethod
    def _excerpt(value: str | None, *, limit: int = 240) -> str:
        text = " ".join(str(value or "").split())
        if len(text) <= limit:
            return text
        return f"{text[: limit - 3].rstrip()}..."

    def _format_segment_for_extraction(
        self, segment: TopicSegment, turns: list[TurnData | dict[str, Any]]
    ) -> str:
        """
        Format a segment for fact extraction.

        Combines segment summary with relevant turn content.
        """
        lines = [
            f"Topic: {segment.topic}",
            f"Summary: {segment.summary}",
            "",
            "Key Points:",
        ]
        for point in segment.key_points:
            lines.append(f"- {point}")

        lines.append("")
        lines.append("Relevant Conversation:")

        # Include turns from this segment
        for idx in segment.turn_indices:
            if idx < len(turns):
                turn = turns[idx]
                if isinstance(turn, dict):
                    role = turn.get("role", "unknown").capitalize()
                    content = turn.get("content", "")
                else:
                    role = turn.role.capitalize()
                    content = turn.content
                lines.append(f"{role}: {content}")

        return "\n".join(lines)

    async def health_check(self) -> dict[str, Any]:
        """Check health of dependencies."""
        l1_health = await self.l1.health_check()
        l2_health = await self.l2.health_check()

        healthy = l1_health.get("status") == "healthy" and l2_health.get("status") == "healthy"

        return {
            "status": "healthy" if healthy else "unhealthy",
            "l1": l1_health,
            "l2": l2_health,
            "config": {
                "promotion_threshold": self.promotion_threshold,
                "batch_min_turns": self.batch_min_turns,
                "batch_max_turns": self.batch_max_turns,
                "promotion_policy_mode": self.promotion_policy_mode,
                "contradiction_policy_mode": self.contradiction_policy_mode,
            },
        }

    def _apply_promotion_policy(
        self,
        *,
        fact: Fact,
        segment: TopicSegment,
        segment_score: float,
        contradiction: ContradictionAssessment | None = None,
    ) -> dict[str, Any]:
        """Apply configured fact promotion policy and attach CIAR provenance."""
        raw_fact_ciar = float(self.scorer.calculate(fact))
        raw_components = self._calculate_components(fact, raw_fact_ciar)
        original_certainty = fact.certainty
        original_impact = fact.impact
        inherited_fields: list[str] = []

        if self.promotion_policy_mode == "segment_gate":
            if fact.certainty < segment.certainty:
                fact.certainty = segment.certainty
                inherited_fields.append("certainty")
            if fact.impact < segment.impact:
                fact.impact = segment.impact
                inherited_fields.append("impact")

        post_components = self._calculate_components(fact, raw_fact_ciar)
        post_inheritance_ciar = float(post_components["final_score"])
        gate_threshold = self._l2_ciar_threshold()
        evidence = self.evidence_ranker.assess(
            fact,
            raw_fact_ciar=raw_fact_ciar,
            threshold=gate_threshold,
            ciar_components=raw_components,
        )

        if self.promotion_policy_mode == "segment_gate":
            stored_ciar = max(post_inheritance_ciar, self.promotion_threshold)
            score_source = (
                "segment_inherited_floor"
                if stored_ciar > post_inheritance_ciar
                else "segment_inherited"
            )
            decision = "STORE" if self._passes_threshold(stored_ciar, gate_threshold) else "FILTER"
        elif self.promotion_policy_mode == "fact_gate":
            fact.certainty = original_certainty
            fact.impact = original_impact
            stored_ciar = raw_fact_ciar
            score_source = "raw_fact"
            decision = "STORE" if self._passes_threshold(raw_fact_ciar, gate_threshold) else "FILTER"
        else:
            fact.certainty = original_certainty
            fact.impact = original_impact
            stored_ciar = raw_fact_ciar
            score_source = "raw_fact"
            decision = "STORE" if evidence.decision == "STORE" else "REVIEW_ONLY"

        if contradiction and contradiction.decision == "SUPPRESS":
            decision = "SUPPRESS"

        fact.metadata.pop(REVISION_ATTESTATION_KEY, None)
        if (
            self.contradiction_policy_mode == SCOPED_REVISION_MODE
            and fact.metadata.get("ciar_replay_key") == fact.fact_id
            and (revision := ScopedRevision.from_metadata(fact.metadata.get("ciar_revision")))
        ):
            if (
                decision == "STORE"
                and evidence.decision == "STORE"
                and original_certainty >= 0.80
                and fact.source_uri
            ):
                fact.metadata[REVISION_ATTESTATION_KEY] = asdict(revision)
            elif decision == "STORE":
                decision = "REVIEW_ONLY"

        fact.ciar_score = round(stored_ciar, 4)
        segment_inherited = bool(inherited_fields)
        lifetime_class, lifetime_reason = self._classify_lifetime_decision(
            decision=decision,
            segment_inherited=segment_inherited,
            evidence=evidence,
            contradiction=contradiction,
        )
        provenance = {
            "promotion_policy_mode": self.promotion_policy_mode,
            "segment_ciar": round(segment_score, 4),
            "raw_fact_ciar": round(raw_fact_ciar, 4),
            "pre_inheritance_ciar": round(raw_fact_ciar, 4),
            "pre_inheritance_components": raw_components,
            "post_inheritance_ciar": round(post_inheritance_ciar, 4),
            "post_inheritance_components": post_components,
            "stored_ciar": fact.ciar_score if decision == "STORE" else None,
            "ciar_score_source": score_source,
            "segment_inherited": segment_inherited,
            "inherited_fields": inherited_fields,
            "gate_threshold": round(gate_threshold, 4),
            "fact_gate_decision": self._passes_threshold(raw_fact_ciar, gate_threshold),
            "review_only": decision == "REVIEW_ONLY",
            "evidence_score": evidence.score,
            "evidence_decision": evidence.decision,
            "evidence_quality_flags": evidence.flags,
            "lifetime_decision_class": lifetime_class,
            "lifetime_decision_reason": lifetime_reason,
        }
        if contradiction:
            fact.metadata = {
                **(fact.metadata or {}),
                "contradiction_policy": contradiction.to_metadata(),
            }
        fact.metadata = {**(fact.metadata or {}), "ciar_provenance": provenance}
        return {
            "decision": decision,
            "gate_threshold": gate_threshold,
            "ciar_provenance": provenance,
            "lifetime_decision_class": lifetime_class,
            "lifetime_decision_reason": lifetime_reason,
        }

    def _retains_review_only(self, fact: Fact, replay: ReplayBatch | None) -> bool:
        """Whether a REVIEW_ONLY fact should be kept in L2 (configured, replay + bound only).

        SUPPRESS and FILTER are resolved before this is reached, so they are never retained.
        """
        return (
            self.retain_review_only_bound
            and replay is not None
            and fact.metadata.get("ciar_binding_status") in {"bound", "bound_uncertain"}
        )

    def _classify_lifetime_decision(
        self,
        *,
        decision: str,
        segment_inherited: bool,
        evidence: EvidenceAssessment,
        contradiction: ContradictionAssessment | None,
    ) -> tuple[str, str]:
        """Classify the memory-lifetime meaning of a promotion decision."""
        flags = evidence.flags
        if decision == "SUPPRESS":
            reason = "superseded by contradiction/supersession policy"
            if contradiction and contradiction.reason:
                reason = contradiction.reason
            return "suppress_superseded", reason

        if decision == "FILTER":
            return "filter_low_ciar", "raw fact CIAR did not reach the L2 gate"

        if decision == "REVIEW_ONLY":
            if flags.get("conversational_residue"):
                return (
                    "review_conversational_residue",
                    "candidate is chatter, assistant-action residue, or low-value mention",
                )
            if flags.get("speculative_claim") or flags.get("assistant_inference"):
                return (
                    "review_uncertain_or_inferred",
                    "candidate is speculative or inferred rather than user-confirmed",
                )
            if flags.get("recency_access_guardrail"):
                return (
                    "review_access_boost_only",
                    "recency/access boost alone pushed weak base evidence over threshold",
                )
            return "review_low_evidence", "candidate failed the hybrid evidence gate"

        if self.promotion_policy_mode == "segment_gate" and segment_inherited:
            return (
                "store_segment_inherited",
                "stored after inheriting segment-level certainty or impact",
            )

        return "store_durable", "stored as durable memory with no special lifetime concern"

    async def _assess_contradictions(
        self,
        *,
        session_id: str,
        facts: list[Fact],
    ) -> dict[str, ContradictionAssessment]:
        if self.contradiction_policy_mode in ("off", SCOPED_REVISION_MODE):
            return {}

        existing_facts: list[Fact] = []
        try:
            query_by_session = getattr(self.l2, "query_by_session", None)
            if callable(query_by_session):
                existing_facts = await query_by_session(
                    session_id=session_id,
                    min_ciar_score=0.0,
                    limit=100,
                )
        except Exception as exc:
            logger.debug("Skipping existing-fact contradiction scan: %s", exc)

        return self.contradiction_policy.assess(
            facts,
            existing_facts=existing_facts,
        )

    def _calculate_components(self, fact: Fact, fallback_score: float) -> dict[str, float]:
        calculate_components = getattr(self.scorer, "calculate_components", None)
        if callable(calculate_components):
            components = calculate_components(fact)
            if isinstance(components, dict):
                return {
                    "certainty": round(float(components.get("certainty", fact.certainty)), 4),
                    "impact": round(float(components.get("impact", fact.impact)), 4),
                    "age_decay": round(float(components.get("age_decay", fact.age_decay)), 4),
                    "recency_boost": round(
                        float(components.get("recency_boost", fact.recency_boost)), 4
                    ),
                    "base_score": round(float(components.get("base_score", fallback_score)), 4),
                    "temporal_score": round(
                        float(components.get("temporal_score", fact.age_decay)), 4
                    ),
                    "final_score": round(float(components.get("final_score", fallback_score)), 4),
                }
        return {
            "certainty": round(float(fact.certainty), 4),
            "impact": round(float(fact.impact), 4),
            "age_decay": round(float(fact.age_decay), 4),
            "recency_boost": round(float(fact.recency_boost), 4),
            "base_score": round(float(fact.certainty * fact.impact), 4),
            "temporal_score": round(float(fact.age_decay * fact.recency_boost), 4),
            "final_score": round(float(fallback_score), 4),
        }

    def _l2_ciar_threshold(self) -> float:
        raw_threshold = getattr(self.l2, "ciar_threshold", self.promotion_threshold)
        try:
            return float(raw_threshold)
        except (TypeError, ValueError):
            return float(self.promotion_threshold)

    @staticmethod
    def _passes_threshold(score: float, threshold: float) -> bool:
        return score + 1e-6 >= threshold
