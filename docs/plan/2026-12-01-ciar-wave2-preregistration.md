# CIAR Wave 2 preregistration: policy contrast on fresh cohorts

> **Redacted public copy** of the internally preregistered plan. Group codes,
> digests of private files, selector paths, host names and features that
> could map groups to benchmark items are removed; the dated text, criteria,
> cohort sizes, session windows, decision rules and amendments are kept.

Status: **Frozen 2026-12-01, before any Wave 2 output was generated or read.**
Requirements YAAM-REQ-0009, YAAM-REQ-0014, YAAM-REQ-0017, YAAM-REQ-0029 and
YAAM-REQ-0034 apply. Parent plan:
CIAR, fact correction and procedural rule updates (development repository).
Running log: CIAR roadmap completion (kept in the development repository).

## Question

Does scoped revision in CIAR promotion (`hybrid_gate+scoped_revision`) answer
HaluMem Dynamic Update questions correctly more often than the same stack with
contradiction handling off (`hybrid_gate+off`)? Does it do so without harming
Basic Fact Recall or CL-bench procedural use?

Earlier live work (P0, 2026-11-30) held the policy at `scoped_revision` in both
arms and varied the replay profile. Wave 2 is therefore the first paired live
contrast of the policy itself on the frozen evidence path.

## Frozen arms

Both arms are identical except for one setting.

| Setting | Baseline | Candidate |
| --- | --- | --- |
| `promotion_policy_mode` | `hybrid_gate` | `hybrid_gate` |
| `contradiction_policy_mode` | **`off`** | **`scoped_revision`** |
| Replay profile (`YAAM_CIAR_REPLAY_PROFILE`) | HaluMem `natural_grounded`; CL-bench `natural_source` | same per corpus |
| Evidence retention (`YAAM_CIAR_REPLAY_RETAIN_EVIDENCE`) | `1` | `1` |
| Retrieval `top_k` | 8 | 8 |
| Answer reserve (`YAAM_CIAR_REPLAY_ANSWER_TOKENS`) | 4096 | 4096 |
| Extraction reserve (`MAS_MAX_OUTPUT_TOKENS`) | 4096 | 4096 |
| Generator | lab `qwen3.8-27b-ud-q4_k_m`, thinking off | same |
| Route | `POST /v2/memory/l2/replay`, then `/replay/query` | same |
| Code | the merge commit of the Wave 1 PR, recorded in the run lock | same |

**Profile per corpus (amended 2026-12-01, before any Wave 2 output).** CL-bench uses
`natural_source`, which packs the source procedure passages ahead of facts; this
was the P0 CL-bench treatment. HaluMem keeps `natural_grounded`.

**Fixed extraction.** The baseline arm records every extraction response
(`--extraction-record`). The candidate arm replays the same records with
`--require-recorded-extraction` and makes no extraction calls. Natural profiles
segment deterministically into windows, so the two arms receive identical facts.
Any difference in an answer therefore arises from promotion, storage, retrieval,
packing or the answer call, not from extraction sampling. A missing record stops
the candidate group; it is never regenerated.

## Cohorts

All items are disjoint from the exposed DEV groups and from
each other. Custody is the private, git-ignored directory on the coordinator workstation
the private evaluator run directory `ciar-2026-11` with a
SHA-256 manifest. Runners go to the lab data node; gold stays on the coordinator workstation.

| Corpus | Source | Groups | Pairs | Classes |
| --- | --- | --- | --- | --- |
| HaluMem | natural-final cohort | 2 profiles | 12 | 7 Basic Fact Recall, 5 Dynamic Update |
| HaluMem | R8 cohort | 4 profiles | 28 | 17 Basic Fact Recall, 11 Dynamic Update |
| CL-bench | R8 cohort | 2 workflows | 14 | procedural use |

Runner digests are recorded in the private run lock.

The R8 groups were answered once by an earlier coordinator-workstation stack on 2026-11-28. Those
answers were never graded, and Wave 2 does not open, reuse or compare against
them. Two natural-final CL-bench groups are excluded because they
were partly answered and then stopped. Every CL-bench cohort records zero
verified native rule changes, so CL-bench measures procedural use and harm only.
It cannot test rule updates.

## Endpoints

**Primary.** HaluMem Dynamic Update, 16 pairs. The outcome per arm is the
judge label `Correct` together with `update_state = latest_supported`. The
effect is the count of discordant pairs, *b* (candidate correct, baseline not)
against *c* (baseline correct, candidate not).

**Secondary, harm.** HaluMem Basic Fact Recall, 24 pairs, judge label `Correct`.
Same discordant-pair summary.

**Secondary, procedural.** CL-bench, 14 pairs, the upstream binary rubric score
per answer. Same discordant-pair summary.

