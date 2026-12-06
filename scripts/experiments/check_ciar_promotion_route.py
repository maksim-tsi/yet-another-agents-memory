#!/usr/bin/env python3
"""Replay the public CIAR routes with in-process dependencies and fixed extraction."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, NamedTuple

import httpx

from src.agents.memory_agent import MemoryAgent
from src.agents.models import RunTurnRequest
from src.api.v2_router import router
from src.evaluation.agent_wrapper import (
    AgentWrapperState,
    NullKnowledgeStoreManager,
    RateLimiter,
    WrapperConfig,
    create_app,
)
from src.llm.client import LLMResponse
from src.memory.ciar_scorer import CIARScorer
from src.memory.engines.promotion_engine import PromotionEngine
from src.memory.engines.topic_segmenter import TopicSegment
from src.memory.models import Episode, EpisodeStoreInput, Fact, TurnData
from src.memory.namespace import project_scoped_session_id
from src.memory.tiers.working_memory_tier import WorkingMemoryTier
from src.memory.unified_memory_system import UnifiedMemorySystem

PROJECT = "ciar-dev-a"
SESSION = "vela-workflow"
QUESTION = "Which shipment route and export format apply now?"
INTRO = "Activate the initial Vela record."
UPDATE = "Activate the revised Vela record."


class Source(NamedTuple):
    source_id: str
    text: str
    kind: str
    version: int
    certainty: float


INITIAL = (
    Source("r3-fact-v1", "Shipment TERN-84 was routed to FENNEL7.", "event", 1, 0.99),
    Source(
        "r3-rule-v1",
        "For Vela reports, use MARIGOLD8 format when exporting.",
        "instruction",
        1,
        0.98,
    ),
    Source("r3-unaffected", "Vela retains CONTROL11 as the audit label.", "event", 1, 0.86),
)
REVISED = (
    Source(
        "r3-fact-v2",
        "Correction: shipment TERN-84 is now routed to CLOVER9 instead of FENNEL7.",
        "event",
        2,
        0.91,
    ),
    Source(
        "r3-rule-v2",
        "Correction: for Vela reports, use INDIGO3 format instead of MARIGOLD8.",
        "instruction",
        2,
        0.90,
    ),
)
FOREIGN = ("OTHERSESSION21", "OTHERPROJECT22")
L3_TEXT = "Check the signed source record before answering. " * 3 + "L3-EVIDENCE-27."


def digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


class NetworkDenial:
    def __init__(self) -> None:
        self.attempts: list[str] = []

    def __call__(self, event: str, _args: tuple[Any, ...]) -> None:
        if event in {
            "socket.connect",
            "socket.getaddrinfo",
            "socket.gethostbyname",
            "socket.sendto",
            "socket.sendmsg",
        }:
            self.attempts.append(event)
            raise RuntimeError(f"Synthetic route attempted network I/O ({event})")


class OperatingMemory:
    def ping(self) -> bool:
        return True


class MemoryL1:
    def __init__(self) -> None:
        self.turns: dict[str, list[TurnData]] = defaultdict(list)

    async def store(self, turn: TurnData) -> str:
        self.turns[turn.session_id].append(turn)
        return turn.turn_id

    async def retrieve_session(self, session_id: str) -> list[TurnData]:
        return list(reversed(self.turns[session_id]))


class MemoryPostgres:
    """In-memory adapter boundary for the real L2 tier's insert, list and search."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}

    async def insert(self, table: str, data: dict[str, Any]) -> str:
        assert table == "working_memory"
        identity = data["fact_id"]
        if identity in self.rows:
            raise ValueError(f"Duplicate synthetic fact: {identity}")
        self.rows[identity] = {**data, "tier": "L2"}
        return identity

    async def query(self, table: str, filters: dict, order_by: str, limit: int) -> list[dict]:
        assert table == "working_memory" and order_by == "ciar_score DESC, last_accessed DESC"
        rows = (
            row for row in self.rows.values() if all(row.get(k) == v for k, v in filters.items())
        )
        return [row.copy() for row in sorted(rows, key=lambda row: -row["ciar_score"])[:limit]]

    async def execute(
        self, sql: str, query: str, session: str, minimum: float, copy: str, limit: int
    ) -> list[dict]:
        assert "content_tsv" in sql and query == copy
        words = set(re.findall(r"[a-z0-9]+", query.lower()))
        rows = await self.query(
            "working_memory",
            {"session_id": session},
            "ciar_score DESC, last_accessed DESC",
            len(self.rows),
        )
        return [
            row
            for row in rows
            if row["ciar_score"] >= minimum
            and words <= set(re.findall(r"[a-z0-9]+", row["content"].lower()))
        ][:limit]


