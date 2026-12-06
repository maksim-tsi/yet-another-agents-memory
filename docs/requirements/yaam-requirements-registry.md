# YAAM Requirements Registry

**Status:** Initial registry  
**Date:** 2026-05-24  
**Registry format:** Markdown canonical view plus CSV mirror  
**Priority model:** Customer consensus, then MVP need, security/observability risk, and system impact  

## Summary

This registry normalizes the first external customer requirement submissions for
YAAM interface evolution and MCP planning. It captures shared requirements,
customer-specific extensions, and discussion items that should be reviewed
before implementation planning.

Source customer systems:

- TRA
- iAIMS
- Skill Factory
- SCM Cognitive Sandwich
- Maritime Port Sandbox
- SCM-Cert-Bench

## Registry

| ID | Title | Source customers | Tier | Interface | Operation | MVP | Priority | Status | Implementation area |
|---|---|---|---|---|---|---|---|---|---|
| YAAM-REQ-0001 | Keep API Wall, REST v2, and MCP as distinct interfaces | TRA, iAIMS, Skill Factory, SCM Cognitive Sandwich, Maritime Port Sandbox, SCM-Cert-Bench | Service | Multiple | Interface | Yes | P0 | Accepted | Public interface architecture |
| YAAM-REQ-0002 | Expose read-heavy MCP memory query | TRA, iAIMS, Skill Factory, SCM Cognitive Sandwich, Maritime Port Sandbox, SCM-Cert-Bench | Unified | MCP | Read tool | Yes | P0 | Accepted | MCP service layer |
| YAAM-REQ-0003 | Expose MCP context assembly | TRA, iAIMS, Skill Factory, SCM Cognitive Sandwich, Maritime Port Sandbox, SCM-Cert-Bench | Unified | MCP | Read tool/resource | Yes | P0 | Accepted | Unified retrieval/context service |
| YAAM-REQ-0004 | Preserve REST v2 for backend and batch integrations | TRA, iAIMS, Skill Factory, Maritime Port Sandbox, SCM-Cert-Bench | Service | REST v2 | Read/write API | Yes | P0 | Accepted | REST v2 gateway |
| YAAM-REQ-0005 | Provide scoped L2 fact store and retrieve | TRA, iAIMS, Skill Factory, SCM-Cert-Bench | Raw | REST v2, MCP | Read/write | Yes | P0 | Accepted | L2 working memory service |
| YAAM-REQ-0006 | Provide L3 episode assimilation/store | TRA, iAIMS, Skill Factory, SCM Cognitive Sandwich, Maritime Port Sandbox, SCM-Cert-Bench | Raw | REST v2, MCP | Write/lifecycle | Yes | P0 | Accepted | L3 episodic memory service |
| YAAM-REQ-0007 | Provide L3 semantic episode query | TRA, iAIMS, SCM Cognitive Sandwich, Maritime Port Sandbox, SCM-Cert-Bench | Unified | REST v2, MCP | Read | Yes | P0 | Accepted | L3 retrieval service |
| YAAM-REQ-0008 | Provide L4 final artifact/document storage | TRA, iAIMS, Skill Factory, SCM Cognitive Sandwich | Raw | REST v2, MCP | Write/lifecycle | Yes | P0 | Accepted | L4 semantic memory service |
| YAAM-REQ-0009 | Return provenance on all reads and writes | TRA, iAIMS, Skill Factory, SCM Cognitive Sandwich, Maritime Port Sandbox, SCM-Cert-Bench | Service | Multiple | Provenance | Yes | P0 | Accepted | Shared response model |
| YAAM-REQ-0010 | Enforce session/task/tenant/run scoping | TRA, iAIMS, Skill Factory, SCM Cognitive Sandwich, Maritime Port Sandbox, SCM-Cert-Bench | Service | Multiple | Security | Yes | P0 | Accepted | Authorization/scope policy |
| YAAM-REQ-0011 | Keep default MCP resources read-only | iAIMS, Skill Factory, SCM Cognitive Sandwich, Maritime Port Sandbox, SCM-Cert-Bench | Service | MCP | Resource/security | Yes | P0 | Accepted | MCP authorization policy |
| YAAM-REQ-0012 | Allowlist mutating and lifecycle MCP tools | TRA, iAIMS, Skill Factory, SCM Cognitive Sandwich, Maritime Port Sandbox, SCM-Cert-Bench | Service | MCP | Security | Yes | P0 | Accepted | MCP authorization policy |
| YAAM-REQ-0013 | Never expose secrets, raw env, or sensitive traces through resources | iAIMS, Skill Factory, SCM Cognitive Sandwich, Maritime Port Sandbox, SCM-Cert-Bench | Service | MCP | Security | Yes | P0 | Accepted | Redaction policy |
| YAAM-REQ-0014 | Propagate trace context and expose Phoenix-auditable operations | TRA, iAIMS, Skill Factory, SCM Cognitive Sandwich, Maritime Port Sandbox, SCM-Cert-Bench | Service | Multiple | Observability | Yes | P0 | Accepted | Observability/tracing |
| YAAM-REQ-0015 | Provide health and configuration inspection | iAIMS, Skill Factory, SCM Cognitive Sandwich, Maritime Port Sandbox, SCM-Cert-Bench | Service | REST v2, MCP | Read/resource | Yes | P0 | Accepted | Health/config service |
| YAAM-REQ-0016 | Provide Evidence Table generation | iAIMS, Skill Factory, SCM Cognitive Sandwich, Maritime Port Sandbox, SCM-Cert-Bench | Agentic | MCP, REST v2 | Read/agentic | Mixed | P1 | Accepted | Evidence service |
| YAAM-REQ-0017 | Provide CIAR explanation with components and policy metadata | TRA, iAIMS, Skill Factory, Maritime Port Sandbox, SCM-Cert-Bench | Agentic | MCP | Read | Mixed | P1 | Accepted | CIAR policy service |
| YAAM-REQ-0018 | Return partial results with warnings for degraded agentic services | iAIMS, Skill Factory, Maritime Port Sandbox, SCM-Cert-Bench | Unified | MCP, REST v2 | Reliability | Yes | P1 | Accepted | Error handling |
| YAAM-REQ-0019 | Support artifact draft/revision/feedback/commit lineage | SCM Cognitive Sandwich | Artifact | MCP | Write/lifecycle/read | Yes | P1 | Needs discussion | Artifact service |
| YAAM-REQ-0020 | Provide artifact lineage resources | SCM Cognitive Sandwich | Artifact | MCP | Resource/read | Yes | P1 | Accepted | Cognitive Sandwich MCP domain pack |
| YAAM-REQ-0021 | Store deterministic feedback and solver/sandbox evidence | SCM Cognitive Sandwich, Maritime Port Sandbox, Skill Factory, SCM-Cert-Bench | Artifact/Raw | MCP, REST v2 | Write | Yes | P1 | Accepted | Evidence/artifact ingestion |
| YAAM-REQ-0022 | Store and query Skill Factory generation, QA, and curation memory | Skill Factory | Raw/Unified | REST v2, MCP | Read/write | Yes | P2 | Accepted | Skill Factory MCP domain pack |
| YAAM-REQ-0023 | Provide Skill Factory resources for skills, CTTs, and runs | Skill Factory | Raw/Unified | MCP | Resource/read | Yes | P2 | Accepted | Skill Factory MCP domain pack |
| YAAM-REQ-0024 | Store and query maritime port/run/scenario evidence | Maritime Port Sandbox | Raw/Unified | REST v2, MCP | Read/write | Yes | P2 | Needs discussion | Domain-specific memory views |
| YAAM-REQ-0025 | Provide maritime resources for runs, scenarios, ports, and facts | Maritime Port Sandbox | Raw/Unified | MCP | Resource/read | Yes | P2 | Needs discussion | MCP resources/customer views |
| YAAM-REQ-0026 | Keep LangChain tools out of customer-facing YAAM contracts | TRA, iAIMS, Skill Factory, SCM Cognitive Sandwich, Maritime Port Sandbox, SCM-Cert-Bench | Service | LangChain | Interface constraint | Yes | P1 | Accepted | Tool/service boundary |
| YAAM-REQ-0027 | Avoid direct customer library calls into YAAM internals | TRA, iAIMS, Skill Factory, Maritime Port Sandbox, SCM-Cert-Bench | Service | Direct library | Interface constraint | Yes | P1 | Accepted | Public interface boundary |
| YAAM-REQ-0028 | Preserve transitional facade only until MCP parity for SCM Cognitive Sandwich | SCM Cognitive Sandwich | Service | Direct library, MCP | Compatibility | Yes | P2 | Needs discussion | Migration planning |
| YAAM-REQ-0029 | Provide contradiction/supersession and safe-refusal review as opt-in | Skill Factory, iAIMS, TRA, SCM-Cert-Bench | Agentic | MCP | Lifecycle/read | Mixed | P1 | Accepted | Contradiction policy service |
| YAAM-REQ-0030 | Provide autonomous consolidation/distillation as opt-in only | Skill Factory, SCM Cognitive Sandwich | Agentic | MCP | Lifecycle | No | P3 | Deferred | Lifecycle service |
| YAAM-REQ-0031 | Provide MCP prompt templates for evidence, memory inspection, and CIAR explanation | iAIMS, Skill Factory, SCM Cognitive Sandwich, Maritime Port Sandbox, SCM-Cert-Bench | Agentic | MCP | Prompt | Mixed | P1 | Accepted | MCP prompts |
| YAAM-REQ-0032 | Support domain-specific prompt templates | Skill Factory, SCM Cognitive Sandwich, SCM-Cert-Bench | Agentic | MCP | Prompt | Mixed | P2 | Accepted | MCP domain packs |
| YAAM-REQ-0033 | Preserve fail-fast behavior for write/assimilation failures | TRA, iAIMS, Skill Factory, Maritime Port Sandbox, SCM-Cert-Bench | Service | REST v2, MCP | Reliability | Yes | P1 | Accepted | Error handling |
| YAAM-REQ-0034 | Track performance budgets for query, context, evidence, and CIAR operations | iAIMS, Skill Factory, Maritime Port Sandbox, SCM-Cert-Bench | Service | Multiple | Performance | Yes | P1 | Accepted | SLO/observability |
| YAAM-REQ-0035 | Require implementation plans to reference requirement IDs | Internal governance | Service | Documentation | Governance | Yes | P0 | Accepted | Documentation governance |
| YAAM-REQ-0036 | Enforce benchmark answer-leakage and contamination guards | SCM-Cert-Bench | Service | MCP, REST v2 | Security/read policy | Yes | P0 | Accepted | Authorization/scope policy |
| YAAM-REQ-0037 | Store maintainer-only Gold task curation decisions | SCM-Cert-Bench | Raw/Unified | REST v2, MCP | Write/read | Yes | P1 | Accepted | Curation memory service |
| YAAM-REQ-0038 | Store and retrieve trace and artifact correlation metadata | SCM-Cert-Bench | Service | REST v2, MCP | Metadata read/write | Yes | P1 | Accepted | Observability/tracing |
| YAAM-REQ-0039 | Provide SCM-Cert-Bench task, evidence, curation, and episode resources | SCM-Cert-Bench | Raw/Unified | MCP | Resource/read | Yes | P2 | Needs discussion | MCP resources/customer views |
| YAAM-REQ-0040 | Attribute user self-facts to the user only from the user's own words | Internal (CIAR research) | Service | Internal | Write/promotion | No | P1 | Accepted | CIAR source binding |
| YAAM-REQ-0041 | Rank recalled facts for the prompt by meaning, not only by shared words | Internal (CIAR research) | Service | Internal | Read/context packing | No | P1 | Accepted | CIAR context packing |
| YAAM-REQ-0042 | Name the session user in the answer prompt from the user's own words | Internal (CIAR research) | Service | Internal | Read/context packing | No | P1 | Accepted | CIAR context packing |
| YAAM-REQ-0043 | Keep first-person facts without a confirmed speaker out of the answer prompt | Internal (CIAR research) | Service | Internal | Read/context packing | No | P1 | Accepted | CIAR context packing |
| YAAM-REQ-0044 | Answer dated questions from record dates instead of refusing | Internal (CIAR research) | Service | Internal | Read/answer | No | P1 | Accepted | CIAR answer generation |
| YAAM-REQ-0045 | Read scoped revisions as of a past date | Internal (CIAR research) | Service | Internal | Read | No | P1 | Accepted | CIAR revision read |
| YAAM-REQ-0046 | Keep facts quoted from no user turn out of the answer prompt | Internal (CIAR research) | Service | Internal | Read/context packing | No | P1 | Accepted | CIAR context packing |

