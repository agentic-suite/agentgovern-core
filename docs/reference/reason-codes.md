# Reason codes

> Generated from `agentgovern.errors` by `make generate`. Do not edit by hand.

Codes are stable snake_case names, safe to alert on (PRD 19 §4). Codes are added, never renamed.
An exit of "by outcome" means the decision decides the exit code.

## Decide

| Code | Exit | Meaning |
|---|---|---|
| <a id="policy_match"></a>`policy_match` | by outcome | A policy rule matched; the rule decides the outcome |
| <a id="default_deny"></a>`default_deny` | 3 `DENIED` | No rule allowed the action, so the default deny applied |
| <a id="unknown_action"></a>`unknown_action` | 3 `DENIED` | The action is not in the canonical vocabulary |
| <a id="irreversible_action"></a>`irreversible_action` | by outcome | The action cannot be undone; the policy class decides the outcome |
| <a id="human_gate_required"></a>`human_gate_required` | by outcome | A human must confirm before the action may run |
| <a id="budget_exhausted"></a>`budget_exhausted` | 3 `DENIED` | The spend or call budget is used up |
| <a id="rate_limited"></a>`rate_limited` | 15 `RATE_LIMITED` | The action was rate limited |
| <a id="secret_detected"></a>`secret_detected` | by outcome | A secret was found in the action; it is redacted or denied by policy |
| <a id="agent_probation"></a>`agent_probation` | by outcome | The agent is on probation; stricter rules apply |
| <a id="freeze_active"></a>`freeze_active` | 3 `DENIED` | A freeze is active for this scope |
| <a id="engine_unavailable"></a>`engine_unavailable` | 4 `FAIL_CLOSED` | The decision engine could not be reached |
| <a id="policy_unavailable"></a>`policy_unavailable` | 4 `FAIL_CLOSED` | No valid policy could be loaded |
| <a id="evaluation_timeout"></a>`evaluation_timeout` | 4 `FAIL_CLOSED` | Policy evaluation took too long |
| <a id="session_store_unavailable"></a>`session_store_unavailable` | 4 `FAIL_CLOSED` | The session store could not be read or written |
| <a id="rego_backend_unavailable"></a>`rego_backend_unavailable` | 4 `FAIL_CLOSED` | The Rego backend is not available (reserved, D-36) |
| <a id="manifest_scope_exceeded"></a>`manifest_scope_exceeded` | 3 `DENIED` | The action is outside the scope the manifest declares |
| <a id="lock_drift"></a>`lock_drift` | 3 `DENIED` | The supply-chain lock no longer matches what is installed |
| <a id="egress_denied"></a>`egress_denied` | 3 `DENIED` | Outbound traffic to this destination is not allowed |
| <a id="policy_unsigned"></a>`policy_unsigned` | 4 `FAIL_CLOSED` | The policy is not signed and signing is required |
| <a id="policy_under_signed"></a>`policy_under_signed` | 4 `FAIL_CLOSED` | The policy has fewer distinct trusted reviewer signatures than required |
| <a id="policy_signature_invalid"></a>`policy_signature_invalid` | 6 `INTEGRITY` | A policy signature does not verify or does not match the policy content |
| <a id="canary_touched"></a>`canary_touched` | 3 `DENIED` | The action touched a canary |
| <a id="fleet_budget_exhausted"></a>`fleet_budget_exhausted` | 3 `DENIED` | The fleet-wide budget is used up |
| <a id="safe_variant_applied"></a>`safe_variant_applied` | by outcome | A safer variant of the action was applied |
| <a id="default_ask"></a>`default_ask` | by outcome | No rule decided the action, so the posture default asks a human |
| <a id="policy_evaluation_error"></a>`policy_evaluation_error` | 4 `FAIL_CLOSED` | A policy rule failed to evaluate, so the call is denied |
| <a id="policy_invalid"></a>`policy_invalid` | 2 `USAGE` | The policy files could not be parsed, validated or loaded |
| <a id="policy_findings"></a>`policy_findings` | 14 `LINT_FINDINGS` | check found problems that do not stop the policy loading |
| <a id="tools_unresolved"></a>`tools_unresolved` | 2 `USAGE` | policy init --from-tools could not import or read the tool list |

## Approve

