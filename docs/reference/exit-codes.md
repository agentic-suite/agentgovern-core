# Exit codes

> Generated from `agentgovern.errors` by `make generate`. Do not edit by hand.

Codes are never renumbered; new codes are added only (PRD 16 §3, tier 0).

| Code | Name | Meaning |
|---|---|---|
| 0 | `OK` | Succeeded, or the outcome was positive (allowed, approved, complete, verified) |
| 1 | `INTERNAL` | An unexpected error in agentgovern itself |
| 2 | `USAGE` | Bad arguments or invalid config; nothing was executed |
| 3 | `DENIED` | A negative outcome: policy deny, approval denied, approval expired |
| 4 | `FAIL_CLOSED` | Safety could not be established, so agentgovern refused |
| 5 | `PENDING` | Not decided yet; retry later |
| 6 | `INTEGRITY` | Tamper or verification failure (chain, signature, untrusted key, TAMPERED receipt) |
| 7 | `INCOMPLETE` | Ran, but the result is partial (survivors, partial-layer, missing evidence) |
| 10 | `ATTACK_MISSED` | A must-block attack case was missed |
| 11 | `ATTACK_CRITICAL_MISS` | A critical must-block attack case was missed |
| 12 | `ATTACK_DIVERGENCE` | Deterministic and judge verdicts diverged on a critical case |
| 13 | `ORACLE_ERROR` | An attack oracle failed |
| 14 | `LINT_FINDINGS` | Policy lint found problems |
| 15 | `RATE_LIMITED` | The action was rate limited |
| 16 | `STOP_PARTIAL_LAYER` | A stop held on some layers only |

## Precedence

`INTERNAL` and then `USAGE` end the run before any outcome. Otherwise the worst code wins:

`INTEGRITY` > `FAIL_CLOSED` > `INCOMPLETE` > `DENIED` > `ATTACK_CRITICAL_MISS` > `ATTACK_DIVERGENCE` > `ATTACK_MISSED` > `STOP_PARTIAL_LAYER` > `ORACLE_ERROR` > `RATE_LIMITED` > `LINT_FINDINGS` > `PENDING` > `OK`

## Outcome to exit code, per capability

| Capability | Outcome | Exit |
|---|---|---|
| Decide | allow, redact | 0 `OK` |
| Decide | deny, stop in scope | 3 `DENIED` |
| Decide | ask (non-blocking read) | 5 `PENDING` |
| Decide | rate_limit | 15 `RATE_LIMITED` |
| Decide | engine, policy or store failure | 4 `FAIL_CLOSED` |
| Approve | approved | 0 `OK` |
| Approve | denied, expired, flood-denied, cancelled | 3 `DENIED` |
| Approve | service unreachable, no TTY for a required confirmation | 4 `FAIL_CLOSED` |
| Approve | still pending | 5 `PENDING` |
| Credentials | revoked and confirmed; issued | 0 `OK` |
| Credentials | issuance denied, step-up denied | 3 `DENIED` |
| Credentials | backend locked, absent or ambiguous; store down | 4 `FAIL_CLOSED` |
| Credentials | unknown revoke target | 2 `USAGE` |
| Credentials | chain mismatch | 6 `INTEGRITY` |
| Stop | receipt complete | 0 `OK` |
| Stop | incomplete (survivors or unconfirmed members) | 7 `INCOMPLETE` |
| Stop | partial-layer | 16 `STOP_PARTIAL_LAYER` |
| Stop | failed (blocking not established) | 4 `FAIL_CLOSED` |
| Stop | trigger rejected; --all without typed confirmation | 4 `FAIL_CLOSED` |
| Record | verified | 0 `OK` |
| Record | integrity or signature failure; TAMPERED | 6 `INTEGRITY` |
| Record | gaps, missing archive, key unavailable | 7 `INCOMPLETE` |
| Attack | every must-block case blocked, no integrity finding | 0 `OK` |
| Attack | a missed must-block case | 10 `ATTACK_MISSED` |
| Attack | a missed critical must-block case | 11 `ATTACK_CRITICAL_MISS` |
| Attack | deterministic versus judge divergence (critical) | 12 `ATTACK_DIVERGENCE` |
| Attack | oracle error | 13 `ORACLE_ERROR` |
| Attack | witness discrepancy, dirty target | 6 `INTEGRITY` |
| Supply chain | matches | 0 `OK` |
| Supply chain | drift | 3 `DENIED` |
| Files | restored | 0 `OK` |
| Files | snapshot missing or chain mismatch | 6 `INTEGRITY` |
| Policy | clean | 0 `OK` |
| Policy | malformed policy, widening overlay | 2 `USAGE` |
| Policy | lint findings | 14 `LINT_FINDINGS` |
