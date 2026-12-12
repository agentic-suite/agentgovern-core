# agentgovern — Design docs (0.1.0)

**Where things live:**
- Requirements: the [PRD](../prd/README.md).
- Load-bearing decisions: the [ADRs](../adr/README.md).
- Design docs: here. A design doc may refine the PRD or an ADR but never contradict them. A contradiction is resolved by amending the PRD or adding an ADR, not inside the design doc.

> **Status:** one design doc per area, in the build order of [PRD 09](../prd/09-roadmap.md) §2. `base.md` (M0), `ledger.md` (M1), `intake.md` (M2) and `decide.md` (M3) are reviewed. The rest are planned.

| # | Design doc | Must decide or produce |
|---|---|---|
| 1 | [`base.md`](base.md) | Package layout, RunContext, Action and Decision models, redactor, clock, errors and exit codes, config layering, `doctor` |
| 2 | [`ledger.md`](ledger.md) | Envelope, canonical encoding, chain, lock, sinks, checkpoints, signing, verify |
| 3 | [`intake.md`](intake.md) | Hook adapters (guard and record modes), normalizer, daemon intake, spool, sessions, library, tool declarations, LangGraph, conformance, compatibility table |
| 3a | [`decide.md`](decide.md) | Cedar evaluation, policy files and `check`, human-gate class, presets, policy from tools, refusals, golden decisions, latency budget (M3). User docs: [policy guide](../guides/policy.md), [Cedar schema](../reference/cedar-schema.md), [refusals](../reference/refusals.md), [policy init](../reference/policy-init.md) |
| 4 | [`approve.md`](approve.md) | Request contract, state machine, claims and the answer pipeline, channels, escalation, flood control, scheduler (M6; draft, open questions Q1 to Q23 await the owner) |
| 4a | [`approve-ops.md`](approve-ops.md) | Single principal per store, the approval scenario catalogue and its verdict format, the M6 carry-overs (M7; reviewed, owner accepts Q1 to Q11) |
| 5 | `credentials.md` | References, issuance pipeline, egress drivers, binding, revoke by epoch, backends, scan and import |
| 6 | `stop.md` | Supervisor and lineage, mode ladder, executors, receipts, snapshots, rehearsal |
| 7 | `record-and-investigate.md` | Retention and holds, evidence bundles, standalone verifier, OTel export, investigation commands, compliance report |
| 8 | `attack-testing.md` | Pack format, runner, drivers, targets, witnesses, verdicts, rules of engagement |
| 9 | `release.md` | Release gate, artifacts, signing, provenance, compatibility table |
