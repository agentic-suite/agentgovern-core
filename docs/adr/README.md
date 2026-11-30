# agentgovern — Architecture Decision Records

ADRs record the **load-bearing decisions** and their rationale.

**Statuses:** `proposed` → `accepted` → (rarely) `superseded`. Superseding an ADR requires a new ADR that names it, so decisions are never silently reversed.

**Format:** each ADR has Context, Decision and Consequences, plus a header line giving status, date, the decision it maps to (D-xx in [PRD 10](../prd/10-decisions.md)) and the PRDs it affects.

> **Status: planned.** None written yet.

## Planned

| # | Decision to record | Maps to | Status |
|---|---|---|---|
| 0001 | One package, one core, one command; the flow intake → decide → approve → enforce → record; module layout; dependency budget; Python versions | D-1, D-2, D-14 | not started |
| 0002 | Ledger: envelope, canonical encoding, hash over `payload_digest`, checkpoints, sinks and capability flags, signing | D-11 | not started |
| 0003 | Action and Decision models: canonical vocabulary, six outcomes, combination rule, fail-closed reason codes | D-7, D-6 | not started |
| 0004 | Policy: Cedar, posture presets, rule packs, budgets and rate limits, shadow mode | D-4 | not started |
| 0005 | Approvals: state machine, action binding, claims plus principal, timeout = deny, escalation, flood control | D-8 | not started |
| 0006 | Credentials: references, issuance pipeline, egress drivers, binding, revoke by epoch, backends | D-9 | not started |
| 0007 | Stop: mode ladder, scopes, block-new-first, kill order, executors, receipts, evidence before termination | D-10 | not started |
| 0008 | Telemetry and export: OTel GenAI semconv pin, `agentgovern.*` attributes, OCSF, AAT | D-12 | not started |
| 0009 | Attack testing: pack format, witnesses, verdict matrix, rules of engagement | D-13 | not started |
| 0010 | CLI, exit codes, reason codes, error envelope, layered config, `doctor` | — | not started |
| 0011 | Keys and trust: purposes, rotation, trust store, self-attested labelling | — | not started |
| 0012 | Evidence and claims: results files, read-time recompute, claims ledger, forbidden phrases | — | not started |