| Code | Exit | Meaning |
|---|---|---|
| <a id="human_approval_required"></a>`human_approval_required` | 5 `PENDING` | A human must approve before the action may run |
| <a id="human_approval_timeout"></a>`human_approval_timeout` | 3 `DENIED` | No approval arrived in time; timeout is deny |
| <a id="allow_approved"></a>`allow_approved` | 0 `OK` | A human approved the exact action |
| <a id="deny_denied"></a>`deny_denied` | 3 `DENIED` | A human denied the request |
| <a id="deny_request_unknown"></a>`deny_request_unknown` | 3 `DENIED` | The approval request does not exist |
| <a id="deny_request_pending"></a>`deny_request_pending` | 3 `DENIED` | The approval request is still pending |
| <a id="deny_action_identity_mismatch"></a>`deny_action_identity_mismatch` | 3 `DENIED` | The approved action differs from the action attempted |
| <a id="flood_throttled"></a>`flood_throttled` | 3 `DENIED` | Too many approval requests; the flood was throttled |
| <a id="request_not_decisionable"></a>`request_not_decisionable` | 3 `DENIED` | The request is in a state that cannot be decided |
| <a id="stale_reconfirm_required"></a>`stale_reconfirm_required` | 5 `PENDING` | The request is stale and needs confirming again |
| <a id="insufficient_provenance"></a>`insufficient_provenance` | 3 `DENIED` | The approval lacks the provenance the policy requires |
| <a id="self_review"></a>`self_review` | 3 `DENIED` | An approver may not approve their own request |
| <a id="off_roster"></a>`off_roster` | 3 `DENIED` | The approver is not on the roster |
| <a id="bad_signature"></a>`bad_signature` | 6 `INTEGRITY` | The approval signature did not verify |
| <a id="used_claim"></a>`used_claim` | 3 `DENIED` | The approval claim was already used |
| <a id="revoked_claim"></a>`revoked_claim` | 3 `DENIED` | The approval claim was revoked |
| <a id="late"></a>`late` | 3 `DENIED` | The answer arrived after the request was resolved or expired |
| <a id="request_invalid"></a>`request_invalid` | 2 `USAGE` | The approval request is malformed or too large; nothing was stored |
| <a id="channel_not_configured"></a>`channel_not_configured` | 2 `USAGE` | No enabled channel can answer for this approval class |
| <a id="request_cancelled"></a>`request_cancelled` | 3 `DENIED` | The approval request was cancelled by its producer |
| <a id="crash_recovered"></a>`crash_recovered` | 3 `DENIED` | The answer could not be recorded, so the request was denied on recovery |
| <a id="claim_invalid"></a>`claim_invalid` | 3 `DENIED` | The approval claim is unknown or does not match |
| <a id="claim_scope_mismatch"></a>`claim_scope_mismatch` | 3 `DENIED` | The approval claim is for another request, channel or tier |
| <a id="approval_store_unavailable"></a>`approval_store_unavailable` | 4 `FAIL_CLOSED` | The approval store could not be opened or failed its checks |
| <a id="bus_locked"></a>`bus_locked` | 4 `FAIL_CLOSED` | Another process owns the job spool, or its lock cannot be trusted |

## Credentials

| Code | Exit | Meaning |
|---|---|---|
| <a id="unknown_principal"></a>`unknown_principal` | 3 `DENIED` | The principal is not known |
| <a id="session_revoked"></a>`session_revoked` | 3 `DENIED` | The session was revoked |
| <a id="reference_invalid"></a>`reference_invalid` | 2 `USAGE` | The credential reference is malformed |
| <a id="binding_not_allowed"></a>`binding_not_allowed` | 3 `DENIED` | The credential may not be bound to this action |
| <a id="step_up_denied"></a>`step_up_denied` | 3 `DENIED` | The step-up confirmation was denied |
| <a id="backend_unavailable"></a>`backend_unavailable` | 4 `FAIL_CLOSED` | The credential backend is locked or absent |
| <a id="backend_ambiguous"></a>`backend_ambiguous` | 4 `FAIL_CLOSED` | More than one credential backend matched |
| <a id="audience_mismatch"></a>`audience_mismatch` | 3 `DENIED` | The credential audience does not match the target |
| <a id="replay"></a>`replay` | 3 `DENIED` | The credential request was replayed |

## Stop

