# ADR-NNN: <Decision title>

- **Status:** Proposed
- **Date:** YYYY-MM-DD
- **Owners:** <decision owner>
- **Blocks:** <PR / Phase>
- **Related:** <contract sections, code paths, other ADRs>

## Review Card

Fill this in first; a reviewer decides from it whether to read the rest. Keep it to a glance — it is a
summary of §1–§4, not a second copy of them. Report the complexity level only; the review time follows
from it (§ Complexity levels) — the two are never chosen independently.

| Item | Value |
|---|---|
| Core decision question | <one sentence, phrased as the question the ADR answers> |
| Recommended decision | <e.g. "Option B (adopt X)", or "keep status quo"> |
| Why decide now | <the observed problem, the blocked PR / Phase, or the cost of waiting> |
| Impact boundary | <the one boundary: e.g. L2↔L3 ports, L4 Profile composition, firmware protocol> |
| Options considered | <2–3, including "keep status quo"> |
| Decision drivers | <≤5> |
| Independent constraints | <≤5; one per Requirement ID below> |
| Directly depends on | <ADR-0NN …> |
| Complexity | `S` / `M` / `XL` |
| Estimated review | derived from the level: `S` → 15 min · `M` → 30 min · `XL` → split, no review |

## Complexity budget (hard limits, from ADR-024 onwards)

| Limit | Value |
|---|---|
| Core decisions per ADR | 1 |
| Options, including status quo | ≤3 |
| Decision drivers | ≤5 |
| Independent MUST / MUST NOT constraints | ≤5 (one Requirement ID each) |
| Main architectural boundaries | 1 (may include directly coupled modules) |
| Body length | 2–3 pages |

### Complexity levels

| Level | Criteria | Review budget | Outcome |
|---|---|---|---|
| `S` | One boundary, contained blast radius, no cross-module coupling beyond the direct caller; fits every budget above. | 15 min | May go to review as Proposed |
| `M` | Still **one** core decision, but the single boundary spans several directly coupled modules (e.g. a port plus its two adapters), or the rollback touches more than one layer. Fits every budget above. | 30 min | May go to review as Proposed |
| `XL` | Exceeds **any** hard limit above — more than one core decision, >3 options, >5 drivers, >5 constraints, or more than one boundary. | none | **Not reviewed.** Split, or shrink the scope, and re-submit |

- **`XL` never goes to Accepted**, and is never reviewed as-is: the only useful outcome of an XL
  submission is the split proposal.
- When in doubt between `S` and `M`, ask how many modules must change to honour the decision and to
  roll it back; more than the direct caller means `M`.
- Judgement is by *independent decisions and constraints*, not by keyword count or line count.
- Implementation plans, full interface definitions and test suites live in their own documents or in
  code; the ADR carries a two-line summary and a link.

## 1. Context and problem

Describe the current behavior and why a decision is needed. Include exact repository paths, call chains, tests, and constraints. Distinguish observed facts from assumptions.

## 2. Decision drivers

List the requirements and trade-offs that matter: correctness, portability, latency, safety, operability, compatibility, testability, and migration cost. At most five.

## 3. Considered options

### Option A — <name>

- Benefits:
- Costs / risks:

### Option B — <name>

- Benefits:
- Costs / risks:

Option C is allowed only when it is a genuinely different approach; one of the options should state
what happens if nothing changes.

## 4. Proposed / accepted decision

State one precise decision. Use **Proposed** while awaiting approval. Once accepted, write the enforceable rule and its scope here.

### Requirement IDs

Tag every independent, executable, verifiable constraint with an explicit ID; this is what a
conformance matrix links to, so the wording here is the only source of truth.

```markdown
- **ADR-NNN-R1** MUST …            (one sentence, testable)
- **ADR-NNN-R2** MUST NOT …
- **ADR-NNN-R3** MAY …
```

- Format `ADR-NNN-Rn`, numbered from R1; at most five per ADR.
- The ID lives in the body text, never derived from section or line order.
- An ID is stable for the life of the ADR: moving or rewording a constraint keeps its ID.
- A withdrawn ID is never reused; record it as withdrawn in §11 instead.
- ADRs before ADR-024 have no IDs and are not retrofitted.

## 5. Consequences

### Positive

-

### Negative / trade-offs

-

### Follow-up work

-

## 6. Contract and dependency impact

- Layers / domains:
- Ports / DTOs / Capability IDs:
- Adapters / Profiles:
- Import/dependency direction:
- Compatibility facade / public API:

## 7. Migration plan

Summarise the PR order and the compatibility window in three lines or fewer; link the detailed plan
instead of pasting it here (e.g. `docs/architecture/REFACTOR_EXECUTION_PLAN.md`).

## 8. Verification and evidence

Summarise each evidence kind and link the suite; do not paste test cases.

- Unit / Contract tests: <path, one line>
- Integration tests: <path, one line>
- Hardware / platform evidence: <what was measured on which rig, or `none yet`>
- Observability / trace fields: <record fields a reviewer can re-open>
- Criteria for marking capabilities `verified`: <the bar>

## 9. Rollback

Describe how to revert safely without leaving stale locks, half-open device handles, schema incompatibility, or changed public behavior.

## 10. Security and safety

Address permissions, sensitive screen data, non-idempotent actions, resource ownership, cancellation, and fail-safe behavior.

## 11. Decision log

| Date | Status | Change | Rationale |
|---|---|---|---|
| YYYY-MM-DD | Proposed | Initial proposal | |
