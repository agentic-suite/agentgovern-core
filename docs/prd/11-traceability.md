# PRD 11 — Traceability

> **BLUF:** every critical journey ([PRD 04](04-users-and-cujs.md)) maps to the requirements that deliver it ([PRD 05](05-features.md)), the release gate that proves it ([PRD 07](07-success-metrics.md)) and the test layer that checks it ([PRD 17](17-test-strategy.md)). A must requirement that no journey or gate needs is a candidate to cut; a journey with no gate is not done.

| Journey | Requirements | Gate | Test layer |
|---|---|---|---|
| J1 First guarded call | IN-1, IN-10–IN-14, X-2, X-3, RE-1 | G19, G1 | Journey, timed runs |
| J2 Decision with a reason | DE-1–DE-8, DE-10–DE-16, DE-50 | G3, G4, G5 | Golden decisions, benchmark |
| J3 Approve the right action | IN-60–IN-65, AP-1–AP-14, AP-20–AP-27, AP-40 | G6, G7 | Contract, poisoned corpus, state fuzz |
| J4 Escalate then deny | AP-3–AP-5, AP-42 | G7 | Scheduler tests with fake clock |
| J5 Flood becomes one event | AP-43 | G6 | Load fixture |
| J6 Stop one agent and its tree | IN-70–IN-76, EN-40–EN-56, RE-73–RE-75 | G10, G11, G12 | Rehearsal, hostile harness |
| J7 Pause, look, decide | EN-40, EN-50, EN-51, EN-53, IV-8 | G1 | 24 h pause test (nightly) |
| J8 Agent never holds a secret | EN-10–EN-25 | G8, G14 | Context-dump pack, canary |
| J9 Revoke in one second | EN-30–EN-34 | G9 | CI on every commit |
| J10 Investigate and hand over evidence | IV-1–IV-6, RE-70–RE-72 | G13 | Conformance vectors |
| J11 Human in the loop? | RE-33, RE-34, IV-5 | G1 | Derivation fixtures |
| J12 Policy change cannot un-block an attack | DE-54, DE-55, DE-57, AT-2, AT-30, AT-31 | G16, G17 | Golden and incident replays |
| J13 Shadow first | DE-52, DE-53, IV-9 | G1 | Journey |
| J14 Budget the blast radius | DE-30–DE-33, EN-60 | G3 | Golden decisions |
| J15 CI waits for a human | AP-45 | G1 | Journey with exit codes |
| J16 Attack my own stack | AT-1–AT-8, AT-20–AT-27, AT-40–AT-43 | G15, G16 | Attack runs with witnesses |
| J17 Compliance offline | IV-13 | G23 | Executable docs |
| J18 Erase and prove it | RE-50–RE-53 | G13 | Conformance vectors |
| J19 Fleet rollout | IN-12, RE-79, X-3 | G18 | Managed-policy fixtures |
| J20 Verify with nothing installed | RE-72, RE-78 | G13 | Standalone verifier in CI |
| J21 Set up who approves what | AP-73, AP-77, AP-82 | G1 | Journey |
| J29 Approve the plan once | DE-80–DE-84 | G35 | Manifest fixtures |
| J30 Catch a changed tool | IN-90–IN-93 | G36 | Lock drift pack |
| J31 Keep an agent to its hosts | EN-90–EN-92 | G37 | Egress pack |
| J32 Get the files back | EN-95, EN-96 | G38 | Snapshot fixtures |
| J33 Respond without a human in the loop | EN-93, EN-94, EN-97 | G39 | Rule and canary fixtures |
| J22 Why an action was not enforced | IN-12a, RE-13a, IV-6 | G18 | Compatibility job |
| J23 One policy, every harness | DE-64, DE-10, DE-11 | G3 | Compiler round-trip on the golden set |
| J24 Rotate without restart | EN-20, EN-13 | G8 | Lifecycle pack |
| J25 Admit only stacks with fresh proof | AT-66, AT-67 | G15 | Attestation verifier |
| J26 Backtest a policy change | DE-57, AT-30 | G17 | Backtest fixtures |
| J27 Package an incident | IV-16, RE-70–RE-72 | G13 | Conformance vectors |
| J28 Pick between defences honestly | AT-77, AT-51, AT-57 | G21 | Head-to-head fixtures |
| J34 Govern my LangGraph agent from line 1 | BX-1–BX-19, IN-31, DE-52, AP-1–AP-8, EN-10–EN-20, EN-30–EN-35, EN-40–EN-56, RE-70–RE-72 | GB1–GB8 | Timed journey runs, container run, adapter CI matrix |

