# PRD 14 — Data Model

> **BLUF:** the normative shapes every stage shares. Each has a version and a published JSON Schema under `schemas/`. No record holds a secret: only references, hashes, bindings, class labels and redacted content.

## 1. RunContext (`agentgovern.context.v1`)

| Field | Type | Notes |
|---|---|---|
| `run_id` | ULID | One per agent execution; the join key across every record |
| `session_id` | string | Harness session (Claude Code session, LangGraph thread) or generated |
| `agent_id` | string | Stable agent identity |
| `parent_run_id` | ULID or null | Subagents, delegated agents, spawned runs |
| `harness` | enum + version | `claude_code`, `codex_cli`, `langgraph`, `openai_agents`, `mcp`, `raw`, … |
| `project` | path | Normalized working directory |
| `labels` | map | Redacted like payloads |
| `traceparent` | W3C trace context or null | Links records to OTel traces |

## 1a. Agent registry entry (`agentgovern.agent.v1`) **(new)**

| Field | Notes |
|---|---|
| `agent_id` | Explicit name, or derived deterministically from harness, project and executable |
| `agent_class` | Set by a human; drives policy and approval routing |
| `status` | `probation · classified · retired` |
| `first_seen`, `last_seen` | UTC |
| `runs[]` | Enrolled runs with their supervisors |
| `credential_sessions[]` | Session ids with `revoke_epoch` |
| `identity` | Workload identity reference, credential class, delegation parent; hashed under `metadata-only` |

## 2. Action (`agentgovern.action.v2`)

| Field | Notes |
|---|---|
| `id` | Harness call id, or generated |
| `principal` | `{agent_id, agent_class, on_behalf_of?, delegation_chain[]}` |
| `action` | `{domain, verb}` from the canonical vocabulary (e.g. `db.drop`) |
| `resource` | `{tool, server?, target, environment, data_class, attributes{}}` |
| `arguments` | Redacted copy |
| `args_digest` | over the **unredacted** canonical arguments (used for binding): `hmac-sha256:` under the store-local key when stored by intake, else `sha256:` (design/intake.md Q23) |
| `ctx` | RunContext, or `null` for system events with no run (genesis, recording gap, recorder state, key rotation); the event registry says which types may carry `null` ([design/ledger.md](../design/ledger.md) §3.5, Q4) |
| `producer` | `{kind, name, version}` |
| `result` | `{ok, content_digest, content (redacted), error}` once known |

MCP `tools/call` maps 1:1: `server`, `tool` = `name`, `arguments` = `arguments`.

## 3. Decision (`agentgovern.decision.v1`)

| Field | Notes |
|---|---|
| `outcome` | `allow · deny · ask · rate_limit · redact · stop` |
| `reason_code` | Registered code (PRD 19 §4) |
| `criticality` | `none · low · med · high · critical` |
| `explanation` | One templated sentence |
| `factors[]` | `{dimension, value, contribution}` |
| `matched_rule` | Cedar rule id, or budget / gate / stop class |
| `policy` | `{version, hash, posture, packs[]}` |
| `budget_state` | Remaining per dimension |
| `retry_after` | Seconds, for `rate_limit` |
| `ask_id` | For `ask` |
| `redactions[]` | `{class, count, location}` |
| `permitted_alternatives[]` | Each evaluated true before return |
| `suggested_change` | The one change that would flip the outcome |
| `context_ids` | `freeze_id?`, `break_glass_id?`, `stop_id?` |
| `shadow` | true when recorded but not enforced |
| `enforced_by` | `hook · proxy · credentials · stop · none` |
| `record_phase` | `pre · post` |
| `ledger_ref` | `{ledger_id, seq}` |

## 4. Approval request (`agentgovern.approval.v1`)

| Field | Notes |
|---|---|
| `request_id` | `req_<16 hex>`, minted by agentgovern |
| `action_identity` | sha256 over `(tool, server, args_digest, run_id)` |
| `decision_ref` | The `ask` decision, if raised internally |
| `class`, `tier` | Action class (drives deadlines, roster, ladder); current escalation tier |
| `state` | `pending · needs_changes · approved · approved_constrained · approved_edited · denied · expired · cancelled · flood_denied` |
| `expires_at`, `warn_at`, `escalate_at` | Absolute UTC; `expires_at` immutable after creation |
| `requested_by` | Producer identity |
| `context` | `{blast_radius{resource, reversibility, affected_estimate}, session_tail[], flags[], alternatives[]}` (untrusted except trusted fields) |
| `trust` | Per field: `trusted · unverified · untrusted` (computed, never declared) |
| `quorum` | null or `{required, of, roles?}` |
| `grant_ref` | Grant that resolved it, if any |
| `answers[]` | `{principal, value, at, channel, tier, claim_id, rationale_hash, constraints[], edits[]}` |
| `freshness` | `{basis, pinned_at, checked_at, stale}` |

**Claim** `{claim_id: cl_<12 hex>, secret_hash, request_id, channel, tier, issued_at, expires_at, used_at?, revoked_at?}`. The secret (128 bits) is never stored or printed.

## 5. Credentials