## Requirement Details

### YAAM-REQ-0001: Keep API Wall, REST v2, and MCP as distinct interfaces

Customers consistently reject using the API Wall as the primary YAAM memory
interface. REST v2 remains important for backend integration and batch jobs,
while MCP is the planned agent-host interface.

Acceptance evidence: interface documentation continues to distinguish API Wall,
REST v2, and MCP; MCP implementation does not replace existing REST v2 routes.

### YAAM-REQ-0002: Expose read-heavy MCP memory query

All customer systems require a discoverable read query surface for memory
retrieval. The common minimum is a scoped query with ranking metadata,
provenance, tier/source ids, and partial-result indicators.

Acceptance evidence: MCP clients can discover and call a memory query tool with
structured input and output schema.

### YAAM-REQ-0003: Expose MCP context assembly

All customers need a context-building operation that composes relevant L2/L3/L4
evidence into a bounded context bundle for agents, auditors, or reports.

Acceptance evidence: context responses include source ids, tier metadata,
provenance, warnings, and size/token metadata where available.

### YAAM-REQ-0004: Preserve REST v2 for backend and batch integrations

TRA, iAIMS, Skill Factory, Maritime Port Sandbox, and SCM-Cert-Bench require
REST v2 for runtime, scripts, ingestion, administrative reads, or test harnesses.