class MemoryL3:
    """Prove the direct API path and publication without running the storage stack."""

    def __init__(self) -> None:
        self.rows: list[Episode] = []

    async def store(self, item: EpisodeStoreInput) -> str:
        self.rows.append(item.episode.model_copy(update={"stored_scope_verified": True}))
        return item.episode.episode_id

    async def search_similar(
        self, query_embedding: list[float], limit: int, filters: dict[str, str]
    ) -> list[Episode]:
        assert len(query_embedding) == 64
        return [row for row in self.rows if row.session_id == filters["session_id"]][:limit]


class SyntheticInference:
    def __init__(self) -> None:
        self.prompts: list[str] = []
        self.embedding_inputs: list[str] = []

    async def get_embedding(self, text: str) -> list[float]:
        self.embedding_inputs.append(text)
        return [1.0] + [0.0] * 63

    async def generate(self, prompt: str, **_kwargs: Any) -> LLMResponse:
        self.prompts.append(prompt)
        return LLMResponse(text="Acknowledged.", provider="synthetic", model="fixed")


class SyntheticSegmenter:
    def __init__(self) -> None:
        self.batches: list[int] = []

    async def segment_turns(self, turns: list[dict], _metadata: dict) -> list[TopicSegment]:
        self.batches.append(len(turns))
        latest_user = next(turn for turn in reversed(turns) if turn["role"] == "user")
        assert latest_user["content"] in {INTRO, UPDATE}
        version = 1 if latest_user["content"] == INTRO else 2
        return [
            TopicSegment(
                segment_id=f"vela-segment-{version}",
                topic="Vela revision",
                summary="Fixed Vela procedure and shipment extraction.",
                certainty=0.95,
                impact=0.95,
            )
        ]


class SyntheticExtractor:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    async def extract_facts(self, _text: str, metadata: dict) -> list[Fact]:
        segment_id = metadata["topic_segment_id"]
        sources = INITIAL if segment_id == "vela-segment-1" else REVISED
        self.calls.append([source.source_id for source in sources])
        return [
            Fact(
                fact_id=source.source_id,
                session_id=metadata["session_id"],
                content=source.text,
                fact_type=source.kind,
                certainty=source.certainty,
                impact=0.99,
                source_uri=metadata["source_uri"],
                topic_segment_id=segment_id,
                metadata={"fixture_version": source.version, "source_uri": metadata["source_uri"]},
            )
            for source in sources
        ]


def make_runtime(mode: str):
    l1, l2, l3 = MemoryL1(), WorkingMemoryTier(MemoryPostgres()), MemoryL3()
    segmenter, extractor, inference = (
        SyntheticSegmenter(),
        SyntheticExtractor(),
        SyntheticInference(),
    )
    engine = PromotionEngine(
        l1,
        l2,
        segmenter,
        extractor,
        CIARScorer(),
        config={"contradiction_policy_mode": mode},
    )
    memory = UnifiedMemorySystem(
        OperatingMemory(),
        NullKnowledgeStoreManager(),
        llm_client=inference,
        l1_tier=l1,
        l2_tier=l2,
        promotion_engine=engine,
    )
    agent = MemoryAgent("ciar-replay", inference, memory, config={"max_turns": 0, "model": "fixed"})
    config = WrapperConfig("full", "baseline", 0, "fixed", "", "", "turn", project_id=PROJECT)
    app = create_app(config)
    app.include_router(router)
    app.state.wrapper = AgentWrapperState(
        agent=agent,
        memory_system=memory,
        l1_tier=l1,
        l2_tier=l2,
        redis_client=memory.redis_client,
        agent_type="full",
        agent_variant="baseline",
        session_prefix="turn",
        rate_limiter=RateLimiter(min_delay=0.0),
        project_id=PROJECT,
    )
    return app, l3, segmenter, extractor, inference


