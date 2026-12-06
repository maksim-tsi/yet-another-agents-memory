"""Paired Wave 2 analysis as preregistered (docs/plan/2026-12-01-ciar-wave2-preregistration.md).

Reads the blinded judge queues and the judge journal, re-attaches arm labels
offline, and reports per corpus and class: discordant pairs b (candidate
correct, baseline not) and c, ties, the paired difference with a 95% Newcombe
interval (method 8), the exact one-sided sign test, harm flags and missingness, and
the HaluMem label counts per arm with the confirmation's hallucination harm flag
(candidate at least --hallucination-flag more `Hallucination` labels). No network.

    python scripts/experiments/ciar_wave2_analysis.py --judge-dir J --out report.json
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

BASELINE, CANDIDATE = "off", "scoped_revision"
Z = 1.959963984540054


def correct(corpus: str, klass: str | None, grade: dict) -> bool:
    if corpus == "clbench":
        return grade.get("Overall Score") == 1
    if klass == "Dynamic Update":
        return grade.get("label") == "Correct" and grade.get("update_state") == "latest_supported"
    return grade.get("label") == "Correct"


def wilson(successes: int, n: int) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = successes / n
    centre = (p + Z * Z / (2 * n)) / (1 + Z * Z / n)
    half = Z * math.sqrt(p * (1 - p) / n + Z * Z / (4 * n * n)) / (1 + Z * Z / n)
    return (centre - half, centre + half)


def newcombe_paired(a: int, b: int, c: int, d: int) -> tuple[float, float, float]:
    """Difference (candidate - baseline) with Newcombe's (1998) method 8 interval for paired data.

    Wilson score intervals combined with the uncorrected phi coefficient. Method 10
    would add a continuity correction to phi; the preregistrations name only a
    Newcombe interval.
    """
    n = a + b + c + d
    if n == 0:
        return (math.nan, math.nan, math.nan)
    p1, p2 = (a + b) / n, (a + c) / n
    l1, u1 = wilson(a + b, n)
    l2, u2 = wilson(a + c, n)
    denominator = (a + b) * (c + d) * (a + c) * (b + d)
    phi = (a * d - b * c) / math.sqrt(denominator) if denominator else 0.0
    delta = math.sqrt(max((p1 - l1) ** 2 - 2 * phi * (p1 - l1) * (u2 - p2) + (u2 - p2) ** 2, 0.0))
    epsilon = math.sqrt(max((u1 - p1) ** 2 - 2 * phi * (u1 - p1) * (p2 - l2) + (p2 - l2) ** 2, 0.0))
    diff = p1 - p2
    return (diff, diff - delta, diff + epsilon)


def sign_test(b: int, c: int) -> float:
    """Exact one-sided P(X >= b) for X ~ Binomial(b + c, 1/2)."""
    n = b + c
    if n == 0:
        return 1.0
    return sum(math.comb(n, k) for k in range(b, n + 1)) / 2 ** n


def decide(result: dict) -> str:
    if result["b_candidate_only"] > result["c_baseline_only"] and result["sign_test_one_sided_p"] < 0.05:
        return "improvement"
    return "inconclusive"


def grades(judge_dir: Path) -> dict[str, dict]:
    graded: dict[str, dict] = {}
    for line in (judge_dir / "judge-journal.jsonl").read_text().splitlines():
        row = json.loads(line)
        if row["event"] == "terminal" and row.get("grade") is not None:
            graded[row["blind_id"]] = row["grade"]
    return graded


def summarise(cells: dict[str, dict[str, bool | None]], missing_wrong: bool,
              baseline: str = BASELINE, candidate: str = CANDIDATE) -> dict:
    a = b = c = d = 0
    excluded = 0
    for outcome in cells.values():
        base, cand = outcome.get(baseline), outcome.get(candidate)
        if base is None or cand is None:
            if not missing_wrong:
                excluded += 1
                continue
            base, cand = bool(base), bool(cand)
        if base and cand:
            a += 1
        elif cand:
            b += 1
        elif base:
            c += 1
        else:
            d += 1
    diff, low, high = newcombe_paired(a, b, c, d)
    return {"pairs": a + b + c + d, "excluded": excluded, "both_correct": a, "b_candidate_only": b,
            "c_baseline_only": c, "both_wrong": d, "candidate_rate": (a + b) / max(a + b + c + d, 1),
            "baseline_rate": (a + c) / max(a + b + c + d, 1), "difference": diff,
            "newcombe95": [low, high], "sign_test_one_sided_p": sign_test(b, c)}


def analyse(judge_dir: Path, baseline: str = BASELINE, candidate: str = CANDIDATE,
            primary: str = "halumem/Dynamic Update", max_missing: int = 4,
            hallucination_flag: int = 5) -> dict:
    graded = grades(judge_dir)
    report: dict = {"strata": {}, "missing": {}}
    labels: dict[str, Counter] = defaultdict(Counter)
    for corpus in ("halumem", "clbench"):
        queue = json.loads((judge_dir / f"{corpus}-queue.json").read_text())["items"]
        strata: dict[str, dict[str, dict[str, bool | None]]] = defaultdict(lambda: defaultdict(dict))
        missing = Counter()
        for item in queue:
            grade = graded.get(item["blind_id"])
            if corpus == "halumem" and grade is not None and "skip" not in item:
                labels[item["arm"]][grade.get("label")] += 1
            if "skip" in item:
                missing[(item["arm"], item["skip"])] += 1
                outcome = None
            elif grade is None:
                missing[(item["arm"], "no_grade")] += 1
                outcome = None
            else:
                outcome = correct(corpus, item["class"], grade)
            strata[item["class"]][item["case"]][item["arm"]] = outcome
        if corpus == "halumem":
            halumem_cells = strata
        for klass, cells in strata.items():
            primary_result = summarise(cells, False, baseline, candidate)
            sensitivity = summarise(cells, True, baseline, candidate)
            entry = {"complete_case": primary_result, "missing_as_wrong": sensitivity}
            if f"{corpus}/{klass}" == primary:
                entry["endpoint"] = "primary"
                entry["decision"] = decide(primary_result)
            else:
                entry["endpoint"] = "secondary harm"
                entry["harmed"] = primary_result["c_baseline_only"] - primary_result["b_candidate_only"] >= 3
            report["strata"][f"{corpus}/{klass}"] = entry
        report["missing"][corpus] = {f"{arm}:{reason}": count for (arm, reason), count in sorted(missing.items())}
    halumem_incomplete = sum(
        entry["complete_case"]["excluded"] for key, entry in report["strata"].items() if key.startswith("halumem/")
    )
    report["halumem_incomplete_pairs"] = halumem_incomplete
    report["halumem_labels"] = {arm: dict(sorted(counts.items())) for arm, counts in sorted(labels.items())}
    base_h = labels[baseline]["Hallucination"]
    cand_h = labels[candidate]["Hallucination"]
    # Confirmation harm rule: flag when the candidate has at least `hallucination_flag` more labels.
    report["hallucination_harm"] = {"baseline": base_h, "candidate": cand_h,
                                    "threshold": hallucination_flag,
                                    "flagged": cand_h - base_h >= hallucination_flag}
    if primary == "halumem/all":
        # Confirmation design: the primary endpoint pools every HaluMem question.
        cells = {case: arms for key, value in halumem_cells.items() for case, arms in value.items()}
        pooled = summarise(cells, False, baseline, candidate)
        report["strata"]["halumem/all"] = {
            "endpoint": "primary", "complete_case": pooled,
            "missing_as_wrong": summarise(cells, True, baseline, candidate), "decision": decide(pooled)}
    if halumem_incomplete > max_missing:
        # Preregistered: too many missing HaluMem pairs make the primary endpoint not estimable.
        report["strata"][primary]["decision"] = "not estimable"
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--judge-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--baseline-arm", default=BASELINE)
    parser.add_argument("--candidate-arm", default=CANDIDATE)
    parser.add_argument("--primary", default="halumem/Dynamic Update",
                        help="Primary stratum; halumem/all pools every HaluMem question (confirmation design)")
    parser.add_argument("--max-missing", type=int, default=4, help="HaluMem pairs that may be missing")
    parser.add_argument("--hallucination-flag", type=int, default=5,
                        help="Flag when the candidate has at least this many more Hallucination labels")
    args = parser.parse_args()
    report = analyse(args.judge_dir, args.baseline_arm, args.candidate_arm, args.primary, args.max_missing,
                     args.hallucination_flag)
    args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