Acceptance evidence: REST v2 remains documented and tested independently of MCP.

### YAAM-REQ-0005: Provide scoped L2 fact store and retrieve

Multiple customers require working-memory facts for deterministic tool outputs,
task facts, skill metadata, benchmark evidence, and final synthesis evidence.

Acceptance evidence: writes return fact ids and provenance; reads enforce scope.

### YAAM-REQ-0006: Provide L3 episode assimilation/store

Customers need L3 persistence for repair loops, generation attempts, simulation
runs, deterministic feedback, and prior episode reuse.

Acceptance evidence: L3 write returns episode id and audit metadata, and the
episode is retrievable by relevant scope fields.

### YAAM-REQ-0007: Provide L3 semantic episode query

TRA, iAIMS, SCM Cognitive Sandwich, Maritime Port Sandbox, and SCM-Cert-Bench
require similar episode retrieval before planning, repair, diagnosis, or audit.

Acceptance evidence: query returns scoped ranked episodes with provenance.

### YAAM-REQ-0008: Provide L4 final artifact/document storage

Customers need verified final artifacts, reports, or knowledge documents stored
as durable L4 knowledge.

Acceptance evidence: finalization returns knowledge id and preserves consensus
or source metadata.

### YAAM-REQ-0009: Return provenance on all reads and writes

