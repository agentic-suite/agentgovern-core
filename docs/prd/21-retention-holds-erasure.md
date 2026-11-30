# PRD 21 — Retention, Legal Hold and Erasure

> **BLUF:** records are kept for a configured time, then tombstoned, never hard-deleted. Legal holds suspend that. Erasure removes content but keeps the chain verifiable, and the erasure is itself a record. Requirements are RE-50–RE-54 in [PRD 05](05-features.md); this PRD states the rules.

## 1. Defaults

| Record class | Default | Notes |
|---|---|---|
| Activity records (tool calls, decisions, approvals, credential lifecycle) | 30 days or 1024 MB, whichever first | Default; configurable per class (D-38 in PRD 10) |
| Stop journal, receipts | 90 days hot, then archived | Receipts are small and kept with the journal |
| Stop evidence snapshots | 90 days hot, then archived encrypted | Trace windows encrypted at rest (D-39) |
| Rejects store, spool | Size-capped and rotated | Never exported |
| Attack runs, findings, waivers | Findings and waivers: their lifetime plus 1 year; run artifacts: 90 days | Configurable (D-58) |
| Approval exports, evidence bundles | Written only on request; not retained by agentgovern after writing | |
| Profiles | `high-risk-12mo`, `general-6mo`, custom | Drive `agentgovern retention apply` |

## 2. Rules

1. **Tombstone, never delete.** Retention and purge null the payload and set a tombstone; the chain still verifies because the hash covers the payload digest.
2. **The act is evidence.** Every tombstone, purge, hold, release and override is a hashed event.
3. **Holds win.** While a hold covers a record, retention skips it and purge refuses. An override needs a reason and is shown on the front page of every bundle and report that touches it.
4. **Atomic and locked.** Retention takes the append lock and replaces files atomically; nothing is lost to a concurrent append.
5. **Full store fails closed.** Recording stops and surfaces; nothing is silently overwritten.
6. **Derived data follows.** Indexes, exports and archives honour tombstones and holds.
7. **Erasure on request.** Content and identifiers are removed in place while hashes remain as non-reversible commitments; documented as "tamper-evident, not forgettable by rewrite".
8. **Never stored at all:** secret values, unredacted arguments, full transcripts, browser session credentials.

## 3. Commands

`agentgovern purge <session> --reason … --yes` · `agentgovern hold add --scope … --ref CASE-123` · `hold list` · `hold release` · `agentgovern retention apply [--dry-run]` · `agentgovern archive --before DATE`.

## 4. Privacy notice

`agentgovern governance notice` renders from the effective config what is recorded, what is not, who can see it, how long it is kept and how to ask for erasure; each statement maps to a config key, and statements that cannot be backed are omitted and listed. Labelled "not legal advice". **(should)**