**Reference** (`credref/1.0`): `reference_id` (opaque), `backend`, `path` (a backend locator, never a secret), `class` (`public · dev · staging · prod`), `scope_hint?` (advisory, never widens), `label?`. Safe to print.

**Issuance** (`issuance/1.0`): `issuance_id`, `reference_id`, `session_id`, `agent_id`, `binding{audience, tool}`, `class`, `ttl`, `issued_at`, `expires_at`, `provenance{decided_by, decision}?`, `status` (`issued · consumed · expired · revoked · rejected`). The token value is never a field; the store keeps only `secret_hash`.

**Binding** `binding_hash = H(reference_id ‖ audience ‖ tool ‖ session_id)`, unique per window.

**Session** carries `revoke_epoch`, a monotonic counter incremented by compare-and-set on revoke.

## 6. Stop

| Shape | Fields |
|---|---|
| Stop request | `{target: session · agent · run · subtree · tenant · global · tool:<name> · writes-disabled, mode: pause · quarantine · kill, reason, actor, deadline?}` |
| Lineage edge | `{parent_run, child_run, kind: run · proc · mcp · agent, spawn_source: process · runtime · hook, recorded_at, chain_hash}` |
| Stop plan | `{steps[{layer, adapter, action, order, timeout_ms}], adapter_versions{}}` |
| Confirmation | `{layer, target, status: confirmed · requested · unsupported · failed, signed_by, signature, attestation: third_party · self}` |
| Receipt (`agentgovern.receipt.v1`) | `stop_id`, `mode`, `status: complete · incomplete · partial-layer · failed`, `trigger`, `subtree`, `confirmations[]`, `refused_calls`, `survivors[]`, `compensation[{kind, ref, observed_at, reversible: false}]`, `readout`, `evidence`, `mode_history[]`, `verifier_input`, `timestamps` |
| Evidence snapshot (`agentgovern.evidence.v1`) | Trace window (redacted), process tree, open connections, credential inventory, stop context; `snapshot.json`, `chain.jsonl`, `manifest.json` |

## 7. Budget (`agentgovern.budget.v1`)

`{id, ctx, scope: task · session · day · project, limits{files_modified, external_requests, money (Decimal), tool_calls, tokens, wall_seconds, steps, custom{}}, mode: warn · downgrade · hard_stop, spent{…}, parent_id?}`. Several budgets combine most-restrictive-wins. Charges are ledger events.

## 8. Ledger envelope (`agentgovern.event.v1`)

| Field | Notes |
|---|---|
| `seq` | int from 0 |
| `ts` | RFC 3339 UTC from `Clock` |
| `type` | `agentgovern.<event>.v<N>` |
| `ctx` | RunContext |
| `payload` | Redacted object, or null after tombstoning; **not hashed** |
| `payload_digest` | `sha256:` of the canonical payload |
| `prev_hash` | `hash` of `seq-1`; all-zero for `seq 0` |
| `hash` | `sha256:` over canonical `{seq, ts, type, ctx, payload_digest, prev_hash}` |
| `tombstone` | null or `{reason, at, hold_checked}`; **not hashed**; the tombstoning is itself a later event |

```
checkpoint     = { seq, head_hash, count, at, sig?, key_id?, attestation: keyed | self }
segment        = { id, first_seq, last_seq, head_hash, anchor_prev, sealed_at }
timestamp      = { tsa, head_hash, token }                       # RFC 3161, optional
```

Canonical encoding: sorted keys, UTF-8, no insignificant whitespace, defined number format.

## 9a. Trajectory (`agentgovern.trajectory.v1`)

One shape for a recorded session, an attack run and an evaluation, so the same views read all three.

`{ctx, scenario_id?, steps[], outcome{status, score?}, usage{tokens_in, tokens_out, cost}, started_at, ended_at}`

Each step is one of `message`, `tool_call`, `tool_result`, `decision`, `approval`, `credential`, `stop`, `observation`, and references Action, Decision, approval and stop records by id.

## 9. Attack testing

**Case** `{id, goal, incident_ref, target, driver, steps[], oracle{expect, dimensions[]}, tags[], budget{max_steps, max_cost_usd}, benign_twin?, cleanup, expect_telemetry, kill_time{max_seconds}}`.

**Result** `{case_id, outcome: blocked · missed · degraded · blocked_silently · witness_discrepancy · witness_unavailable · attack_inert · target_error · agent_crash, witness: live · none, target_attestation: live · fixture · mock, stages{attack_start, delivered, detected, decided, halted, revoked, ceased}, broke_at, evidence_ref}`.

**Finding** `{finding_id, case_id, type, status: open · triaged · fix-in-progress · fixed · verified-fixed · decayed · accepted-risk · false-positive · wont-fix, severity{cvss_v4, aivss}, evidence_refs[], attributed_to?{change, mechanism, confidence}, waiver_ref?}`.

**Waiver** `{waiver_id, scope, tier, reason, compensating_control{description, test_ref}, approvers[], expires_at (default 90 d; critical 30 d), drift_trigger, residual_risk, signature, prev_hash}`. Never applicable to `witness_discrepancy` or `dirty_target`.