Provenance is a shared requirement across all customer systems. Returned data
should identify source tier, source id, timestamps, producing agent/system, and
scope ids where applicable.

Acceptance evidence: public responses include provenance fields for memory ids.

### YAAM-REQ-0010: Enforce session/task/tenant/run scoping

All customer systems rely on isolation boundaries. Scope identifiers vary by
customer, but the shared requirement is explicit and enforceable scoping.

Acceptance evidence: cross-session and cross-tenant reads are blocked unless
explicitly allowed by query/filter semantics.

### YAAM-REQ-0011: Keep default MCP resources read-only

Most customers expect resources to be safe inspection surfaces. Mutations should
be tools, not resources.

Acceptance evidence: MCP resources cannot mutate memory state.

### YAAM-REQ-0012: Allowlist mutating and lifecycle MCP tools

Customers request controlled write/lifecycle access. Mutating tools must not be
broadly model-callable by default.

Acceptance evidence: write/lifecycle tool availability is controlled by
server-side configuration or caller capability.

### YAAM-REQ-0013: Never expose secrets, raw env, or sensitive traces through resources

Customers explicitly prohibit exposing secrets, raw environment values, raw LLM
reasoning traces, database URLs, and unredacted logs through MCP resources.

Acceptance evidence: resource responses are redacted and covered by permission
tests.

### YAAM-REQ-0014: Propagate trace context and expose Phoenix-auditable operations

Customers require traceability for memory reads/writes, evidence aggregation,
CIAR explanation, and agentic review.

Acceptance evidence: calls propagate trace context and emit auditable spans.

### YAAM-REQ-0015: Provide health and configuration inspection

Customers need to distinguish healthy, degraded, unconfigured, and unavailable
tiers before deciding whether to fail fast or continue without memory context.

Acceptance evidence: health/config endpoint or MCP resource reports tier status
without exposing secrets.

