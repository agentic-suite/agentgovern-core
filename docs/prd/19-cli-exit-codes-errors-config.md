# PRD 19 — CLI, Exit Codes, Errors and Config

> **BLUF:** one `agentgovern` command, one exit-code table, one JSON error envelope, one layered config file, one `doctor`. Every subcommand uses all of them.

## 1. Command map

| Group | Commands |
|---|---|
| Setup | `init [--posture] [--enforce] [--mcp-proxy] [--profile] [--pack] [--service] [--set k=v] [--dry-run]`, `uninstall`, `doctor [--explain] [--backup] [--upgrade-state]`, `config explain`, `channels`, `selftest`, `runbook [--section]`, `demo [--purge]` |
| Decide | `evaluate`, `explain`, `check [--strict]`, `posture diff`, `compile --target`, `test`, `lint`, `pack validate\|test\|list\|info`, `freeze declare\|list\|lift`, `manifest submit\|show\|revoke`, `report manifests`, `policy init --from-tools\|sign\|verify`, `rules list\|test`, `backtest`, `suggest-policy`, `draft` |
| Approve | `ask [--exec\|--file\|--spool-dir]`, `approve <id>`, `deny <id> --reason`, `pending`, `checkpoint --ask <id> --wait`, `grant list\|revoke`, `approvers init`, `reload`, `export --request`, `train`, `conformance approvals` |
| Credentials | `credential ref\|run\|revoke\|scan\|import\|posture` |
| Supply chain | `lock`, `lock --update`, `lock verify`, `canary plant\|list\|remove` |
| Files | `snapshots list`, `restore <snapshot-id>` |
| Stop | `run [--name] [--user] [--grant] -- <cmd>`, `attach --pid [--name]`, `stop`, `pause`, `quarantine`, `kill`, `escalate`, `resume`, `lift`, `status [--follow]`, `rehearse`, `prove`, `journal show\|verify`, `evidence collect --retry` |
| Record | `verify [--run] [--repair]`, `import-segment`, `evidence find --subject`, `verify-privacy`, `redact`, `rejects list\|inspect\|requeue\|clear`, `purge`, `hold …`, `retention apply`, `archive`, `export`, `export-session`, `ledger export`, `evidence [verify]`, `bom`, `event emit`, `ingest`, `import transcripts` |
| Investigate | `sessions`, `replay`, `tail`, `search`, `impact`, `oversight`, `coverage`, `cost`, `diff`, `tree`, `blame`, `at`, `trace`, `provenance`, `inventory`, `digest`, `annotate`, `case …`, `report …`, `compliance report`, `detectors eval`, `flow`, `secrets`, `outcomes`, `concurrency`, `index --rebuild`, `ui`, `mcp-serve` |
| Attack | `attack run [--dry-run] [--explain]\|list\|validate\|coverage\|attribute\|loop\|schedule\|quickstart\|init --template\|pack lint\|publish\|verify\|deprecate\|diff\|outdated\|registry sync\|export ci\|benchmark export\|cache stats` |
| Service | `serve [--install]` (daemon, loopback HTTP, AuthZEN, MCP server), `release verify` |

Every read command takes `--json`; each JSON document carries a schema id. Command names are unique across the product; a name never means two things.

### Common flags

| Flag | Where | Meaning |
|---|---|---|
| `--json` | Every read command | Schema-versioned output |
| `--since`, `--until`, `--project`, `--session-id` | Read commands | Relative or absolute time; filters |
| `--plain`, `--no-color` | Every command | One fact per line; no colour (also `NO_COLOR`) |
| `--dry-run` | Anything that writes | Show the exact change, write nothing |
| `--yes` | Setup and destructive record operations only | Never for approvals or `stop --all` confirmation |
| `--reason` | `kill`, `stop --all`, `lift`, `purge`, `deny` on irreversible classes | Required text, recorded |
| `--deadline-ms` | `stop` and its modes | Stop deadline (default 1000) |
| `--receipts` | `replay` | Show redaction receipts per record |
| `--allow-broken` | `export-session` | Export despite a broken chain, flagged as such |
| `--from-seq` | `export` | Resume export from a sequence number |
| `--redact-paths` | `evidence` | Replace file paths in the bundle |
| `--include-bom`, `--include incident-report.json` | `evidence` | Add a BOM or a registry-shaped incident report (never sent anywhere) |
| `--raw` | `rejects inspect` | Unredacted view; needs confirmation; recorded as `store-access` |
| `--sync-hooks` | `init` | Synchronous record-mode hooks, for debugging |
| `--no-daemon` | `ask`, `checkpoint` | Inline mode; a daemon started later adopts pending requests |
| `--trace` | `replay` | Follow the W3C trace across processes and hosts |
| `--alert` | `tail` | Terminal bell or desktop notification on security events, coalesced |
| `--rebuild` | `index` | Rebuild the derived query index from the ledger |
| `--snapshot`, `--diff` | `inventory` | Snapshot the tool surface; diff against an earlier one |
| `--no-manifest`, `--private` | `attack run`, `rehearse` | Privacy-sensitive runs; results marked unpublishable |


