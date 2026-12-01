# agentgovern — Design docs (0.1.0)

**Where things live:**
- Requirements: the [PRD](../prd/README.md).
- Load-bearing decisions: the [ADRs](../adr/README.md).
- Design docs: here. A design doc may refine the PRD or an ADR but never contradict them. A contradiction is resolved by amending the PRD or adding an ADR, not inside the design doc.

> **Status:** one design doc per area, in the build order of [PRD 09](../prd/09-roadmap.md) §2. `base.md` is reviewed (M0). `ledger.md` is a draft awaiting review (M1, open questions marked `[DECIDE]`). The rest are planned.

| # | Design doc | Must decide or produce |
|---|---|---|
| 1 | [`base.md`](base.md) | Package layout, RunContext, Action and Decision models, redactor, clock, errors and exit codes, config layering, `doctor` |
| 2 | [`ledger.md`](ledger.md) | Envelope, canonical encoding, chain, lock, sinks, checkpoints, signing, verify |
| 3 | `intake-and-decide.md` | Hook adapters (guard and record modes), normalizer, Cedar evaluation, rule packs, budgets, shadow mode, latency budget |
| 4 | `approve.md` | Request contract, state machine, claims and the answer pipeline, channels, escalation, flood control, scheduler |
| 5 | `credentials.md` | References, issuance pipeline, egress drivers, binding, revoke by epoch, backends, scan and import |
| 6 | `stop.md` | Supervisor and lineage, mode ladder, executors, receipts, snapshots, rehearsal |
| 7 | `record-and-investigate.md` | Retention and holds, evidence bundles, standalone verifier, OTel export, investigation commands, compliance report |
| 8 | `attack-testing.md` | Pack format, runner, drivers, targets, witnesses, verdicts, rules of engagement |
| 9 | `release.md` | Release gate, artifacts, signing, provenance, compatibility table |
