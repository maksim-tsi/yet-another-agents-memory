# Public release for the IP&M revision 2 (2026-12-06)

Tag: `paper-ipm-revision2-2026-12-06`. Previous public tag:
`paper-public-2026-06-13`.

This release is a curated export from the authors' development repository at
revision `e87a238` (branch `dev`). The public repository has its own history,
so the development commits cited in the manuscript do not resolve here. The
reviewer supplement maps each cited build to its configuration and data
version.

## What changed since the June snapshot

- **CIAR replay and read path** (`src/memory/services/ciar_replay.py`,
  `ciar_ranking.py`, `ciar_predicates.py`, `src/api/ciar_replay_router.py`,
  migration `005_ciar_replay_identity.sql`). This covers scoped, checkpointed
  replay over the ordinary promotion engine, plus subject-aware and opt-in
  semantic ranking. It also adds predicate canonicalization, retention of bound
  sub-threshold facts, the v2 extraction instruction, speaker binding, and the
  opt-in as-of read and unmatched-authority exclusion (YAAM-REQ-0040 to
  YAAM-REQ-0046).
- **Contradiction policy, promotion and tiers.** The scoped-revision changes in
  `src/memory/contradiction_policy.py`, `engines/` and `tiers/`.
- **REST v2.** An opt-in episode text projection (`docs/user-guide/rest-v2.md`).
- **Storage adapters.** An API key for a secured Qdrant, and idempotent
  PostgreSQL writes keyed by the CIAR replay identity.
- **Tests** for each of the above (`tests/memory/test_ciar_*.py` and others).
  Fixture text is synthetic.
- **Analysis tools** in `scripts/experiments/`:
  - `ciar_wave2_analysis.py`: paired statistics. It reports the difference
    with Newcombe's method 8 interval, the exact sign test, the harm flags and
    the HaluMem label counts per arm, including the confirmation's
    hallucination flag (`--hallucination-flag`, default 5).
  - `ciar_recall_trace.py`: the offline recall-loss tracer. A batch in which
    no fact passed promotion is reported as a loss at `promoted`.
  - `ciar_du_trace.py`: the offline Dynamic Update tracer. Run it from the
    repository root as `python -m scripts.experiments.ciar_du_trace` (see its
    docstring).
- **Preregistrations.** Redacted copies of the three internally preregistered
  CIAR plans (`docs/plan/2026-12-0[125]-ciar-*.md`). The dated text, criteria,
  cohort sizes, session windows, decision rules and amendments are kept.
  Group codes, digests of private files, selector paths, host names, and
  features that could map groups to benchmark items are removed.
- **Requirements registry.** YAAM-REQ-0040 to YAAM-REQ-0046. Benchmark
  examples are replaced by placeholders.

## Running the replay route

The replay routes are not part of the public REST server. The local launcher
`scripts/experiments/ciar_local_runtime.py` opens them only for one project
and an explicit list of sessions:

- `--project`;
- one `--session` per session;
- `--policy off|scoped_revision`;
- a checkpoint directory;
- a bearer token in `CIAR_RUNTIME_HTTP_TOKEN`.

It listens on 127.0.0.1 only. Cohort runners, gold files and the judge are not
included (see below).

## Settings of the historical recall-fix baseline

The recall-fix confirmation ran on internal build `0f94f0c`. Its frozen plan
obtains the baseline by leaving four variables unset. In this release those
four fixes are on by default. A literal reading of the plan would therefore
give both arms the four fixes. To restore the tested contrast, set these
variables for the baseline arm:

```
YAAM_CIAR_REPLAY_RANKING=overlap
YAAM_CIAR_PREDICATE_CANON=0
YAAM_CIAR_RETAIN_REVIEW_ONLY=0
YAAM_CIAR_EXTRACTION_PROMPT=v1
```

The candidate arm keeps the defaults for those four. The speaker-binding
defaults changed after that experiment. On 2026-12-05,
`YAAM_CIAR_PRONOUNLESS_SELF`, `YAAM_CIAR_SESSION_USER_ANCHOR` and
`YAAM_CIAR_EXCLUDE_UNBOUND_SELF` became default on. Set all three to `0` in
both arms to approach the earlier behaviour. Binding-rule changes that have no
flag remain, so these settings restore the meaning of the contrast but do not
reproduce the historical run exactly.

The as-of confirmation (internal build `b67366a`) ran both arms on that
build's defaults. Those defaults included subject-aware ranking and the
recall fixes. The candidate set `YAAM_CIAR_AS_OF_READ=1` and
`YAAM_CIAR_EXCLUDE_UNMATCHED_AUTHORITY=1`.

## What is not included, and why

- **Cohort selection, live runners and the judge harness**
  (`ciar_*_cohort.py`, `inspect_ciar_benchmark_eligibility.py`, `ciar_r8_*`,
  `ciar_wave2_group.py`, `ciar_wave2_judge.py`). The selection code would
  reconstruct the evaluator splits, which we keep private for contamination
  control. The runners and the judge depend on it.
- **Internal reports, run logs, evidence receipts and customer-integration
  notes.** They contain lab topology, private paths or quoted benchmark text.
- **Benchmark text, reference answers, model answers and judge journals.**
  HaluMem is released under CC BY-NC-ND 4.0, and we do not redistribute the
  selected text.

## Overlap check

Before release, every line added since the June snapshot was compared with the
private evaluation material: the HaluMem and CL-bench files used, runner and
gold files, judge queues, answers and judge journals. The comparison looked
for shared word sequences of five or more words. All matches with benchmark
content were rewritten. The remaining matches are our own instruction text,
which also appears in recorded prompts, and the public dataset and licence
identifiers.

The strict Phoenix scope in `src/observability/phoenix_m4.py` uses a
placeholder host.