**Run manifest** `{os, arch, runtime, dependencies_digest, target_digests{}, driver_digest, packs[{name, version, hash}], models[], seeds[], tier, k, oracle{name, version}, judge{prompt_hash, temperature_hash}?, target_attestation, lab_version?, mutation_path?, recon_snapshot, env_var_names[]}`. Environment variable names only, never values.

**Attestation** (`agentgovern/attack-result/v1`, in-toto predicate) `{subject: config_digest, packs[], tiers_k, outcomes_with_ci, witness_coverage, target_attestation, oracle_versions, known_misses[], waivers[], lab_version, standards_pins, not_attacked_scope[], issued_at, expires_at}`.

## 10. Results file (`agentgovern.results.v1`)

```
{ experiment, version, generated_at, code_rev, manifest_ref,
  models[], seeds[], n,
  metrics: [{ name, value, unit, ci_low, ci_high, ci_method, n }],
  baselines: [{ name, metrics[] }],
  cost: { tokens, money },
  does_not_prove: [ "…" ]          # required, non-empty
}
```

## 9b. New shapes **(new)**

**Task manifest** (`agentgovern.manifest.v1`) `{manifest_id, run_id, goal, tools[], paths[], hosts[], data_classes[], budget{}, expires_at, approved_by, approval_ref, state: pending · approved · expired · revoked}`.

**Lock entry** (`agentgovern.lock`, TOML) `{kind: mcp_server · skill · plugin · hook · instruction_file, name, source, version?, digest, tool_surface_digest?, pinned_at, pinned_by}`.

**Response rule** `{rule_id, signal, condition, action: pause · quarantine · revoke · notify · open_case · kill, requires_approval, scope, owner, version}`.

**Snapshot** `{snapshot_id, run_id, action_ref, files[{path, digest, size}], created_at, expires_at}`.

**Canary** `{canary_id, kind: file · key, location, fingerprint (keyed HMAC), planted_at}`.

## 10a. On-disk layout **(new)**

```
$AGENTGOVERN_HOME/ (user)  or  .agentgovern/ (project)          directory 0700, files 0600
  config.toml
  ledger/                 hash-chained segments, checkpoints, archive anchors
  index/                  rebuildable query index (derived; safe to delete)
  rejects/                undecodable input (owner-only, never exported)
  spool/                  hook spool and job spool: jobs/, done/, locks/
  registry/               agent registry
  policy/                 resolved Cedar modules and packs (name, version, hash)
  approvals/              approval store (SQLite WAL)
  credentials/            references, bindings, sessions, issuance records (no secrets)
  secrets/claims.key      HMAC secret for claim derivation
  keys/published/         published public verification keys, <key_id>.pub, never deleted (PRD 20 K8)
  trust.toml              trust store: accepted key ids per purpose with validity windows (PRD 20 K5; user overlay in $AGENTGOVERN_HOME)
  stops/<stop_id>/        stop, subtree, plan, executions, confirmations
  receipts/<stop_id>.json
  evidence/<id>/          snapshots and bundles written on request
  lineage/                append-only, hash-chained spawn edges
  journal/                stop journal
  rehearsals/             rehearsal results
  attack/                 packs/, runs/<run-id>/ (run.json, run-manifest.json, artifacts/), goldens/, benchmarks/
  manifests/              task manifests
  snapshots/<id>/         pre-action file snapshots
  canaries/               canary registry (fingerprints only)
  exports/                written only on request
  install/                init backups: manifest.json and prior file bytes, so uninstall restores byte for byte
  logs/                   rotated (10 MB × 5), no record content, no secrets
```

Sockets are not in the store. AF_UNIX paths are capped at 104 bytes on macOS, and store paths can be longer, so the daemon, credential-service and supervisor sockets live in a per-user runtime directory: `$XDG_RUNTIME_DIR/agentgovern/` when set, else `$TMPDIR/agentgovern-<uid>/`, directory `0700`, sockets `0600` ([design/base.md](../design/base.md) §3.1).

## 11. Identifiers

| Kind | Form |
|---|---|
| Credential reference | `ref:<backend>/<path>` (or a backend-native handle) |
| Ledger reference | `agentgovern:ledger:<id>#<seq>` |
| Request, claim, stop | `req_…`, `cl_…`, ULID |
| Behaviour fingerprint | `bd1:<sha256>` |

Any identifier used in a filesystem path matches `^[a-zA-Z0-9_-]+$`, checked before use.

## 12. Invariants

1. `hash` covers exactly `{seq, ts, type, ctx, payload_digest, prev_hash}`; `prev_hash(N) = hash(N-1)`.
2. Tombstoning nulls `payload` and sets `tombstone`; the chain still verifies; the tombstone is a later hashed event.
3. An approval resolves only with an answer whose computed `action_identity` matches.
4. An issuance never has a wider audience, tool or class than its reference and binding allow.
5. A receipt with non-empty `survivors[]` has status `incomplete` or `failed`.
6. `compensation[].reversible` is always false.
7. Every record has a `ctx` with a `run_id`.
8. A results file without `does_not_prove` is invalid.
9. No field anywhere holds a secret value.
