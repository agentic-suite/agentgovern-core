# PRD 22 — Evidence Completeness

> **BLUF:** an intact ledger is not enough; a verifier also needs to know whether anything is **missing**. agentgovern proves the recorder was on, reconciles the record against independent ground truth, classifies every gap, and reports completeness as its own verdict next to integrity and leak-freedom.

## 1. Three verdicts

| Verdict | Question | Produced by |
|---|---|---|
| **Intact** | Was anything edited, reordered or truncated? | Chain, checkpoints, anchors, signatures |
| **Complete** | Was anything not recorded? | Attestation, coverage windows, gap events, coverage reconciliation |
| **Leak-free** | Did any secret or personal data get in? | Redaction receipts, canary scan, privacy verification |

They are never collapsed into one "verified".

## 2. Proving the recorder was on

| Mechanism | What it shows |
|---|---|
| Recorder attestation at session start (RE-79) | Which hooks were effective, a digest of hook and permission config, managed-policy status; `attestation:absent` otherwise |
| Coverage windows (RE-13) | Recording active from T1 to T2, configured as X |
| Recording-gap events (RE-8) | Outages as records, not silence |
| Spool recovery marks (IN-14) | Records written late are marked `recovered` with original times |
| Hook-error records (IN-13) | A hook that failed is visible |
| Heartbeat from the stop supervisor | The supervisor for an enrolled run was alive |

## 3. Reconciling against ground truth

`agentgovern coverage` compares the record with independent sources and classifies every difference:

`gap:daemon-down`, `gap:rejected`, `gap:trust-gated-headless`, `gap:hook-not-installed`, `gap:transcript-format-drift`, `gap:harness-drift`, `gap:sampled`, `gap:unexplained`.

- Sources: harness transcripts (read under an allow-list with a canary test), the harness's own telemetry, lineage observations.
- With no ground truth, coverage is `unknown`, never 100%.
- `gap:unexplained` should be zero; a non-zero value is a bug with a reproduction.

## 4. Coverage of the action space

- Per harness and stage, the compatibility table ([PRD 05](05-features.md) IN-80) says what can be seen at all.
- An action that bypasses every hook, the MCP proxy, the credential layer and the process layer is invisible; every verify report says so.
- Every decision records `enforced_by` (hook, proxy, credentials, stop or none); coverage reports the share of decisions in each, per harness, so "decided" is never confused with "enforced".
- Every record carries `record_phase` (pre or post execution); a denial with no phase evidence counts as `unknown`.
- Sampling is visible: ordinary steps that were sampled out appear as `gap:sampled`; security-relevant records are never sampled.
- Imported, ingested and runner-segment records are counted per producer and shown as weaker than locally witnessed ones.
- Policy coverage (`agentgovern report coverage-policy`) names exercised-but-uncovered actions and dead rules.

## 5. In every bundle

Per-producer counts, gaps and their classes, attestation status, coverage windows, tombstones and purges, and the forensic-soundness statement: what the chain proves (append-order integrity), what it does not (an attacker with disk access can rewrite a chain before a checkpoint is anchored; the absence of a record is not proof of the absence of an action).