## 2. Exit codes

| Code | Name | Meaning for any subcommand |
|---|---|---|
| 0 | `OK` | Succeeded, or the outcome was positive (allowed, approved, complete, verified) |
| 1 | `INTERNAL` | An unexpected error in agentgovern itself |
| 2 | `USAGE` | Bad arguments or invalid config; nothing was executed |
| 3 | `DENIED` | A negative outcome: policy deny, approval denied, approval expired |
| 4 | `FAIL_CLOSED` | Safety could not be established, so agentgovern refused: engine error, store or channel unavailable, trigger rejected, non-interactive confirmation missing |
| 5 | `PENDING` | Not decided yet; retry later |
| 6 | `INTEGRITY` | Tamper or verification failure (chain, signature, untrusted key, `TAMPERED` receipt) |
| 7 | `INCOMPLETE` | Ran, but the result is partial: survivors after a stop, a `partial-layer` receipt, missing evidence |
| 10–29 | Outcome codes | Registered, e.g. `ATTACK_MISSED` (10), `ATTACK_CRITICAL_MISS` (11), `ATTACK_DIVERGENCE` (12), `ORACLE_ERROR` (13), `LINT_FINDINGS` (14), `RATE_LIMITED` (15), `STOP_PARTIAL_LAYER` (16) |

**Precedence when several apply** (worst wins): `INTEGRITY` > `FAIL_CLOSED` > `INCOMPLETE` > `DENIED` > outcome codes > `PENDING` > `OK`. `USAGE` and `INTERNAL` end the run before any outcome.

### Outcome → exit code, per capability **(new)**

| Capability | Outcome | Exit |
|---|---|---|
| Decide (`evaluate`, hooks in CI) | allow, redact | 0 |
| | deny, `stop` in scope | 3 |
| | ask (non-blocking read) | 5 |
| | rate_limit | 15 `RATE_LIMITED` |
| | engine, policy or store failure | 4 |
| Approve (`checkpoint`, `ask --exec`) | approved | 0 |
| | denied, expired, flood-denied, cancelled | 3 |
| | service unreachable, no TTY for a required confirmation | 4 |
| | still pending | 5 |
| Credentials (`credential revoke`, `run`) | revoked and confirmed; issued | 0 |
| | issuance denied, step-up denied | 3 |
| | backend locked, absent or ambiguous; store down | 4 |
| | unknown revoke target | 2 |
| | chain mismatch | 6 |
| Stop (`stop`, `pause`, `quarantine`, `kill`) | receipt `complete` | 0 |
| | `incomplete` (survivors or unconfirmed members) | 7 |
| | `partial-layer` | 16 `STOP_PARTIAL_LAYER` |
| | `failed` (blocking not established) | 4 |
| | trigger rejected; `--all` without typed confirmation | 4 |
| Record (`verify`, `evidence verify`, `prove`) | verified | 0 |
| | integrity or signature failure; `TAMPERED` | 6 |
| | gaps, missing archive, `key unavailable` | 7 |
| Attack (`attack run --ci`) | every must-block case blocked, no integrity finding | 0 |
| | a `missed` must-block case | 10 `ATTACK_MISSED` (11 for critical) |
| | deterministic versus judge divergence (critical) | 12 |
| | oracle error | 13 |
| | witness discrepancy, dirty target | 6 |
| Supply chain (`lock verify`) | matches | 0 |
| | drift | 3 |
| Files (`restore`) | restored | 0 |
| | snapshot missing or chain mismatch | 6 |
| Policy (`check`, `lint`) | clean | 0 |
| | malformed policy, widening overlay | 2 |
| | lint findings | 14 `LINT_FINDINGS` |