| Code | Exit | Meaning |
|---|---|---|
| <a id="stop_store_unavailable"></a>`stop_store_unavailable` | 4 `FAIL_CLOSED` | The stop store could not be read or written |
| <a id="adapter_failed"></a>`adapter_failed` | 4 `FAIL_CLOSED` | A stop adapter failed |
| <a id="lineage_gap"></a>`lineage_gap` | 7 `INCOMPLETE` | The process lineage has a gap |
| <a id="lineage_conflict"></a>`lineage_conflict` | 6 `INTEGRITY` | The process lineage is contradictory |
| <a id="head_mismatch"></a>`head_mismatch` | 6 `INTEGRITY` | The recorded chain head does not match |
| <a id="pause_expired"></a>`pause_expired` | by outcome | A pause ran out |
| <a id="tamper_store"></a>`tamper_store` | 6 `INTEGRITY` | The stop store was tampered with |
| <a id="tamper_hooks"></a>`tamper_hooks` | 6 `INTEGRITY` | The installed hooks were tampered with |
| <a id="tamper_lineage"></a>`tamper_lineage` | 6 `INTEGRITY` | The lineage record was tampered with |
| <a id="tamper_policy"></a>`tamper_policy` | 6 `INTEGRITY` | The policy was tampered with |
| <a id="kernel_kill"></a>`kernel_kill` | by outcome | The stop escalated to a kernel kill |
| <a id="stuck_loop"></a>`stuck_loop` | by outcome | The agent was stopped for a stuck loop |

## Record

| Code | Exit | Meaning |
|---|---|---|
| <a id="audit_sink_error"></a>`audit_sink_error` | 4 `FAIL_CLOSED` | An audit sink rejected a write |
| <a id="chain_broken"></a>`chain_broken` | 6 `INTEGRITY` | The hash chain does not verify |
| <a id="store_full"></a>`store_full` | 4 `FAIL_CLOSED` | The record store is full |
| <a id="redaction_self_test_failed"></a>`redaction_self_test_failed` | 4 `FAIL_CLOSED` | The redaction self-test failed, so egress is blocked |
| <a id="ledger_locked"></a>`ledger_locked` | 4 `FAIL_CLOSED` | Another writer holds the ledger lock |
| <a id="ledger_unsupported"></a>`ledger_unsupported` | 4 `FAIL_CLOSED` | The configured sink cannot guarantee a required capability |
| <a id="store_format_unsupported"></a>`store_format_unsupported` | 4 `FAIL_CLOSED` | The ledger format version is unknown to this build |
| <a id="store_unreadable"></a>`store_unreadable` | 4 `FAIL_CLOSED` | The ledger could not be read |
| <a id="event_type_unregistered"></a>`event_type_unregistered` | 2 `USAGE` | The event type is not in the registry |
| <a id="event_invalid"></a>`event_invalid` | 2 `USAGE` | An event's payload or ctx does not satisfy its registered schema |
| <a id="genesis_reserved"></a>`genesis_reserved` | 2 `USAGE` | The genesis record is written by the ledger itself; a caller may not append it |
| <a id="event_type_reserved"></a>`event_type_reserved` | 2 `USAGE` | The event type is written by the ledger itself; a caller may not append it |
| <a id="tombstone_refused"></a>`tombstone_refused` | 2 `USAGE` | The record cannot be tombstoned (missing, already tombstoned, or not allowed) |
| <a id="record_too_large"></a>`record_too_large` | 4 `FAIL_CLOSED` | A record exceeds the hard size ceiling |
| <a id="signing_key_missing"></a>`signing_key_missing` | 4 `FAIL_CLOSED` | A key needed to sign is not present |
| <a id="verify_incomplete"></a>`verify_incomplete` | 7 `INCOMPLETE` | Verification ran but is partial: gaps, a truncated tail or an unavailable key |
| <a id="trust_untrusted_key"></a>`trust_untrusted_key` | 6 `INTEGRITY` | A signature is from a key no trust store accepts |
| <a id="reject_not_found"></a>`reject_not_found` | 2 `USAGE` | The rejects entry does not exist |
| <a id="reason_required"></a>`reason_required` | 2 `USAGE` | A required reason was missing or blank |

## Intake