### YAAM-REQ-0016: Provide Evidence Table generation

Evidence Table is a shared audit need, especially for final answers, repair
loops, skill debugging, and failed simulations.

Acceptance evidence: Evidence Table responses include claim, source tier/id,
provenance, CIAR/policy metadata where available, visibility, and warnings.

### YAAM-REQ-0017: Provide CIAR explanation with components and policy metadata

Customers need CIAR primarily for audit/debugging, not for core deterministic
runtime decisions.

Acceptance evidence: explanation includes certainty, impact, age decay, recency
boost, final score, policy version, review/suppression status where available.

### YAAM-REQ-0018: Return partial results with warnings for degraded agentic services

For read flows, customers prefer raw/unified results with warnings when
Evidence Table or CIAR explanation is unavailable.

Acceptance evidence: read responses can report `partial=true` or equivalent
warning metadata without mutating state.

### YAAM-REQ-0019: Support artifact draft/revision/feedback/commit lineage

SCM Cognitive Sandwich requires native artifact lineage primitives. This is a
major product extension and should be discussed before implementation. The
Cognitive Sandwich MCP domain pack provides metadata-derived read-only lineage
views, but native transactional lifecycle semantics remain deferred to an
artifact service milestone.

Acceptance evidence: lineage captures artifact, revisions, feedback, commits,
payload hashes, and verification states.

### YAAM-REQ-0020: Provide artifact lineage resources

SCM Cognitive Sandwich requires read-only artifact lineage resources for
inspection and repair context generation. The first supported path is the
optional Cognitive Sandwich MCP domain pack, which reconstructs lineage from
canonical metadata written through generic L2/L3/L4 tools.

Acceptance evidence: resource returns ordered lineage nodes with provenance and
redacted payload behavior.

### YAAM-REQ-0021: Store deterministic feedback and solver/sandbox evidence

SCM Cognitive Sandwich, Maritime Port Sandbox, Skill Factory, and
SCM-Cert-Bench all need to store external deterministic feedback or benchmark
judge evidence.

Acceptance evidence: stored feedback is linked to episode, artifact, run, or
skill scope and is queryable later.

### YAAM-REQ-0022: Store and query Skill Factory generation, QA, and curation memory

Skill Factory requires memory views keyed by CTT, skill name, run id, QA status,
active-tool status, and sandbox outcomes.

Acceptance evidence: Skill Factory acceptance tests can retrieve relevant
generation history, validated skill facts, and QA decisions through the
optional Skill Factory MCP domain pack.

### YAAM-REQ-0023: Provide Skill Factory resources for skills, CTTs, and runs

Skill Factory requests MCP resources such as `yaam://skills/{skill_name}`,
`yaam://ctts/{ctt_id}`, and `yaam://runs/{run_id}/episodes`.

Acceptance evidence: resources expose non-sensitive metadata, enforce scope, and
are enabled only by the optional Skill Factory MCP domain pack.

### YAAM-REQ-0024: Store and query maritime port/run/scenario evidence

Maritime Port Sandbox requires storing port status facts, admin mutations, and
completed simulation runs with payload hashes and audit metadata.

Acceptance evidence: queries by run, scenario, port code, disruption type, and
tenant/task scope return relevant evidence.

### YAAM-REQ-0025: Provide maritime resources for runs, scenarios, ports, and facts

Maritime Port Sandbox requests resources such as `yaam://runs/{run_id}/context`,
`yaam://runs/{run_id}/scenarios/{scenario_id}`, and
`yaam://ports/{port_code}/facts`.

Acceptance evidence: resources enforce scope and do not expose hidden admin
routes to consumer-only agents.

### YAAM-REQ-0026: Keep LangChain tools out of customer-facing YAAM contracts

All customer submissions either reject LangChain tools or treat them as not
required. Shared YAAM services should be below any LangChain or MCP adapter.

Acceptance evidence: customer-facing docs do not require LangChain tool usage.

### YAAM-REQ-0027: Avoid direct customer library calls into YAAM internals

Most customers explicitly reject direct storage or internal library coupling.
SCM Cognitive Sandwich has a temporary facade exception.

Acceptance evidence: customer integrations use REST v2, MCP, or documented
facade transition points.

### YAAM-REQ-0028: Preserve transitional facade only until MCP parity for SCM Cognitive Sandwich

