"""Trace HaluMem Dynamic Update questions through a CIAR replay run, old and new value apart.

Offline and read-only. For every Dynamic Update (case, arm) it parses the annotated old and
new value from the gold evidence ("... from "A" to "B" ...") and reports, for each value:

    dialogue   turns up to the query's batch that mention the value
    extracted  extracted facts that mention it, with their revision scope
    stored     those facts whose replay id is in a batch receipt's source_ids
    revision   those facts whose replay id is in a receipt's version_source_ids
    packed     packed prompt records that mention it

It also classifies the question (asks for the change, or for the current value) and attaches
the judge grade when a judge directory is given. Matching is lexical; every row is meant to be
read by a person.

Run from the repository root as a module (the script imports ``scripts.experiments``):

    python -m scripts.experiments.ciar_du_trace --work W --runner R --gold G \\
        --label wave2 [--judge-dir J --arm-alias baseline=scoped_revision] --out du.json

The replay session of each fact is read from the checkpoint, so no run name is needed.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from scripts.experiments.ciar_recall_trace import replay_id, words

CHANGE = re.compile(r"\b(chang\w*|evolv\w*|shift\w*|progress\w*|transition\w*|how has|how did)\b", re.I)
QUOTED = re.compile(r"from\s+[\"'“](.+?)[\"'”]\s+to\s+[\"'“](.+?)[\"'”]", re.I)
FROM_TO = re.compile(r"from\s+(.+?)\s+to\s+(.+?)(?:\s+(?:USD|EUR|by|on|in|after|due|following)\b|[.,;]|$)", re.I)


def values(case: dict) -> tuple[str | None, str | None]:
    """Old and new value from the first evidence line or reference stating 'from A to B'."""
    for text in [*(e.get("memory_content", "") for e in case.get("evidence", [])), case["reference"]]:
        match = QUOTED.search(text) or FROM_TO.search(text)
        if match:
            return match.group(1).strip(" \"'"), match.group(2).strip(" \"'")
    return None, case["reference"]


def _number(token: str) -> str:
    """Drop thousands separators and a sentence-final point or comma ("15." -> "15")."""
    return token.replace(",", "").rstrip(".")


def value_terms(value: str | None) -> set[str]:
    if not value:
        return set()
    terms = words(value) | set(re.findall(r"\d[\d,.]*", value))
    return {_number(t) for t in terms}


def mentions(text: str, terms: set[str]) -> bool:
    if not terms:
        return False
    found = words(text) | {_number(t) for t in re.findall(r"\d[\d,.]*", text)}
    # Short values must match whole; longer free-text values need two thirds of their terms.
    need = len(terms) if len(terms) <= 2 else -(-2 * len(terms) // 3)
    return len(terms & found) >= need


def load_arm(arm_dir: Path, group: str, sequences: list[int]) -> dict:
    journal = next((arm_dir / "checkpoint").iterdir())
    facts, stored, versions = [], set(), set()
    for sequence in sequences:
        batch = json.loads((journal / f"batch-{sequence}.json").read_text())
        stored |= set(batch["receipt"].get("source_ids", []))
        versions |= set(batch["receipt"].get("version_source_ids", []))
        for key, phase in batch["phases"].items():
            if not key.startswith("extract-"):
                continue
            segment = int(key.split("-")[1])
            for index, fact in enumerate(phase["result"]):
                revision = fact.get("metadata", {}).get("ciar_revision") or {}
                facts.append({
                    "id": replay_id(fact["session_id"], f"{group}-b{sequence}", sequence, segment, index),
                    "sequence": sequence, "text": fact["content"],
                    "binding": fact.get("metadata", {}).get("ciar_binding_status"),
                    "predicate": revision.get("predicate"), "operation": revision.get("operation"),
                    "subject": revision.get("subject"),
                })
    queries = {}
    for path in journal.glob("query-*.json"):
        data = json.loads(path.read_text())
        queries[data["receipt"]["prompt_sha256"]] = data["answer_input"]
    return {"facts": facts, "stored": stored, "versions": versions, "queries": queries}


def judge_grades(judge_dir: Path | None, aliases: dict[str, str]) -> dict[tuple[str, str], dict]:
    if judge_dir is None:
        return {}
    graded = {}
    for line in (judge_dir / "judge-journal.jsonl").read_text().splitlines():
        row = json.loads(line)
        if row["event"] == "terminal" and row.get("grade") is not None:
            graded[row["blind_id"]] = row["grade"]
    out = {}
    for item in json.loads((judge_dir / "halumem-queue.json").read_text())["items"]:
        if item["blind_id"] in graded:
            out[(item["case"], aliases.get(item["arm"], item["arm"]))] = graded[item["blind_id"]]
    return out


def stage_hits(value: str | None, turns: list[dict], facts: list[dict], state: dict,
               packed: list[dict]) -> dict:
    terms = value_terms(value)
    hits = [f for f in facts if mentions(f["text"], terms)]
    return {
        "dialogue": sum(mentions(t["text"], terms) for t in turns),
        "extracted": len(hits),
        "stored": sum(f["id"] in state["stored"] for f in hits),
        "revision": sum(f["id"] in state["versions"] for f in hits),
        "packed": sum(mentions(p.get("text", ""), terms) for p in packed),
        "facts": [{k: f[k] for k in ("sequence", "predicate", "operation", "binding")}
                  | {"stored": f["id"] in state["stored"], "revision": f["id"] in state["versions"],
                     "text": f["text"][:160]} for f in hits[:6]],
    }


def trace(args: argparse.Namespace) -> list[dict]:
    gold = {case["id"]: case for case in json.loads(args.gold.read_text())["cases"]}
    aliases = dict(item.split("=", 1) for item in args.arm_alias)
    grades = judge_grades(args.judge_dir, aliases)
    rows = []
    for group in json.loads(args.runner.read_text())["groups"]:
        prefix = args.work / f"halumem-{group['id']}"
        if not prefix.exists():
            continue
        batches = sorted(group["batches"], key=lambda b: b["sequence"])
        for arm in ("off", "scoped_revision"):
            arm_dir = prefix / arm
            if not arm_dir.exists():
                continue
            state = load_arm(arm_dir, group["id"], [b["sequence"] for b in batches])
            answers = {}
            for line in (arm_dir / "answers.jsonl").read_text().splitlines():
                row = json.loads(line)
                if row["status"] == "answered":
                    answers[row["case"]] = row
            for batch in batches:
                for query in batch.get("queries", []):
                    if query.get("class") != "Dynamic Update":
                        continue
                    case = gold[query["id"]]
                    old, new = values(case)
                    answer = answers.get(query["id"])
                    turns = [{"text": t.get("content", "")} for b in batches
                             if b["sequence"] <= batch["sequence"] for t in b["turns"]]
                    facts = [f for f in state["facts"] if f["sequence"] <= batch["sequence"]]
                    prompt = state["queries"].get(answer["prompt_sha256"]) if answer else None
                    packed = (prompt or {}).get("packed", [])
                    rows.append({
                        "run": args.label, "case": query["id"], "arm": arm,
                        "kind": "change" if CHANGE.search(case["question"]) else "current",
                        "question": case["question"], "reference": case["reference"],
                        "old": old, "new": new,
                        "annotated_update_evidence": case.get("annotated_update_evidence"),
                        "old_value": stage_hits(old, turns, facts, state, packed) if old else None,
                        "new_value": stage_hits(new, turns, facts, state, packed),
                        "grade": grades.get((query["id"], arm)),
                        "answer": (answer or {}).get("answer", "")[:500],
                    })
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                     allow_abbrev=False)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--runner", type=Path, required=True)
    parser.add_argument("--gold", type=Path, required=True)
    parser.add_argument("--label", required=True, help="Run label recorded on each row")
    parser.add_argument("--judge-dir", type=Path)
    parser.add_argument("--arm-alias", action="append", default=[],
                        help="judge_arm=local_arm, e.g. baseline=scoped_revision for a single-arm run")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rows = trace(args)
    args.out.write_text(json.dumps(rows, indent=2) + "\n")
    print(json.dumps({"rows": len(rows)}))


if __name__ == "__main__":
    main()