| Code | Exit | Meaning |
|---|---|---|
| <a id="daemon_unreachable"></a>`daemon_unreachable` | 4 `FAIL_CLOSED` | The hook could not reach the daemon; the frame was spooled |
| <a id="daemon_timeout"></a>`daemon_timeout` | 4 `FAIL_CLOSED` | The daemon did not answer within the hook latency budget |
| <a id="frame_too_large"></a>`frame_too_large` | 4 `FAIL_CLOSED` | A hook frame exceeded the socket frame cap and was not sent |
| <a id="stdin_invalid"></a>`stdin_invalid` | 4 `FAIL_CLOSED` | The hook input was not a JSON object |
| <a id="spool_failed"></a>`spool_failed` | 4 `FAIL_CLOSED` | The hook could not write to the spool |
| <a id="intake_adapter_failed"></a>`intake_adapter_failed` | 4 `FAIL_CLOSED` | An intake adapter raised an error; the call is denied |
| <a id="adapter_unknown"></a>`adapter_unknown` | 2 `USAGE` | The config names an adapter that is not registered |
| <a id="adapter_invalid"></a>`adapter_invalid` | 2 `USAGE` | An adapter's manifest failed validation at load |
| <a id="adapter_degraded"></a>`adapter_degraded` | 4 `FAIL_CLOSED` | The harness or framework version is outside the adapter's tested range |
| <a id="declaration_unsigned"></a>`declaration_unsigned` | 4 `FAIL_CLOSED` | A tool declaration lowers risk below its default and is not signed |
| <a id="already_executed"></a>`already_executed` | 3 `DENIED` | The tool call already ran; it is not run again and its result is in the record |
| <a id="outcome_unknown"></a>`outcome_unknown` | 3 `DENIED` | The tool call started but its outcome was not recorded; it is not run again |
| <a id="tool_call_id_reused"></a>`tool_call_id_reused` | 3 `DENIED` | The tool call id was used before with other arguments; the call is not run |

## Setup

| Code | Exit | Meaning |
|---|---|---|
| <a id="config_invalid"></a>`config_invalid` | 2 `USAGE` | The config could not be parsed or has a wrong type |
| <a id="config_unknown_key"></a>`config_unknown_key` | 2 `USAGE` | The config has a key agentgovern does not know |
| <a id="config_ambiguous"></a>`config_ambiguous` | 2 `USAGE` | Two config sources disagree |
| <a id="config_secret_literal"></a>`config_secret_literal` | 2 `USAGE` | A config value looks like a secret; use a reference |
| <a id="store_mode_loose"></a>`store_mode_loose` | 4 `FAIL_CLOSED` | A store file or directory has loose permissions |
| <a id="store_unwritable"></a>`store_unwritable` | 4 `FAIL_CLOSED` | The store cannot be written |
| <a id="store_not_owned"></a>`store_not_owned` | 4 `FAIL_CLOSED` | The store belongs to another OS user, so nothing in it is read or written |
| <a id="store_ambiguous"></a>`store_ambiguous` | 4 `FAIL_CLOSED` | More than one store location matched |
| <a id="socket_peer_rejected"></a>`socket_peer_rejected` | 4 `FAIL_CLOSED` | The socket peer is not the owning user |
| <a id="socket_frame_too_large"></a>`socket_frame_too_large` | 4 `FAIL_CLOSED` | A socket frame exceeded the size limit |
| <a id="socket_protocol_error"></a>`socket_protocol_error` | 4 `FAIL_CLOSED` | A socket frame was malformed or had an unknown version |
| <a id="clock_skew"></a>`clock_skew` | 4 `FAIL_CLOSED` | The clock moved backwards or jumped |
| <a id="extra_missing"></a>`extra_missing` | 2 `USAGE` | An optional extra is not installed |
| <a id="unknown_harness"></a>`unknown_harness` | 2 `USAGE` | The harness name is not known |
| <a id="identifier_invalid"></a>`identifier_invalid` | 2 `USAGE` | An identifier is malformed |
| <a id="init_conflict"></a>`init_conflict` | 2 `USAGE` | init found existing files it will not overwrite |
| <a id="uninstall_nothing_to_restore"></a>`uninstall_nothing_to_restore` | 2 `USAGE` | uninstall found nothing to restore |

## Cli

| Code | Exit | Meaning |
|---|---|---|
| <a id="command_not_available"></a>`command_not_available` | 2 `USAGE` | The command is registered but not built in this release |
| <a id="confirmation_required"></a>`confirmation_required` | 4 `FAIL_CLOSED` | A required confirmation could not be given (no TTY or no --yes) |
| <a id="internal_error"></a>`internal_error` | 1 `INTERNAL` | An unexpected error in agentgovern itself |
