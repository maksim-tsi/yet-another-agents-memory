"""Run an isolated CIAR REST arm against disposable PostgreSQL and local llama.cpp."""

from __future__ import annotations

import argparse
import asyncio
import fcntl
import hashlib
import json
import os
import time
from contextlib import asynccontextmanager
from contextvars import ContextVar
from pathlib import Path
from secrets import compare_digest
from uuid import uuid4

import httpx
import uvicorn
from fastapi import FastAPI, Header, HTTPException

from scripts.experiments.check_ciar_promotion_route import MemoryL1, OperatingMemory
from src.agents.memory_agent import MemoryAgent
from src.api.ciar_replay_router import create_replay_router
from src.evaluation.agent_wrapper import AgentWrapperState, NullKnowledgeStoreManager, RateLimiter
from src.llm.providers.base import LLMResponse
from src.memory.ciar_scorer import CIARScorer
from src.memory.engines.fact_extractor import FactExtractor
from src.memory.engines.promotion_engine import PromotionEngine
from src.memory.engines.topic_segmenter import TopicSegmenter
from src.memory.services.ciar_replay import (
    read_checkpoint,
    require_private_dir,
    review_only_retention,
    write_checkpoint,
)
from src.memory.tiers.working_memory_tier import WorkingMemoryTier
from src.memory.unified_memory_system import UnifiedMemorySystem
from src.storage.postgres_adapter import PostgresAdapter

PROVIDER_ATTEMPT_ID: ContextVar[str | None] = ContextVar("ciar_provider_attempt_id", default=None)


def json_schema(value):
    """Translate the provider-neutral constraints used by these YAAM schemas."""
    if isinstance(value, list):
        return [json_schema(child) for child in value]
    if not isinstance(value, dict):
        return value
    result = {name: json_schema(child) for name, child in value.items() if name != "propertyOrdering"}
    kind = result.get("type")
    if isinstance(kind, str):
        result["type"] = kind.lower()
    if result.pop("nullable", False):
        result["type"] = [result["type"], "null"]
    return result


class LocalLedger:
    def __init__(self, path: Path, cap: int, rate: int, name: str) -> None:
        self.path, self.cap, self.rate, self.name = path, cap, rate, name

    async def reserve(self, phase: str) -> str:
        attempt = uuid4().hex
        while True:
            with self.path.open("a+") as journal:
                fcntl.flock(journal, fcntl.LOCK_EX)
                journal.seek(0)
                calls = [row for line in journal if (row := json.loads(line))["event"] == "dispatch"]
                if len(calls) >= self.cap:
                    raise RuntimeError("Local inference budget exhausted")
                now = time.time()
                active = [row["time"] for row in calls if row["time"] + 60 > now]
                if len(active) < self.rate:
                    self.write(journal, {"event": "dispatch", "id": attempt, "time": now,
                                         "arm": self.name, "phase": phase})
                    return attempt
                wait = min(active) + 60 - now
            await asyncio.sleep(wait + .02)

    def terminal(self, attempt: str, status: str, usage: dict | None = None) -> None:
        with self.path.open("a") as journal:
            fcntl.flock(journal, fcntl.LOCK_EX)
            self.write(journal, {"event": "terminal", "id": attempt, "time": time.time(),
                                 "status": status, "usage": usage})

    @staticmethod
    def write(journal, data: dict) -> None:
        journal.write(json.dumps(data, separators=(",", ":")) + "\n")
        journal.flush()
        os.fsync(journal.fileno())


class LocalInference:
    def __init__(self, client: httpx.AsyncClient, model: str, ledger: LocalLedger,
                 extraction_record: Path | None = None, record_only: bool = False) -> None:
        self.client, self.model, self.ledger = client, model, ledger
        self.extraction_record = extraction_record
        self.record_only = record_only
        if extraction_record is not None:
            require_private_dir(extraction_record)

    async def generate(self, prompt: str, model: str | None = None, **kwargs) -> LLMResponse:
        schema = kwargs.get("response_schema")
        phase = ("segment" if prompt.startswith("Segment the following") else "extract") if schema else "answer"
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": kwargs["system_instruction"]},
                         {"role": "user", "content": prompt}],
            "temperature": kwargs["temperature"],
            "max_tokens": kwargs["max_output_tokens"],
            "stream": False,
        }
        if schema:
            payload["response_format"] = {"type": "json_schema", "json_schema": {
                "name": f"ciar_{phase}", "schema": json_schema(
                    schema.model_dump(mode="json", by_alias=True, exclude_none=True)
                ),
            }}
        return await self.complete(payload, phase)

    async def complete(self, payload: dict, phase: str) -> LLMResponse:
        record_path = None
        if phase == "extract" and self.extraction_record is not None:
            key = hashlib.sha256(json.dumps(
                payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            ).encode()).hexdigest()
            record_path = self.extraction_record / f"{key}.json"
            saved = read_checkpoint(record_path)
            if saved is not None:
                if "result" not in saved:
                    raise RuntimeError("Recorded extraction has no terminal response")
                outcome = self.response(saved["result"])
                if outcome.metadata["finish_reason"] not in {"stop", "completed"}:
                    raise RuntimeError("Recorded extraction was not completed")
                return outcome
            if self.record_only:
                raise RuntimeError("Required DEV extraction recording is absent")
            write_checkpoint(record_path, {"intent": key})
        attempt = await self.ledger.reserve(phase)
        try:
            marker = PROVIDER_ATTEMPT_ID.set(attempt)
            try:
                response = await self.client.post("/v1/chat/completions", json=payload)
            finally:
                PROVIDER_ATTEMPT_ID.reset(marker)
            response.raise_for_status()
            result = response.json()
            if result["model"] != self.model:
                raise ValueError("Local inference model identity differs from lock")
            choice = result["choices"][0]
            reason = choice["finish_reason"]
        except httpx.HTTPStatusError as exc:
            self.ledger.terminal(attempt, f"http_{exc.response.status_code}")
            raise RuntimeError(f"Local inference HTTP {exc.response.status_code}") from None
        except Exception as exc:
            self.ledger.terminal(attempt, type(exc).__name__)
            raise RuntimeError(f"Local inference failed: {type(exc).__name__}") from None
        self.ledger.terminal(attempt, reason, result.get("usage"))
        if record_path is not None:
            if reason not in {"stop", "completed"}:
                # Keep the existing intent so an ambiguous extraction cannot be reused or replayed.
                raise RuntimeError("Extraction capture did not complete")
            write_checkpoint(record_path, {"result": result})
        outcome = self.response(result)
        outcome.metadata["ciar_provider_attempt_id"] = attempt
        return outcome

    def response(self, result: dict) -> LLMResponse:
        if result["model"] != self.model:
            raise ValueError("Local inference model identity differs from lock")
        choice = result["choices"][0]
        return LLMResponse(choice["message"].get("content") or "", "llamacpp", self.model,
                           result.get("usage"), {"finish_reason": choice["finish_reason"]})

    async def health_check(self):
        return (await self.client.get("/health")).is_success


