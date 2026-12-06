# CIAR as-of read and unmatched-authority exclusion: fresh-question confirmation (draft plan)

> **Redacted public copy** of the internally preregistered plan. Group codes,
> digests of private files, selector paths, host names and features that
> could map groups to benchmark items are removed; the dated text, criteria,
> cohort sizes, session windows, decision rules and amendments are kept.

Status: **frozen 2026-12-05, before any model call on sessions 13–36.** The
owner approved it as drafted on 2026-12-05, including a unit test for the
selector. Nothing below changes after launch.

Requirements: YAAM-REQ-0045 (as-of read) and YAAM-REQ-0046 (unmatched-authority
exclusion).

> **Note added for the public release (2026-12-06).** The plan below is
> unchanged apart from host names. It describes the `base` ranking as lexical.
> Both executed arms ran on the build's defaults, which include subject-aware
> ranking, so the result compares the two read changes under that shared
> configuration. The outcome: the default-change rule was not met and both
> flags stay off.

## Question

Should two default-off flags be turned on by default?

- **`YAAM_CIAR_AS_OF_READ=1`** answers a dated question from the record
  version that was current on its date.
- **`YAAM_CIAR_EXCLUDE_UNMATCHED_AUTHORITY=1`** keeps facts whose quote
  matches no user turn out of the prompt.

The question is whether together they improve answers on questions that no
model has seen, without adding hallucinations.

Exploratory runs on exposed cohorts point that way:
- Wave 2 BFR 15 → 16;
- k BFR 26 → 28, DU 0 → 1;
- no credit taken from values that only the assistant states.

See the wave-log section "As-of read alone, and facts quoted from no user
turn".

## Why an extension cohort

HaluMem-Medium has no unused profile left:
- 16 profiles were used by the earlier cohorts (7 and 9);
- the rest are excluded or too short.

The nine confirmation profiles do, however, continue far beyond the 12
sessions replayed so far. Questions in
sessions 13 and later have never been sent to a model.

**Later-session cohort.** Each group is the same confirmation profile replayed from
session 1 to session 36. Only the questions asked in sessions 13–36 are
scored. The selection depends on dataset structure only.

| | count |
| --- | ---: |
| Groups | 9 |
| Sessions replayed | 324 (108 reused, 216 new) |
| Basic Fact Recall questions (sessions 13–36) | 105 |
| Dynamic Update questions (sessions 13–36) | 31 |

The personas are exposed: their first 12 sessions have been used three
times. The questions, gold answers and sessions 13–36 are fresh. This is a
weaker test than a new profile. It is the strongest test HaluMem-Medium still
allows.

## Arms

Both arms replay one extraction.
- Sessions 1–12 reuse the `ciar-2026-12-confirm` `fix` records.
- Sessions 13–36 are extracted once, with prompt v2.

Neither flag changes extraction.

| arm | flags |
| --- | --- |
| `base` | dev defaults (C, anchor and unbound exclusion on; lexical ranking) |
| `cand` | `base` + `YAAM_CIAR_AS_OF_READ=1` + `YAAM_CIAR_EXCLUDE_UNMATCHED_AUTHORITY=1` |

## Labels fixed before any answer exists

For each DU question, a supervisor reads the turns and records who first
states the gold's new value:
- the user;
- the assistant only;
- nobody.

The labels and their hash go into the run lock before the first answer is
generated. "DU-user" is the DU subset whose value the user states.

## Endpoints and decision rule

- **Primary.** All 136 pairs, scored correct or not. The effect is the
  discordant pairs: *b* (`cand` correct, `base` wrong) against *c*.
- **Improvement claim.** Only if *b* > *c* and the exact one-sided sign test
  gives *p* < 0.05.
- **Default-on recommendation.** All of these must hold:
  1. *b* ≥ *c* on all pairs;
  2. DU-user correct in `cand` is not lower than in `base`;
  3. hallucinations in `cand` are at most 2 higher than in `base`;
  4. no DU question labelled "assistant only" or "nobody" is newly credited
     in `cand`.
- **Report regardless of outcome.** Per-class counts, per-item changes, the
  facts dropped by the exclusion and how many questions received an as-of
  date.
- **No post hoc additions.** No subgroup, threshold or arm is added after
  answers exist.

## Judge and budget

- gpt-6.1-terra with answer_focus. Both arms go into one blinded queue with a
  fixed seed, set in the run lock.
- 272 items, about USD 0.25. The cap is USD 2.
- Lab Qwen extraction:
  - about 430 calls for sessions 13–36;
  - at the measured 2 minutes per call, about **14 hours**, run group by
    group;
  - each group gets one retry after 30 minutes, then the chain halts.
- Answers: 272 calls.

## Work before launch

1. A private selector. It writes the private runner, gold and receipt for the
   nine groups. Batches 1–12 must be byte-identical to the confirmation runner so that the existing records are reused.
   This is checked by hash before launch.
2. The DU labels, as above.
3. A run lock under
   the private evaluator run directory `ciar-2026-12-xconfirm`.

## Outcome handling

- **If the recommendation holds:** a PR turns both flags on by default; the
  owner decides.
- **If not:** both flags stay off, and the report names the failing condition.

## Frozen inputs

- **Selector.** Private; its digest is in the run lock.
  - Output: 9 groups, 324 batches, 136 pairs (105 BFR, 31 DU).
  - Runner, gold and membership digests are in the private run lock.
  - Batches 1–12 of every group carry exactly the turns of the confirmation
    runner. This
    was checked before launch.
- **DU labels.** A private file in the run directory:
  - 21 user;
  - 8 assistant only;
  - 2 nobody.
- **Code.** Development-repository revision b67366a (the YAAM-REQ-0046 branch).
- **Extraction.**
  - `base` runs with `YAAM_W2_EXTRACTION=record`. It reuses the
    `ciar-2026-12-confirm` `fix` records for sessions 1–12 and records
    sessions 13–36.
  - `cand` runs with `YAAM_W2_EXTRACTION=replay` on a copy of the completed
    records.
- **Judge.** gpt-6.1-terra, answer_focus, seed 20261215, one blinded queue
  for both arms. Cap: USD 2 above the cumulative USD 2.2963.
