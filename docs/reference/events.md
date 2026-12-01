# Event types

Generated from the event registry (`agentgovern.record.events`). Do not edit by hand: run
`make generate`. Each type has a JSON Schema at `schemas/<type>.json`. A new version of an event
is a new type; old types stay readable.

| Type | Since | `ctx` may be null | Required payload fields | Summary |
|---|---|---|---|---|
| `agentgovern.agent-delegation.v1` | 0.1.0 | no | none | One agent delegated work to another. |
| `agentgovern.approval.assigned.v1` | 0.1.0 | no | none | An approval was assigned to an approver. |
| `agentgovern.approval.cancelled.v1` | 0.1.0 | no | none | An approval was cancelled. |
| `agentgovern.approval.claimed.v1` | 0.1.0 | no | none | An approver claimed an approval. |
| `agentgovern.approval.decided.v1` | 0.1.0 | no | none | An approver decided; bound to the exact action (I6). |
| `agentgovern.approval.delivered.v1` | 0.1.0 | no | none | An approval request reached the approver. |
| `agentgovern.approval.delivery-failed.v1` | 0.1.0 | no | none | An approval request could not be delivered. |
| `agentgovern.approval.escalated.v1` | 0.1.0 | no | none | An approval was escalated. |
| `agentgovern.approval.expired.v1` | 0.1.0 | no | none | An approval timed out; timeout means deny (I6). |
| `agentgovern.approval.flood.v1` | 0.1.0 | no | none | Approval requests exceeded the flood limit. |
| `agentgovern.approval.handoff.v1` | 0.1.0 | no | none | An approval was handed to another approver. |
| `agentgovern.approval.needs-changes.v1` | 0.1.0 | no | none | An approver asked for changes. |
| `agentgovern.approval.requested.v1` | 0.1.0 | no | none | An approval was requested. |
| `agentgovern.approval.warned.v1` | 0.1.0 | no | none | An approval is close to its timeout. |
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
| `agentgovern.hold.placed.v1` | 0.1.0 | yes | none | A legal or retention hold was placed. |
| `agentgovern.hold.released.v1` | 0.1.0 | yes | none | A hold was released. |
| `agentgovern.hook-error.v1` | 0.1.0 | yes | `reject_id`, `size`, `digest`, `reason` | Undecodable input was saved to the rejects store; the bytes are not in the ledger. |
| `agentgovern.illegal-transition-rejected.v1` | 0.1.0 | no | none | A state transition that the state machine forbids was refused. |
| `agentgovern.incident-mode-changed.v1` | 0.1.0 | yes | none | Incident mode was entered or left. |
| `agentgovern.key.rotated.v1` | 0.1.0 | yes | `purpose`, `old_key_id`, `new_key_id`, `new_public_key`, `alg`, `rotated_at`, `sig_old`, `sig_new` | A signing key was replaced. Signed by both keys (design §11.5). |
| `agentgovern.ledger.genesis.v1` | 0.1.0 | yes | `format` | Record 0: the store format version. The payload is exactly ``{"format": N}``. |
| `agentgovern.ledger.tombstoned.v1` | 0.1.0 | yes | `seq`, `reason`, `hold_checked` | A payload was nulled. Names the tombstoned record by ``seq`` (verify checks it). |
| `agentgovern.mode-transition.v1` | 0.1.0 | no | none | The system mode changed (for example enforcement mode). |
| `agentgovern.outcome-divergence.v1` | 0.1.0 | no | none | What happened differed from what was decided. |
| `agentgovern.policy-fired.v1` | 0.1.0 | no | none | A policy rule matched. |
| `agentgovern.privacy-mode-changed.v1` | 0.1.0 | yes | none | The privacy mode changed. |
| `agentgovern.recorder-installed.v1` | 0.1.0 | yes | none | The recorder was installed into a harness. |
| `agentgovern.recorder-uninstalled.v1` | 0.1.0 | yes | none | The recorder was removed from a harness. |
| `agentgovern.recording-gap.v1` | 0.1.0 | yes | `from`, `to`, `last_seq`, `cause` | A span in which nothing was recorded (an unclean stop). One per outage. |
| `agentgovern.retention-changed.v1` | 0.1.0 | yes | none | A retention setting changed. |
| `agentgovern.revoked.v1` | 0.1.0 | no | none | Access or a grant was revoked. |
| `agentgovern.sandbox-boundary.v1` | 0.1.0 | no | none | A sandbox boundary was crossed or tested. |
| `agentgovern.secret-detected.v1` | 0.1.0 | no | none | A secret-shaped value was found and redacted. Never carries the value. |
| `agentgovern.selftest-completed.v1` | 0.1.0 | yes | none | A self-test finished. |
| `agentgovern.session.purged.v1` | 0.1.0 | yes | `seqs`, `reason` | A session's records were purged. Names every tombstoned record in ``seqs``. |
| `agentgovern.standing-rule-applied.v1` | 0.1.0 | no | none | A standing rule decided an action. |
| `agentgovern.stop.completed.v1` | 0.1.1 | no | none | A stop completed. |
| `agentgovern.stop.raised.v1` | 0.1.1 | no | none | A stop was raised. |
| `agentgovern.store-access.v1` | 0.1.0 | yes | none | Someone read protected store content (for example ``rejects inspect --raw``). |
| `agentgovern.systemic-coverage-failure.v1` | 0.1.0 | yes | none | A coverage failure affecting the whole system. |
| `agentgovern.tool-surface-changed.v1` | 0.1.0 | no | none | The set or shape of tools an agent can reach changed. |
| `agentgovern.trigger.rejected.v1` | 0.1.1 | no | none | A stop trigger was rejected. |
| `agentgovern.writeback-failed.v1` | 0.1.0 | no | none | A write-back to the ledger or an external system failed. |