def engine_config(policy: str) -> dict[str, object]:
    """PromotionEngine config for the paired replay.

    YAAM_CIAR_RETAIN_REVIEW_ONLY (default on, "0" disables) governs review-only retention;
    the replay service applies the same flag to its store and read paths.
    """
    return {"contradiction_policy_mode": policy, "retain_review_only_bound": review_only_retention()}


def application(
    args: argparse.Namespace, token: str, model_client: httpx.AsyncClient | None = None,
    embedder: object | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        pg = PostgresAdapter({"url": args.database, "table": "working_memory"})
        await pg.connect()
        try:
            if model_client is None:
                client = httpx.AsyncClient(base_url=f"http://127.0.0.1:{args.model_port}",
                                           trust_env=False, follow_redirects=False, timeout=450)
            else:
                client = model_client
            async with client as http:
                inference = LocalInference(http, args.model, LocalLedger(
                    args.ledger, args.cap, args.rate, args.project
                ), args.extraction_record, args.require_recorded_extraction)
                l1, l2 = MemoryL1(), WorkingMemoryTier(pg)
                engine = PromotionEngine(l1, l2, TopicSegmenter(inference), FactExtractor(inference),
                                         CIARScorer(), engine_config(args.policy))
                memory = UnifiedMemorySystem(OperatingMemory(), NullKnowledgeStoreManager(),
                                             inference, l1_tier=l1, l2_tier=l2,
                                             promotion_engine=engine)
                app.state.wrapper = AgentWrapperState(
                    agent=MemoryAgent("ciar-r8", inference, memory), memory_system=memory,
                    l1_tier=l1, l2_tier=l2, redis_client=memory.redis_client, agent_type="full",
                    agent_variant="baseline", session_prefix="ciar-r8",
                    rate_limiter=RateLimiter(min_delay=0.0), project_id=args.project,
                )
                yield
        finally:
            await pg.disconnect()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    # Read by the replay router for the opt-in semantic ranking modes (YAAM-REQ-0041).
    app.state.replay_embedder = embedder

    @app.get("/ready")
    async def ready(authorization: str = Header(default="")):
        if not compare_digest(authorization.encode(), f"Bearer {token}".encode()):
            raise HTTPException(status_code=401, detail="Unauthorized")
        return {"policy": f"hybrid_gate+{args.policy}", "project": args.project, "model": args.model}

    app.include_router(create_replay_router(
        checkpoint=args.checkpoint, project=args.project, sessions=frozenset(args.session), bearer=token
    ))
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True, type=int)
    parser.add_argument("--model-port", required=True, type=int)
    parser.add_argument("--model", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--policy", required=True, choices=("off", "scoped_revision"))
    parser.add_argument("--database", required=True)
    parser.add_argument("--checkpoint", required=True, type=Path)
    parser.add_argument("--ledger", required=True, type=Path)
    parser.add_argument("--cap", required=True, type=int)
    parser.add_argument("--rate", required=True, type=int)
    parser.add_argument("--session", action="append", required=True)
    parser.add_argument("--extraction-record", type=Path, help="Private serial DEV comparison only")
    parser.add_argument("--require-recorded-extraction", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    if args.require_recorded_extraction and args.extraction_record is None:
        parser.error("Recorded extraction replay requires a private source")
    uvicorn.run(application(args, os.environ.pop("CIAR_RUNTIME_HTTP_TOKEN")),
                host="127.0.0.1", port=args.port, access_log=False, log_level="warning")


if __name__ == "__main__":
    main()