SCM Cognitive Sandwich currently depends on a local facade boundary until MCP
parity exists. The Cognitive Sandwich MCP domain pack provides partial parity
for audit/context/reporting paths, while native mutating artifact lifecycle
tools remain a separate milestone.

Acceptance evidence: migration plan defines facade deprecation or coexistence.

### YAAM-REQ-0029: Provide contradiction/supersession and safe-refusal review as opt-in

Multiple customers request review, and SCM-Cert-Bench needs contradiction-aware
safe-refusal support for adversarial benchmark tasks. Review remains explicit
and should not trigger autonomous mutation by default.

Acceptance evidence: contradiction review returns supporting and conflicting
evidence, an infeasibility or safe-refusal rationale when applicable, and remains
explicitly invoked.

### YAAM-REQ-0030: Provide autonomous consolidation/distillation as opt-in only

Customers treat autonomous lifecycle actions as future or privileged behavior.

Acceptance evidence: lifecycle tools are not enabled by default for customers.

### YAAM-REQ-0031: Provide MCP prompt templates for evidence, memory inspection, and CIAR explanation

Customers request common prompts for evidence tables, memory inspection, and
CIAR explanation.

Acceptance evidence: prompt discovery returns documented templates and variables.

### YAAM-REQ-0032: Support domain-specific prompt templates

Skill Factory, SCM Cognitive Sandwich, and SCM-Cert-Bench request specialized
prompts such as repair-pattern summaries, artifact-repair context, contradiction
review, and curation summaries.

Acceptance evidence: domain prompts are optional, scoped to relevant callers,
and exposed through MCP domain packs rather than the generic always-on surface.
The Cognitive Sandwich pack provides artifact repair context and artifact
lineage summary prompts.

### YAAM-REQ-0033: Preserve fail-fast behavior for write/assimilation failures

For mutating flows, customers generally prefer explicit failure over silent
empty writes or degraded persistence.

Acceptance evidence: failed writes return structured retryable/non-retryable
errors without pretending persistence succeeded.

### YAAM-REQ-0034: Track performance budgets for query, context, evidence, and CIAR operations

iAIMS, Skill Factory, Maritime Port Sandbox, and SCM-Cert-Bench provide latency
budgets for read, write, context, Evidence Table, CIAR explanation, and
contradiction review flows.

Acceptance evidence: plans and tests record workflow-level latency budgets.

### YAAM-REQ-0035: Require implementation plans to reference requirement IDs

To prevent architectural drift, future implementation plans should reference
the requirement IDs they satisfy.

Acceptance evidence: new plans and reports cite registry IDs.

### YAAM-REQ-0036: Enforce benchmark answer-leakage and contamination guards

SCM-Cert-Bench requires runtime retrieval to exclude hidden benchmark answers,
ground-truth reasoning, judge notes, curation records, and other fields that
would contaminate evaluated agents.

Acceptance evidence: runtime context retrieval fails closed or returns only
visibility-filtered memory with a leakage guard indicator and audit metadata.

### YAAM-REQ-0037: Store maintainer-only Gold task curation decisions

SCM-Cert-Bench requires durable storage for Gold task approval, rejection,
defect, and source-triad review decisions while keeping those records hidden
from evaluated runtime agents.

Acceptance evidence: curation writes return a stable curation record id,
visibility scope, source-triad links, timestamp, and audit id; runtime agents are
denied access.

### YAAM-REQ-0038: Store and retrieve trace and artifact correlation metadata

SCM-Cert-Bench needs YAAM records to correlate Phoenix traces, OpenRouter calls,
local JSONL artifacts, task ids, run ids, validation failures, and memory ids for
debugging and reproducibility.

Acceptance evidence: metadata writes and reads preserve correlation ids,
external trace ids, safe artifact references, linked memory ids, and degraded
trace status when an external trace cannot be verified.

### YAAM-REQ-0039: Provide SCM-Cert-Bench task, evidence, curation, and episode resources

SCM-Cert-Bench requests customer-specific MCP resources for task evidence,
session facts, episodes, curation records, health, and CIAR configuration. These
views should be discussed after generic MCP resources remain stable.

Acceptance evidence: resource templates enforce visibility scope, deny
runtime-only callers access to maintainer curation records, and return
JSON-parseable provenance-bearing data.

### YAAM-REQ-0040: Attribute user self-facts to the user only from the user's own words