**Mechanism counts** for every pair, from receipts and retained prompts:
revisions stored, prompt sources that are stored revisions, and whether the
latest supporting value was packed. These counts are descriptive only.

## Analysis

- Paired, per corpus and class. The report states *b*, *c*, ties, and the
  difference in proportions with a 95% Newcombe interval for paired data.
- **Decision rule for the primary endpoint.** We claim an improvement only if
  *b* > *c* and an exact one-sided sign test on the discordant pairs gives
  *p* < 0.05. With 16 pairs this needs, for example, 5–0, 7–1 or 8–1; 6–1 (p = 0.0625) and 8–2
  (p = 0.0547) do not qualify. Any other
  result is reported as **inconclusive**, not as a failure or a pass.
- **Harm flag.** If *c* − *b* ≥ 3 on Basic Fact Recall or on CL-bench, that
  corpus is reported as harmed.
- No subgroup, cohort or threshold is added after outputs are seen. A post hoc
  look is labelled exploratory.
- The supervisor reads every discordant Dynamic Update pair against the
  reference and records agreement with the judge. Disagreements are reported
  but do not change the label.

## Missingness

- A pair is **complete** when both arms return a `stop` answer and a parsed
  judge label.
- Ambiguous model stages are never re-sent. Interrupted work resumes only from
  checkpoints and the extraction record.
- **Primary analysis:** complete pairs only. **Sensitivity analysis:** an arm
  with a missing answer counts as wrong. Both analyses are reported, with
  missing counts per arm and per reason.
- If more than 4 of the 40 HaluMem pairs are missing, the primary endpoint is
  reported as **not estimable**.

## Grading

- **One fixed judge** for all HaluMem answers. It is distinct from the
  generator, called at temperature 0 with one call per answer, and constrained
  by a strict JSON Schema with `label` and `update_state`. Its provider, model
  identifier and request template SHA-256 are written into the run lock before
  the first Wave 2 dispatch, and do not change afterwards. Instructions: the R8
  HaluMem instruction (`HALU_INSTRUCTIONS` in
  `scripts/experiments/ciar_r8_judge.py`). The upstream HaluMem prompt is not
  available in custody.
- **CL-bench** uses the pinned upstream `eval.py` template (SHA-256
  `571288566bc1…`), with one call per answer to the same fixed judge.
- The judge sees question, reference, evidence and answer only. Arm labels are
  removed and item order is shuffled with a seed recorded in the run lock.
- A schema-invalid or truncated judge response counts as a missing grade. It is
  retried once, as a new request with its own ledger entry.
- The judge budget ceiling is USD 10 for about 110 calls.

## Placement and budget

The application and a disposable PostgreSQL 16 per group run on the lab data node,
the generator runs on the lab inference node, and the coordinator workstation holds coordination, custody
and grading. The Qwen budget is about 14 extraction calls per HaluMem group
(baseline only, as in Wave 0) plus one answer call per item and arm. Extraction takes
roughly 25 minutes per HaluMem group, so the expected Wave 2 wall time is about
3–4 hours including CL-bench and both answer passes. A per-group ledger caps calls; reconciliation of dispatches against
terminal statuses is part of the result.

## Amendment during the run (2026-12-01, owner decision)

The first pass stopped three extraction stages at the worker's pre-send size
bound: one HaluMem extraction window and the single CL-bench context turn of
both CL-bench groups. Without the exact
tokenizer that P0 used, the bound counts every byte as a token, so it admits
at most 11,264 content bytes. None of the three requests left the worker: each
failed in about 4 ms with no usage. Their prompts are roughly 3,000–6,000
tokens against the 12,288-token input limit.

At that point no CL-bench answer existed, and no answer of the affected HaluMem group or any other
Wave 2 answer had been read. The owner chose to:

- treat the three stages as **provably unsent**, not ambiguous, and resume
  from checkpoints. Only their incomplete intent markers are removed, and every
  completed extraction record is kept;
- drop the byte bound for Wave 2 workers (`LabClient(byte_envelope=False)`).
  The lab server runs with context shift off, so it rejects an over-context
  prompt with HTTP 400 rather than truncating it. The reported `prompt_tokens`
  must still fit 12,288, and `finish_reason=length` still fails the stage.

Every request already completed in the first pass was under the old bound, so
the change alters none of them. The candidate arm makes no extraction calls,
and the answer calls are unchanged, so the two arms remain identical apart from
the policy.

## Open items to close before the first dispatch

1. The judge credential path and model identifier (owner decision).
2. The CL-bench upstream `eval.py`. macOS purged the coordinator-workstation copy from a temporary directory
   between 2026-11-30 and 2026-12-01. It must be fetched again at the pinned
   revision and match SHA-256 `571288566bc1…` before CL-bench grading.
