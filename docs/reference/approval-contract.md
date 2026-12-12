# Approval contract

> **BLUF:** an approval request is one document, `approval-request/1.0`, bound to the exact action. The store keeps it as the record `agentgovern.approval.v1` and answers every read with one `resolution/1.0` document. Trust is computed per field and never declared: a value is `trusted` only when the decision stage, in the same process, vouches for it. The request is checked in a fixed order (shape, redact, size, trust), and a rejected request leaves nothing behind. This page is checked against `src/agentgovern/approve/` and `intake/ask.py`, not against the design. Where they differ, see [Differs from the design](#differs-from-the-design).

Scope: the request, the stored record, the resolution, trust, size and redaction, and the reason code each read returns. The states and the single use of an approval are in [approval states](approval-states.md). Who can answer, and how, is in [channels](channels.md). Config keys are in [configuration.md](configuration.md#approval). Background and reasons: [design/approve.md](../design/approve.md) §5, §6, §9. Requirements: IN-60 to IN-65, IN-81, AP-2, AP-6, AP-7, AP-10 to AP-14.

No JSON Schema file is published for these three documents in 0.1.0. `schemas/` holds the approval event schemas only ([events.md](events.md)). The Python models are `Request`, `ApprovalRecord` and `Resolution` in `approve/contract.py`.

## How a request is made

| Path | Who calls it | What it does |
|---|---|---|
| An `ask` decision | The pipeline, for a policy `ask` that a shadow policy does not let through (IN-60) | Builds the request from the action, the run context and the decision. Fills every trusted field from the decision, so they are `trusted`. The call is denied until a human approves it. |
| Library `ask()` | `agentgovern.ask(action, ctx, expires_in=300)` | Evaluates the action first. A policy `deny` with no request behind it raises no request and returns a deny. Any other outcome finds or raises one request. It never uses an approval. |
| Socket `create` op | A producer on the `ask` phase | Takes a whole `approval-request/1.0` object, without `action_identity`. Nothing in it is trusted. The deadline is clamped. The daemon computes the keyed digest of the `arguments`, builds the identity from it and stores the request with the arguments redacted. A document that carries an `action_identity` is `request_invalid`, naming that field (see below). |

An `ask` that cannot raise a request (a config error, a store or ledger failure) is a deny. Nothing is left half stored.

The same action in the same session is one request while the request is alive (IN-63). Only the call that creates it writes `approval.requested` and publishes the first delivery job, so any number of identical asks give one event and one job. The window is the request's own life: a request matches while `now < expires_at`, in any state except `approved` and already used. After a human deny, a cancel or a flood denial, an identical retry finds that request and asks nobody again.

Before anything is stored, the class is resolved to its tiers, rosters and channels. A class with no enabled channel that can answer is `channel_not_configured`. A class with a tier that has no roster member, or a `critical` class with fewer than 2 distinct roster members, is `config_invalid`. A channel that is configured but down passes: delivery fails later as an event, and the deadline still applies.

How an `ask` picks its class, and how a deadline is clamped, are in [configuration.md](configuration.md#approval) (class mapping and deadlines).

## The request: `approval-request/1.0`

A request has no `trust` field. A producer cannot declare any.

| Field | Type | Required | Notes |
|---|---|---|---|
| `schema` | const `"approval-request/1.0"` | yes | |
| `action_identity` | `sha256:<64 hex>` | set by the daemon | What the approval is bound to. A producer does not send it: the daemon computes it from the keyed digest of the producer's `arguments` and stores it. A `create` that carries the field is refused `request_invalid` on `action_identity`. See [identity](approval-states.md#binding-and-single-use). |
| `tool` | text, 1 or more characters | yes | Request text. |
| `server` | text or `null` | no | Request text. |
| `action` | `{domain, verb}` | yes | From the normalizer. |
| `arguments` | object | yes | Request text. No float: use an integer or a decimal string. |
| `ctx` | run context | yes | Agent, session, run, traceparent. `session_id` and `run_id` of the stored record are copied from it. |
| `environment`, `data_class` | text | yes | |
| `class` | text matching `^[a-z][a-z0-9_-]{0,63}$` | yes | The approval class. |
| `reason_code` | a registered reason code | yes | |
| `matched_rule` | text or `null` | no | The id of the rule that asked. The card shows `[unknown]` when `null`. |
| `policy_ref` | `{version, hash, posture, packs}` or `null` | no | |
| `criticality` | `none`, `low`, `med`, `high`, `critical` | yes | |
| `expires_at` | UTC instant with `Z` or `+00:00` | yes | Local time without an offset is refused. |
| `requested_by` | `{kind, name, version}` | yes | The producer. Shown on the card. |
| `blast_radius` | `{resource, reversibility, affected_estimate, credential_class}` | no | Each member defaults to `unknown`. `reversibility` is `reversible`, `irreversible` or `unknown`. `affected_estimate` is a count or `unknown`. |
| `session_tail` | list of `{title, outcome}` | no | Recent calls of the session, by title. Defaults to `[]`. |
| `alternatives` | list of `domain.verb` | no | Each matches `^[a-z_]+\.[a-z_]+$`. Defaults to `[]`. |
| `decision_ref` | `{ledger_id, seq}` or `null` | no | The ledger record of the `ask` decision, when raised inside the product. |

A missing field is rejected by name. So is an unknown one. `action_identity` is the one field a producer must leave out: a producer holds no store key, so it could only send an unkeyed digest, and a stored unkeyed digest lets someone test guesses at redacted arguments offline (I9).

On the internal path the stage fills the values as follows. The identity is computed from the action. The deadline is the class deadline, or the producer's value clamped to the class floor and ceiling. In `blast_radius`, `reversibility` is `irreversible` when the declared class is `irreversible` or the reason code is `irreversible_action`. Every other member is `unknown`. `session_tail` is the last decisions of the session read from the ledger (`decision.evaluated` and `denied` records), as `domain.verb (tool)` and the outcome. A ledger that cannot be read gives an empty list.

## Intake checks, in order

`validate_request` runs the same four checks for every path:

| # | Check | A failure |
|---|---|---|
| 1 | **Shape.** Strict construction. An unknown field, a wrong type, a float, a non-object or a non-text key. | `request_invalid`, naming the field |
| 2 | **Redact.** Free text a producer supplied goes through the one redactor. Receipts say what was removed and where, never the value. An `alternatives` entry the redactor would change is refused. | `request_invalid`, naming `alternatives.<n>` |
| 3 | **Size.** The canonical JSON of the whole redacted request against `[approval] max_request_bytes` (default 262,144, 256 KiB). | `request_invalid`, naming the largest field and the sizes |
| 4 | **Trust.** Computed per field (below). | n/a |

`request_invalid` is exit 2 `USAGE`. It names the field by its dotted path (`ctx.run_id`, `session_tail.0.title`), or `$` for the whole document. The message never holds the value. A producer-supplied `trust` key is refused with "trust is computed by agentgovern and cannot be supplied". The check has no side effect, so a rejected request leaves no row, no event and no job. A request object is checked again, never trusted because it already is one.

Redaction runs before the size check, so a placeholder is never cut in half. These fields are redacted: `tool`, `server`, `arguments`, `requested_by`, `session_tail`, `matched_rule`, `environment`, `data_class`, `blast_radius.resource`, `blast_radius.credential_class` and `alternatives`. An `alternatives` entry is a `domain.verb` name, so a secret cannot fit one; it still goes through the redactor, and one the redactor would change makes the request `request_invalid` (a placeholder is not a name). The other fields are typed (a registered code, a pattern, a fixed set) and hold no free text.

## Trust

Trust is a fact about where a value came from. Every stored request carries a `trust` map, computed at intake.

| Value | Meaning |
|---|---|
| `trusted` | The decision stage vouched for this exact value, in process. |
| `unverified` | A field the stage could vouch for, but did not. The card shows the word "unverified" beside it. |
| `untrusted` | Free text from the agent, a tool or a producer. Always shown under a fixed label, escaped and capped. |

| Fields | Value |
|---|---|
| `reason_code`, `matched_rule`, `policy_ref`, `criticality`, `class`, `environment`, `data_class`, `alternatives`, `decision_ref` | `trusted` when the request holds exactly what the decision stage vouches for, else `unverified` |
| `blast_radius` | `trusted` when it equals what the stage computed, else `untrusted` |
| `tool`, `server`, `arguments`, `session_tail`, `requested_by` | `untrusted`, always |

The stage vouches through a `TrustSource` built in process from the `Decision` it received. It is never part of a request document and never read from a wire. A value that differs from what the stage vouches for is `unverified`, so a forged field is never trusted. With no source, which is the case for the socket `create` op, every field that could be trusted is `unverified`. No scheme for signed producers is built in 0.1.0.

## The stored record: `agentgovern.approval.v1`

The record holds every field of the request except `schema`, and adds these. It is kept in the store's own database, which is not a published format ([state-layout.md](state-layout.md)).

| Field | Notes |
|---|---|
| `request_id` | `req_<16 hex>`, minted by the store. Not a secret. |
| `state` | `pending`, `approved`, `denied`, `expired`, `cancelled` or `flood_denied`. See [approval states](approval-states.md). |
| `tier` | The current ladder tier, 1 first. |
| `trust` | The map above. |
| `created_at`, `decided_at` | UTC instants. `decided_at` is set at the terminal change. |
| `session_id`, `run_id` | Must equal `ctx.session_id` and `ctx.run_id`. Only the run that raised a request may cancel it. |
| `graph_version` | `1`. |
| `warn_at`, `escalate_at` | Absolute UTC instants of the next warning and the next ladder tier, or `null`. |
| `consumed_at` | Set once, when the approval is used. |
| `tx_pending` | The reservation a prepared answer holds until it commits or aborts. A column, not a state. |
| `quorum` | `{required, of}`, or `null` for the default of any one approver. |
| `answers` | The answer log. Each entry: `principal`, `value` (`approve` or `deny`), `at`, `channel`, `tier`, `claim_id`, `rationale_hash` (a digest of the deny reason, never the text). |
| `resolution` | The `resolution/1.0` document, written at the terminal change. |

`expires_at` cannot change after creation. The store refuses an update of it. The record is read back through the contract's validators on every change, so a stored document that disagrees with its own state or resolution is refused.

## The resolution: `resolution/1.0`

Every reader of a request gets this one document. There is one table for it, in `approve/contract.py`.

| Field | Notes |
|---|---|
| `schema` | const `"resolution/1.0"` |
| `request_id` | `null` only for `unknown`. An id the store does not hold is never echoed. |
| `status` | `approved`, `denied`, `expired`, `cancelled`, `flood_denied`, or the two reads `pending` and `unknown` |
| `outcome` | `allow` only for `approved`, else `deny` |
| `reason_code` | One of the codes below |
| `explanation` | One fixed sentence. No request field, argument or id is ever put in it. |
| `retryable` | Follows the decide refusal table. Every approval code is `false`. |
| `rescope_hint` | One fixed sentence on what to change, or `null` |
| `answered_by` | The principal of a human answer, or `null`. Set only for `allow_approved` and `deny_denied`. For a quorum it is the principal whose answer completed it. Never made up. |
| `action_identity` | Required for any request the store holds |
| `decided_at` | Set exactly when `status` is terminal |

A document whose status and reason code do not belong together is refused when it is built. Exit codes follow the reason code ([exit-codes.md](exit-codes.md)): approved is 0, a resolved request that is not approved is 3, a status read of a pending request is 5.

### Reason codes by read

| Read | Result | `status` | `reason_code` | Exit |
|---|---|---|---|---|
| Any | A human approved | `approved` | `allow_approved` | 0 |
| Any | A human denied | `denied` | `deny_denied` | 3 |
| Any | The answer could not be recorded: a crash between prepared and recorded, or a ledger failure at the commit | `denied` | `crash_recovered` | 3 |
| Any | The deadline passed | `expired` | `human_approval_timeout` | 3 |
| Any | The producer withdrew it | `cancelled` | `request_cancelled` | 3 |
| Any | Flood control denied the ask | `flood_denied` | `flood_throttled` | 3 |
| Status read (`get`, `wait`, `resolve` with `read = status`, the `ask` frame, the CLI) | Still pending | `pending` | `human_approval_required` | 5 |
| Enforcer read (`resolve` with `read = enforcer`, the default) | Still pending, so the call is denied for now | `pending` | `deny_request_pending` | 3 |
| Any | No such request | `unknown` | `deny_request_unknown` | 3 |

The one code a call can end in beyond these is the enforcer's own: [consuming an approval](approval-states.md#binding-and-single-use) can also give `deny_action_identity_mismatch` and `request_not_decisionable`. Code meanings are in [reason-codes.md](reason-codes.md#approve).

The library type `ApprovalResolution` in `sdk.py` has the same fields. For an ask that raised no request (a policy deny, a failure) it has `request_id = None`, `status = denied` and the real cause as `reason_code`. The contract has no status for "refused before a request", so `denied` is the nearest value.

## What a harness does with the answer

| Caller | Behaviour |
|---|---|
| Claude Code guard hook | The first call raises a request and is denied. The refusal tells the model to stop and ask the user to approve `req_...` with `agentgovern pending`, then retry. A retry while pending finds the same request and is denied `deny_request_pending`. A retry after approval finds the approved, unused request and is allowed once (`allow_approved`). A retry after a deny, cancel or flood denial is denied with that reason. A call with other arguments is another identity and another request. |
| Library `ask()` | `request.wait()` polls the store every 0.25 s until the request is terminal or its deadline passes, then returns the resolution. A store that cannot be read is a deny. `request.cancel()` withdraws it. |
| LangGraph guard | Calls `interrupt()` with `{request_id, action_identity, card}`. After a resume it ignores the resume value and reads the stored resolution by request id. It then uses the approval once. `GovernedToolNode` digests the request again where it reaches the tool. |

## The card

One renderer builds the same card for every channel, from the stored record (`approve/card.py`). A card has a header and four blocks.

| Block | Holds |
|---|---|
| Request (header) | id, state, class, `expires`, `time left` |
| Action | tool, server, `domain.verb`, arguments, environment, data class |
| Policy | matched rule, reason code, policy version and hash, criticality, freeze flags (always `[unknown]` before 0.1.1), the answer channel, the limit |
| Blast radius | resource, affected count, reversibility, credential class |
| Session | agent, session, requested by, the last 5 calls, counters and earlier requests (both `[unknown]` in 0.1.0) |
| Answer | the last 8 hex characters of the action identity, `requested by`, the keys, the confirmation prompt |

Rules the renderer keeps:

- Chrome (labels, state, class, deadline, keys, the confirmation prompt, the identity suffix) is built from typed fields. No request text is put in it.
- Request text is escaped, capped and shown inside double quotes under the label `untrusted (from the agent):`. A string is capped at 200 characters and the arguments block at 1,024, counted on the original text, with "+N chars omitted". Control and ANSI characters, line breaks, bidirectional controls, zero-width characters and unassigned code points become visible escapes. A URL has its `://` broken to `[://]`, so no terminal makes it a link.
- A field the request does not carry shows `[unknown]`, never a blank. A field that is trusted only when vouched for, and was not, shows "(unverified)".
- Keys show only when the channel can answer and the request is pending. Text in an argument cannot add one.
- Output is ASCII unless the terminal reports UTF-8. `NO_COLOR` and `--no-color` remove colour. `--plain` prints one fact per line, each with its block as a prefix.

## Differs from the design

| Where | Design | Code |
|---|---|---|
| Redaction (§5.4) | `alternatives` pass through the redactor | They do. An alternative the redactor would change is refused with `request_invalid`, not stored with a placeholder, because the contract limits it to `domain.verb`. `blast_radius.credential_class`, `matched_rule`, `environment` and `data_class` are also redacted, which the design does not list. |
| Producer identity (§9.1) | The identity is the stage's computation from the keyed `args_digest` of the unredacted arguments; a producer-supplied identity is `request_invalid` | The same. A producer sends its `arguments` and no identity. `ApprovalIntake.submit`, which the socket `create` op calls, computes the keyed digest (HMAC under the store key, canonical form, so key order does not matter), builds the identity from it with no declaration digest, stores it, and stores the arguments redacted. A document that carries `action_identity` is refused `request_invalid` naming the field. The producer never sends or sees the keyed form. To use the approval it sends the same `arguments` again in the `consume` frame ([socket protocol](socket-protocol.md#producer-requests-and-consume)). The change is made in `approval-request/1.0` in place: 0.1.0 is unreleased. |
| Schemas (§4) | `approval-request/1.0` and `resolution/1.0` each get a JSON Schema | None is published. |
