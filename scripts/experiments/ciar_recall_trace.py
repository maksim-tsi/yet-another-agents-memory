"""Trace where the gold fact of each HaluMem answer was lost in a CIAR replay run.

Offline and read-only. For every (case, arm) it locates the gold fact by key terms (reference
words absent from the question) in:

    dialogue   runner turns up to the query's batch
    extracted  facts in the batch checkpoints (extraction is shared by both arms)
    promoted   extracted facts whose replay id is in the batch receipt's source_ids
    pool       the query's candidate_source_ids (retrieval)
    packed     the records packed into the answer prompt

and reports the first stage with no match. Matching is lexical, so every wrong answer is
meant to be read by a person; the output lists the best-matching text at each stage.

    python scripts/experiments/ciar_recall_trace.py --work W --runner R --gold G --out trace.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

STOP = set(["a", "an", "the", "and", "or", "of", "to", "in", "on", "at", "for", "with", "by", "from", "as", "is", "are", "was", "were", "be", "been", "has", "have", "had", "his", "her", "their", "its", "he", "she", "they", "it", "this", "that", "these", "those", "what", "which", "who", "whom", "how", "when", "where", "why", "does", "did", "do", "current", "currently", "latest", "new", "now", "as-of", "about", "into", "over", "after", "before", "since", "than", "then", "there", "here", "also", "more", "most", "very", "can", "could", "would", "should", "will"])
STAGES = ("dialogue", "extracted", "promoted", "pool", "packed")


def words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9][a-z0-9'-]+", text.lower()) if w not in STOP and len(w) > 2}


def key_terms(question: str, reference: str) -> set[str]:
    return words(reference) - words(question) or words(reference)


def score(text: str, terms: set[str]) -> float:
    return len(words(text) & terms) / max(len(terms), 1)


def replay_id(session: str, batch_id: str, sequence: int, segment: int, index: int) -> str:
    seed = json.dumps([session, batch_id, sequence, segment, index], separators=(",", ":"))
    return f"ciar-r7-{hashlib.sha256(seed.encode()).hexdigest()}"


def load_arm(arm_dir: Path, group: str, session: str, sequences: list[int]) -> dict:
    journal = next((arm_dir / "checkpoint").iterdir())
    facts, promoted = [], set()
    for sequence in sequences:
        batch = json.loads((journal / f"batch-{sequence}.json").read_text())
        promoted |= set(batch["receipt"].get("source_ids", []))
        for key, phase in batch["phases"].items():
            if not key.startswith("extract-"):
                continue
            segment = int(key.split("-")[1])
            for index, fact in enumerate(phase["result"]):
                facts.append({"id": replay_id(session, f"{group}-b{sequence}", sequence, segment, index),
                              "sequence": sequence, "text": fact["content"],
                              "binding": fact.get("metadata", {}).get("ciar_binding_status"),
                              "observed_at": fact.get("metadata", {}).get("ciar_source_observed_at")})
    queries = {}
    for path in journal.glob("query-*.json"):
        data = json.loads(path.read_text())
        queries[data["receipt"]["prompt_sha256"]] = data["answer_input"]
    return {"facts": facts, "promoted": promoted, "queries": queries}


def best(items: list[dict], terms: set[str], text_key: str = "text") -> dict | None:
    scored = [(score(item[text_key], terms), item) for item in items]
    scored = [pair for pair in scored if pair[0] > 0]
    if not scored:
        return None
    value, item = max(scored, key=lambda pair: pair[0])
    return {**item, "match": round(value, 2)}


def trace(args: argparse.Namespace) -> list[dict]:
    gold = {case["id"]: case for path in args.gold for case in json.loads(path.read_text())["cases"]}
    rows = []
    for runner_path in args.runner:
        runner = json.loads(runner_path.read_text())
        for group in runner["groups"]:
            prefix = args.work / f"halumem-{group['id']}"
            if not prefix.exists():
                continue
            batches = sorted(group["batches"], key=lambda b: b["sequence"])
            for arm in ("off", "scoped_revision"):
                arm_dir = prefix / arm
                if not arm_dir.exists():
                    # Single-arm runs (confirmation, YAAM_W2_ARM) hold only one arm directory.
                    continue
                session = f"{args.run}:{args.run}-{group['id']}-{arm}"
                state = load_arm(arm_dir, group["id"], session, [b["sequence"] for b in batches])
                # An empty receipt is a real outcome (nothing passed the promotion threshold) and
                # shows up as a loss at "promoted". Ids that are present but never match mean the
                # replay session or batch naming is wrong.
                if state["promoted"] and state["facts"] and not any(
                        f["id"] in state["promoted"] for f in state["facts"]):
                    raise ValueError(f"Replay ids do not match receipts for {group['id']}/{arm}")
                answers = {}
                for line in (arm_dir / "answers.jsonl").read_text().splitlines():
                    row = json.loads(line)
                    if row["status"] == "answered":
                        answers[row["case"]] = row
                for batch in batches:
                    for query in batch.get("queries", []):
                        case = gold[query["id"]]
                        answer = answers.get(query["id"])
                        terms = key_terms(case["question"], case["reference"])
                        turns = [{"text": t.get("content", ""), "sequence": b["sequence"]}
                                 for b in batches if b["sequence"] <= batch["sequence"] for t in b["turns"]]
                        facts = [f for f in state["facts"] if f["sequence"] <= batch["sequence"]]
                        prompt = state["queries"].get(answer["prompt_sha256"]) if answer else None
                        by_id = {f["id"]: f for f in facts}
                        pool = [by_id[i] for i in (prompt or {}).get("candidate_source_ids", []) if i in by_id]
                        packed = (prompt or {}).get("packed", [])
                        found = {
                            "dialogue": best(turns, terms),
                            "extracted": best(facts, terms),
                            "promoted": best([f for f in facts if f["id"] in state["promoted"]], terms),
                            "pool": best(pool, terms),
                            "packed": best(packed, terms),
                        }
                        first_loss = next((stage for stage in STAGES
                                           if not found[stage] or found[stage]["match"] < args.threshold), "none")
                        rows.append({
                            "case": query["id"], "arm": arm, "class": query.get("class"),
                            "question": case["question"], "reference": case["reference"],
                            "evidence": [e.get("memory_content") for e in case.get("evidence", [])],
                            "terms": sorted(terms), "first_loss": first_loss,
                            "answer": (answer or {}).get("answer", "")[:400],
                            "pool_size": len((prompt or {}).get("candidate_source_ids", [])),
                            "found": {stage: (None if hit is None else
                                              {"match": hit["match"], "text": hit["text"][:200],
                                               **({"binding": hit["binding"]} if "binding" in hit else {})})
                                      for stage, hit in found.items()},
                        })
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--work", type=Path, required=True, help="gen-final/work directory")
    parser.add_argument("--runner", type=Path, action="append", required=True)
    parser.add_argument("--gold", type=Path, action="append", required=True)
    parser.add_argument("--run", default="yaam-w2-20261201")
    parser.add_argument("--threshold", type=float, default=0.5, help="Share of key terms a stage must contain")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rows = trace(args)
    args.out.write_text(json.dumps(rows, indent=1) + "\n")
    print(json.dumps({"rows": len(rows)}))


if __name__ == "__main__":
    main()