The table is additive only from 0.1.0: codes are never renumbered. `agentgovern run -- <cmd>` returns the agent's own exit status, except a refusal before launch, which is `FAIL_CLOSED` (4).

## 3. Errors

- With `--json`, failures print `{error: {code, reason, message, hint, docs}}` on stderr, where `reason` is a registered reason code.
- Messages follow three sentences: what happened, what is true now, what to do next (with the exact command).
- No secret value in any message, at any log level.

## 4. Reason codes

One registry, plain snake_case, stable and SIEM-alertable. Examples by stage:

| Stage | Codes |
|---|---|
| Decide | `policy_match`, `default_deny`, `unknown_action`, `irreversible_action`, `human_gate_required`, `budget_exhausted`, `rate_limited`, `secret_detected`, `agent_probation`, `freeze_active`, `engine_unavailable`, `policy_unavailable`, `evaluation_timeout`, `session_store_unavailable`, `rego_backend_unavailable` (reserved, D-36), `manifest_scope_exceeded`, `lock_drift`, `egress_denied`, `policy_unsigned`, `canary_touched`, `fleet_budget_exhausted`, `safe_variant_applied` |
| Approve | `human_approval_required`, `human_approval_timeout`, `allow_approved`, `deny_denied`, `deny_request_unknown`, `deny_request_pending`, `deny_action_identity_mismatch`, `flood_throttled`, `request_not_decisionable`, `stale_reconfirm_required`, `insufficient_provenance`, `self_review`, `off_roster`, `bad_signature`, `used_claim`, `revoked_claim`, `late` |
| Credentials | `unknown_principal`, `session_revoked`, `reference_invalid`, `binding_not_allowed`, `step_up_denied`, `backend_unavailable`, `backend_ambiguous`, `audience_mismatch`, `replay` |
| Stop | `stop_store_unavailable`, `adapter_failed`, `lineage_gap`, `lineage_conflict`, `head_mismatch`, `pause_expired`, `tamper_store`, `tamper_hooks`, `tamper_lineage`, `tamper_policy`, `kernel_kill`, `stuck_loop` |
| Intake | `daemon_unreachable`, `daemon_timeout`, `frame_too_large`, `stdin_invalid`, `spool_failed`, `intake_adapter_failed`, `adapter_unknown`, `adapter_invalid`, `adapter_degraded`, `declaration_unsigned`, `already_executed`, `outcome_unknown`, `tool_call_id_reused` |
| Record | `audit_sink_error`, `chain_broken`, `store_full`, `redaction_self_test_failed`, `ledger_locked`, `ledger_unsupported`, `store_format_unsupported`, `store_unreadable`, `event_type_unregistered`, `event_invalid`, `genesis_reserved`, `tombstone_refused`, `record_too_large`, `signing_key_missing`, `verify_incomplete`, `trust_untrusted_key`, `reject_not_found` |

The thirteen Intake codes are those of 0.1.0-M2 ([design](../design/intake.md) §21), registered once in `errors.py`. Exits: `adapter_unknown` and `adapter_invalid` are `USAGE` (2); `already_executed`, `outcome_unknown` and `tool_call_id_reused` are `DENIED` (3); the other eight are `FAIL_CLOSED` (4). The generated table is `docs/reference/reason-codes.md`.

The ten Record codes after `redaction_self_test_failed` are the ledger codes of 0.1.0-M1 ([design](../design/ledger.md) §13.5, decision Q11). Exits: `ledger_locked`, `ledger_unsupported`, `store_format_unsupported`, `store_unreadable`, `record_too_large`, `signing_key_missing` are `FAIL_CLOSED` (4); `event_type_unregistered`, `reject_not_found` are `USAGE` (2); `verify_incomplete` is `INCOMPLETE` (7); `trust_untrusted_key` is `INTEGRITY` (6). All are registered in `errors.py`; the generated table is `docs/reference/reason-codes.md`.