async def post(client: httpx.AsyncClient, route: str, **payload: Any) -> dict:
    response = await client.post(route, json=payload)
    response.raise_for_status()
    return response.json()


async def check_bypasses(client, state, l3, segmenter, extractor, inference) -> dict:
    wrapper_session = state.apply_prefix("wrapper-control")
    for index in range(10):
        await post(
            client,
            "/v2/memory/l1/turns",
            session_id=wrapper_session,
            agent_id="offline",
            turn_id=f"raw-{index}",
            role="user",
            content="REST-only baseline turn",
        )
    assert len(await state.l1_tier.retrieve_session(wrapper_session)) == 10
    wrapper_reply = await post(
        client,
        "/run_turn",
        session_id="wrapper-control",
        role="user",
        content="Wrapper-only baseline turn",
        turn_id=10,
    )
    assert wrapper_reply["metadata"]["promotion_reason"] == "skip_l1_write"
    assert len(await state.l1_tier.retrieve_session(wrapper_session)) == 12
    assert await state.l2_tier.query_by_session(wrapper_session) == []

    state.memory_system.l3_tier = state.l3_tier = l3
    l3_id = (
        await post(
            client,
            "/v2/memory/l3/assimilate",
            session_id="episode-control",
            agent_id="offline",
            text_to_assimilate=L3_TEXT,
        )
    )["episode_id"]
    result = await post(
        client,
        "/v2/memory/l3/query",
        session_id="episode-control",
        agent_id="offline",
        nl_query="Read evidence",
        top_k=8,
        include_evidence=True,
    )
    (episode,) = result["results"]
    assert episode["source_id"] == episode["provenance"]["source_id"] == l3_id
    assert episode["evidence_kind"] == "source" and episode["evidence_text"] == L3_TEXT
    assert "L3-EVIDENCE-27" not in episode["content"]
    assert inference.embedding_inputs == [L3_TEXT, "Read evidence"]
    state.memory_system.l3_tier = state.l3_tier = None
    assert not segmenter.batches and not extractor.calls
    return {
        "raw_rest_turns": 10,
        "wrapper_turns": 2,
        "wrapper_promotion": "skip_l1_write",
        "l3_full_source_bound_to_ack": True,
        "promotion_calls": 0,
    }