CIAR binds a fact about the session user (subject `@session-user`) only when
the cited source quote comes from a user turn and the user is its speaker.
The check must reject quoted or reported speech and assistant or system text,
but should not reject the user's own first-person statements because of
surface form. In particular:

- first person includes `I`, `me`, `my`, `mine` and `myself`;
- a reporting verb (`said`, `told me`, `according to` a person) disqualifies
  the sentence that holds the quote, not the whole turn; `according to` a test,
  report or document is not third-party speech;
- an optional, default-off mode may bind a pronoun-less quote from a
  first-person user turn as uncertain (certainty at most 0.5) when the quote
  names no other subject.

Facts that the assistant states about the user stay unbound; this requirement
does not change that rule.

Source: HaluMem Dynamic Update analysis and re-run (2026-12-03, 2026-12-04),
the CIAR wave log (development repository).

Acceptance evidence: unit tests cover each rule and its rejection cases; the
default-off mode is measured on a cohort before any default change.

Default: on since the confirmation-cohort check of 2026-12-05 (CIAR wave log,
development repository); `YAAM_CIAR_PRONOUNLESS_SELF=0` turns it off.

### YAAM-REQ-0041: Rank recalled facts for the prompt by meaning, not only by shared words

When more current facts apply than fit in the prompt, CIAR must be able to rank
them by semantic similarity to the question, so that a fact that answers the
question in other words (a fact about a diagnosis for a question about
health) is not crowded out by facts that only repeat the question's
words. In particular:

- an opt-in ranking mode orders facts by embedding similarity to the question
  (`semantic`), and a second mode fuses that order with the lexical
  subject-aware order by reciprocal rank (`hybrid`);
- the lexical subject-aware ranking stays the default until a mode is measured
  on a cohort;
- the ranking only reorders facts that the read path already returns; it does
  not change which facts are stored, bound or current;
- a semantic mode without an embedding provider fails closed (the query is
  refused), and the query journal records the ranking mode and embedding model.

Source: speaker-binding runs (2026-12-04), where both Dynamic Update targets
were stored and bound but not packed, the CIAR wave log (development repository).

Acceptance evidence: unit tests cover both modes, ties, the missing-embedder
refusal and flag validation; each mode is measured on the Wave 2 HaluMem groups
before any default change.

### YAAM-REQ-0042: Name the session user in the answer prompt from the user's own words