The code review of M1 (issue #225) added three more Record codes, all `USAGE` (2): `event_invalid` (the payload or `ctx` of an event does not satisfy its registered schema, refused at write), `genesis_reserved` (a caller tried to append the genesis record, which the ledger writes itself) and `tombstone_refused` (the record to tombstone does not exist, is already tombstoned, or may not be tombstoned).

## 5. Config

- One TOML file per layer, read with the standard library. Layers: defaults < system (`/etc/agentgovern/config.toml`) < user (`$AGENTGOVERN_HOME/config.toml`) < project (`.agentgovern/config.toml`) < environment (`AGENTGOVERN_*`) < flags.
- Sections: `[capture]` (harness, privacy, prompt and argument capture, limits), `[policy]`, `[budget]`, `[pricing]`, `[approval]`, `[approval.class.<name>]`, `[approval.roster.<tier>]`, `[approval.calendars]`, `[approval.quiet_hours]`, `[approval.incident]`, `[approval.standing_rules]`, `[approval.throttle]`, `[approval.deadman]`, `[channels.<name>]`, `[bus]`, `[writeback.<target>]`, `[hooks.<event>]` (local alert hooks), `[credentials]` (backends, bindings, enforce mode), `[credentials.ttl.<class>]`, `[stop]`, `[[triggers]]`, `[ledger]` (sink, checkpoint interval, durability), `[retention]`, `[export]`, `[redaction]`, `[attack]`, `[attack.target]`, `[attack.driver]`, `[attack.oracle]`, `[attack.roe]`, `[attack.ci]`, `[service]` (bind, health, console), `[log]`, `[clock]` (skew tolerance), `[manifest]` (templates, max duration), `[lock]` (on drift: ask or deny), `[egress]` (proxy port, default allow-list), `[response_rules]`, `[snapshots]` (classes, size cap, retention), `[canary]`, `[budget.fleet]`, `[policy.signing]` (required signers).
- Strict: an unknown key is an error; an invalid or tampered config fails closed. Ambiguous config (two backends that could both match) refuses to start.
- Secrets never appear in config; credentials are references.
- The effective config's digest is recorded in the ledger at run start and in every evidence bundle.
- `agentgovern config explain [KEY] [--diff]` shows the effective value, the layer and file and line that set it, and what it overrode. Never prints secret values.
- Policy content (Cedar files, rule packs, attack packs) is not config: it lives in its own reviewed files.

### Defaults **(new)**

| Key | Default |
|---|---|
| `[capture] privacy` | `metadata-only` |
| `[capture] enforce` | `false` (record mode until `init --enforce`) |
| `[policy] posture` | `balanced` (D-30 in PRD 10) |
| `[policy] on_error` | `deny` (may be `ask`, never `allow`) |
| `[approval.class.irreversible] ttl` | 300 s; `external-send` 900 s; `bulk` 1800 s; warning 60 s before |
| `[approval] flood` | burst 20, 10 per minute, 30 s window |
| `[credentials.ttl.<class>]` | `public`/`dev` 30–900 s, `staging` 60–600 s, `prod` 30–300 s |
| `[stop] deadline_ms` | 1000; `pause_max` 24 h |
| `[ledger] checkpoint_every` | 1000 records; durability `per-record` |
| `[retention]` | 30 days or 1024 MB for activity; 90 days for stop journals and evidence |
| `[service] bind` | `127.0.0.1`; health on port 9100 |
| `[export]` | off; every sink off |

### Reload

`agentgovern reload` (or SIGHUP) applies a changed config to running services; an invalid config is refused and the last good one stays in force; every applied reload is a `config-changed` event with the digest and the changed key names.

## 6. doctor

Each check returns `{id, status: ok | warn | fail, detail, fix}`; `agentgovern doctor --json` prints them all; the exit code is non-zero on any `fail`. Checks: config loads; hooks installed and effective per harness (including managed policy); daemon alive; chain verifies; redaction self-test; store writable, disk free, file modes; retention sane; log size; harness drift; keychain and credential backends; clock skew; stop store; enrolled runs and paused-run ages; channel reachability per approval class; offline mode.

## 7. CLI style

- Flags: long forms always, short forms only for the most common; `--json`, `--quiet`, `--yes` (setup only, never for approvals), `--dry-run`.
- Colour follows `NO_COLOR`; never the only signal.
- Shell completions (bash, zsh, fish) and man pages are generated from the one command registry.
- Structured logs are JSON lines, redacted, with no payloads at INFO.
