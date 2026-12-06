"""Tests for the offline CIAR recall-loss tracer."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "experiments"))

from ciar_recall_trace import key_terms, replay_id, score, trace

from src.memory.engines.promotion_engine import ReplayBatch
from src.memory.models import Fact


def test_replay_id_matches_promotion_engine_binding():
    batch = ReplayBatch(batch_id="g01-b3", sequence=3, turns=[])
    fact = Fact(fact_id="x", session_id="s", content="I dislike crowded trains")
    batch.bind_fact(fact, "run:run-g01-off", 0, 2)
    assert fact.fact_id == replay_id("run:run-g01-off", "g01-b3", 3, 0, 2)
    seed = json.dumps(["run:run-g01-off", "g01-b3", 3, 0, 2], separators=(",", ":"))
    assert fact.fact_id == f"ciar-r7-{hashlib.sha256(seed.encode()).hexdigest()}"


def test_key_terms_drop_question_words():
    terms = key_terms("What job did Tomas Berg hold as of Mar 03, 2024?", "Head Baker")
    assert terms == {"head", "baker"}
    assert score("I run the kitchen at Northgate Bakery as Head Baker.", terms) == 1.0
    assert score("Tomas Berg is male.", terms) == 0.0


def test_trace_reports_promotion_loss_when_no_fact_passes_the_threshold(tmp_path: Path):
    """An empty promotion receipt is a loss at "promoted", not an id mismatch."""
    text = "I run the kitchen at Northgate Bakery as Head Baker."
    journal = tmp_path / "work" / "halumem-g01" / "scoped_revision" / "checkpoint" / "j1"
    journal.mkdir(parents=True)
    (journal / "batch-1.json").write_text(json.dumps({
        "receipt": {"source_ids": []},
        "phases": {"extract-0": {"result": [{"content": text}]}},
    }))
    (journal.parent.parent / "answers.jsonl").write_text(json.dumps(
        {"status": "answered", "case": "q1", "answer": "Unknown.", "prompt_sha256": "none"}) + "\n")
    runner = tmp_path / "runner.json"
    runner.write_text(json.dumps({"groups": [{"id": "g01", "batches": [
        {"sequence": 1, "turns": [{"content": text}], "queries": [{"id": "q1", "class": "Basic Fact Recall"}]},
    ]}]}))
    gold = tmp_path / "gold.json"
    gold.write_text(json.dumps({"cases": [
        {"id": "q1", "question": "What job did Tomas Berg hold as of Mar 03, 2024?", "reference": "Head Baker"},
    ]}))
    args = argparse.Namespace(work=tmp_path / "work", runner=[runner], gold=[gold], run="run", threshold=0.5)

    rows = trace(args)

    assert [(r["case"], r["arm"], r["first_loss"]) for r in rows] == [("q1", "scoped_revision", "promoted")]
    assert rows[0]["found"]["extracted"]["match"] == 1.0
