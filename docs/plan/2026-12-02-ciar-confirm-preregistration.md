# CIAR recall-fix confirmation: preregistration

> **Redacted public copy** of the internally preregistered plan. Group codes,
> digests of private files, selector paths, host names and features that
> could map groups to benchmark items are removed; the dated text, criteria,
> cohort sizes, session windows, decision rules and amendments are kept.

Status: **frozen 2026-12-02, before any model call on this cohort.** Owner
decisions of 2026-12-02 apply: the design was approved and cohort variant B was
chosen. Requirements YAAM-REQ-0009, YAAM-REQ-0014 and YAAM-REQ-0029 apply.

Background:
- recall-loss analysis and DEV run (running log kept in the development repository);
- the opt-in fixes, pull requests 20–24 of the development repository.

## Question

Does the recall-fix package raise the share of correctly answered HaluMem
questions on a fresh cohort? The package is subject-aware ranking, predicate
canonicalization, low-priority retention and extraction prompt v2. Does it do
so without harming CL-bench procedural use?

On the exposed DEV group it raised correct answers from 6/18 to 13/18. This study
tests whether that holds on data never used before.

## Arms

Both arms use the same code, generator, route, profiles and contradiction
policy. Only the fix flags differ.

| Setting | Baseline | Candidate |
| --- | --- | --- |
| Promotion and contradiction policy | `hybrid_gate` + `scoped_revision` | same |
| `YAAM_CIAR_REPLAY_RANKING` | unset (`overlap`) | `subject_aware` |
| `YAAM_CIAR_PREDICATE_CANON` | unset | `1` |
| `YAAM_CIAR_RETAIN_REVIEW_ONLY` | unset | `1` |
| `YAAM_CIAR_EXTRACTION_PROMPT` | unset (`v1`) | `v2` |
| Replay profile | HaluMem `natural_grounded`; CL-bench `natural_source` | same |
| Evidence retention, top-k, answer and extraction reserves | `1`, 8, 4096, 4096 | same |
| Generator | lab `qwen3.8-27b-ud-q4_k_m`, thinking off | same |
| Code | merge commit of the PR carrying this file, recorded in the run lock | same |

Each arm extracts for itself, because the extraction prompt is part of the
treatment. Each arm is a separate run with its own disposable PostgreSQL per
group (`YAAM_W2_ARM=scoped_revision`). Runs alternate group by group (baseline
and candidate of the first group, then of the second, and so on), so any drift in the lab service affects
both arms alike.

## Cohort

The selector (kept private) uses dataset structure only: session order and question types.

- **HaluMem-Medium.**
  - Source: HF `IAAR-Shanghai/HaluMem` at `cb04336a…`, file SHA-256
    `486fbc13…`.
  - The 7 profiles eligible under the original rule were all used
    earlier. They are excluded by construction.
  - Selected: unused profiles with a chronological 12-session prefix.
    This gives 9 profiles with 108 batches and
    **63 pairs** (51 Basic Fact Recall, 12 Dynamic Update).
  - Runner, gold and membership digests are in the private run lock.
- **CL-bench.**
  - Source: HF `tencent/CL-bench` at `b28a5832…`, file SHA-256 `d5fc88d4…`.
  - The original selector at the next unused workflows gives two workflows:
    **14 pairs**.
  - Runner and gold digests are in the private run lock.
- **Disjointness.** None of the groups matches any of the 12 earlier groups. No item has been seen by any model.
- **Custody.** the private evaluator run directory `ciar-2026-12-confirm`
  (git-ignored). Runners go to the lab data node; gold stays on the coordinator workstation.

## Endpoints

**Primary: all 63 HaluMem pairs.**
- An answer counts as correct when the judge label is `Correct`, and, for
  Dynamic Update, `update_state` is `latest_supported`.
- The effect is the number of discordant pairs:
  - *b*: candidate correct, baseline not;
  - *c*: baseline correct, candidate not.

**Secondary (reported, no separate claim).**
- Basic Fact Recall, 51 pairs.
- Dynamic Update, 12 pairs.

**Harm.**
- CL-bench, 14 pairs, scored with the pinned upstream rubric template. Flag at
  *c* − *b* ≥ 3.
- Separately, the number of HaluMem answers labelled `Hallucination` in each
  arm. Flag if the candidate has at least 5 more.

**Mechanism counts (descriptive).** For each answer: whether the gold fact was
packed (`ciar_recall_trace.py`), retained-fact counts, and stored revisions.

## Analysis

- **Paired.** Report *b*, *c*, ties, and the difference with a 95% Newcombe
  interval (`ciar_wave2_analysis.py --primary halumem/all --baseline-arm
  baseline --candidate-arm candidate --max-missing 6`).
- **Decision rule.** Claim an improvement only if *b* > *c* and the exact
  one-sided sign test gives *p* < 0.05. Anything else is reported as
  **inconclusive**.
- **No post hoc additions.** No subgroup, cohort or threshold is added after
  outputs are seen. Any later look is labelled exploratory.
- **Supervisor reading.** The supervisor reads every discordant primary pair
  and records agreement with the judge. Disagreements are reported; labels
  are not changed.

## Missingness

- A pair is **complete** when both arms return a `stop` answer and a parsed
  grade.
- Ambiguous model stages are never re-sent. Resumption uses checkpoints and
  extraction records only.
- **Analyses.** The primary analysis uses complete pairs. The sensitivity
  analysis counts a missing answer as wrong.
- If more than 6 of the 63 HaluMem pairs are missing, the primary endpoint is
  **not estimable**.

## Grading

- **Judge.**
  - Model: `gpt-6.1-terra`, reasoning medium.
  - Request: OpenAI Responses API with `store=false` and strict JSON Schema.
  - Output cap: 4,096 tokens.
  - Instruction: answer-focused HaluMem instruction (SHA-256 `ec426e09…`).
    CL-bench uses the pinned upstream `eval.py` template (SHA-256
    `571288566bc1…`).
- **Blinding.** Arm labels are removed and items are shuffled with seed
  20261203. One call per answer. A schema-invalid or truncated response is
  retried once as a new request.
- **Transport.** Calls go through the lab launcher, at least 6.5 s apart.
  The shared USD 30 cap applies; about USD 0.45 was already spent, and this
  study expects about USD 1.

## Placement and budget

- **Placement.** The application and PostgreSQL run on the lab data node; the
  generator runs on the lab inference node. the coordinator workstation holds coordination, custody and
  grading.
- **Qwen budget.** About 20–25 extraction calls per HaluMem group and arm,
  plus one answer call per item and arm. Expected wall time is 13–14 hours.
- **Ledgers.** A per-group ledger caps calls. Reconciling dispatches against
  terminal statuses is part of the result.