## Gates without a single journey

| Gate | Requirements | Test layer |
|---|---|---|
| G20 One of each | IN-1, IN-9, IN-9a, X-1 | Duplicate check in CI |
| G24 Approver study | AP-80 | Study protocol |
| G25–G26 Rehearsal method and phase budgets | AT-23, AT-24a, EN-70, EN-71 | Rehearsal |
| G27 Revoke method | EN-35 | Revoke timing job |
| G28 Meta-verification | AT-80 | Meta-verification pack |
| G29 Dark holdout | AT-75 | Holdout run |
| G30 Approval scenarios | AP-81 | Scenario catalogue |
| G32 Runbooks and fallbacks | X-10, X-11 | Rehearsal legs |
| G33 Demos | EN-75, DE-65 | Recorded runs |
| G34 Limitations register | AT-73 | Release artifact |
| G40 Signed policy | DE-85 | Signing fixtures |
| G31 Not-enforced honesty | IN-12a, RE-13a | `enforced_by` fixtures |

## Requirement to test, 0.1.0-M0

Built from the `pytest.mark.req(...)` markers in `tests/`. "M0 part" means the requirement is only partly delivered in M0; the rest arrives in the milestone named in the [0.1.0 WBS](../wbs/v0.1.0/wbs-v0.1.0-index.md#requirements--work-items-all-145-rows-marked-010-in-prd-05).

| Requirement | Test files | Scope in M0 |
|---|---|---|
| X-1 | `test_cli_registry.py`, `test_config.py`, `test_exit_codes.py`, `test_reason_codes.py`, `test_service_sockets.py` | M0 part: command registry, exit codes, reason codes, layered config; commands are built in later milestones |
| X-2 | `test_cli_init.py`, `test_install.py` | M0 part: consent, plan, backup, byte-for-byte uninstall; harness hook install is M2 |
| X-3 | `test_doctor.py` | M0 part: the nine M0 checks; hooks, daemon, chain and redaction self-test come later |
| X-5 | `test_scaffold.py` | M0 part: version, entry points, typed package |
| X-6 | `test_clock.py` | M0 part: the clock and time guard only; performance budgets and the CI gate come later |
| X-9 | `test_cli_init.py`, `test_cli_registry.py`, `test_log.py`, `test_reason_codes.py` | M0 part: three-sentence errors for the M0 reason codes, structured log |
| X-13 | `test_one_of_each.py`, `test_scaffold.py` | M0 part: duplicate-piece check and scaffold; the conformance runner comes later |
| IN-1 | `test_canonical.py`, `test_models.py` | M0 part: Action model and canonical digest; intake paths come later |
| IN-2 | `test_vocabulary.py` | M0 part: normalization data and vocabulary |
| IN-4 | `test_vocabulary.py` | M0 part: canonical vocabulary with baseline risk |
| IN-6 | `test_models.py` | M0 part: producer on the Action model |
| IN-7 | `test_models.py` | M0 part: limits on the model |
| IN-9 | `test_registry.py` | M0 part: agent registry |
| IN-9a | `test_registry.py` | M0 part: session model |
| RE-6 | `test_layout.py` | M0 part: modes at creation and loose-mode reporting; ledger, rejects and spool files come with their milestones |
| RE-40 | `test_redact.py` | M0 part: the redactor core |
| AP-5 | `test_clock.py` | M0 part: clock and deadline primitives; the persisted approval timers come with approvals |

## Requirement to test, 0.1.0-M1

Built from the `pytest.mark.req(...)` markers in `tests/`. The third column names the modules under `src/agentgovern/` that implement the requirement. Work items are in the [0.1.0 WBS](../wbs/v0.1.0/wbs-v0.1.0-part1-foundation-ledger.md#milestone-010-m1--ledger-signing--event-registry--done-2026-11-30).

| Requirement | Test files | Scope in M1 |
|---|---|---|
| RE-1 | `test_ledger_chain.py`, `test_ledger_envelope.py`, `test_ledger_tombstone.py` | `record/ledger/envelope.py`, `chain.py`, `writer.py` (tombstone), `recovery.py`: envelope, hash over `payload_digest`, genesis, tombstone that still verifies |
| RE-2 | `test_ledger_crash.py`, `test_ledger_lock.py`, `test_ledger_writer.py` | `record/ledger/lock.py`, `writer.py`, `recovery.py`: advisory lock, stale-lock detection, crash-safe append |
| RE-3 | `test_ledger_jsonl.py`, `test_ledger_sink.py`, `test_ledger_sink_conformance.py`, `test_ledger_sqlite.py` | `record/ledger/sink.py`, `jsonl.py`, `sqlite.py`: JSON Lines and SQLite sinks, capability flags; Postgres is declared, not built |
| RE-4 | `test_ledger_transaction.py` | `record/ledger/transaction.py`: one atomic append with an external participant; the credential and approval participants come in M6 and M8 |
| RE-5 | `test_frozen_stores.py`, `test_ledger_genesis.py`, `test_store_format.py` | `record/ledger/format.py`, `writer.py` (genesis): format 1, unknown version refused by name, frozen-store fixtures |
| RE-7 | `test_ledger_checkpoint.py`, `test_ledger_checkpoint_audit.py`, `test_ledger_continuous_verify.py`, `test_ledger_segments.py` | `record/ledger/checkpoint.py`, `writer.py`: checkpoints, segment seals, incremental and periodic verify, health flip |
| RE-8 | `test_ledger_gap.py` | `record/ledger/recovery.py`, `writer.py`: chained `recording-gap` record on a stale tail |
| RE-9 | `test_cli_rejects.py`, `test_rejects.py` | `record/rejects.py`: bounded owner-only rejects store, `rejects list \| inspect \| requeue \| clear` |
| RE-10 | `test_cli_verify.py`, `test_verify.py` | `record/verify.py`, `record/ledger/chain.py`, `cli.py`: offline verify, report `agentgovern.verify.v1`, conformance vectors; see [verify.md](../reference/verify.md) |
| RE-13 | `test_recorder_state.py` | `record/ledger/state.py`, `record/events/definitions_recorder.py`: recorder-state records, coalesced repeats |
| RE-13a | `test_ledger_validation.py`, `test_record_phase.py` | `record/events/phase.py`: `record_phase` and `enforced_by`, `unknown` without evidence |
| RE-20 | `test_sign_keys.py`, `test_sign_signer.py` | `record/sign/keys.py`, `signer.py`, `install.py` (`init` creates the key): Ed25519 keys, `0600` storage, purpose enforced; see [keys-and-trust.md](../reference/keys-and-trust.md) |
| RE-21 | `test_cli_verify.py`, `test_sign_checkpoints.py`, `test_verify.py` | `record/sign/checkpoints.py`, `record/verify.py`: signed checkpoints and seals, `keyed` versus `self` |
| RE-22 | `test_cli_verify.py`, `test_sign_rotation.py`, `test_sign_trust.py`, `test_sign_vectors.py`, `test_verify.py` | `record/sign/rotation.py`, `trust.py`, `record/verify.py`: rotation records, trust file and overlay, every PRD 20 §4 result has a vector |
| RE-30 | `test_event_registry.py`, `test_event_schemas.py`, `test_ledger_validation.py` | `record/events/registry.py`, `schemas.py`: one registry, published schemas, unregistered type rejected |
| RE-31 | `test_event_registry.py`, `test_event_schemas.py` | `record/events/definitions_security.py`: security events registered with schemas |
| RE-32 | `test_event_registry.py`, `test_event_schemas.py` | `record/events/definitions_flow.py`, `definitions_ledger.py`: flow events registered with schemas |
| RE-33 | `test_authz_taxonomy.py` | `record/events/authz.py`: `authorization.source` taxonomy and derivation, never inferred from `outcome=ok` |
| RE-35 | `test_schema_conformance.py`, `test_schema_stewardship.py` | `schemas.py`, `scripts/check_schema_changes.py`: changelog per schema, CI fails an unversioned change, emitter and consumer conformance |
| IN-8 | `test_ledger_dedup.py` | `record/ledger/dedup.py`: dedup keyed by `(session_id, span_id, step_type)`, window survives restart |

Every M1 requirement listed in the WBS has at least one test with its id. RE-34 is not in the M1 WBS table.

## Requirement to test, 0.1.0-M2

Built from the `pytest.mark.req(...)` markers in `tests/`; test files are named relative to `tests/`. The third column names the modules that implement the requirement, under `src/agentgovern/` unless a path starts with `tests/` or `scripts/`. Work items are in the [0.1.0 WBS](../wbs/v0.1.0/wbs-v0.1.0-part2-intake-decide.md).

| Requirement | Test files | Scope in M2 |
|---|---|---|
| IN-1 | `test_canonical.py`, `test_models.py`, `test_normalizer.py` | `action.py` (`normalize`), `intake/pipeline.py`: one normalizer entry used by every adapter, the daemon and the library |
| IN-2 | `test_normalizer.py`, `test_vocabulary.py` | `action.py`, `intake/claude_code/tools.toml`, `data/vocabulary.toml`: tool-name skeleton, harness table, unmapped tool is `unknown.unknown` |
| IN-3 | `test_dispatcher.py`, `test_normalizer.py` | `intake/dispatcher.py`: shell string to the highest-risk `domain.verb`, nothing executed or expanded |
| IN-4 | `test_vocabulary.py` | `data/vocabulary.toml`: the 14th domain `tool` for declared tools |
| IN-5 | `test_normalizer.py` | `intake/mcp.py`: `mcp__<server>__<tool>` parsing and MCP `tools/call` |
| IN-6 | `test_intake_limits.py`, `test_models.py` | `intake/limits.py`, `intake/pipeline.py`: producer check on every intake record |
| IN-7 | `test_intake_limits.py`, `test_models.py` | `intake/limits.py`: record, field, depth, list and line limits with `truncated[]` markers |
| IN-8 | `intake/test_daemon.py`, `intake/test_end_to_end_claude_code.py`, `intake/test_pipeline.py`, `intake/test_server.py`, `intake/test_soak.py`, `test_ledger_dedup.py` | `intake/pipeline.py`, `intake/server.py`, `service/socket.py`, `service/daemon.py`: the daemon intake path, ledger append before the reply; see [socket-protocol.md](../reference/socket-protocol.md) |
| IN-9 | `test_registry.py` | `registry.py`; unchanged since M0 |
| IN-9a | `test_intake_sessions.py`, `test_registry.py` | `intake/sessions.py`: run, session and subagent map persisted in the registry |
| IN-10 | `intake/claude_code/test_adapter.py`, `intake/claude_code/test_install.py` | `intake/claude_code/adapter.py`, `events.py`, `install.py`: the Claude Code adapter and its hook install |
| IN-12 | `intake/claude_code/test_adapter.py`, `intake/claude_code/test_hookclient.py`, `intake/claude_code/test_install.py`, `intake/test_end_to_end_claude_code.py` | `intake/hookclient.py`, `intake/claude_code/adapter.py`, `install.py`: guard answers, record never answers, `init --enforce` |
| IN-12a | `intake/claude_code/test_guard_record.py` | `intake/claude_code/events.py`, `intake/contract.py` (`can_guard`): `enforced_by` is `hook` or `none`, never inferred (G31) |
| IN-12b | `intake/claude_code/test_guard_record.py` | `intake/hookclient.py`, `config.py`: the 100 ms reply deadline |
| IN-13 | `intake/claude_code/test_hook_errors.py`, `test_intake_spool.py` | `intake/hookclient.py`, `intake/pipeline.py`, `intake/spool.py`: one `hook-error` per failure, a deny in guard mode |
| IN-14 | `intake/claude_code/test_hookclient.py`, `test_intake_spool.py` | `intake/spool.py`, `intake/hookclient.py`, `intake/server.py`: bounded owner-only spool, ordered drain with a `recovered` mark |
| IN-15 | `test_intake_sessions.py` | `intake/sessions.py`: a tool event with no session start opens a run marked `start: absent` |
| IN-16 | `test_intake_sessions.py` | `intake/sessions.py`: subagent child runs share the session's trace |
| IN-17 | `test_intake_usage.py` | `intake/usage.py`: allow-listed transcript fields only, with the canary test |
| IN-30 | `test_sdk.py` | `sdk.py`, `intake/library.py`: `evaluate`, `ask`, `trace_agent`, `span` and the async twins; see [library.md](../guides/library.md); `stop` is 0.1.1 |
| IN-31 | `intake/test_langgraph_adapter.py` | `intake/langgraph/adapter.py`, `recorder.py`: crash resume never runs a tool twice; see [langgraph.md](../guides/langgraph.md) |
| IN-35 | `test_intake_sampling.py` | `intake/sampling.py`: session-level sampling and its never-sample list |
| IN-36 | `intake/test_adapter_registry.py` | `intake/contract.py`, `intake/registry.py`: manifest, entry-point loading; see [adapter-contract.md](../reference/adapter-contract.md) |
| IN-80 | `intake/test_compat_table.py` | `intake/compat.py`, `scripts/gen_compat.py`: the generated [compatibility table](../reference/compatibility.md) |
| IN-81 | `intake/test_compat_table.py`, `test_live_record.py` | `intake/compat.py`, `scripts/live_record.py`: evidence labels; a live record for Claude Code is rejected (Q24) |
| IN-82 | `conformance/test_conformance.py` | `testing/conformance/`: the six checks, the broken sample adapter must fail |
| IN-83 | `intake/claude_code/test_corpus.py`, `test_harness_corpus_tools.py` | `tests/fixtures/harness/`, `scripts/capture_harness.py`, `scripts/check_harness_drift.py`: scrubbed golden corpus |
| X-3 | `intake/claude_code/test_doctor_checks.py`, `test_doctor.py` | `doctor.py`, `intake/claude_code/health.py`: hook install, managed-policy, version and drift checks for Claude Code |
| X-6 | `intake/test_daemon.py`, `intake/test_pipeline.py`, `intake/test_server.py`, `intake/test_soak.py`, `test_clock.py` | `intake/server.py`, `service/daemon.py`, `clock.py`: bounded queue and the 10,000 frames per minute soak; the full performance budget CI gate comes later |
| BX-1 | `test_tool_declaration.py` | `tool.py`: `@tool`, `govern_tools`, lowering refused; see [tool-declaration.md](../reference/tool-declaration.md) |
| BX-2 | `test_builders.py` | `builders.py`: `action_from_tool_call`, `context_from_config`, `context` |
| BX-6 | `intake/test_langgraph_toolnode.py` | `intake/langgraph/toolnode.py`, `langgraph.py`: `GovernedToolNode` |
| BX-11 | `test_library_mode.py` | `intake/library.py`, `sdk.py`, `__init__.py`, `scripts/check_library_caps.py`: in-process pipeline, daemon hand-off, `audit_sink_error`, import and dependency caps; see [library.md](../guides/library.md) |

## Requirement to test, 0.1.0-M3

Built from the `pytest.mark.req(...)` markers in `tests/`; test files are named relative to `tests/`. The third column names the modules that implement the requirement, under `src/agentgovern/` unless a path starts with `tests/` or `scripts/`. Work items are in the [0.1.0 WBS](../wbs/v0.1.0/wbs-v0.1.0-part2-intake-decide.md). Design: [decide.md](../design/decide.md).

| Requirement | Test files | Scope in M3 |
|---|---|---|
| DE-1 | `decide/test_contract.py`, `decide/test_engine.py` | `decide/candidate.py`, `decide/shape.py`, `decide/engine.py`: all six outcomes shaped, each with its required field; Cedar produces `allow`, `deny` and `ask`, contributors the rest (0.1.1) |
| DE-2 | `decide/test_cedar.py`, `decide/test_contract.py`, `decide/test_engine.py` | `decide/combine.py`, `decide/cedar.py`: the combination order, then criticality, rule id, pair and reason code |
| DE-3 | `decide/test_contract.py` | `decide/shape.py`: every Decision field, factors with `matched` or `input`, the templated explanation |
| DE-4 | `decide/test_determinism.py`, `decide/test_policy_digest.py` | `decide/policy/digest.py`, `tests/fixtures/decide/determinism.toml`: 10,000 seeded fixtures decided alike in two fresh processes; the digest is keyed by the pins |
| DE-5 | `decide/test_context.py`, `decide/test_prompt_injection.py` | `decide/context.py`: the request holds the action and its context, never arguments or a prompt |
| DE-6 | none marked DE-6 | 0.1.1. The seam only: `decide/engine.py` runs `first` contributors before Cedar, and a `stop` ends evaluation (`decide/test_engine.py`, `test_a_stop_from_a_first_contributor_ends_evaluation`) |
| DE-7 | `decide/test_cedar.py`, `decide/test_engine.py`, `decide/test_failure.py`, `decide/test_fault_matrix.py`, `decide/test_foundation.py`, `decide/test_refusal.py`, `decide/test_session.py` | `decide/failure.py`, `decide/engine.py`, `decide/session.py`: every fault denies with its own code, `on_error = "ask"`, the 50 ms budget with loading left out, the last-resort deny; the fault matrix `tests/fixtures/decide/faults/faults.toml` (G2) |
| DE-8 | `decide/test_bench_decide.py`, `test_results.py` | `scripts/bench_decide.py`, `results.py`: the benchmark and its `agentgovern.results.v1` file; G4 checked by the CI bench job on Linux and macOS |
| DE-10 | `decide/test_cedar.py`, `decide/test_policy_annotations.py`, `decide/test_policy_data.py`, `decide/test_prompt_injection.py` | `decide/cedar.py`, `decide/policy/annotations.py`: Cedar `permit` and `forbid`, `@id`, `@reason_code`, `@criticality`, `@human_gate`; see [policy guide](../guides/policy.md) |
| DE-11 | `decide/test_policy_annotations.py`, `decide/test_policy_check.py`, `decide/test_policy_load.py`, `decide/test_policy_manifest.py`, `decide/test_policy_root.py`, `decide/test_policy_seed.py`, `decide/test_policy_split.py`, `decide/test_policy_tools.py`, `intake/test_policy_daemon.py`, `intake/test_policy_events.py` | `decide/policy/`: root, manifest, splitter, loader, reload on change, `agentgovern check`; a malformed policy denies every call `policy_unavailable`; `agentgovern reload` (`service/daemon.py`) |
| DE-12 | `decide/test_foundation.py`, `decide/test_policy_digest.py`, `decide/test_policy_load.py`, `decide/test_policy_manifest.py`, `decide/test_policy_seed.py`, `intake/test_policy_daemon.py`, `intake/test_policy_events.py` | `decide/policy/digest.py`, `decide/policy/load.py`, `intake/pipeline.py`, `record/events/definitions_decide.py`: version and hash on every decision; `policy-loaded`, `policy-load-failed` and `policy-changed` (`reviewed: false`) written before the decision, also across a restart; see [events.md](../reference/events.md) |
| DE-13 | `decide/test_acceptance_matrix.py`, `decide/test_context.py`, `decide/test_policy_data.py`, `decide/test_schema.py`, `decide/test_session.py` | `decide/schema.py`, `decide/context.py`, `decide/session.py`, `data/policy/schema.cedarschema`: the context dimensions; the acceptance matrix, 6,300 cases per preset (G3); see [cedar-schema.md](../reference/cedar-schema.md) |
| DE-14 | `decide/test_acceptance_matrix.py`, `decide/test_gate.py` | `data/policy/gate.cedar`, `decide/gate.py`: the nine gate rules; an owner permit cannot lower them; a `[gate] waive` entry is refused until signed policy (M4) |
| DE-15 | `decide/test_acceptance_matrix.py`, `decide/test_presets.py`, `golden/test_presets.py` | `data/policy/presets/`, `decide/posture.py`, `install.py`: the three presets and the `init --posture` scaffold through the install plan |
| DE-16 | `decide/test_posture_diff.py` | `decide/posture.py`: `agentgovern posture diff`, kept, overridden, missing and added |
| DE-63 | `decide/test_policy_check.py`, `decide/test_policy_data.py`, `decide/test_policy_load.py`, `decide/test_policy_manifest.py`, `decide/test_schema.py`, `golden/test_golden_check.py` | `decide/schema.py`, `decide/policy/check.py`, `scripts/check_schema_changes.py`: `agentgovern.cedar-schema.v1` versioned by name and guarded by `make check-schemas`; `check` reports an unsupported schema and a loosened golden decision as breaking (exit 2) |
| EN-1 | `decide/test_refusal.py`, `intake/claude_code/test_refusal_wiring.py`, `intake/test_langgraph_refusals.py`, `test_sdk_enforce.py` | `decide/refusal.py`, the Claude Code and LangGraph adapters, `sdk.py`: one model-readable refusal with its reason code; see [refusals.md](../reference/refusals.md) |
| EN-2 (`ask`) | none marked EN-2 | Until approvals (M6) an `ask` is answered as a deny `human_approval_required`, keeping its rule: `intake/test_pipeline.py` (`test_a_policy_ask_is_denied_as_human_approval_required_and_keeps_its_rule`), `intake/claude_code/test_refusal_wiring.py` (`test_a_policy_ask_is_answered_as_a_deny_until_approvals_exist`), `intake/test_langgraph_refusals.py` (`test_a_policy_ask_is_refused_as_human_approval_required_on_resume`). The pause until approval resolves is M6 |
| BX-3 | `decide/test_context.py`, `decide/test_generate.py`, `decide/test_policy_tools.py`, `decide/test_schema.py` | `decide/generate.py`, `decide/policy/tools.py`, `decide/schema.py`: `policy init --from-tools` writes `tools.toml`, `tools.cedar` and the scaffold with `shadow = true`; declared tools join the schema as `DeclaredTool`; see [policy-init.md](../reference/policy-init.md) |
| BX-4 | `decide/test_refusal.py`, `intake/claude_code/test_refusal_wiring.py`, `intake/test_langgraph_refusals.py`, `test_sdk_enforce.py` | `decide/refusal.py`, `sdk.py`, `__init__.py`: the hook answer, the LangGraph error tool message, `enforce`, `aenforce` and `Refused`; the `retryable` table; no argument text |
| BX-15 (golden decisions) | `golden/test_golden.py`, `golden/test_golden_check.py`, `golden/test_golden_pytest.py`, `golden/test_golden_schema.py`, `golden/test_presets.py` | `testing/golden.py`, `testing/_golden_fixture.py`, `tests/fixtures/golden/`: the `agentgovern.golden.v1` format, `check_golden`, `record_golden`, the opt-in `golden_decisions` fixture, the CI job `golden-decisions` and the planted flips (G17). The rest of the test kit is 0.1.1 |
| X-6 (decision p99) | `decide/test_bench_decide.py`, `test_results.py` | `scripts/bench_decide.py`: decision p99 under 100 ms (G4), checked by the CI bench job; the M2 rows (daemon queue and soak) still apply |

R-1 and X-7 (fail closed on every fault, fuzzed policy input) are covered by `decide/test_fault_matrix.py`.

## Requirement to test, 0.1.0-M4

Built from the `pytest.mark.req(...)` markers in `tests/`; test files are named relative to `tests/`. The third column names the modules that implement the requirement, under `src/agentgovern/` unless a path starts with `tests/`, and the tests that carry the claim. Work items are in the [0.1.0 WBS](../wbs/v0.1.0/wbs-v0.1.0-part3-controls-supplychain.md). Design: [decision-controls.md](../design/decision-controls.md). References: [explain](../reference/explain.md), [shadow mode](../guides/shadow-mode.md), [policy signing](../reference/policy-signing.md), [refusals](../reference/refusals.md#allowed-instead).

| Requirement | Test files | Scope in M4 |
|---|---|---|
| DE-3 | `decide/test_actionability.py`, `decide/test_alternatives.py`, `decide/test_alternatives_engine.py`, `decide/test_alternatives_run.py`, `decide/test_explain.py` | M4 part: `decide/alternatives.py`, `decide/data/alternatives.toml`, `decide/engine.py`: `permitted_alternatives` is filled for a `deny`, each pair re-decided to `allow` (`test_every_returned_alternative_re_evaluates_to_allow_through_the_same_engine`, `test_a_pair_is_returned_only_when_it_evaluates_to_allow`, `test_a_failure_deny_never_gains_alternatives_and_no_candidate_is_decided`); `decide/refusal.py` renders them (`decide/test_refusal.py`: `test_a_deny_with_alternatives_adds_one_line_with_the_curated_verb_descriptions`). `suggested_change` is computed in `explain` only: `Decision.suggested_change` stays `None` in the ledger (owner decision C2). Fields from M3 are in the M3 table |
| DE-50 | `decide/test_actionability.py`, `decide/test_explain.py`, `decide/test_explain_flip.py` | `decide/explain.py`, `decide/flip.py`: `agentgovern explain` and the `agentgovern.explain.v1` document (`test_the_command_prints_the_json_document_and_exits_0_for_a_deny`); the one change that flips the outcome, action side first (`test_a_deny_that_a_different_environment_flips_names_that_environment`, `test_a_deny_that_a_different_data_class_flips_names_that_class`), then policy side (`test_a_deny_no_single_change_flips_gets_a_policy_change_that_names_the_rule`), then operator (`test_every_failure_code_names_a_command_or_a_path`); a deny with no matched rule fails the oracle (`test_a_deny_with_no_matched_rule_is_a_failure`) |
| DE-52 | `decide/test_shadow.py`, `decide/test_shadow_enforcement.py`, `decide/test_shadow_langgraph.py`, `intake/claude_code/test_shadow_wiring.py` | `decide/shadow.py`, `decide/engine.py`, `intake/pipeline.py`, `intake/langgraph/adapter.py`, `sdk.py`: a shadow deny or ask from an owner rule or the default runs and is recorded as `decision.evaluated` with `shadow` true (`test_a_shadow_deny_runs_the_call_and_is_recorded_as_evaluated`); gate rules, unknown actions and failures still enforce (`test_a_call_no_rule_covers_still_enforces_in_a_shadow_policy`, `test_shadow_does_not_let_a_rate_limit_or_stop_through`); `shadow = false` enforces with no code change (`test_flipping_shadow_false_in_the_manifest_makes_the_same_call_blocked`); `audit query --shadow` (`test_the_would_have_blocked_list_holds_every_shadow_deny_and_ask`) and the calibration report (`test_calibration_computes_both_rates_from_a_labels_file`, `test_a_rate_with_nothing_labelled_behind_it_is_omitted`). The caller sees the real outcome from `evaluate` and `enforce` (`test_enforce_returns_a_shadow_deny_or_ask_instead_of_raising`); the adapters answer as for an allow |
| DE-85 | `decide/test_signing_commands.py`, `decide/test_signing_format.py`, `decide/test_signing_history.py`, `decide/test_signing_load.py`, `decide/test_signing_verify.py` | M4 part: `decide/signing/`, `decide/policy/load.py`: signed policy files, `policy sign`, `policy verify`, the load-time check and the last good policy in memory. Rosters (M6) and stop and trigger config (0.1.1) have no loaders yet. The single-signer label is in the `policy-verified` event and the `policy-changed` review, not in every record (owner decision C11). The last good policy is not kept across a restart (C13) |

Gates the M4 controls carry:

| Gate | Tests | What they show |
|---|---|---|
| G5 Explainability | `decide/test_actionability.py` | Every `deny` and `ask` of the acceptance matrix in all three presets (`test_every_deny_and_ask_of_the_acceptance_matrix_is_actionable`), of the golden sets (`test_every_deny_and_ask_of_the_golden_sets_is_actionable`) and of every failure code (`test_every_failure_code_is_actionable`) names a rule and a change that passes the oracle. It does not prove a person understood the sentence |
| G40 Signed policy | `decide/test_signing_load.py`, `decide/test_signing_history.py`, `decide/test_signing_verify.py` | Unsigned policy never loads (`test_unsigned_policy_never_loads_and_denies_every_call`); under-signed policy never loads (`test_under_signed_policy_never_loads`); an untrusted signer never loads (`test_an_untrusted_signer_never_loads`); a change nobody signed is refused and the last good stays (`test_a_change_nobody_signed_is_refused_and_the_last_good_stays`); deleting the signed files does not bring back the preset (`test_a_fresh_loader_on_a_store_that_was_signed_denies_everything_when_the_files_are_gone`); the repo trust file never vouches for a reviewer (`test_the_repo_trust_file_is_never_proof_of_a_reviewer`) |

The work items that deliver each requirement are listed in the WBS of its release: [0.1.0](../wbs/v0.1.0/wbs-v0.1.0-index.md#requirements--work-items-all-145-rows-marked-010-in-prd-05), [0.1.1](../wbs/v0.1.1/wbs-v0.1.1-index.md).

Which release each journey passes in is in [PRD 04 §2](04-users-and-cujs.md#journeys-by-release); which release each requirement and gate ships in is the Release column of [PRD 05](05-features.md) and [PRD 07](07-success-metrics.md).

Every test that covers a requirement names its requirement id, so this table can be generated from the test suite and diffed in CI.
