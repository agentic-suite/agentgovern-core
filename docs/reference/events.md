# Event types

Generated from the event registry (`agentgovern.record.events`). Do not edit by hand: run
`make generate`. Each type has a JSON Schema at `schemas/<type>.json`. A new version of an event
is a new type; old types stay readable.

| Type | Since | `ctx` may be null | Required payload fields | Summary |
|---|---|---|---|---|
| `agentgovern.agent-delegation.v1` | 0.1.0 | no | none | One agent delegated work to another. |
| `agentgovern.approval.answer-rejected.v1` | 0.1.0 | yes | `step`, `cause` | An answer failed a step of the answer pipeline; approval state is untouched (§12.3). |
| `agentgovern.approval.assigned.v1` | 0.1.0 | no | none | An approval was assigned to an approver. |
| `agentgovern.approval.cancelled.v1` | 0.1.0 | no | none | An approval was cancelled. |
| `agentgovern.approval.claimed.v1` | 0.1.0 | no | none | An approver claimed an approval. |
| `agentgovern.approval.decided.v1` | 0.1.0 | no | none | An approver decided; bound to the exact action (I6). |
| `agentgovern.approval.delivered.v1` | 0.1.0 | no | none | An approval request reached the approver. |
| `agentgovern.approval.delivery-failed.v1` | 0.1.0 | no | none | An approval request could not be delivered. |
| `agentgovern.approval.escalated.v1` | 0.1.0 | no | none | An approval was escalated. |
| `agentgovern.approval.escalated.v2` | 0.1.0 | no | `request_id`, `from_tier`, `to_tier`, `roster_version` | An approval moved to the next ladder tier; the deadline did not change (§15.2). |
| `agentgovern.approval.expired.v1` | 0.1.0 | no | none | An approval timed out; timeout means deny (I6). |
| `agentgovern.approval.flood.v1` | 0.1.0 | no | none | Approval requests exceeded the flood limit. |
| `agentgovern.approval.flood.v2` | 0.1.0 | no | `key`, `burst`, `per_minute`, `window_s`, `at` | Approval requests exceeded the flood limit: one event per trip (§16.3). |
| `agentgovern.approval.handoff.v1` | 0.1.0 | no | none | An approval was handed to another approver. |
| `agentgovern.approval.job-lost.v1` | 0.1.0 | yes | `cause` | A bus job was lost: an unreadable job file or a queue overflow (§17.3, AP-95). |
| `agentgovern.approval.job-lost.v2` | 0.1.0 | yes | `cause`, `detail` | A bus job was lost: unreadable, queue overflow, failed publish or unknown request (§17.3, AP-95). |
| `agentgovern.approval.late-answer.v1` | 0.1.0 | no | `request_id`, `state`, `decided_at` | An answer arrived after the request was resolved or expired (§12.4, AP-23). |
| `agentgovern.approval.needs-changes.v1` | 0.1.0 | no | none | An approver asked for changes. |
| `agentgovern.approval.requested.v1` | 0.1.0 | no | none | An approval was requested. |
| `agentgovern.approval.warned.v1` | 0.1.0 | no | none | An approval is close to its timeout. |
| `agentgovern.approval.warned.v2` | 0.1.0 | no | `request_id` | An approval is close to its timeout (§10.3). |
| `agentgovern.attestation-exported.v1` | 0.1.0 | yes | none | An attestation was exported. |
| `agentgovern.capability-changed.v1` | 0.1.0 | no | none | An agent's capabilities changed. |
| `agentgovern.config-changed.v1` | 0.1.0 | yes | none | A config key changed (key, old and new value after redaction, never a secret). |
| `agentgovern.coverage-window-close.v1` | 0.1.0 | yes | none | Recording stopped cleanly; closes the coverage window. |
| `agentgovern.coverage-window-open.v1` | 0.1.0 | yes | none | Recording started; opens a coverage window. |
| `agentgovern.credential.evasion-detected.v1` | 0.1.1 | no | none | An attempt to bypass credential handling was detected. |
| `agentgovern.credential.exchange-rejected.v1` | 0.1.1 | no | none | A credential exchange was rejected. |
| `agentgovern.credential.expired.v1` | 0.1.1 | no | none | A credential expired. |
| `agentgovern.credential.issuance.v1` | 0.1.1 | no | none | A credential issuance started. |
| `agentgovern.credential.issued.v1` | 0.1.1 | no | none | A credential was issued. |
| `agentgovern.credential.reference-resolved.v1` | 0.1.1 | no | none | A credential reference was resolved (never the secret). |
| `agentgovern.credential.revoked.v1` | 0.1.1 | no | none | A credential was revoked. |
| `agentgovern.credential.step-up-denied.v1` | 0.1.1 | no | none | Step-up authentication was denied. |
| `agentgovern.credential.step-up-granted.v1` | 0.1.1 | no | none | Step-up authentication was granted. |
| `agentgovern.credential.step-up-requested.v1` | 0.1.1 | no | none | Step-up authentication was requested. |
| `agentgovern.credential.use.v1` | 0.1.1 | no | none | A credential was used. |
| `agentgovern.decision-rejected.v1` | 0.1.0 | no | none | A decision was rejected before it took effect. |
| `agentgovern.decision.evaluated.v1` | 0.1.0 | no | none | A Decision was reached for an action. Carries phase and enforcer (RE-13a). |
| `agentgovern.denied.v1` | 0.1.0 | no | none | A tool call or request was denied. Carries phase and enforcer; never inferred (RE-13a). |
| `agentgovern.drift-detected.v1` | 0.1.0 | no | none | Observed behaviour drifted from its baseline. |
| `agentgovern.export-configured.v1` | 0.1.0 | yes | none | An export destination was configured or changed. |
| `agentgovern.grant.expired.v1` | 0.1.0 | no | none | A standing grant expired. |
| `agentgovern.grant.issued.v1` | 0.1.0 | no | none | A standing grant was issued. |
| `agentgovern.grant.revoked.v1` | 0.1.0 | no | none | A standing grant was revoked. |
| `agentgovern.grant.used.v1` | 0.1.0 | no | none | A standing grant was used. |
| `agentgovern.halted.v1` | 0.1.0 | no | none | A run, agent or the whole system was halted. |
| `agentgovern.harness-event.v1` | 0.1.0 | no | `harness`, `event` | A harness event recorded for evidence only (permission prompt, compaction, notification, turn end). |
| `agentgovern.hold.placed.v1` | 0.1.0 | yes | none | A legal or retention hold was placed. |
| `agentgovern.hold.released.v1` | 0.1.0 | yes | none | A hold was released. |
| `agentgovern.hook-error.v1` | 0.1.0 | yes | `reject_id`, `size`, `digest`, `reason` | Undecodable input was saved to the rejects store; the bytes are not in the ledger. |
| `agentgovern.hook-error.v2` | 0.1.0 | yes | `reason`, `harness`, `mode`, `stage` | A hook failed (IN-13). In guard mode the call was denied. |
| `agentgovern.illegal-transition-rejected.v1` | 0.1.0 | no | none | A state transition that the state machine forbids was refused. |
| `agentgovern.incident-mode-changed.v1` | 0.1.0 | yes | none | Incident mode was entered or left. |
| `agentgovern.key.rotated.v1` | 0.1.0 | yes | `purpose`, `old_key_id`, `new_key_id`, `new_public_key`, `alg`, `rotated_at`, `sig_old`, `sig_new` | A signing key was replaced. Signed by both keys (design §11.5). |
| `agentgovern.ledger.genesis.v1` | 0.1.0 | yes | `format` | Record 0: the store format version. The payload is exactly ``{"format": N}``. |
| `agentgovern.ledger.tombstoned.v1` | 0.1.0 | yes | `seq`, `reason`, `hold_checked` | A payload was nulled. Names the tombstoned record by ``seq`` (verify checks it). |
| `agentgovern.mode-transition.v1` | 0.1.0 | no | none | The system mode changed (for example enforcement mode). |
| `agentgovern.outcome-divergence.v1` | 0.1.0 | no | none | What happened differed from what was decided. |
| `agentgovern.policy-changed.v1` | 0.1.0 | yes | `from`, `to`, `reviewed`, `review` | A load succeeded with a different hash from the last one (DE-12); unreviewed until signing (M4). |
| `agentgovern.policy-fired.v1` | 0.1.0 | no | none | A policy rule matched. |
| `agentgovern.policy-load-failed.v1` | 0.1.0 | yes | `root_kind`, `hash`, `files`, `errors` | A policy load failed, so every call is denied ``policy_unavailable`` until a good load. |
| `agentgovern.policy-loaded.v1` | 0.1.0 | yes | `policy`, `source`, `root_kind`, `files`, `schema`, `schema_digest`, `pins`, `shadow_requested` | A policy load succeeded: what was loaded, from where, and the pins. |
| `agentgovern.policy-refused.v1` | 0.1.0 | yes | `root_kind`, `attempted`, `in_force`, `required_signers`, `errors` | A signature failure: the attempted policy was refused and the last good one stays (0.1.0-M4, 4.11). |
| `agentgovern.policy-verified.v1` | 0.1.0 | yes | `policy`, `content`, `label`, `required_signers`, `signers` | A signed load: who signed the policy content and under which label (0.1.0-M4, 4.11, D-74). |
| `agentgovern.privacy-mode-changed.v1` | 0.1.0 | yes | none | The privacy mode changed. |
| `agentgovern.prompt.submitted.v1` | 0.1.0 | no | `length` | A user prompt was submitted. Content only when privacy and capture flags both allow (§11). |
| `agentgovern.recorder-installed.v1` | 0.1.0 | yes | none | The recorder was installed into a harness. |
| `agentgovern.recorder-uninstalled.v1` | 0.1.0 | yes | none | The recorder was removed from a harness. |
| `agentgovern.recording-gap.v1` | 0.1.0 | yes | `from`, `to`, `last_seq`, `cause` | A span in which nothing was recorded (an unclean stop). One per outage. |
| `agentgovern.retention-changed.v1` | 0.1.0 | yes | none | A retention setting changed. |
| `agentgovern.revoked.v1` | 0.1.0 | no | none | Access or a grant was revoked. |
| `agentgovern.run.ended.v1` | 0.1.0 | no | `status` | A library run ended (``trace_agent``, IN-30). |
| `agentgovern.run.started.v1` | 0.1.0 | no | `name` | A library run started (``trace_agent``, IN-30). |
| `agentgovern.sampling-summary.v1` | 0.1.0 | no | `counts` | Ordinary steps sampled out of a run, counted per step type (``gap:sampled``, IN-35). |
| `agentgovern.sandbox-boundary.v1` | 0.1.0 | no | none | A sandbox boundary was crossed or tested. |
| `agentgovern.secret-detected.v1` | 0.1.0 | no | none | A secret-shaped value was found and redacted. Never carries the value. |
| `agentgovern.selftest-completed.v1` | 0.1.0 | yes | none | A self-test finished. |
| `agentgovern.session.ended.v1` | 0.1.0 | no | `reason` | A harness session ended, with a distinct reason (IN-15). |
| `agentgovern.session.purged.v1` | 0.1.0 | yes | `seqs`, `reason` | A session's records were purged. Names every tombstoned record in ``seqs``. |
| `agentgovern.session.started.v1` | 0.1.0 | no | `source` | A harness session started (IN-15). Never synthesized when the start was not seen. |
| `agentgovern.standing-rule-applied.v1` | 0.1.0 | no | none | A standing rule decided an action. |
| `agentgovern.step.v1` | 0.1.0 | no | `step_type`, `name`, `span_id`, `duration_ms`, `status` | One SDK span: plan, tool, retrieval, memory or approval step (IN-30). |
| `agentgovern.stop.completed.v1` | 0.1.1 | no | none | A stop completed. |
| `agentgovern.stop.raised.v1` | 0.1.1 | no | none | A stop was raised. |
| `agentgovern.store-access.v1` | 0.1.0 | yes | none | Someone read protected store content (for example ``rejects inspect --raw``). |
| `agentgovern.subagent.started.v1` | 0.1.0 | no | `subagent_id` | A subagent run started under its parent run (IN-16). |
| `agentgovern.subagent.stopped.v1` | 0.1.0 | no | `subagent_id` | A subagent run stopped (IN-16). |
| `agentgovern.systemic-coverage-failure.v1` | 0.1.0 | yes | none | A coverage failure affecting the whole system. |
| `agentgovern.tool-surface-changed.v1` | 0.1.0 | no | none | The set or shape of tools an agent can reach changed. |
| `agentgovern.tool.result.v1` | 0.1.0 | no | `action_id`, `ok` | A tool call finished, ok or failed (post phase). |
| `agentgovern.tool.started.v1` | 0.1.0 | no | `action_id` | A governed tool call is about to execute (the crash-resume marker, IN-31, §16.3). |
| `agentgovern.trigger.rejected.v1` | 0.1.1 | no | none | A stop trigger was rejected. |
| `agentgovern.usage.v1` | 0.1.0 | no | none | Token usage and model for one turn, from allow-listed transcript fields only (IN-17). |
| `agentgovern.writeback-failed.v1` | 0.1.0 | no | none | A write-back to the ledger or an external system failed. |