async def run_positive(client, state, mode, segmenter, extractor, inference) -> dict:
    session = project_scoped_session_id(SESSION, PROJECT)
    for index, text in enumerate(["Neutral fixture turn."] * 4 + [INTRO, UPDATE]):
        request = RunTurnRequest(session_id=session, role="user", content=text, turn_id=index)
        reply = await state.agent.run_turn(request)
        assert reply.metadata["promotion_status"] == "completed"
    assert segmenter.batches == [10, 12]
    assert extractor.calls == [
        [source.source_id for source in group] for group in (INITIAL, REVISED)
    ]

    for marker, scope in zip(
        FOREIGN, (f"{PROJECT}:other-session", f"ciar-dev-b:{SESSION}"), strict=True
    ):
        await state.l2_tier.store(
            Fact(fact_id=marker, session_id=scope, content=marker, certainty=1.0, impact=1.0)
        )

    payload = {"session_id": SESSION, "agent_id": "offline", "max_turns": 0}
    current = (await post(client, "/v2/memory/context", **payload, max_facts=10))["context"]
    narrow = (await post(client, "/v2/memory/context", **payload, max_facts=1))["context"]
    history = (
        await post(
            client,
            "/v2/memory/l2/facts",
            session_id=SESSION,
            agent_id="offline",
            task_id="audit",
            action="retrieve",
        )
    )["facts"]
    by_id = {item["source_id"]: item for item in current["items"]}
    historical_ids = sorted(item["fact_id"] for item in history)
    assert historical_ids == sorted(source.source_id for source in INITIAL + REVISED)
    assert narrow["items"][0]["source_id"] == INITIAL[0].source_id
    assert set(by_id) == set(historical_ids) - (
        {INITIAL[0].source_id, INITIAL[1].source_id} if mode == "suppress_superseded" else set()
    )
    probe = RunTurnRequest(
        session_id=session,
        role="user",
        content=QUESTION,
        turn_id=6,
        metadata={"skip_l1_write": True},
    )
    await state.agent.run_turn(probe)
    prompt = inference.prompts[-1]
    facts = "## Key Facts (Working Memory)"
    rules = "## [ACTIVE STANDING ORDERS]"
    assert facts in prompt and rules in prompt
    prompt_sections = {
        "event": prompt.split(facts, 1)[1],
        "instruction": prompt.split(rules, 1)[1].split(facts, 1)[0],
    }
    bindings = {}
    for source in INITIAL + REVISED:
        present = source.source_id in by_id
        assert (source.text in prompt_sections[source.kind]) is present
        assert source.source_id not in prompt
        if present:
            item = by_id[source.source_id]
            assert item["content"] == source.text
            assert item["provenance"]["source_id"] == source.source_id
            assert item["provenance"]["session_id"] == session
            assert item["metadata"]["fixture_version"] == source.version
            assert (
                item["metadata"]["source_uri"]
                == f"l1:{session}:segment:vela-segment-{source.version}"
            )
            bindings[source.source_id] = {"version": source.version, "text_in_native_prompt": True}
    for forbidden in FOREIGN:
        assert forbidden not in prompt and forbidden not in by_id
    prompt = re.sub(r"(?m)^- Current Time: \d{2}:\d{2}$", "- Current Time: <clock>", prompt)
    return {
        "promotion_batch_sizes": segmenter.batches,
        "extraction_events": extractor.calls,
        "wide_current_sources": bindings,
        "top1_current_source": narrow["items"][0]["source_id"],
        "raw_persisted_l2_sources": historical_ids,
        "native_prompt_has_source_ids": False,
        "native_prompt_clock_normalized_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
        "captured_stub_generation_calls": len(inference.prompts),
        "foreign_source_count": 0,
    }


async def run() -> dict:
    comparisons = {}
    for mode in ("off", "suppress_superseded"):
        app, l3, segmenter, extractor, inference = make_runtime(mode)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://yaam.invalid"
        ) as client:
            state = app.state.wrapper
            negative = await check_bypasses(client, state, l3, segmenter, extractor, inference)
            positive = await run_positive(client, state, mode, segmenter, extractor, inference)
            comparisons[mode] = {"bypass_controls": negative, **positive}
    return {
        "fixture_sha256": digest([INITIAL, REVISED, FOREIGN, INTRO, UPDATE, QUESTION, L3_TEXT]),
        "route": "synthetic adapters, real REST, agent, L2 tier, policy and prompt assembly",
        "raw_persisted_history_is_not_as_of_api": True,
        "provider_calls": 0,
        "contradiction_policy_matrix": comparisons,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    os.environ.update(
        MAS_PROMOTION_MODE="barrier", PYTHON_DOTENV_DISABLED="1", OTEL_SDK_DISABLED="true"
    )
    denial = NetworkDenial()
    sys.addaudithook(denial)
    evidence = asyncio.run(run())
    if denial.attempts:
        raise RuntimeError(
            f"Network attempts occurred during the synthetic replay: {denial.attempts}"
        )
    evidence["network_attempts"] = len(denial.attempts)
    result = json.dumps(evidence, sort_keys=True, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        with args.output.open("x", encoding="utf-8") as output:
            output.write(result)
    print(result, end="")


if __name__ == "__main__":
    main()