Facts that the user states about themselves are stored in the first person
("I have ..."). When a question names the person ("How
has <name>'s health changed?"), the answer generator must
be able to tell that the first-person records are that person's. In particular:

- an opt-in mode adds the session user's latest certain name fact to the answer
  prompt, outside the evidence slots, and tells the generator that records
  bound to subject `@session-user` are the session user's own statements;
  first-person text without that binding has no confirmed speaker, because the
  extractor may copy it from an assistant turn;
- only a name fact bound to `@session-user` qualifies, so a name taken from an
  assistant or quoted turn never identifies the user;
- without such a fact the prompt is unchanged, and the receipt records which
  fact anchored the prompt.

Source: semantic packing runs (2026-12-04), where the right first-person fact
was packed but the answer refused because no record named the user,
the CIAR wave log (development repository).

Acceptance evidence: unit tests cover selection, the subject rule, the prompt
and receipt, and flag validation; the mode is measured on the Wave 2 HaluMem
groups before any default change.

Default: on since the confirmation-cohort check of 2026-12-05 (CIAR wave log,
development repository); `YAAM_CIAR_SESSION_USER_ANCHOR=0` turns it off.

### YAAM-REQ-0043: Keep first-person facts without a confirmed speaker out of the answer prompt

The extractor sometimes copies an assistant's sentence about the user into a
first-person fact ("My <property> has shifted from <value> to <value>"). Binding leaves such a fact unbound, but the packer still
places it in the prompt, where it reads like the user's own words. In
particular:

- an opt-in mode drops, before packing, every fact whose recorded binding
  status is neither `bound` nor `bound_uncertain` and whose text is in the
  first person (`I`, `me`, `my`, `mine`, `myself`);
- the freed slots go to the next ranked facts; facts without a recorded status
  and third-person facts are unaffected;
- the receipt records how many facts were dropped.

Source: semantic packing runs (2026-12-04), where Dynamic Update answers were
taken from unbound first-person copies of assistant turns,
the CIAR wave log (development repository).

Acceptance evidence: unit tests cover the drop rule, slot refill, untouched
facts, the receipt and flag validation; the mode is measured on the Wave 2
HaluMem groups, including its recall cost for genuine unbound user facts,
before any default change.

Default: on since the confirmation-cohort check of 2026-12-05 (CIAR wave log,
development repository); `YAAM_CIAR_EXCLUDE_UNBOUND_SELF=0` turns it off.

### YAAM-REQ-0044: Answer dated questions from record dates instead of refusing

Questions often name a date ("as of <date>", "since <date>"). The
generator then tends to refuse when no packed record carries that exact date,
even though the applicable records are present. Benchmark question dates also
do not always match session dates. In particular:

- an opt-in answer instruction tells the generator that records need not carry
  the task's exact date;
- for the state as of or by a date, it answers from the latest applicable
  record at or before that date; if no applicable record is that early, it
  answers from the earliest one and gives its date;
- for a change since a date, it uses the records after it;
- the instruction changes only the answer prompt, not reading, ranking or
  packing.

Source: semantic packing and exclusion runs (2026-12-04), where about 10% of
HaluMem answers refused or erred on dates, the CIAR wave log (development repository).

Acceptance evidence: unit tests cover the instruction with the flag on and
off and flag validation; the mode is measured on the Wave 2 groups and the
confirmation cohort before any default change.

### YAAM-REQ-0045: Read scoped revisions as of a past date

Scoped revision returns only the current version of each property. A question
about a past date ("<property> as of <date>") then sees a later
value, and the value that was current on that date is hidden. In particular:

- `read_current_l2(..., as_of=date)` reads the state at the end of that
  calendar day. Facts whose source turn (`ciar_source_observed_at`) is dated
  later are dropped from the complete revision scope before versions are
  resolved, so a value superseded only later becomes current again;
- facts without a source date are kept, because their time cannot be judged;
- `as_of` is supported only under the `scoped_revision` policy; other policies
  reject it;
- the change sits above the storage layer (`src/memory/contradiction_policy.py`,
  `src/memory/unified_memory_system.py`); `src/storage/` is unchanged;
- an opt-in replay mode (`YAAM_CIAR_AS_OF_READ=1`) derives the date from an
  "as of / by / on <date>" question, never from "since", and records it in the
  receipt.

Source: Dynamic Update analysis (2026-12-03), two temporal failures in the
confirmation cohort, the CIAR wave log (development repository).
On the Wave 2 and confirmation cohorts, 56 of the 57 dated questions whose
value a user turn states have that turn on or before the question's date, so
the cutoff rarely hides an answer.

Acceptance evidence: unit tests cover date parsing, the cutoff before
resolution, undated facts, the unified read and the replay flag; the mode is
measured on a cohort before any default change.

Measured 2026-12-06 together with YAAM-REQ-0046 on 136 fresh questions
(preregistered later-session cohort). The default-on rule failed: DU-user fell from 11
to 10 and hallucinations rose from 26 to 31. The mode stays opt-in.

### YAAM-REQ-0046: Keep facts quoted from no user turn out of the answer prompt

YAAM-REQ-0043 drops unbound facts written in the first person. The extractor
also copies assistant sentences in the third person ("<name>'s <property>
has shifted to <value>"). Binding records these as
`unmatched_authority`, because their quote matches no user or system turn.
In particular:

- an opt-in mode (`YAAM_CIAR_EXCLUDE_UNMATCHED_AUTHORITY=1`) drops, before
  packing, every fact whose recorded binding status is `unmatched_authority`,
  whatever its grammatical person;
- the freed slots are refilled from the remaining ranked facts, and the
  receipt records the drop count;
- facts with any other status, or no recorded status, are untouched, so
  third-person profile lines (`subject_outside_quote`) stay.

Source: third-person copy analysis of 2026-12-04
(evidence note in the paper repository).
There, 21 of 24 `unmatched_authority` facts read like assistant turns and 1
like a user turn.

Acceptance evidence: unit tests cover the rule, the receipt and flag
validation; the mode is measured on the Wave 2 HaluMem groups and confirmation-cohort
before any default change.

Measured 2026-12-06 together with YAAM-REQ-0045 on 136 fresh questions
(preregistered later-session cohort). The default-on rule failed (see YAAM-REQ-0045).
The mode stays opt-in.
