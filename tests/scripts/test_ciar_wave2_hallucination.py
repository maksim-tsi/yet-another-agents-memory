"""Hallucination harm flag of the paired CIAR analysis (confirmation preregistration)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "experiments"))

from ciar_wave2_analysis import analyse


def _write(judge: Path, base: list[str], cand: list[str]) -> None:
    items, journal = [], []
    for arm, labels in (("baseline", base), ("candidate", cand)):
        for i, label in enumerate(labels):
            blind = f"{arm}-{i}"
            items.append({"blind_id": blind, "arm": arm, "class": "Basic Fact Recall", "case": f"q{i}"})
            journal.append({"event": "terminal", "blind_id": blind, "grade": {"label": label}})
    (judge / "halumem-queue.json").write_text(json.dumps({"items": items}))
    (judge / "clbench-queue.json").write_text(json.dumps({"items": []}))
    (judge / "judge-journal.jsonl").write_text("".join(json.dumps(r) + "\n" for r in journal))


@pytest.mark.parametrize(("moved", "flagged"), [(4, False), (5, True), (6, True)])
def test_omission_to_hallucination_shifts_raise_the_flag_without_changing_correctness(
        tmp_path: Path, moved: int, flagged: bool) -> None:
    base = ["Correct"] * 4 + ["Omission"] * 8
    cand = ["Correct"] * 4 + ["Hallucination"] * moved + ["Omission"] * (8 - moved)
    _write(tmp_path, base, cand)

    report = analyse(tmp_path, "baseline", "candidate", primary="halumem/all")

    pooled = report["strata"]["halumem/all"]["complete_case"]
    assert (pooled["b_candidate_only"], pooled["c_baseline_only"]) == (0, 0)
    assert report["hallucination_harm"] == {"baseline": 0, "candidate": moved, "threshold": 5,
                                            "flagged": flagged}
    assert report["halumem_labels"]["candidate"]["Hallucination"] == moved
