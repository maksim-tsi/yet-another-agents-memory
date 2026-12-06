"""Tests for the offline CIAR Dynamic Update tracer and its documented command."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _fixture(tmp_path: Path) -> list[str]:
    journal = tmp_path / "work" / "halumem-g01" / "scoped_revision" / "checkpoint" / "j1"
    journal.mkdir(parents=True)
    (journal / "batch-1.json").write_text(json.dumps({
        "receipt": {"source_ids": [], "version_source_ids": []},
        "phases": {"extract-0": {"result": [{
            "session_id": "run:run-g01-scoped_revision", "metadata": {},
            "content": "The spectrometer calibration moved from March 1 to May 15.",
        }]}},
    }))
    (journal.parent.parent / "answers.jsonl").write_text(json.dumps(
        {"status": "answered", "case": "q1", "answer": "May 15.", "prompt_sha256": "none"}) + "\n")
    (tmp_path / "runner.json").write_text(json.dumps({"groups": [{"id": "g01", "batches": [{
        "sequence": 1, "turns": [{"content": "The calibration moved from March 1 to May 15."}],
        "queries": [{"id": "q1", "class": "Dynamic Update"}],
    }]}]}))
    (tmp_path / "gold.json").write_text(json.dumps({"cases": [{
        "id": "q1", "question": "How has the calibration date changed?",
        "reference": 'from "March 1" to "May 15"', "evidence": [],
    }]}))
    return ["--work", str(tmp_path / "work"), "--runner", str(tmp_path / "runner.json"),
            "--gold", str(tmp_path / "gold.json"), "--label", "demo"]


def _run(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "scripts.experiments.ciar_du_trace", *args],
                          cwd=ROOT, capture_output=True, text=True, env={"PATH": "/usr/bin:/bin"})


def test_documented_module_command_traces_both_values(tmp_path: Path) -> None:
    out = tmp_path / "du.json"
    result = _run([*_fixture(tmp_path), "--out", str(out)])

    assert result.returncode == 0, result.stderr
    row = json.loads(out.read_text())[0]
    assert (row["kind"], row["old"], row["new"]) == ("change", "March 1", "May 15")
    # "15." at the end of a sentence still matches the value 15.
    assert (row["new_value"]["dialogue"], row["new_value"]["extracted"], row["new_value"]["stored"]) == (1, 1, 0)
    assert row["old_value"]["dialogue"] == 1


def test_unknown_run_option_is_rejected_not_abbreviated(tmp_path: Path) -> None:
    result = _run([*_fixture(tmp_path), "--run", "x", "--out", str(tmp_path / "du.json")])

    assert result.returncode == 2
    assert "unrecognized arguments: --run x" in result.stderr
