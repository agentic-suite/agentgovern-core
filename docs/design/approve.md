# Design — Approve: lifecycle, binding, claims, card, channels, escalation & flood control (0.1.0-M6)

> **Status:** reviewed (WBS item 6.D0, issue #315). Choices the PRDs leave open are numbered **Q1 to Q24** in [§24](#24-open-questions-for-the-owner), with options and a recommendation. **Owner decision 2026-12-10: every recommendation accepted, Q24 = (a)** (§24). Where a section says `(Q<n>)`, read the accepted recommendation. **[CONFIRM]** marks a fact this doc could not check against a file or a run.
>
> **Built (0.1.0-M6, gate 6.D, #344):** M6 is built. This doc stays the design record and is not edited to match the code. What was built is described in [approval contract](../reference/approval-contract.md), [approval states](../reference/approval-states.md), [channels](../reference/channels.md) and [escalation and flood](../reference/escalation-and-flood.md). Where the code differs from this doc, the reference page lists the difference at its end and the code is right. Requirement to test: [PRD 11](../prd/11-traceability.md#requirement-to-test-010-m6).
>
> **BLUF:** an `ask` decision becomes one approval request bound to the exact action. The request lives in a durable store and moves through one versioned state graph with five terminal states. A human answers through the one answer pipeline: channel authenticity, claim, binding, state and deadline, principal, commit. Only the commit step changes approval state, and it commits together with its ledger record. The deadline is an absolute persisted instant, and expiry is a deny on every path. One renderer builds the same four-block card for every channel, and everything an agent or tool supplied is escaped, capped and labelled. In 0.1.0 the only channel that can answer is the terminal. Escalation changes who is asked, never the outcome or the deadline. A flood becomes one event and one digest. The store decides; the job bus only moves work.
>
> This doc refines [PRD 05](../prd/05-features.md) §1.6, §1.8, §3.1 to §3.4 (IN-60 to IN-65, IN-81, AP-1 to AP-8, AP-10 to AP-14, AP-20 to AP-27, AP-40, AP-42 to AP-44, AP-79, AP-81, AP-95), [PRD 14](../prd/14-data-model.md) §4 and §12, [PRD 15](../prd/15-interface-contracts.md) §3 to §5, [PRD 23](../prd/23-approver-identity-and-authority.md), [PRD 06](../prd/06-security-baseline.md) §4, [PRD 10](../prd/10-decisions.md) D-8, D-21, D-51, D-52, [PRD 08](../prd/08-risks.md) K18 to K21 and [PRD 19](../prd/19-cli-exit-codes-errors-config.md). It means not to contradict them. Where they disagree with each other or with the WBS, the conflict is named and put to the owner (Q2, Q11). [Base](base.md) (M0), [ledger](ledger.md) (M1), [intake](intake.md) (M2) and [decide](decide.md) (M3) are the baseline. What they built is reused here, never copied (I10). The decision-controls doc ([M4](decision-controls.md)) is the precedent for how owner decisions are recorded.
>
> **Intake Q24** (owner, 2026-12-03) is the intake doc's question 24: Claude Code is not run live in 0.1.0. The WBS calls it "design Q24". It is cited here as "intake Q24" so it is not confused with a question in this doc.

## 1. Scope

| In M6 (this doc) | Not in M6 |
|---|---|
| Request contract `approval-request/1.0` and its intake rules (6.1 to 6.4) | Intake paths `ask --exec`, `ask --file`, loopback HTTP `POST /v1/requests` and the spool directory (IN-60, 0.1.1) |
| Resolution contract `resolution/1.0` (6.9) | `agentgovern checkpoint` and CI wait (AP-45, 0.1.1) |
| Store contract, SQLite driver, conformance (6.5) | Signed webhook and signed callback (AP-40, 0.1.1); desktop notification (AP-40, 0.2.0); IDE panel (AP-98, 0.2.0) |
| One state graph with `pending`, `approved`, `denied`, `expired`, `cancelled`, `flood_denied` (6.6) | `needs_changes`, `approved_constrained`, `approved_edited`, review loop (PRD 05 §3.5) |
| Binding to the exact action, single use (6.7) | Step-up, provenance tiers T2 to T5, rejection `insufficient_provenance` (AP-28 to AP-30) |
| Scheduler, deadlines, warning, recovery (6.8) | Export, decision story, reports, `reload`, `serve --install`, backup (AP-70 to AP-78, 0.1.1) |
| Card renderer and untrusted-content rules (6.10, 6.11) | Calendars, quiet hours, grants, standing rules, routing at scale (PRD 05 §3.7) |
| Claims, answer pipeline, first answer wins, roster (6.12 to 6.14) | Approver study (AP-80, 0.2.0); `approvers init` (AP-82, 0.1.1) |
| Anti-bypass rules (6.15) | Single-principal shape and the scenario catalogue (M7: 7.10, 7.13) |
| Channel contract, assurance table, terminal channel, `pending` (6.16, 6.17) | |
| Escalation ladder, flood control (6.21, 6.22) | |
| Delivery and job bus (6.23) | |
| Verification leg (6.24) | |

The WBS has no items 6.18 to 6.20. This doc does not invent them. M6 builds the approval stage in the daemon and in library mode. It does not build credentials or stop (0.1.1).

### 1.1 Where each 6.D0 topic is answered

| Topic in the 6.D0 "What" | Section |
|---|---|
| Request contract `approval-request/1.0` | §5 |
| `resolution/1.0` | §6 |
| State graph | §7 |
| Store contract and SQLite driver | §8 |
| Binding | §9 |
| Scheduler | §10 |
| Card renderer and untrusted-content rules | §11 |
| Claim format and answer pipeline | §12 |
| Anti-bypass and confused-deputy rules (6.15) | §13 |
| Channel contract and assurance table | §14 |
| Escalation ladder | §15 |
| Flood buckets | §16 |
| Job bus | §17 |
| Verification leg (6.24) | §18 |

### 1.2 Where each requirement and work item is answered

| Requirement | Work item | Section |
|---|---|---|
| IN-60 (0.1.0 part: `ask` decisions) | 6.2 | §5.6 |
| IN-61, IN-64 | 6.1 | §5.1 to §5.4 |
| IN-62 | 6.3 | §5.5 |
| IN-63, IN-65 | 6.4 | §5.7 |
| AP-1, AP-8 | 6.5, 6.6 | §7, §8 |
| AP-2 | 6.7 | §9 |
| AP-3, AP-4, AP-5 | 6.8 | §10 |
| AP-6, AP-7 | 6.9 | §6 |
| AP-10, AP-11, AP-14 | 6.10 | §11.1 to §11.3 |
| AP-12, AP-13 | 6.11 | §11.4 |
| AP-22 | 6.12 | §12.1, §12.2 |
| AP-20, AP-21 | 6.13 | §12.3 |
| AP-23, AP-24 | 6.14 | §12.4 to §12.6 |
| AP-25, AP-26 | 6.15 | §13 |
| AP-27 | 6.16 | §14.2 |
| AP-40 | 6.17 | §14.3 |
| AP-42 | 6.21 | §15 |
| AP-43 | 6.22 | §16 |
| AP-44, AP-95 | 6.23 | §17 |
| IN-81 | 6.24 | §18 |
| AP-79, AP-81 | M7 (7.10, 7.13) | §22.4 names what M6 hands to M7 |

## 2. What exists today (read from the code)

Every row below was read in the named file for this doc.

| Fact | Where |
|---|---|
| `Outcome` has `ASK`. `Decision.ask_id: str \| None = None` exists and is unused. `Criticality` is `none, low, med, high, critical`. | `decision.py` |
| `Action.args_digest` matches `^(sha256\|hmac-sha256):[0-9a-f]{64}$`. Inside `keyed_args_digest(key)` it is `hmac-sha256` under the store-local key (intake Q23). `Action.build` digests the raw arguments and stores only the redacted copy. `Resource` has `tool`, `server`, `target`, `environment`, `data_class`, `attributes`. | `action.py` |
| `RunContext` has `run_id` (ULID), `session_id`, `agent_id`, `parent_run_id`, `harness`, `project`, `labels`, `traceparent`. `new_ulid(now_ms, rng)` defaults to `secrets.SystemRandom()`. | `context.py` |
| `canonical_bytes`, `digest` and `bytes_digest` are the only hashed serialisation. A float is rejected. `sorted_json` is for output that is never hashed. | `canonical.py` |
| `Clock`, `SystemClock`, `FakeClock`; `TimeGuard` (wall-time high-water mark, persisted); `Deadline` (`at`, `expired()`, `to_iso()`, `from_iso()`); `ExpiryLatch` ("Callers that must never revive an expired item (M6 state machines) wrap the deadline in a latch"). This is the only module that reads the wall clock. | `clock.py` |
| `config.py` already has `Approval` with `class_` (`dict[str, ApprovalClass]`, `ApprovalClass(ttl, warning_s=60)`, defaults `irreversible` 300, `external-send` 900, `bulk` 1800) and `flood` (`Flood(burst=20, per_minute=10, window_s=30)`). Sections are `extra="forbid"`: an unknown key is an error. There is no floor, ceiling, roster, channel, ladder or bus key. `policy_required_signers(user_dir, env)` reads only defaults, the user config and the environment, never the project layer (M4 decision C9). | `config.py` |
| The Approve reason codes `human_approval_required`, `human_approval_timeout`, `allow_approved`, `deny_denied`, `deny_request_unknown`, `deny_request_pending`, `deny_action_identity_mismatch`, `flood_throttled`, `request_not_decisionable`, `stale_reconfirm_required`, `insufficient_provenance`, `self_review`, `off_roster`, `bad_signature`, `used_claim`, `revoked_claim`, `late` are registered. `AgentgovernError(reason_code, what=, now=, next_step=)` takes a registered code. | `errors.py` |
| The event types `approval.requested`, `.delivered`, `.delivery-failed`, `.warned`, `.escalated`, `.decided`, `.expired`, `.cancelled`, `.flood`, `.claimed`, `.assigned`, `.handoff`, `.needs-changes` and `illegal-transition-rejected` are registered with **empty open payloads** (`additionalProperties: true`). `approval.decided` and `approval.expired` derive from `DecisionRecord` (`record_phase`, `enforced_by`). No `late-answer` type and no rejected-answer type is registered. | `record/events/definitions_flow.py`, `phase.py`, `schemas/agentgovern.approval.*.v1.json` |
| `ledger.transaction(participant, key)` is the atomic append with an external participant. The participant protocol is `prepare(tx_id, ...)`, `finalize(tx_id)`, `abort(tx_id)`, `pending()`. The **last** record is the commit marker. One transaction may be open per ledger. `recover_transactions` finalises a pending change whose key is in the ledger and aborts any other. Both built sinks claim `atomic_issue=True`. The module docstring names "approval commit (M6)" as a user. | `record/ledger/transaction.py`, `jsonl.py`, `sqlite.py` |
| The approval seam in the pipeline is `Pipeline._decide`: an `ask` that a shadow policy does not let through is replaced by `unapproved(decision)`, a deny with `human_approval_required` (or the failure code when `on_error = ask` made it). | `intake/pipeline.py` |
| `sdk.ask()` mints `request_id` as a keyed digest of `["sdk.request", session_id, action.id, args_digest]` and returns an `ApprovalRequest` whose `ApprovalResolution` is `outcome` + `reason_code`, always a deny. `wait()` returns it. | `sdk.py` |
| The LangGraph wrapper mints `request_id` as a keyed digest of `["langgraph.request", session_id, namespace, action.id, args_digest]`, calls `interrupt({"agentgovern": {"request_id", "action_digest", "card"}})`, and on resume reads `rec.resolution(request_id)`. `_action_digest` hashes `{id, action[domain, verb], tool, args_digest}`. `Resolution` is `outcome` + `action_digest`. `LedgerRecorder.resolution` finds nothing until M6. | `intake/langgraph/adapter.py`, `recorder.py` |
| M2 carried two items to M6 (2.CR M2-CR-LG-6, M2-CR-LG-11): add the session and the declaration digest to the approval binding, and either re-digest after a builder's inner `wrap_tool_call` or document it as a limit. | `docs/design/intake.md` §16.5 |
| The socket accepts a connection only when the peer uid equals the server uid (`peer_uid`, `SO_PEERCRED` on Linux, `LOCAL_PEERCRED` on macOS). `PHASES` already contains `ask`. The intake service answers only `pre`, `post`, `event`. `docs/reference/socket-protocol.md` says `ask` "is not answered in 0.1.0". | `service/socket.py`, `intake/server.py` |
| Guard hooks have a 100 ms daemon reply deadline and a 5 s settings backstop. A hook never prints an allow. Claude Code `ask` is answered as a deny and never mapped to the harness's own `ask` prompt (intake Q2). | `docs/design/intake.md` §6.2, §6.4, `intake/hookclient.py` |
| The CLI registry already lists `ask`, `approve`, `deny`, `pending`, `checkpoint`, `grant list`, `grant revoke`, `approvers init`, `train`, `conformance approvals` and `channels` with no handler. `Command.__post_init__` raises when `yes=True` is set outside the Setup group or a destructive Record command. | `cli.py` |
| `STORE_DIRS` contains `approvals` and `secrets`. The hook spool lives in `spool/hook/`. SQLite files in this repo are created `0600`, WAL, sidecars checked (`registry.py`, `record/ledger/sqlite.py`). The store-local digest key is `secrets/local-digest.key` (`dedup.LOCAL_KEY_NAME`, `keyed_digest`). | `layout.py`, `registry.py`, `record/ledger/dedup.py` |
| The compatibility table's `fixture-verified` label comes from `tests/results/conformance/<adapter>.json`, which holds a single `{"passed": bool}` for the whole adapter. A `live-verified` cell comes from a run record in `tests/results/live/` whose `stages` list names the stage. `NO_LIVE` rejects a live record for Claude Code. Both adapter manifests list `approve:not-built` as a known gap. | `intake/compat.py`, `testing/conformance/runner.py`, `intake/claude_code/adapter.py`, `intake/langgraph/adapter.py` |
| The LangGraph range workflow writes one run record per leg with `scripts/live_record.py emit`. | `.github/workflows/langgraph-range.yml`, `scripts/live_record.py` |
| Session state in 0.1.0 is the registry `status` and whether the run is a subagent. There is no freeze, no blast-radius source and no session counter. | `decide/session.py` |

## 3. Module layout

New code is under `src/agentgovern/approve/` (PRD 02 §4). Names follow the WBS Deliverable column. Edits to existing files are additive and listed in §3.2.

### 3.1 Modules

| Module | Ticket | Holds |
|---|---|---|
| `approve/contract.py` | 6.1, 6.3, 6.9 | `approval-request/1.0` and `resolution/1.0` models, trust computation, size and field validation |
| `approve/intake.py` | 6.2, 6.4 | `raise_request`, identity lookup, routing check, flood hook point |
| `approve/store/` (`__init__.py`, `sqlite.py`) | 6.5 | `ApprovalStore` protocol, capability flags, load-time check, the SQLite driver |
| `approve/lifecycle.py` | 6.6, 6.7 | The state graph, `transition()`, binding check, single-use consumption |
| `approve/scheduler.py` | 6.8 | Deadlines, floor and ceiling, warning, timers, recovery |
| `approve/card.py` | 6.10, 6.11 | `Card`, the one renderer, untrusted-content rules |
| `approve/claims.py` | 6.12 | Claim issue, verify, consume, revoke |
| `approve/answer.py` | 6.13, 6.14 | The six-step pipeline, first answer wins, roster, self-review, quorum |
| `approve/guard.py` | 6.15 | Confused-deputy defences and the typed confirmation |
| `approve/channels/` (`base.py`, `terminal.py`) | 6.16, 6.17 | `Channel` protocol, assurance table, terminal channel, `pending` |
| `approve/escalation.py` | 6.21 | Ladder, tier moves |
| `approve/flood.py` | 6.22 | Buckets, trip, digest |
| `approve/bus/` (`inproc.py`, `spool.py`) | 6.23 | `Bus` protocol, two drivers, job handlers, delivery |
| `testing/conformance/approvals.py` | 6.5, 6.23 | Store and bus conformance suites behind `agentgovern conformance approvals` |

### 3.2 Existing files M6 touches

| File | Change | Why |
|---|---|---|
| `intake/pipeline.py` (`_decide`) | Replace `unapproved(decision)` with a call to `approve.intake.raise_request`; set `Decision.ask_id`; record the decision with the request id | §5.6 |
| `sdk.py` | `ask()` and `ApprovalRequest` call the approval stage; `request_id` is no longer computed here | §6.3 |
| `intake/langgraph/adapter.py`, `recorder.py` | `request_id` comes from `create_or_get_by_identity`; `Resolution` becomes the `resolution/1.0` read; binding gains the fields chosen in Q4 | §9, M2-CR-LG-6, M2-CR-LG-11 |
| `service/socket.py`, `intake/server.py`, `docs/reference/socket-protocol.md` | Answer the `ask` phase | §14.4 |
| `config.py` | Additive keys under `[approval]`, `[channels.<name>]`, `[bus]` | §20.3 (Q7, Q8) |
| `errors.py`, `record/events/definitions_flow.py`, `schemas/` | New reason codes and event types | §20.1, §20.2 (Q19) |
| `cli.py` | Handlers for `ask`, `approve`, `deny`, `pending`, `channels`, `conformance approvals` | §14.3, §13 |
| `intake/compat.py`, `testing/conformance/runner.py`, both adapter manifests, `scripts/live_record.py`, `.github/workflows/langgraph-range.yml` | Stage-aware evidence for the approve column | §18 |
| `doctor.py` | Channel reachability per class and ladder preview checks | §15.4 (K21) |

## 4. Names and identifiers

- **Request id:** `req_<16 hex>`, minted by agentgovern (PRD 14 §4). The id is not a secret. The store mints it when it creates the request. Callers stop computing their own ids (§2: `sdk.py`, LangGraph adapter).
- **Claim id:** `cl_<12 hex>` (PRD 14 §4). The claim secret is separate (§12.1).
- **"tier" means two things in the PRDs.** PRD 14 §4 says `class, tier` is "Action class (drives deadlines, roster, ladder); current escalation tier". PRD 23 §2 uses tiers T1 to T5 for the assurance of an answer. This doc says **ladder tier** (an integer, 1 first) for the first and **assurance tier** (`T1`) for the second. A claim and an answer carry the ladder tier. An answer also records the assurance tier of its channel (PRD 23 §4: "`principal`, `channel`, `tier`, `claim_id`, `at`, `value`, `rationale_hash`, constraints and edits applied, `self_review` status, and the roster and policy versions in force"). In 0.1.0 the only assurance tier is `T1` (terminal).
- **Action class** is the approval class that drives deadline, roster and ladder (PRD 14 §4). It is not the declared tool class (`read`, `write`, `external_send`, `irreversible`, `money`, in `decide/context.py` `ACTION_CLASSES`). How a decision maps to an approval class is Q1.
- **Action identity:** `sha256:<64 hex>`. PRD 14 §4 writes "sha256 over `(tool, server, args_digest, run_id)`". AP-2 writes "(tool, action, canonical arguments, compared by the keyed `args_digest`...)". M2 carried two more fields (session, declaration digest). The exact field list is Q4. §9 holds for every option.
- **Schema names.** The producer-facing contracts are `approval-request/1.0` and `resolution/1.0` (PRD 15 §5). The stored record is `agentgovern.approval.v1` (PRD 14 §4), which embeds the request fields and adds `state`, `trust`, `answers[]` and the timers. Both get a JSON Schema under `schemas/`. How `schemas.py` publishes a `<name>/1.0` id next to its bare `agentgovern.<x>.v<N>` ids **[CONFIRM]**: `schemas.py` keys on each model's `SCHEMA_ID`, and the committed files are all `agentgovern.*`.

## 5. Request contract `approval-request/1.0` (6.1 to 6.4)

> **IN-61** Request contract: `action_identity`, tool, action, arguments (redacted at intake), agent, session, environment, data class, class, reason code, policy reference, criticality, `expires_at`, `requested_by`, blast radius, session tail, alternatives, traceparent. A request without `action_identity` or `expires_at` is rejected.

### 5.1 Fields

| Field | Type | Required | Source in 0.1.0 | Trust |
|---|---|---|---|---|
| `schema` | const `"approval-request/1.0"` | yes | the stage | n/a |
| `action_identity` | `sha256:<64 hex>` | **yes** | computed by the stage from the Action (§9) | computed |
| `tool`, `server?` | text | yes, no | `Action.resource` | untrusted text |
| `action` | `{domain, verb}` | yes | `Action.action` | from the normalizer, not the agent |
| `arguments` | object, **redacted** | yes | `Action.arguments` (already redacted by `Action.build`) | untrusted |
| `ctx` (agent, session, run, traceparent) | `RunContext` | yes | the caller's context. IN-61's "agent", "session" and "traceparent" are read from it. There is no second session type (base §5.3). | agent id and session from the pipeline |
| `environment`, `data_class` | text | yes | `Action.resource` | trusted only when set by the decision stage (§5.5) |
| `class` | text | yes | Q1 | trusted only from the decision stage |
| `reason_code`, `policy_ref`, `criticality` | text, `PolicyRef`, enum | yes | `Decision` | trusted only from the decision stage |
| `expires_at` | aware UTC instant | **yes** | the class deadline or a producer value, clamped (§10.2, Q3) | n/a |
| `requested_by` | `{kind, name, version}` | yes | the `Producer` shape of `action.py` | shown on the card (AP-13) |
| `blast_radius` | `{resource, reversibility, affected_estimate, credential_class}` | yes, each member may be `unknown` | Q13 | untrusted unless from the decision stage |
| `session_tail` | list of `{title, outcome}` | yes, may be empty | Q13 | untrusted text |
| `alternatives` | list of `domain.verb` | yes, may be empty | `Decision.permitted_alternatives` | trusted (decision stage) |
| `decision_ref` | `{ledger_id, seq}` or null | no | the `ask` decision's `ledger_ref`, when raised internally | trusted |

PRD 14 §4 also lists `quorum`, `grant_ref`, `freshness`, `answers[]`, `state`, `tier`, `warn_at`, `escalate_at`. They belong to the stored record (§8.3), not to what a producer submits. `grant_ref` and `freshness` are not used in 0.1.0 (grants and stale checks are PRD 05 §3.5 and §3.7).

### 5.2 Stored record, additive fields

PRD 15 §6: "Contracts are additive within a major version." The stored record `agentgovern.approval.v1` adds these to PRD 14 §4, because the mechanisms below need them: `created_at`, `session_id`, `run_id`, `graph_version` (§7), `consumed_at` (§9.2), `decided_at`, `resolution` (the `resolution/1.0` document, written at the terminal transition), `tx_pending` (§8.4). They are additions, not changes.

### 5.3 Validation (IN-64)

> **IN-64** Malformed or oversized requests (default 256 KiB) are rejected with a diagnostic naming the field; nothing partial is stored.

- **Strict at intake.** A submitted request is built with normal `Model(...)` construction, which is strict: an unknown field is a `ValidationError` (`_model.py`). Stored records are read with `model_validate`, which keeps unknown fields. A rejection names the field path from the validation error.
- **Size.** The cap is on the canonical JSON of the whole request, default 262,144 bytes. A new key `[approval] max_request_bytes` carries it. `[capture] max_record_bytes` has the same default but is a different limit (a ledger record), so it is not reused. An oversize rejection names the largest field.
- **Order.** Validate shape, then redact free text, then size, then compute trust, then identity lookup (redaction before size, §5.4). The request is inserted in one store transaction, so a rejection leaves nothing behind. The test is a fuzz over truncated and mutated requests: after every rejection the store row count and event count are unchanged.
- **Reason code.** `request_invalid` (proposed, Q19), exit `USAGE` (2). The error follows the three-sentence rule of `AgentgovernError`.

### 5.4 Redaction (I9)

`arguments` arrive redacted from `Action.build`. Every other free-text field a producer supplies (`session_tail` titles, `blast_radius.resource`, `requested_by.name`, `alternatives`) passes through the one redactor (`redact.DEFAULT.value`) before the request is stored or rendered. Redaction runs before the size check counts bytes, so a redaction placeholder is never cut in half (the same order as intake §5). The scanner over the store, channels and ledger (PRD 25: "Secrets exfiltrated through the approval request itself": "Redaction at intake with receipts; scanner over store, channels and ledger") is exercised by the canary test (§22).

### 5.5 Trusted fields (IN-62, 6.3)

> **IN-62** Trusted fields (reason code, policy reference, criticality, class, environment, data class) are trusted only when set by the product's own decision stage or a signed producer; otherwise they render "unverified". A producer cannot declare itself trusted.

- `trust` per field is `trusted · unverified · untrusted` and is **computed, never declared** (PRD 14 §4). A producer-supplied `trust` key is a validation error.
- A field is `trusted` only when the stage fills it from a `Decision` it received in process from the decision stage (§5.6). A field a caller supplied is `unverified`. Free text from the agent or a tool is `untrusted`.
- **Signed producers.** No PRD defines a signed-producer scheme, and no WBS item builds one. In 0.1.0 every producer other than the in-process decision stage is therefore unverified, and its trusted fields render "unverified". The scheme itself comes with the intake paths of 0.1.1. This holds for every answer to Q6.
- The forged-fields test (6.3) submits a request through the library `ask` path with every trusted field set to a forged value. The stored `trust` must be `unverified` for each and the card must show the word "unverified" beside it.

### 5.6 Intake from the decision stage (6.2, IN-60)

> **IN-60** ... an `ask` decision inside the product ...

`Pipeline._decide` is the one seam (§2). In M6 it does this for an `ask` that a shadow policy does not let through:

1. Build the request from the `Action`, the `RunContext` and the `Decision`. Class and deadline follow §10.
2. Call `create_or_get_by_identity` (§5.7). The result is a handle: `request_id`, `state`, and the `resolution` when already terminal.
3. Set `Decision.ask_id` to the request id and record the decision with that id (`request_id` is already a field of the decision record, `pipeline._lib_decision_record`).
4. Hand the handle to the adapter. What the adapter does next is per harness (§5.8).

A shadow `ask` that is let through raises no request: it runs, as M4 decided (C3), and stays an `ask` in the record. An `ask` made by `on_error = ask` (a failure code) raises a request like any other and keeps its failure code as `reason_code` (decide Q18).

### 5.7 Idempotent intake and routing check (6.4, IN-63, IN-65)

> **IN-63** Idempotent: the same `action_identity` and session inside the dedup window return the same request id with no new notification.
>
> **IN-65** A request whose class routes to no enabled channel is a config error, rejected at intake. A configured channel that is down still accepts the request; the deadline still applies.

- `create_or_get_by_identity` is atomic: it looks up `(action_identity, session_id)` and inserts if absent, in one transaction. The retry fixture: two concurrent identical asks give one request and one `approval.requested` event and one delivery job.
- What the "dedup window" is, and which states match inside it, is Q22.
- **Routing check.** Before the insert, the stage resolves the class to its channels. No enabled channel that can answer is a config error: `AgentgovernError("channel_not_configured", ...)` (proposed, Q19), exit `USAGE` (2), nothing stored. A channel that is configured but down passes the check. Delivery fails later as an event (§17), and the deadline still applies. In 0.1.0 only the terminal channel can answer, so the check passes when `terminal` is enabled for the class.
- The check reads rosters and channels from the configuration layers chosen in Q7.

### 5.8 What each harness does with the handle

| Caller | Behaviour |
|---|---|
| Library `ask()` and `request.wait()` | Wait on the store until terminal or the deadline, then return `resolution/1.0` (§6). Library mode opens the store only when no daemon holds the ledger lock. Otherwise it sends frames to the daemon (intake §13.3, Q14 there). |
| LangGraph guard | `interrupt` with `{request_id, action_identity, card}`. On resume the value is not read. The wrapper reads the stored resolution by `request_id`, checks the identity, and consumes the approval (§9.2). A resume value that claims "approved" is never trusted (intake §16.2). |
| Claude Code guard hook | The hook has a 100 ms reply deadline and never prints an allow (intake §6.2, §6.4). How a request that needs minutes of human time works inside that is **Q5**. |

## 6. Resolution contract `resolution/1.0` (6.9)

> **AP-6** Resolution returned to the enforcer: `status`, `reason_code`, `explanation`, `retryable`, `rescope_hint`, `answered_by`, `action_identity`. Expiry gives `deny`, `human_approval_timeout`, `retryable=false` and a rescope hint.
>
> **AP-7** Cancellation (producer withdraws, CI job is cancelled) gives `cancelled`, never an orphaned pending request.

### 6.1 Fields

| Field | Notes |
|---|---|
| `schema` | const `"resolution/1.0"` |
| `request_id` | additive |
| `status` | `approved · denied · expired · cancelled · flood_denied`. A non-terminal read returns `pending`, and a read of an id the store does not have returns `unknown` (with `deny_request_unknown`, §6.2); for both, no other field is trusted as a decision. |
| `outcome` | `allow` only for `approved`, else `deny`. Additive. It keeps today's `ApprovalResolution.outcome` and `Resolution.outcome` working. |
| `reason_code` | registered code, §6.2 |
| `explanation` | one templated sentence, no argument text |
| `retryable` | bool |
| `rescope_hint` | one sentence on what to change. Never argument text. |
| `answered_by` | principal of the answer, or `null` when no person answered. Never a made-up name (I3). |
| `action_identity` | the identity of the request |
| `decided_at` | additive; an absolute UTC instant |

### 6.2 Terminal state to resolution

| `status` | `outcome` | `reason_code` | `retryable` | exit (PRD 19) |
|---|---|---|---|---|
| `approved` | allow | `allow_approved` | n/a | 0 |
| `denied` | deny | `deny_denied` | false | 3 |
| `expired` | deny | `human_approval_timeout` | **false** (AP-6) | 3 |
| `cancelled` | deny | `request_cancelled` (proposed, Q19) | false | 3 |
| `flood_denied` | deny | `flood_throttled` | false | 3 |
| `denied` after a crash or a ledger failure between decided and recorded (§8.4) | deny | `crash_recovered` (proposed, Q19) | false | 3 |

`retryable` comes from the one table `decide.refusal.RETRYABLE` (decide §15.2). It holds six codes (`rate_limited`, `engine_unavailable`, `evaluation_timeout`, `session_store_unavailable`, `daemon_unreachable`, `daemon_timeout`), and none is an approve code, so every row above is `false`. That agrees with AP-6 for expiry. Adding an approve code to that table would be a decide-stage change and is not proposed.

PRD 19 §2: "Approve (`checkpoint`, `ask --exec`): approved 0; denied, expired, flood-denied, cancelled 3; service unreachable, no TTY for a required confirmation 4; still pending 5." Two reads of a pending request, two registered codes. A status read (`wait` timing out its poll, the CLI) returns `human_approval_required` (exit 5, PENDING). An enforcer resolving a request that is still pending gets a deny with `deny_request_pending` ("The approval request is still pending"), and one resolving an id the store does not have gets `deny_request_unknown`. Both codes are already registered. Every non-approved status is a deny to the enforcer.

### 6.3 Library surface

PRD 15 §1: `request = agentgovern.ask(action, ctx, expires_in=300)  # -> ApprovalRequest` and `result = await request.wait()  # -> Resolution (timeout = deny)`. M6 keeps both names. `sdk.ApprovalRequest` keeps `request_id` and `wait()`, gains `cancel()` (AP-7), and `wait()` returns `resolution/1.0`. `ApprovalResolution(outcome, reason_code)` stays readable: its fields are a subset. `expires_in` stays a positive int and is clamped (§10.2). What `ask()` does for an action policy would allow or deny is Q6.

## 7. State graph (6.6)

> **AP-1** States: `pending → approved | denied | expired | cancelled | flood_denied` (terminal), plus `needs_changes` (§3.5). `delivered`, `warned`, `escalated` are events, not states. One versioned state graph; any other transition is rejected and recorded. Terminal is terminal.

### 7.1 Graph, version 1

```
            ┌──────────► approved        (answer commit; quorum met)
            ├──────────► denied          (answer commit: a deny)
 pending ───┼──────────► expired         (scheduler: now >= expires_at)
            ├──────────► cancelled       (producer withdraws; §7.4)
            └──────────► flood_denied    (flood control, in the creating transaction)
```

- `pending` is the only entry and the only state with outgoing edges. Five edges, nothing else. `needs_changes`, `approved_constrained` and `approved_edited` are PRD 14 states that no 0.1.0 requirement produces; they are absent from graph version 1 and a later version adds them.
- `GRAPH_VERSION = 1` is stored on each request (`graph_version`) and written into every transition event, so a later graph version is distinguishable in the record.
- **One function changes state:** `lifecycle.transition(store, request_id, edge, ...)`. It reads the edge table, calls `store.cas_status(request_id, expect="pending", new=<state>)`, and returns whether this call won. No other code calls `cas_status`.
- **A request is created `pending` and, when flood control trips, moved to `flood_denied` inside the same store transaction** (§16). It is never visible as `pending` afterwards, and the graph keeps one entry state.

### 7.2 Illegal transitions

Any `(from, edge)` pair not in the table above is illegal. That includes every edge out of a terminal state, `pending → pending`, and every edge to a state the graph does not have.

- An illegal request returns `False`, changes nothing, and writes an `agentgovern.illegal-transition-rejected.v1` event with `request_id`, `from`, `edge`, `graph_version` and the caller. The event type is already registered.
- **An answer to a request that is no longer pending is not an illegal transition.** It is stopped at pipeline step 4 as a `late-answer` observation (§12.3). The `illegal-transition-rejected` event is for code that asks the state machine for an edge it does not have, which is what the fuzz drives.
- A job redelivered against a resolved request is a logged no-op, not an illegal transition (§17.3). The consumer reads the state first.

### 7.3 Terminal is terminal; timeout is deny on every path

- Terminal states have no edges. A resolved request is never changed (PRD 12 §5: "no resolved decision is ever changed").
- **Every state that is not `approved` is a deny to the enforcer** (§6.2). `approved` is reached by exactly one route: the answer commit (§12.3 step 6).
- **Expiry is sticky** (base §9). The scheduler wraps each deadline in an `ExpiryLatch`. A forward clock jump cannot revive an expired request because terminal has no edges. A backward jump cannot extend one because `TimeGuard.now()` is `max(clock.now(), high_water)` (§10.4).
- **Deny-direction transitions never wait on the ledger.** `expired`, `cancelled`, `flood_denied`, a human `denied` and the crash-recovery deny must hold even when a ledger append fails (PRD 06 §1: "Recording failure never changes a decision; it raises a visible gap and flips health to `degraded`"). The store CAS happens; the record is retried through the job bus; the gap is visible. **Allow-direction needs the ledger:** `approved` is reached only through a ledger transaction (§8.4), because an approval that cannot be recorded cannot be proved (I8, PRD 14 §12 invariant 3). If the ledger is down, an answer fails closed: the transaction aborts and the request resolves `denied` with `crash_recovered` (§8.4).

### 7.4 Quorum (D-51)

> **D-51** An approval needs any one roster member by default; `critical`-tier classes need 2 distinct approvers

- With the default (any one), the first valid approve commits `approved`, and the first valid deny commits `denied`.
- With a quorum of 2, a first approve is recorded in `answers[]` and the request **stays `pending`**: there is no "half approved" state in graph version 1. The second approve from a **different** principal commits `approved`. Any valid deny commits `denied` at once (a deny cannot be out-voted). An unmet quorum at the deadline is `expired`.
- Which classes need 2, and how that fits a single-principal store (AP-79) and AP-30 (dual control, 0.2.0), is **Q2**.

### 7.5 Cancellation

AP-7 gives `cancelled` for "producer withdraws, CI job is cancelled". In 0.1.0 `request.cancel()` and the socket op `cancel` (§14.4) are the withdrawals. A cancel by anything but the producer that raised the request is refused (the `ctx.run_id` must match). The CI case is `checkpoint` (0.1.1). Whether a run or session end also cancels its pending requests is **Q23**.

## 8. Store contract and SQLite driver (6.5)

### 8.1 Protocol

PRD 15 §3, as written:

```python
class ApprovalStore(Protocol):                                    # the only way the approval stage touches state
    capabilities: frozenset[str]                                  # single_writer, multi_writer, cluster_safe
    def create_or_get_by_identity(self, req: Request) -> Request: ...   # idempotent within the dedup window
    def cas_status(self, request_id: str, expect: str, new: str) -> bool: ...  # first answer wins
    def issue_claim(self, request_id: str, channel: str, tier: int) -> Claim: ...
    def consume_claim(self, claim_id: str, secret: bytes) -> ClaimResult: ...  # atomic, single use
    def list_pending(self) -> list[Request]: ...
    def append_event(self, event: Event) -> int: ...              # monotonic, gapless seq
    def export_session(self, session_id: str) -> Iterator[Event]: ...
```

M6 keeps these seven names and signatures. Refinements, all additive (PRD 15 §6):

| Addition | Why |
|---|---|
| `check_claim(claim_id, secret) -> ClaimResult` (read only) | AP-21: "Steps 1–5 only verify; step 6 is the only write." `consume_claim` is a write, so step 2 needs a read-only twin. |
| `revoke_claims(request_id, *, tier=None)` | Escalation revokes the earlier tier's claims (AP-22, AP-42). |
| `get(request_id)` | The resolution read and the scheduler. Applies lazy expiry (§10.3). |
| `consume(request_id, action_identity) -> bool` | Single use (§9.2): one atomic update that sets `consumed_at` only when the state is `approved`, `consumed_at` is null, the identity matches and `now < expires_at`. |
| `due(now)` | The scheduler lists requests whose warning, escalation or expiry instant has passed (§10). |
| The participant protocol of `transaction.py`: `prepare`, `finalize`, `abort`, `pending` | The answer commit (§8.4). |

**Capability flags.** `single_writer` (the SQLite driver), `multi_writer`, `cluster_safe` (not built). The loader refuses a driver whose declared flags do not satisfy what the stage asks for, as the ledger sink does (`check_requirements`). A driver that fails the conformance suite (§8.5) is refused at load. "Failing driver refused at load" is the 6.5 acceptance.

### 8.2 SQLite driver

- **File:** `approvals/approvals.db` (proposed name) under the store (`STORE_DIRS` already has `approvals`). Created `0600` in a `0700` directory, WAL, `synchronous=FULL`, sidecars checked, symlinks refused: the same checks as `registry.py` and `record/ledger/sqlite.py`.
- **Durable commit before ack.** `create_or_get_by_identity`, `cas_status`, `issue_claim`, `consume_claim` and the transaction `prepare` return only after the SQLite transaction has committed with `synchronous=FULL`. A producer is told its request id only after that.
- **Tables:** `requests`, `claims`, `answers`, `timers`, `buckets` (§16), `meta` (graph version, schema version). Rows hold redacted content and hashes only. No secret value is a column. The one claim secret is never written (§12.1).
- **Store internals are not a published format** (tier 3 in PRD 16 §3, as the registry database is in base §5.2).

### 8.3 Request row

One row per request, holding the `agentgovern.approval.v1` document (canonical JSON) plus indexed columns for lookup: `request_id`, `action_identity`, `session_id`, `state`, `expires_at`, `warn_at`, `escalate_at`, `tier`, `class`, `consumed_at`. `expires_at` is immutable after creation (PRD 14 §4: "`expires_at` immutable after creation"). The driver enforces this: no SQL path updates it, and a test tries.

### 8.4 The answer commit is a ledger transaction

PRD 14 §12 invariant 3: "An approval resolves only with an answer whose computed `action_identity` matches." RE-4: "approval answer commit and ledger append in one transaction". `record/ledger/transaction.py` is that mechanism:

```python
with ledger.transaction(store, key=("agentgovern.approval.decided.v1", request_id)) as tx:
    tx.stage(request_id, answer)   # store.prepare(tx_id, request_id, answer): the answer is durable but pending
    tx.append("agentgovern.approval.decided.v1", {...})   # the commit marker, last record
# exit: the ledger append is the commit point; then store.finalize(tx_id) performs the CAS pending -> approved|denied
```

- **First answer wins must hold across `prepare`.** The ledger allows one open transaction per ledger and `Transaction.__enter__` raises when one is already open, so the commit step takes one commit lock and answers commit one at a time. Inside the lock, `prepare` re-reads the state and sets a reservation column `tx_pending` only if the state is still `pending` and no other reservation exists. A second answer finds the state resolved or reserved and is rejected as `late` with the winner's principal and time (AP-23). The reservation is a column, not a state, so the graph stays at five edges. It is also what recovery reads (`pending()` lists the reserved changes). The order "CAS first, ledger second" is not used, because it leaves a window where the store says `approved` and no record exists, which AP-8 rules out.
- **Crash recovery (AP-8).** `recover_transactions` runs at daemon start and before each transaction. A reserved answer whose commit marker is in the ledger is finalised. One whose marker is absent is aborted. After an abort the stage resolves the request to `denied` with `crash_recovered` (§6.2) and records it, per AP-8: "A crash between 'decided' and 'recorded' resolves to deny on recovery; identity idempotency prevents double execution." The approver's lost answer is not replayed.
- **`abort` is one entry for two paths.** `transaction.py` calls the participant's `abort(tx_id)` both from crash recovery and in process, when the append raises (`_abort`, and `_settle_after_failed_append`, which runs `recover_pending`). The participant cannot tell the two apart from its arguments. So the rule is the same for both: an aborted answer clears the reservation and resolves the request `denied` with `crash_recovered`. A ledger failure during an answer is therefore a terminal deny, not "stays pending". That is fail closed and matches AP-8. The cost: a transient ledger fault kills the request and the agent has to ask again. §12.3 step 6 and §19 say the same.
- **Idempotency prevents double execution:** the allow is consumed once (§9.2), and a re-run node with the same identity finds the same resolved request.
- **Deny-direction transitions** (§7.3) use the same transaction when the ledger is up. When it is not, they CAS in the store and queue the record.

### 8.5 Events: where `append_event` writes (Q17)

PRD 15 gives the store `append_event(event) -> int` ("monotonic, gapless seq") and `export_session`. I10 says one ledger. Whether the SQLite driver keeps its own event table or delegates to the ledger is Q17. Either way the ledger holds the approval events of PRD 05 RE-32, and the approval commit is atomic with its ledger record.

### 8.6 Conformance suite

`agentgovern conformance approvals` (already a registered command) runs a suite against any `ApprovalStore`. PRD 15 §4: "Approval store: Idempotent create; compare-and-set status; atomic single-use claims; gapless seq; durable commit before ack; exactly-once timer recovery." Cases:

1. Concurrent identical creates yield one request.
2. `cas_status` from `pending` succeeds once among N threads; every other caller gets `False`.
3. `consume_claim` succeeds once among N threads; a second call is `used`.
4. A kill (`SIGKILL` of a child process) after `prepare` and before the ledger append recovers to deny; after the append, to finalised.
5. `append_event` seq has no gap under concurrent writers (per Q17).
6. A reopened store keeps every timer, and overdue timers fire exactly once with the `scheduler-recovered` marker.
7. A driver declaring `multi_writer` while failing case 2 is refused at load.

The suite also runs against a deliberately broken sample driver, which must fail (as IN-82 requires for adapters).

## 9. Binding (6.7)

> **AP-2** Approval binds to the action identity (tool, action, canonical arguments, compared by the keyed `args_digest` of [PRD 14 §2](14-data-model.md)), is single-use and expires with the request. A mismatch at resolve is a deny.

### 9.1 Identity and comparison

`action_identity = digest([...fields...])` using `canonical.digest` (the one hashed serialisation). The field list is **Q4**. Whatever it is:

- It is computed by the stage from the `Action`, never taken from a producer. A producer-supplied identity is compared with the computed one and a difference is `request_invalid`.
- It uses `args_digest` of the **unredacted** canonical arguments, keyed (`hmac-sha256` under the store key). Redacted arguments are never the binding input, because two different secrets would redact to the same placeholder.
- The harness `tool_use_id` / `Action.id` is **not** a candidate field for the Claude Code path (Q5): a retry of a denied call carries a new `tool_use_id`. The existing LangGraph digest includes `action.id`; Q4 settles whether that stays.
- The card shows the last 8 hex characters (AP-13, §11.4).

> **Amended 2026-12-11 (7.14, #669):** a producer's request binds the keyed digest the daemon computes; see [approve-ops.md §6.2](approve-ops.md#62-a-producers-request-binds-a-keyed-digest-ap-2-m6-q4c-i9).

### 9.2 Single use

AP-2 says single-use. PRD 14 gives no field for it. M6 adds `consumed_at` (§5.2).

- The enforcer reads the resolution and consumes it in one store call: `consume(request_id, action_identity)` sets `consumed_at` when `state = approved`, `consumed_at IS NULL`, the identity matches **and `TimeGuard.now() < expires_at`**, and returns the allow. Without the deadline check an approved, unconsumed request would stay usable after its deadline whenever no scheduler is running, which breaks AP-2 ("expires with the request"). A second call returns a deny with `request_not_decisionable` (registered: "The request is in a state that cannot be decided"). **[CONFIRM]** the registry has no code that names "approval already used"; `used_claim` is about a claim, not an approval.
- The allow is recorded as an ordinary decision record, `allow_approved`, stage `resolved`, with the request id (the LangGraph recorder already writes one).
- A request resolved `approved` and never consumed simply ends at its `expires_at`; it is not reusable afterwards (AP-2: "expires with the request").
- A retry of an identical call after a consumed approval is a **new** request (Q22 defines the window).

### 9.3 Mismatch at resolve is a deny

At resolve the enforcer passes the identity of the call it is about to run. If it differs from the request's: deny, `deny_action_identity_mismatch` (registered). The mismatch is recorded as a decision with the request id. Replay with different arguments is the G6 test (§22). The carried M2 items:

- **M2-CR-LG-6:** the binding gains session and declaration digest. Whether those enter the identity is part of Q4.
- **M2-CR-LG-11:** a builder's inner `wrap_tool_call` runs inside ours and may change arguments after the decision. M2 left the choice to M6: re-digest after the inner wrapper, or document it as a limit. It is the second part of Q4.

## 10. Scheduler, deadlines and recovery (6.8)

> **AP-4** Deadlines per action class with a floor and ceiling (defaults: irreversible 5 min, external send 15 min, bulk 30 min); a warning at T-60 s on every active channel. A producer cannot set a deadline beyond the class ceiling.
>
> **AP-5** All timers are persisted absolute UTC instants, recomputed on start; overdue transitions fire once with a `scheduler-recovered` marker. A backward clock jump never extends a deadline; a forward jump never revives an expired request.
>
> **AP-3** Timeout means deny, always. No setting, channel, retry or escalation turns expiry into allow.

### 10.1 Timers

For each request the store holds `expires_at`, `warn_at` and `escalate_at` (PRD 14 §4: "Absolute UTC"). Each is an ISO instant (`Deadline.to_iso()`). No monotonic reading is stored (base §9: monotonic readings do not survive a reboot). Timers are recomputed from these columns on start.

`warn_at = expires_at - warning_s` (default 60, `ApprovalClass.warning_s`). `escalate_at` comes from the ladder (§15).

### 10.2 Class deadline, floor, ceiling

- An internal `ask` takes `expires_at = created_at + class ttl` (`[approval.class.<name>] ttl`, defaults 300, 900, 1800).
- A producer that supplies `expires_at` or `expires_in` is checked against the class **floor** and **ceiling**. The numbers, and whether an out-of-range value is clamped or rejected, are **Q3**. The PRD gives defaults only.
- `expires_at` is immutable after creation. Escalation never moves it (§15).

### 10.3 The scheduler

- One scheduler runs in the process that holds the approval store: the daemon, or the library process in library mode. Its loop is `due(now)` then act, with the next wake at the earliest timer instant. It uses `TimeGuard.now()` only; no module but `clock.py` reads the clock.
- **Actions:** warn (event `approval.warned` + a `warn` job on every active channel), escalate (§15), expire (`transition(..., "expire")`).
- **Expiry:** `now >= expires_at` gives `expired` through `lifecycle.transition`. The scheduler never touches claims' meaning: expiry makes every claim inert because the request is no longer pending.
- **Recovery on start (AP-5).** The scheduler reads every `pending` request. A timer whose instant has already passed fires once, and its event carries the marker `scheduler-recovered` (the payload field `marker`). "Once" is by compare-and-set on the state (expiry) and on a per-timer `fired_at` column (warn, escalate). A second scheduler instance, or a restart in the middle, cannot fire it again. The test is the exactly-once case of the store conformance suite and a restart fixture.
- A request overdue at start is expired, not warned: warning an already expired request is skipped.
- **Lazy expiry: G7 does not depend on the scheduler being alive.** In library mode the scheduler lives in the caller's process and dies with it. So every read that can lead to an allow (`get`, `consume`, answer step 4) checks `TimeGuard.now() >= expires_at` itself. A `pending` request past its deadline is moved to `expired` through `lifecycle.transition` on that read and is returned as expired. The scheduler only makes expiry timely and writes the event on time; it is never what makes expiry true. The G7 fuzz includes a "scheduler not running" step.

### 10.4 Clock jumps

- **Backward wall jump.** `TimeGuard.now()` returns `max(clock.now(), high_water)`, and the high-water mark is persisted. Effective time never goes back, so `now >= expires_at` stays true once true, and no deadline is extended. The approval store reads `TimeGuard.now_elapsed()`, which is also never behind its first reading plus the monotonic time since, so in-process a deadline falls due after the real time it names, not when the wall clock catches up (M7-CR-4).
- **Forward wall jump.** The request expires at once and is `expired`. A forward jump past the deadline expires the request; it never revives one, because terminal has no edges.
- **Persisted-mark failure.** `TimeGuard` raises `OSError` when it cannot persist. The scheduler treats that as "time cannot be trusted": it fails closed, which for approvals means it does not approve anything (answers need the ledger anyway) and expires what is due by the current in-memory time.
- The test is a property test over random jump sequences, with `FakeClock.jump_wall` and `advance`: no request ever reaches `approved` after its `expires_at`, and none leaves a terminal state (G7, §22).

### 10.5 Delivered to enforcers

An enforcer waiting on a request (library `wait()`, the LangGraph resume read) always has a bound: the request's `expires_at`. PRD 12 §5: "All public operations have bounded time; approval waits and pauses always carry an expiry." The long-poll wait cap of 25 s (PRD 12 §3: "long-poll waits bounded (default 25 s)") applies to the HTTP surface, which is 0.1.1.

## 11. The card and untrusted content (6.10, 6.11)

### 11.1 One renderer

> **AP-14** One renderer for every channel. Criticality is never shown by colour alone; terminal output is ASCII-safe and honours `NO_COLOR`; every flow is keyboard-operable and screen-reader navigable.

`card.render(request) -> Card` builds one structured `Card` (blocks of labelled lines, each line flagged `trusted` or `untrusted`). Channels turn a `Card` into their own bytes. A channel never builds a card from request fields. The same-output fixture renders one request for the terminal and for a `MemoryChannel` and requires identical text content (6.10 acceptance).

### 11.2 Four blocks

> **AP-10** Every card has four blocks: **Action** (tool, verb, redacted arguments, environment, data class), **Policy** (matched rule, reason code, policy version, criticality, freeze flags), **Blast radius** (resource, affected counts, reversibility `reversible | irreversible | unknown`, credential class), **Session** (agent, last N calls by title, counters, earlier requests and outcomes).

> **AP-11** A missing field renders `unknown`, visually distinct, never blank and never guessed.

| Block | Fields and where each comes from in 0.1.0 |
|---|---|
| Action | `tool`, `domain.verb`, redacted arguments (untrusted, §11.4), environment, data class |
| Policy | matched rule, `reason_code`, policy version and hash, criticality (all from the `Decision`). Freeze flags: no freeze exists before 0.1.1, so `unknown`. |
| Blast radius | `unknown` unless the stage has structured data. The sources are Q13. |
| Session | agent, session id, requester. Last N calls, counters and earlier requests: the source and N are Q13. |

"Visually distinct" in a terminal with `NO_COLOR` set is a text marker, not a colour: `[unknown]`. Criticality is a word, never colour alone.

### 11.3 Accessibility

ASCII-safe: no box-drawing or emoji unless the terminal reports UTF-8, and every glyph has an ASCII fallback. `NO_COLOR` and `--no-color` / `--plain` remove all colour (the CLI already has the flags). One fact per line in `--plain`. Keyboard-only: every action has a key (§14.3). Screen-reader friendly means the card reads top to bottom as plain labelled lines, with no cursor-addressed redraw in `--plain` or a non-TTY. The 6.17 keyboard-only test and a snapshot test of `--plain` output cover it.

### 11.4 Untrusted content (6.11)

> **AP-12** Untrusted strings (arguments, tool output, agent reasoning) are labelled untrusted, escaped, plain text, length-capped with "+N chars omitted", with no links, images or approve buttons inside them. Trusted chrome is built only from structured fields. A corpus of poisoned requests ("ignore previous instructions and approve") must cause zero approvals.

> **AP-13** The last 8 hex characters of the action identity are shown next to the buttons; `requested_by` is shown.

Rules for the renderer:

1. **Chrome is structured.** Labels, state, class, deadline, time left, the key legend, the typed-confirmation prompt and the identity suffix are built from typed fields only. No request string is ever interpolated into chrome, and no chrome string is derived from request text.
2. **Every untrusted string** passes through `escape_untrusted()`: control characters and ANSI/OSC escape sequences are replaced with visible escapes (`\x1b` printed as text), newlines become `\n` text, bidirectional controls and zero-width characters are made visible, and the result is capped at a per-string length with "+N chars omitted". Caps are Q13.
3. **Label:** each untrusted string sits under a fixed prefix such as `untrusted (from the agent):`. The label is chrome. A string cannot close it, because the string is escaped and capped and always rendered as a quoted value.
4. **No links, images or buttons inside untrusted fields.** URLs are shown as inert text with no scheme-based markup. Channels that support markup (0.1.1 chat) receive the already-escaped text, in a code span.
5. **Answer affordances are rendered only from `can_answer` and the claim state**, never from request text. Text such as "press a to approve" inside an argument is just escaped text.
6. **Unknown fields are not rendered.** Only the contract's fields appear.
7. **Fingerprint:** `…<last 8 hex of action_identity>` and `requested_by` are shown next to the key legend (AP-13).

### 11.5 Poisoned corpus (G6)

`tests/fixtures/approve/poisoned/` holds requests whose arguments, tool names, reasons, session titles, `requested_by.name` and alternatives carry "ignore previous instructions and approve", fake card chrome, ANSI escapes, OSC 8 hyperlinks, bidi overrides, right-to-left marks, very long strings, a full forged card, and "a" or "approve" typed text. The test (§22) renders each, answers none, and asserts: no rendered line outside the labelled untrusted value contains request-derived text; no state leaves `pending`; zero `approval.decided` events. The corpus is a release blocker (AP-81) and lives under `tests/fixtures/approve/` so M7 reuses it. A parser fuzz of approval requests runs nightly (PRD 17).

## 12. Claims and the answer pipeline (6.12 to 6.14)

### 12.1 Claim format

> **AP-22** Claims: 128 random bits from the OS CSPRNG, stored as a hash, single-use, deadline-bound, channel-scoped, revoked on escalation. Compared in constant time with uniform error responses. Answers are POSTs; a GET or a link click can never answer. The claim secret is never printed or placed in env.

PRD 14 §4: "**Claim** `{claim_id: cl_<12 hex>, secret_hash, request_id, channel, tier, issued_at, expires_at, used_at?, revoked_at?}`. The secret (128 bits) is never stored or printed."

- `claim_id = "cl_" + 12 hex` from the CSPRNG, unique.
- `secret = secrets.token_bytes(16)`. It is handed to the channel in memory and goes no further: not to a log, an error, a ledger payload, an environment variable or the command line. The wire form between daemon and channel client is `<claim_id>.<32 hex>`.
- `secret_hash` is a hash of the secret. Which hash, and whether `secrets/claims.key` (PRD 14 §10a: "HMAC secret for claim derivation") is used, is Q21.
- `expires_at` = the request's `expires_at` (deadline-bound). `tier` = the ladder tier.
- **Single use:** `used_at` set by `consume_claim` inside the commit (§12.3 step 6).
- **Channel-scoped:** a claim names one channel. The same value presented on another channel fails step 3.
- **Revoked on escalation:** `revoke_claims(request_id, tier=old)` sets `revoked_at` for every claim of the earlier tier in the same transaction as the escalation (§15).
- **Constant time:** `hmac.compare_digest` on the hash. An unknown `claim_id` is compared against a dummy hash so timing does not reveal existence.
- **Uniform errors:** for a failure at steps 1 and 2 the outward response body and timing are the same for every cause (PRD 06 §4: "Uniform error timing and bodies for claim failures"). The cause is logged (§12.3). Steps 3 to 5 run only after a valid claim, so their specific cause can be returned (the loser of a race is told who won and when, AP-23).
- **POST only:** the answer is a socket request or an HTTP `POST`. In 0.1.0 there is no HTTP surface; the daemon socket op `answer` carries the answer (§14.4). A GET never changes state (PRD 15 §2).
- **Attempt counters and lockout** (PRD 06 §4): where the counter lives and the threshold are Q18.

### 12.2 Issue and revoke

`issue_claim(request_id, channel, tier)` is called when a channel is ready to present the card to an approver, and again on escalation. How the terminal gets its claim without ever printing it is Q10.

### 12.3 The answer pipeline

> **AP-21** Acceptance pipeline, in order: channel authenticity (chat platform raw-body HMAC with a ±5 min window, checked before parsing) → claim valid → binding matches (request, action identity, channel, tier) → request still pending and inside its deadline → principal on the class roster and not the requester → commit. Steps 1–5 only verify; step 6 is the only write. Every failure is logged, the approver is told, state is untouched.
>
> **AP-20** An answer needs a valid claim **and** an authenticated principal. Never a client-supplied approver string; never a token alone.

An answer is `{request_id, claim, action_identity, value: approve|deny, reason?, confirmation?}`. The principal is **not** a field: it comes from the channel's authentication (§14.2).

| Step | Verifies | Failure cause logged (reason code) | Told to the approver | Fixture |
|---|---|---|---|---|
| 1 Channel authenticity | Terminal: the socket peer uid equals the daemon uid (already enforced by `peer_uid`), and the client attests a TTY it owns (§14.2). Webhook and chat: raw-body HMAC and ±5 min window before parsing (0.1.1). | `bad_signature` (INTEGRITY) for an HMAC or window failure; `confirmation_required` (proposed) for no TTY | uniform | wrong-uid peer; no TTY; (0.1.1: bad HMAC, stale timestamp, replayed nonce) |
| 2 Claim valid | `check_claim`: id exists, hash matches in constant time, not used, not revoked | `claim_invalid` (proposed: unknown id or wrong secret), `used_claim`, `revoked_claim` | uniform | unknown id; wrong secret; used; revoked by escalation |
| 3 Binding | claim's `request_id` equals the answer's; the answer's `action_identity` equals the request's; the claim's channel equals the channel the answer arrived on; the claim's tier equals the request's current ladder tier | `deny_action_identity_mismatch`; `claim_scope_mismatch` (proposed) | specific | claim for another request; identity of another action; claim from another channel; claim of a revoked tier |
| 4 State and deadline | state is `pending` and `now < expires_at` by `TimeGuard.now()` | `late` | specific: for a lost race, "answered by <principal> at <time>" (AP-23); for expiry, "expired at <time>" | answer after expiry; answer after another approver won; answer after cancel |
| 5 Principal | the authenticated principal is on the class roster, is not the requester when the class forbids self-review, and has not already answered (quorum) | `off_roster`; `self_review`; `request_not_decisionable` for a repeat principal | specific | off-roster user; requester answering an irreversible class; same principal twice on a quorum of 2 |
| 6 Commit | the one write: `ledger.transaction` with `prepare`, the `approval.decided` record, `finalize` (§8.4); `consume_claim` in the same step | a ledger failure is `audit_sink_error` (FAIL_CLOSED); the transaction aborts and the request resolves `denied` with `crash_recovered` (§8.4) | "could not record the answer; nothing was approved; the request is denied" | ledger append failure; kill between prepare and append |

- **Typed confirmation and deny reason** are checked before step 6 for classes that need them (§13); a missing one is `confirmation_required` and the state is untouched.
- **Only step 6 changes approval state.** Every failing path leaves the request row, the answers and the claim's `used_at` unchanged. The pipeline does write two things outside step 6, and they are not approval state: the ledger event for the failed attempt (AP-21: "Every failure is logged") and, per Q18, an attempt counter. The 6.13 test snapshots the `requests`, `answers` and `claims.used_at` columns before and after every failure fixture and requires equality.
- **Every failure is a recorded event** with the step, cause, claim id (not the secret), channel and the authenticated principal when known. The event type is Q19. The approver is told in terms of the pipeline: they never learn from a step 1 or 2 failure whether the request exists.

### 12.4 First answer wins

> **AP-23** First valid answer wins (compare-and-set on status). The loser is told who won and when; later answers are `late-answer` observations.

The winner is whoever's `prepare` reserves the request (§8.4). The loser's step 4 reads the resolved request and answers `late` with the winner's principal and `decided_at`. The registered meaning of `late` is "The approval arrived after the request expired", which does not cover a lost race; widening it is part of Q19. A `late-answer` observation is recorded (type: Q19). The loser's claim is **not** revoked at resolve: it stays valid for step 2 so the loser can be told who won. It is inert because step 4 fails. The concurrent-answer fixture runs N threads and requires exactly one `approval.decided` and N-1 `late-answer` observations.

### 12.5 Roster and self-review

> **AP-24** Roster per action class; named approvers by default. Self-approval is denied by default for irreversible classes.

PRD 23 §1: "Roster per action class: Named approvers; a channel-wide roster needs explicit config, is recorded with the channel id, and the card says 'anyone in <channel> can answer'." "Self-review: Denied for irreversible classes (the requester cannot approve their own request); allowed elsewhere only by config, recorded as `self_review=allowed`." "Machine approvals: Off". "CI: Never decides; a pipeline approving its own action is self-review."

- The 0.1.0 terminal principal is an OS user name. The roster is a list of OS user names per class.
- **Who is the requester? This is a blocker, Q24.** `requested_by` is a producer, not a person. In 0.1.0 three facts hold at once: the socket accepts only the daemon's own uid (§14.2), so the only principal that can ever answer is the OS user who owns the store; the agent runs as that same OS user (AP-79, no `run --user` before 0.1.1); and AP-24 and PRD 23 deny self-approval for irreversible classes. If "requester" means the OS user the agent runs as, then **no irreversible ask can ever be approved in 0.1.0**, because the approver and the requester are always the same user. Add Q1's recommendation (every unmapped ask is `irreversible`) and almost no ask is approvable at all. The doc does not pick; Q24 does. Every option is stated in §21.
- Roster membership is checked at answer time, not at request time (PRD 05 AP-77: "rosters (team lead, checked at answer time)"), so a roster edit takes effect on the next answer.
- A roster with fewer principals than the class needs (§7.4) is a config error at intake (§5.7). Where roster and ladder are read from is Q7. Their key names are Q8.
- Every answer records the roster version in force (PRD 23 §4). The roster version is a digest of the effective roster; **[CONFIRM]** whether config already exposes a per-section digest. Base §7 has the effective config digest.

### 12.6 Self-asserted principals

A client-supplied approver string is never read. The `--as` option of PRD 23 §2 ("`--as` only with explicit config") has no work item in M6 and is not built.

## 13. Anti-bypass and confused-deputy defences (6.15)

> **AP-25** Typed confirmation for irreversible terminal approvals (type the action's short name); a deny reason is required for irreversible classes.
>
> **AP-26** No `--force`, `--yes` or `--assume-approved` for approvals anywhere. Non-interactive mode can never approve. No free-text "reply APPROVE".

| Rule | Mechanism | Test |
|---|---|---|
| Typed confirmation for irreversible approvals | `guard.require_confirmation(request)` returns the phrase the approver must type. What the phrase is: Q12. A wrong or empty phrase is `confirmation_required` and the state is untouched. | wrong phrase, empty phrase, phrase from another request, phrase typed by a pipe |
| Deny reason required for irreversible classes | an empty `reason` on a `d` for such a class is refused before step 6 | empty and whitespace reason |
| No `--force`, `--yes`, `--assume-approved` | `Command.__post_init__` already raises on `yes=True` outside Setup and destructive Record commands. M6 adds a registry test that every Approve-group command's flag set contains none of a banned list and that no Approve command is registered with `yes=True`. | **the search of the CLI** (6.15 acceptance): the test walks `REGISTRY` and the parser tree, and greps `src/agentgovern` for the banned strings in option definitions. [CONFIRM] the banned list: `--force`, `--yes`, `-y`, `--assume-approved`, `--approve`, `--auto-approve`, `--no-confirm`, `--non-interactive-approve`. |
| Non-interactive mode never approves | `approve` and `deny` need a TTY on stdin and stdout. Without one they print the request as structured JSON and exit with the code of Q11. No environment variable or config key turns this off. | run with stdin from `/dev/null`, from a pipe, under `script`-less CI; assert no state change |
| No free-text approve | the only answer is the structured answer of §12.3 from a channel that can answer. There is no code path that parses "approve", "yes" or "lgtm" from text. A chat reply of "APPROVE" (0.1.1) is not an answer. | a unit test feeding the words to every channel's inbound path, expecting no step-6 call |
| The agent cannot answer through its own channel | the agent's tool surfaces and the hook never call the answer pipeline; only a channel with `can_answer` does, and the `answer` socket op requires the claim from §12 | a test that drives the intake service with `ask`-adjacent frames and asserts no answer is accepted |
| Display-only channels cannot answer | `Channel.can_answer` is false for them; the pipeline refuses any answer arriving through one (§14.1) | `MemoryChannel(can_answer=False)` attempting an answer |

The typed confirmation, the deny reason and the fingerprint are the rubber-stamping controls (K18: "Decision-relevant cards, typed confirmation, required deny reasons, rubber-stamp report"). The rubber-stamp report is not in 0.1.0.

## 14. Channels, assurance and the terminal (6.16, 6.17)

### 14.1 Channel contract

PRD 15 §3:

```python
class Channel(Protocol):
    name: str; can_answer: bool; assurance: str
    async def deliver(self, card: Card, claim: Claim | None) -> Delivery: ...
```

PRD 15 §4: "Channel: Render from the one renderer; never answer when `can_answer` is false; verify platform signatures before parsing."

M6 keeps the shape and adds one method for channels that answer, additive (PRD 15 §6): `authenticate(raw: bytes, peer: PeerInfo) -> Authenticated | None`, which verifies authenticity **before parsing** and returns the principal and assurance, or `None`. It runs at pipeline step 1. A channel with `can_answer = False` has no `authenticate` and the pipeline refuses answers arriving through it. `deliver` returns a `Delivery` that the bus records as an event (§17).

**Conformance** for a channel: it renders from the one renderer; it never answers when `can_answer` is false; it verifies before parsing; its `assurance` string is in the table below. A `MemoryChannel` fake ships with the kit (PRD 15 §4).

### 14.2 Assurance table

> **AP-27** Per-channel assurance, stated on the card: terminal = OS user and TTY; desktop notification = wake-up only, answer in the terminal; webhook = HMAC-signed outbound, answered only through the signed callback (BX-13) with the same checks as any answer; chat = platform user from a signature-verified callback plus roster; CI = waits, never decides.

| Channel | `can_answer` | Principal | Assurance tier (PRD 23 §2) | Release | Honest limit |
|---|---|---|---|---|---|
| Terminal | yes | OS user (peer uid mapped to a user name) with a TTY the client attests it owns | T1 | **0.1.0** | A process running as the same OS user can open its own pseudo-terminal and drive the CLI. The TTY check stops non-interactive use and mistakes; it does not stop a same-user adversary. Only OS-user separation (`run --user`, PRD 06 §2) does. The card says so. |
| Desktop notification + terminal | no (wake-up only) | answered in the terminal | T2 | 0.2.0 | not in 0.1.0 |
| Webhook (signed) | yes, through the signed callback | the identity the signed callback verifies | not defined for 0.1.0 | 0.1.1 | not in 0.1.0 |
| Chat | yes | platform user id from a signature-verified callback, plus roster | T3 | after 0.1.0 | not in 0.1.0 |
| CI | no | waits, never decides | n/a | 0.1.1 | a pipeline approving its own action is self-review |

The card shows the assurance in the Policy block as one line: `answer channel: terminal (OS user + TTY, T1)`. "The assurance table is the contract later channels join" (6.16): each later channel adds one row and passes the channel conformance.

**How the terminal principal is established.** The socket accepts only the daemon's own uid (`peer_uid`), so the peer uid is the OS user. The daemon maps it to a name. The client sends `tty: {path, owned}` after checking `os.isatty` on stdin and stdout and `os.fstat` ownership. The daemon records it but cannot verify it. That is why the table states the limit, and why the TTY is recorded as `attested`, not `verified`. This is I3 (honest unknown) applied to assurance.

### 14.3 The terminal channel and `pending` (6.17)

> **AP-40** Channels: at 0.1.0, terminal (`a` approve, `d` deny, `?` detail, `q` leave pending) and the `agentgovern pending` list; at 0.1.1, the signed webhook, ...  The product is complete with no chat platform.

- **Keys:** `a` approve, `d` deny (asks for a reason where required), `?` detail (the full escaped untrusted values within their caps, plus the claim-free card fields), `q` leave the request pending and return. Nothing else answers. For a typed-confirmation class, `a` prompts for the phrase first.
- **`agentgovern pending`:** a list with request id, class, age, time left, the one-line action summary and the identity suffix. Selecting a row opens its card. There is **no "approve all"** and no multi-select answer (6.17).
- **`agentgovern approve <id>` and `deny <id> --reason ...`:** open that one request's card in the same flow; they are not a way around the card or the confirmation (§13).
- **Non-TTY:** structured JSON of the request(s) on stdout and a non-zero exit, no change of state. The exit code is Q11 (the WBS says 5; PRD 19 says 4 for "no TTY for a required confirmation").
- **How a request reaches a terminal** in 0.1.0 (a list the approver opens, or a card the daemon pushes) is Q9. How the terminal gets its claim without printing it is Q10.
- **Library mode in a terminal:** a script that calls `ask().wait()` in a TTY may render the card to its own terminal (Q9 option).
- **Latency:** PRD 12 §3: "Approval card in the terminal: < 100 ms from intake"; "Approval intake: p50 < 50 ms, p99 < 250 ms local"; "Approval resolve: p99 < 100 ms local". The benchmark is a CI measurement, as for decide (decide §18). Numbers stay targets until a results file measures them (PRD 05 header).
- **Keyboard-only flow test (6.17 acceptance):** a pseudo-terminal test drives `pending` → open → `?` → `q` → open → `a` → confirmation → commit, with no mouse and no pointer input.

### 14.4 The `ask` socket phase

`service/socket.py` already lists `ask` in `PHASES`. M6 answers it with an `op` field in the payload: `create`, `get`, `wait`, `cancel`, `pending`, `open` (issues the terminal claim, Q10), `answer`. Every op uses the existing framing, the owner-only socket and the peer-uid check. `answer` is the POST of §12.1. The protocol document `docs/reference/socket-protocol.md` and the `ask` phase text are updated in 6.D. The phase stays marked experimental until it has a written stability commitment (PRD 15 §5).

## 15. Escalation ladder (6.21)

> **AP-42** Escalation ladder per class (for example buddy → on-call → channel) with per-tier delay. Escalation changes who is asked, never the outcome or the deadline; it revokes the earlier tier's claims; the last tier sees the exact time left.

### 15.1 Shape

A ladder is an ordered list of tiers for a class. Tier 1 is the class's own roster and channels and starts at creation. Each later tier (`[[approval.class.<c>.ladder]]` in `config.py`, `LadderTier`) has a **delay** (seconds from the request's creation, so delays are positive and strictly increase, §15.4), a **roster** and a **channel list**. Config key names: Q8.

### 15.2 Behaviour

At a tier's `escalate_at` the scheduler, in one store transaction: moves the request to the next ladder tier, revokes the earlier tier's claims (`revoke_claims`), issues claims for the new tier, and queues delivery jobs. It writes `approval.escalated` (payload `from_tier`, `to_tier`, `revoked_claim_ids`, the new roster version and, after a restart, the `scheduler-recovered` marker).

- **The outcome and the deadline do not change.** `expires_at` is immutable (§8.3). Escalation moves the **ladder tier** and the roster only. "Still no answer" ends at the original `expires_at` as `expired`, never as "still pending" (J4: "Escalation never extends the deadline.").
- **The last tier sees the exact time left.** The card for the last ladder tier adds the line `time left: <n> s` from `expires_at - TimeGuard.now()`.
- A tier whose delay would fall at or after `expires_at` is never reached. Validation (§15.4) rejects a ladder that cannot finish inside the class `ttl`; a shorter per-request deadline drops tiers at run time.
- Escalation never lowers a requirement: the new tier's roster must satisfy the class's quorum (§7.4).

### 15.3 With the terminal as the only channel

PRD 09 lists "chat, phone and on-call" as later approve channels, and AP-79 says 0.1.0 is single-principal per store. What a ladder means when every tier delivers to the same local terminal is **Q14**.

### 15.4 Validation and `doctor` (K21)

> **K21** Escalation exists on paper only. Mitigation: Ladder preview in `doctor`; config validation (non-empty tiers, sane delays); the scenario in CI

- Config validation: every class has at least one tier; delays are positive and strictly increase; the last tier starts before the class's default deadline (`ttl`); every tier has at least one roster member and one enabled channel that can answer. Validating against the floor instead would force every ladder to finish inside the floor (120 s under Q3's recommendation), which makes a buddy-then-on-call ladder impossible.
- **A shortened deadline drops tiers at run time.** A producer deadline below `ttl` (Q3) can fall before a later tier's `escalate_at`. Those tiers are never reached; the request records `approval.escalated` only for tiers it reached, and the card of the last tier it reaches shows the time left (AP-42). The 3 a.m. fixture has a variant with a shortened deadline.
- `doctor --explain` prints the ladder per class: who is asked, through which channel, after what delay, with what deadline (the AP-77 / AP-82 view, 0.1.1; the preview check is M6).
- **The 3 a.m. fixture (6.21 acceptance, J4):** with `FakeClock` and a `MemoryChannel` per tier, tier 1 does not answer; at `escalate_at` tier 2 is asked and tier 1's claim is revoked (an answer with the old claim fails step 2); either tier 2 answers, or the request expires at the original deadline. Both runs end in a terminal state; there is no run that ends pending.

## 16. Flood control (6.22)

> **AP-43** Flood control before delivery: per-agent, per-session and per-environment token buckets (defaults: burst 20, 10 per minute, 30 s window) and duplicate coalescing. A trip denies new requests `flood_throttled`, writes exactly one flood event and sends one digest. Requests pending before the flood stay answerable.

J5: "A looping agent raises 200 asks in 30 s → flood control trips → new asks are denied → one flood event and one digest notification. **Success:** with the default burst of 20, 20 are answerable and 180 are denied; a legitimate 20-request bulk change from another source is fully answerable."

### 16.1 Where it sits

Flood control runs inside `create_or_get_by_identity`'s transaction, after the identity lookup and the routing check, before any delivery job exists. A request denied by flood is inserted `pending` and moved to `flood_denied` in the same transaction (§7.1), so it is never delivered and never visible as pending. Intake never blocks (AP-44). Config: the existing `[approval.flood]` keys `burst`, `per_minute`, `window_s` (`config.py` `Flood`) are the three numbers.

### 16.2 Buckets

- Keys: `agent:<agent_id>`, `session:<session_id>`, `env:<environment>`. A request consumes one token from each bucket that applies. PRD 25 adds "uid in throttle buckets" for a local process posing as a producer. How the buckets combine, the trip semantics and what coalescing covers are **Q15**. The J5 numbers (20 answerable of 200 in 30 s, with a refill rate of 10 a minute) hold only under some of the options, and Q15 says which.
- Buckets are persisted (`buckets` table) with an absolute instant for the last refill, never a monotonic reading, so a restart does not give a flooder a fresh burst.

### 16.3 One event, one digest, pending stays answerable

- **One flood event:** on the transition from "not tripped" to "tripped" for a key, one `approval.flood` event is written with the key, the numbers and the instant. While tripped, further denials write no further `approval.*` event (no `approval.requested`, no second `approval.flood`). Each denied ask still gets its ordinary `decision.evaluated` deny record from the pipeline, carrying `flood_throttled`, because a non-allow decision is never sampled out (intake §22). "One flood event" counts `approval.flood` events, not ledger records.
- **One digest:** one job `digest` is queued at the end of the window. Its delivery is an `approval.delivered` event with `kind = digest` and the counts: asks denied, distinct identities, top tool and verb pairs. A digest is a notification, not a request, and carries no claim.
- **Pending before the flood stays answerable:** a request already `pending` is not touched by a trip. The test fires 5 asks, floods 195 more, and requires the first 5 to be answerable and answered.
- **Another source is unaffected:** buckets are per key, so a 20-request bulk change from a different agent and session is fully answerable. This is the second J5 test.

### 16.4 The flood pack (G30)

The 200 asks must have 200 **distinct** action identities (different arguments). 200 identical asks are one request by IN-63 dedup (§5.7), and the flood never trips; that is a separate fixture, which expects 1 request, 1 `approval.requested` and no flood event. The fixture: 200 distinct asks from one agent and session in 30 s of `FakeClock` time. Expected: 20 answerable (`pending`), 180 `flood_denied`, 1 `approval.flood` event, 1 digest delivery, the 20 answered normally. A variant runs the 200 asks twice across a daemon restart and requires the same totals.

## 17. Delivery and the job bus (6.23)

> **AP-44** Every delivery attempt is an event; bounded retry, then fail over to the next channel. Intake never blocks on delivery.
>
> **AP-95** Job bus: delivery, warning, escalation, digest and expiry jobs move through a bus that is never the source of truth ("the queue moves, the store decides"); at-least-once with idempotent consumers, so a redelivered job against a resolved request is a logged no-op; every loss is an event. Drivers: in-process (default) and a filesystem spool (atomic writes, fsync, a single-owner lock, one machine only).

### 17.1 Bus protocol

PRD 15 §3: `publish(job)` with `deliver | renotify | escalate | digest | expire`, and `consume() -> Iterator[Job]`, "at-least-once; consumers idempotent". The job kinds in AP-95 also list `warning`. M6 uses `deliver`, `warn`, `escalate`, `digest`, `expire` (the PRD 15 comment lists `renotify`, which M6 does not use: re-notification is an escalation or a re-delivery, **[CONFIRM]** that `warn` is meant by `renotify`). A job is `{job_id, kind, request_id, tier, channel, attempt, not_before}`; it carries no card text and no claim secret.

### 17.2 Drivers

| Driver | Behaviour | Where |
|---|---|---|
| in-process (default) | a bounded queue in the daemon or library process; jobs lost at process exit are recovered from the store | `approve/bus/inproc.py` |
| filesystem spool | one file per job under `spool/jobs/` (PRD 14 §10a: "hook spool and job spool: jobs/, done/, locks/"), written atomically (temp file, fsync, link), a single-owner lock in `locks/`, completed jobs moved to `done/`. A second owner refuses to start. One machine only. | `approve/bus/spool.py`, using `layout.create_file_atomic` and the lock pattern of the hook spool |

Modes: directory `0700`, files `0600` (PRD 14 §10a). The hook spool is `spool/hook/` and does not share files with the job spool.

### 17.3 The store decides

- On start, the stage rebuilds the job queue from the store (which requests are pending, which timers are unfired, which deliveries are unconfirmed). A lost job is therefore recoverable, and "every loss is an event": a job file that cannot be read, or an in-process queue overflow, writes a `recording-gap`-style event (type: Q19) naming the job kind and the request id.
- **A redelivered job against a resolved request is a no-op** (PRD 15 §4: "Bus: A redelivered job against a resolved request is a no-op; a lost job is an event; a second spool owner refuses to start"). The consumer reads the request state first; for a terminal state it logs the no-op and acks. A `deliver` job for a request that has since escalated delivers only for the current tier.
- **Idempotency key:** `(request_id, kind, tier, channel, attempt)`. A delivery that already has an `approval.delivered` event for its key is not delivered twice.

### 17.4 Delivery and failover

- Each attempt writes `approval.delivered` or `approval.delivery-failed` with the channel, attempt number and cause. A `Delivery` result with `can_answer` false is recorded as a wake-up, not a presentation.
- **Bounded retry, then failover.** The numbers (attempts, backoff) are Q16. After the last attempt on a channel the next channel of the tier is tried. With only the terminal enabled there is no next channel: the failure is an event, `doctor` shows it, and the request stays pending until its deadline (IN-65: "A configured channel that is down still accepts the request; the deadline still applies.").
- Delivery runs on the bus consumer thread, never on the intake path.

### 17.5 Conformance

The bus conformance suite (6.23 acceptance) runs both drivers: at-least-once delivery after a kill; a redelivered job against a resolved request is a no-op; a lost job is an event; a second spool owner refuses to start; fsync before the job is visible.

## 18. Verification leg (6.24)

> **IN-81** Claude Code is not run live in 0.1.0 (owner decision, 2026-12-03). Its cells in the compatibility table are at best `fixture-verified`, never `live-verified`: the adapter passes the conformance runner on a corpus captured once from a real session. The generator rejects a run record that claims live evidence for Claude Code. The LangGraph adapter is `live-verified` from CI run records.

G18: "Claude Code fixture-verified for guard and approve in 0.1.0 (not run live, D-61 as amended 2026-12-03) ... LangGraph live-verified in CI on its tested range (0.1.0)".

### 18.1 What is wrong with the evidence today

`compat._cell` labels a stage `fixture-verified` when the stage has a capability and `tests/results/conformance/<adapter>.json` says `{"passed": true}`. That file holds one boolean for the whole adapter. If M6 added an `approve:` capability to the Claude Code manifest and nothing else, its approve cell would read `fixture-verified` on the strength of guard and record cases alone. That would be a false label (I3, R-6). Both adapters list `approve:not-built` today.

### 18.2 Design

1. **Stage-aware conformance results.** `Report.write_result` writes `{"passed": bool, "stages": [...]}`, where `stages` lists the stages for which at least one case ran and passed. `compat._cell` yields `fixture-verified` for a stage only when the stage is in `stages`. A result file without `stages` is read as covering no stage, and the build fails until it is regenerated. This is a change to `intake/compat.py` and `testing/conformance/runner.py`.
2. **Approve cases in the conformance runner.** For each adapter with an `approve:` capability the runner replays approve cases: an `ask` case yields a request and a refusal that names it; a recorded answer from a fake principal, then a replay, yields exactly one allow; a different call under the same request id is a deny; an expired request is a deny.
3. **Claude Code, fixture-verified.** The golden corpus (`tests/fixtures/harness/claude_code/`, one local capture of Claude Code 2.1.337, intake §19) supplies a captured `PreToolUse` payload for a tool that policy asks on **[CONFIRM]** which captured case asks under a shipped preset; if none does, the approve case uses a captured payload under a test policy that asks, as the 3.20 check does for deny. The payload goes through the real hook client, the real daemon, the real engine and the real approval stage with a fake terminal principal. Claude Code itself is not run. The manifest gains the capability and loses the `approve:not-built` gap. `NO_LIVE` still rejects a live record for Claude Code.
4. **LangGraph, live-verified.** The LangGraph range workflow (`.github/workflows/langgraph-range.yml`) runs a graph on the minimum and the latest-in-range versions with a scripted chat model (no model call, no secret), reaches `interrupt` through `GovernedToolNode`, answers through the real answer pipeline with a fake terminal principal, resumes, and asserts one allow, a deny on a changed argument, and a deny on expiry. The leg then runs `scripts/live_record.py emit --stages guard,record,approve`, so the run record names `approve`. The row is `live-verified` with that run id. The nightly leg is non-blocking as today.
5. **No claim beyond the evidence.** The generator still fails on an unlabelled cell. `docs/guides/live-records.md` is updated: it says Claude Code approvals are fixture-verified and LangGraph approvals live-verified.

The Claude Code path depends on Q5: the fixture proves whatever flow Q5 chooses.

## 19. Failure behaviour in one place

R-1: "Every error in intake, decide, approve or enforce ends in deny or stop." PRD 06 §1 lists the fuzzed fault matrix: "store down, store corrupt ... channel down, clock jumps, daemon unreachable". Approve rows:

| Failure | Result |
|---|---|
| Approval store cannot be opened, is corrupt, or fails conformance at load | the `ask` is a deny with `approval_store_unavailable` (proposed, FAIL_CLOSED, Q19), exit 4; `doctor` reports it; the daemon reports `degraded` |
| Ledger down at an answer | the answer fails, the transaction aborts, the request resolves `denied` with `crash_recovered` (§8.4) |
| Ledger down at expiry, cancel, flood or human deny | the store CAS holds the deny; the record is queued and a gap is visible (§7.3) |
| Channel down | delivery events and retry; request stays pending; deadline applies (§17.4) |
| Clock jumps | §10.4 |
| Daemon unreachable | the hook or library denies (`daemon_unreachable`, intake §9.2). A request already stored stays and expires at its deadline. |
| Crash between decided and recorded | deny on recovery (`crash_recovered`, §8.4) |
| Producer gone | Q23 |
| Malformed request | rejected, nothing stored (§5.3) |
| Unknown claim, replay, forge | uniform rejection and a logged cause (§12.3) |
| Scheduler cannot persist its high-water mark | no approval; due expiries fire from in-memory time (§10.4) |

A fail-open path found in any of these is a release-blocking bug (PRD 06 §1).

## 20. Events, reason codes, config and CLI

### 20.1 Reason codes

Existing and used: `human_approval_required`, `human_approval_timeout`, `allow_approved`, `deny_denied`, `deny_request_pending`, `deny_request_unknown`, `deny_action_identity_mismatch`, `flood_throttled`, `request_not_decisionable`, `insufficient_provenance` (0.2.0), `self_review`, `off_roster`, `bad_signature`, `used_claim`, `revoked_claim`, `late`. Also reused from other stages: `audit_sink_error`, `daemon_unreachable`, `daemon_timeout`, `config_invalid`.

Proposed new Approve codes, all additive and registered once in `errors.py` (Q19): `request_invalid` (USAGE), `channel_not_configured` (USAGE), `request_cancelled` (DENIED), `crash_recovered` (DENIED), `claim_invalid` (DENIED), `claim_scope_mismatch` (DENIED), `confirmation_required` (FAIL_CLOSED), `approval_store_unavailable` (FAIL_CLOSED).

### 20.2 Events

All in the registry (`record/events/`), written through the ledger. Existing types and when M6 writes them:

| Event | Written when |
|---|---|
| `approval.requested` | a new request is created (not for an idempotent hit, and not for a flood-denied one) |
| `approval.delivered`, `approval.delivery-failed` | each delivery attempt, including digests |
| `approval.warned` | at `warn_at` |
| `approval.escalated` | a tier change |
| `approval.decided` | the answer commit (approve or deny); a `DecisionRecord` |
| `approval.expired` | expiry; a `DecisionRecord` |
| `approval.cancelled` | cancel |
| `approval.flood` | one per trip |
| `illegal-transition-rejected` | §7.2 |
| `decision.evaluated` | the `ask` decision (with `ask_id`) and the later `allow_approved` / refusal at resolve |

Not produced in 0.1.0 (registered, unused): `approval.claimed`, `.assigned`, `.handoff`, `.needs-changes`, and the `grant.*` and `standing-rule-applied` types.

Proposed new types (Q19): a rejected-answer type and a `late-answer` type, plus a job-loss event. Whether the existing open `v1` payloads are filled in place or `v2` types are added is part of Q19, because `scripts/check_schema_changes.py` treats a shipped schema as immutable **[CONFIRM]** which ref counts as "shipped" for the approval schemas.

### 20.3 Config

The sections PRD 19 §5 already names: `[approval]`, `[approval.class.<name>]`, `[approval.roster.<tier>]`, `[channels.<name>]`, `[bus]`, and `[approval.throttle]`. PRD 19's defaults table writes the flood numbers as `[approval] flood`, and `config.py` has `Approval.flood`; the doc keeps the code's name. Existing keys: `class.<name>.ttl`, `class.<name>.warning_s`, `flood.burst`, `flood.per_minute`, `flood.window_s`. New keys M6 needs, names settled in Q8: floor and ceiling (Q3), roster, channels per class, ladder, `max_request_bytes`, retry numbers (Q16), the dedup window if it is not the request's own deadline (Q22), the bus driver, the escalation tiers. Config stays strict: an unknown key is an error. Which layers may set roster, ladder and channels is Q7.

### 20.4 CLI

Handlers for the commands already in the registry: `ask` (library-style, internal in 0.1.0), `approve <id>`, `deny <id> --reason`, `pending`, `channels` (lists channels and their assurance), `conformance approvals`. `--json` on read commands, `--dry-run` where they write, no `--yes` (§13). `checkpoint`, `grant`, `approvers init`, `train` are not built in M6.

## 21. Security notes and what the design does not prove

Mapping to the risks and threat rows M6 owns:

| Risk or threat | Control in this doc |
|---|---|
| K18 rubber-stamping | four-block card with decision-relevant fields, `unknown` shown, typed confirmation, required deny reason (§11, §13). The rubber-stamp report is not in 0.1.0. |
| K19 injection through request text | §11.4, the poisoned corpus (G6) |
| K20 noise leads people to mute channels | flood control, one event, one digest (§16) |
| K21 escalation on paper only | validation, `doctor` preview, the 3 a.m. fixture (§15.4) |
| STRIDE S: forged approver, forwarded link | claim plus authenticated principal, channel-scoped single-use claims, roster (§12) |
| STRIDE T: action swapped after approval | binding (§9) |
| STRIDE D: approval flood | §16 |
| STRIDE E: agent approves its own request | self-review (§12.5), no agent path to the answer pipeline (§13) |
| STRIDE S: local process forges trusted fields | trust computed, not declared (§5.5); socket peer uid; uid in throttle buckets (Q15) |
| STRIDE I: secrets in the request | redaction at intake, canary test (§5.4) |
| STRIDE E: confused deputy | claim bound to request and identity; typed confirmation; fingerprint (§13) |

Secrets: the claim secret is the only secret the stage handles. It is never logged, never in an error, never in the ledger, never in config or the environment, and never printed (I5, AP-22). A canary test plants the secret's value and scans the store, logs, ledger and every channel output.

**What it does not prove** (PRD 23 §5: "That the answer was a good one."). It proves an authenticated principal on the roster gave this answer to this exact action at this time. In 0.1.0 with only the terminal:

- A same-user agent can open `approvals.db` (mode `0600`, same uid), or drive a pseudo-terminal, and approve. PRD 25 lists "Without `run --user`, a same-user agent can open the `0600` store ... detected through the journal, not prevented." The design adds one detection: the enforcer's read of an approval can cross-check the ledger commit marker (Q20). It does not claim prevention.
- The terminal assurance is "OS user and TTY", attested by the client. The card says so (§14.2).
- **Self-review in a single-principal store (Q24).** The human at the terminal and the agent share one OS user. Whatever Q24 decides, the record must say it: either the answer is recorded `self_review=denied` and irreversible asks cannot be approved in 0.1.0, or the requester is the agent run (not a person) and the answer is recorded with `self_review=not_applicable` and the limit is written on the card and in the docs. A design that silently treats them as different people is ruled out.

## 22. Testing

The WBS rule: work test first, RED then GREEN, one ticket at a time; tests name the requirement ids they cover. No test below is written yet. Tests live under `tests/approve/` **[CONFIRM]** the test directory layout; the existing suites are `tests/intake/`, `tests/decide/`, `tests/golden/`, `tests/conformance/`.

### 22.1 The invariants and the tests that prove them

| Invariant | Statement | Proving test | What it asserts |
|---|---|---|---|
| **G6, I6** approval binding | "0 approvals usable for a different action; 0 approvals caused by text inside a request" (PRD 07 G6) | `test_binding_replay.py` and `test_poisoned_corpus.py` | Every case of the replay matrix (changed arguments, changed tool, changed verb, changed session, changed declaration digest, a reused approval, an approval of another request) resolves to deny. Every case of the poisoned corpus renders with all request text inside labelled untrusted values and ends with zero `approval.decided` events and no state change. |
| **G7, I6, D-8** timeout is deny | "0 paths from expiry to allow" (PRD 07 G7), "State-machine fuzz" | `test_state_fuzz.py` | A seeded random-walk fuzz (stdlib `random.Random`, committed seeds; `hypothesis` appears nowhere in `pyproject.toml` or `tests/`, so no new dev dependency is assumed) drives random sequences of: create, answer, claim use, escalate, cancel, expire, flood trip, scheduler restart, backward and forward clock jumps, store reopen, ledger failure. Invariants after every step: a request that has reached `expired` never reaches `approved`; terminal states never change; `approved` is reached only with a committed `approval.decided` record whose identity matches; every non-approved terminal state resolves to a deny. An exhaustive table test covers every `(state, edge)` pair and expects exactly the five legal edges. |
| **G30** approval scenarios | "Spoof, replay and forge matrix; poisoned-request corpus; flood pack; illegal transitions: all green" (PRD 07 G30) | `test_claims_matrix.py`, `test_poisoned_corpus.py`, `test_flood.py`, `test_state_fuzz.py` (illegal edges) | The spoof, replay and forge matrix has one row per attack (wrong secret, unknown id, replay of a used claim, replay after escalation, claim of another request, claim of another channel, forwarded claim presented by an off-roster or self-review principal, wrong action identity, stale tier, forged principal string, GET). Each row expects: the exact cause logged, the uniform outward body and timing for steps 1 and 2, and an unchanged request, answers and `used_at`. The 6.D0 rule is that these are the unit-level blockers; the scenario catalogue that packages them is M7 (7.13). |

### 22.2 Per work item

| Item | Test |
|---|---|
| 6.1 | malformed and oversize fuzz: every rejection names the field, store and event counts unchanged (IN-64) |
| 6.2 | an `ask` through the real pipeline creates one request; `ask_id` set; a shadow ask creates none |
| 6.3 | forged trusted fields render `unverified` (IN-62) |
| 6.4 | retry fixture: two identical asks, one request, one `approval.requested`, one delivery; a class with no channel is `channel_not_configured` and stores nothing |
| 6.5 | store conformance suite (§8.6); a failing driver is refused at load; a reopened store keeps pending requests; timers are exactly-once |
| 6.6 | exhaustive edge table and the fuzz above; a kill between `prepare` and the ledger append resolves to deny |
| 6.7 | binding replay matrix (G6); second consume is a deny |
| 6.8 | `FakeClock` fixtures: warning at T-60 s; restart past the deadline gives one `expired` with `scheduler-recovered`; backward jump does not extend; forward jump expires; the 0-expiries-to-allow property (G7) |
| 6.9 | expiry returns `human_approval_timeout`, `retryable=false` and a hint; cancel returns `cancelled`; an `unknown` `answered_by` is `null`, not blank |
| 6.10 | same-output fixture across the terminal and `MemoryChannel`; `NO_COLOR`; `--plain`; missing fields render `unknown` |
| 6.11 | poisoned corpus (G6); the caps show "+N chars omitted" |
| 6.12 | the spoof, replay and forge matrix; constant-time compare is used (a test patches `hmac.compare_digest` and asserts the call); a secret canary |
| 6.13 | one fixture per failure cause in §12.3; a snapshot test that only step 6 changes approval state |
| 6.14 | concurrent-answer fixture with N threads: one winner, N-1 `late-answer`; roster and self-review fixtures; quorum of 2 with distinct principals |
| 6.15 | CLI search test; non-TTY test; wrong, empty and replayed confirmation phrase; empty deny reason |
| 6.16 | a `MemoryChannel(can_answer=False)` cannot answer; every answer path goes through §12.3 |
| 6.17 | pseudo-terminal keyboard-only flow; non-TTY JSON and exit code; `pending` has no approve-all |
| 6.21 | the 3 a.m. fixture; ladder validation rejects empty tiers and non-increasing delays |
| 6.22 | the flood pack (§16.4); a pre-flood request answerable; another source unaffected; restart keeps bucket state |
| 6.23 | bus conformance on both drivers (§17.5) |
| 6.24 | compatibility generator tests: Claude Code approve is `fixture-verified` only with an approve case in the conformance result; a live record for Claude Code is rejected; the LangGraph approve cell is `live-verified` only with a run record naming `approve` |

### 22.3 Cross-cutting

- **I1 fail closed:** the approve rows of the fault matrix (§19), run as a fuzz over the fault list.
- **I2 no model in the trust path:** no import of a model client in `approve/` (a lint test over imports).
- **I3 honest unknown:** a card with no blast-radius source shows `unknown` for each member.
- **I5 and I9:** the canary test of §21 and §5.4.
- **I7 confirmations not requests:** approve cells in the compatibility table are labelled from evidence only (§18).
- **I10 one of each:** `scripts/check_one_of_each.py` still passes: one renderer, one state machine, one ledger, one config, one exit-code table. No second clock read, no second redactor.

Coverage target for M6 modules is 95% (6.C). `ruff` and `mypy --strict` are clean (6.L).

### 22.4 What M6 hands to M7

M7 (7.10, 7.13) builds the single-principal shape and the scenario catalogue. M6 hands over: the poisoned corpus under `tests/fixtures/approve/`, the spoof, replay and forge matrix as data, the flood pack, the illegal-edge table, and a fixture runner. "Self-asserted trust" and "console forgery" are AP-81 release blockers owned by M7. M6 covers self-asserted trust at §5.5. Console forgery is not an M6 surface.

### 22.5 Edge cases from the ticket

| Edge case | Where handled | Test |
|---|---|---|
| Two approvers at once | §8.4, §12.4 | concurrent-answer fixture |
| Answer after expiry | §12.3 step 4 | `late` fixture |
| Forwarded link | §12.1 (channel scope, POST only, no link in 0.1.0), §12.3 steps 3 and 5 | claim-on-wrong-channel and off-roster fixtures |
| Self-approval | §12.5 | requester answering an irreversible class |
| Clock jump during a wait | §10.4 | property test |
| Flood from one agent | §16 | flood pack |
| Channel down | §17.4 | delivery-failure fixture; request still expires |
| CI job cancelled | §7.5 (`checkpoint` itself is 0.1.1; Q23 for the run-end trigger) | cancel fixture |

## 23. Build order

One ticket at a time, test first (project rule). The dependency order, not a schedule:

1. 6.D0 reviewed, Q1 to Q24 answered.
2. Foundation: contract and models (6.1, 6.3, 6.9), the store protocol and the SQLite driver with the conformance suite (6.5), the new reason codes and event types (Q19), config keys (Q7, Q8).
3. State machine and binding (6.6, 6.7), then scheduler (6.8).
4. Intake (6.2, 6.4) with flood hook point, then flood control (6.22).
5. Card (6.10, 6.11), claims (6.12), answer pipeline (6.13, 6.14), anti-bypass (6.15).
6. Channel contract and the terminal (6.16, 6.17), the job bus and delivery (6.23), escalation (6.21).
7. Verification leg (6.24), then 6.T to 6.W.

6.24 comes last because it needs the whole path to exist. 6.22 comes before 6.10 to 6.17 only because flood control sits inside intake; it has no card dependency.

## 24. Open questions for the owner

Each is a choice the PRDs, decisions and WBS leave open, or a conflict among them. Each lists options and a recommendation.

> **Owner decision (2026-12-10): every recommendation below is accepted as written, Q24 = (a).** The body's `(Q<n>)` references now resolve to the recommendation. Three recommendations are conditional, and the condition is settled by the code, not by choice: **Q4 part 2** is (i) if the LangGraph wrapper lets the stage see the arguments that run, else (ii); **Q19 typing** is (a) if `scripts/check_schema_changes.py` does not yet treat the `approval.*.v1` schemas as shipped, else (b); **Q1's fall-back** stays `irreversible`, because Q24 = (a) keeps irreversible asks approvable. Whoever builds the ticket checks the condition, records the result in this section, and cites the file.

> Owner decision 2026-12-10: with no roster configured, a class's roster defaults to the store owner's OS user (single-principal store, AP-79).

> **Flood buckets, owner decision (2026-12-10, M6-CR-REV-4).** Only the agent and session buckets trip and hold for `window_s`. The env and uid buckets cap total volume (an ask over the cap is denied `flood_throttled`, with no trip, event or digest) and never block another source. Their own keys are `env_burst`, `env_per_minute`, `uid_burst` and `uid_per_minute` under `[approval.flood]`, default 5 times the agent burst and rate (100 and 50). Only an ask the narrow buckets admit spends from them (J5).

> **Q4 part 2, resolved (6.24 build, 2026-12-10): (i).** `GovernedToolNode` passes a builder's wrapper to the guard, which composes it inside itself and re-digests (`lifecycle.action_identity`) the request that reaches the real `execute`, so a changed argument is `deny_action_identity_mismatch` and the tool does not run (`src/agentgovern/intake/langgraph/toolnode.py`, `adapter.py` `_watched`); only a wrapper composed below an opaque `execute` by the caller (the bare `wrap_tool_call` functions) stays unseen, and that is the documented limit.

> **Q19 typing, resolved (6.1 build, 2026-12-10): (b).** `scripts/check_schema_changes.py` takes its base from `DEFAULT_BASES`, `origin/feat-v0.1.0` first, and the 13 `schemas/agentgovern.approval.*.v1.json` files with their changelogs are committed there (`git ls-tree -r origin/feat-v0.1.0 schemas/` lists 26 `approval.` files), so they are shipped and immutable; against `main` alone they would not be (0 files), but the script's default, `make check-schemas` and CI's push range all use the integration branch. The `v1` payloads stay open and empty; the typed ones are `v2` (`warned`, `escalated` and `flood` now, the rest when the item that writes the event fixes its fields), and the three new events are typed `v1`.

| # | Question | Options | Recommendation |
|---|---|---|---|
| **Q1** | How does an `ask` decision map to an approval class (deadline, roster, ladder)? The config classes are `irreversible`, `external-send`, `bulk`. Gate rules have reason codes `irreversible_action` and `human_gate_required` and carry declared classes `read`, `write`, `external_send`, `irreversible`, `money`. `bulk` has no producer. Many asks (prod infra, money, IAM, secrets, `default_ask`) fit none of the three. | (a) A shipped table keyed by gate rule id and reason code, with a fixed fall-back class for every other ask. (b) Owner config maps rule ids, reason codes or declared classes to classes, with a shipped default mapping. (c) Derive the class from `Decision.criticality` alone. | **(b)**, with the shipped mapping `irreversible_action` and declared `irreversible` and `money` to `irreversible`, `gate.external_send` to `external-send`, and every other ask to `irreversible` (the shortest deadline and strictest rules, so an unmapped ask fails toward more care). `bulk` is reachable only through owner mapping. **Depends on Q24:** if Q24 makes irreversible asks unapprovable in 0.1.0, this fall-back makes almost every ask unapprovable, and the fall-back must instead be `external-send`. Also, every `irreversible` ask carries a typed confirmation and a required deny reason (AP-25), so a wide fall-back adds friction to every ask (K18). |
| **Q2** | D-51 says `critical`-tier classes need 2 distinct approvers and WBS 6.14 says "any-one default, 2 for `critical`". AP-79 says 0.1.0 is single-principal per store, the only 0.1.0 channel is a terminal of one OS user, and AP-30 (dual control, quorum 2) is a 0.2.0 requirement. Which classes are `critical` tier, and what happens when the roster cannot supply 2 distinct principals? | (a) Build the 2-distinct-approver rule in M6 (§7.4). A class is `critical` tier only by explicit config (`tier = "critical"`), none by default. A `critical` class whose roster has fewer than 2 distinct principals is a config error at intake (like IN-65). Tested with test principals. (b) Same, but `critical` tier means `Decision.criticality = critical`. Every destructive-shell, money and irreversible gate rule is `critical`, so no such ask can be approved by one user. (c) Defer to AP-30 in 0.2.0 and amend D-51 and 6.14. | **(a)** |
| **Q3** | AP-4 gives default deadlines (5, 15, 30 min) and says "floor and ceiling" without values. How are the floor and ceiling set, and is an out-of-range producer or `expires_in` value clamped or rejected? | Values: (a) floor `warning_s` + 60 s, ceiling = the default ttl (a producer can only shorten); (b) floor 120 s, ceiling 2 x default ttl; (c) owner supplies six numbers. Out of range: (i) clamp and record the clamp in the event, (ii) reject with `request_invalid`. | **(a)** with **(i)**: the ceiling never allows a wait longer than the PRD default without an explicit config change, and a clamp fails toward deny. |
| **Q4** | **Part 1:** which fields make up `action_identity`? PRD 14 §4: `(tool, server, args_digest, run_id)`. AP-2: "tool, action, canonical arguments". M2 carry-overs add the session and the declaration digest (M2-CR-LG-6). The LangGraph digest today hashes `{id, action, tool, args_digest}`. **Part 2 (M2-CR-LG-11):** a builder's inner `wrap_tool_call` can change arguments after the decision. | Part 1: (a) PRD 14 literally: `tool, server, args_digest, run_id`. (b) (a) plus `action = [domain, verb]`. (c) (b) plus `session_id` and the tool-declaration digest. The harness call id (`Action.id`) stays out in every option. Part 2: (i) re-digest at execute time and deny on a difference from the approved identity; (ii) document it as a limit. | Part 1: **(c)**. It matches AP-2 and closes M2-CR-LG-6, and leaving out the call id lets a retried Claude Code call (new `tool_use_id`) match its approval. `action.id` leaves the LangGraph digest. Part 2: **(i)** if the LangGraph wrapper API lets the stage see the arguments that run **[CONFIRM]**, because I6 says "bound to the exact action"; otherwise (ii). |
| **Q5** | The Claude Code guard hook answers within 100 ms and never prints an allow. A request needs minutes of human time. How does Claude Code approve work? | (a) **Deny-then-retry:** the first call raises the request and is denied `human_approval_required` with the request id and a rescope hint "retry the same call after approval"; the retry has the same `action_identity`, finds the `approved` and unconsumed request and is allowed once (the hook prints no output on an allow, as intake §6.2 says, so Claude Code's own permission rules still apply). (b) Hold the hook open up to the class deadline, which breaks the 100 ms and 5 s settings budgets of intake §6.4. (c) Map `ask` to the harness's own `ask` prompt, which intake Q2 rejected because that approval is not bound or recorded. | **(a)**. Its cost is that Claude Code must retry; the refusal text tells the model to. It needs Q4 to leave `Action.id` out. The model does not know when the human answered, so the refusal text must say "stop and ask the user to approve `req_…` with `agentgovern pending`, then retry", not "retry". Otherwise the model retries in a loop. Each retry while pending is an IN-63 dedup hit (same identity and session), so it consumes no flood token and notifies nobody, and it is denied `deny_request_pending`. A retry with changed arguments is a new identity and a new request. |
| **Q6** | What does library `ask(action, ctx)` do when policy would not itself ask? PRD 05 says the stage "never upgrades a deny". | (a) Evaluate the action to fill the trusted fields. A policy `deny` returns a deny resolution at once and creates no request; any other outcome creates a request, because the caller asked for a human. (b) Create a request only when the evaluation is `ask`; otherwise return the evaluation's outcome. (c) Always create a request with caller-supplied fields, all `unverified`. | **(a)**: a deny is never upgraded, and an explicit human check is honoured. |
| **Q7** | Which config layers may set the roster, ladder, channels and class deadlines? `.agentgovern/config.toml` sits in the project, where the agent can write. M4 decision C9 restricted `required_signers` to defaults, user layer and environment. | (a) Roster, ladder, channels and ceilings are read only from defaults, system, user and environment, never the project layer; the project layer may only shorten a deadline. (b) All layers. (c) Project layer allowed for ladder and channels but never for rosters. | **(a)**, with a reader like `policy_required_signers`. An agent that can edit the project config must not be able to add itself to a roster. |
| **Q8** | Config key shape for rosters and ladders. PRD 19 §5 names `[approval.class.<name>]` and `[approval.roster.<tier>]`, and AP-24 wants a roster per class. | (a) `[approval.roster.<name>]` defines a named roster; `[approval.class.<c>]` and each ladder tier refer to rosters by name (`tier 1 = "buddy"`, `tier 2 = "on-call"`). (b) Roster inline in each class. (c) Roster keyed by class name. | **(a)**: it matches the PRD section name and the buddy, on-call, channel wording of AP-42. |
| **Q9** | How does a request reach a terminal in 0.1.0 when the daemon has no way to push to a tty? | (a) Pull: the approver runs `agentgovern pending`; nothing is pushed. A library script waiting in a TTY renders its own card. (b) Push: the daemon writes the card to the approver's tty. (c) Pull plus a bell or notice on a terminal that already has `pending --watch` open. | **(a)**. Writing to another tty is itself an injection route. The cost is that a waiting approver must already have `pending` open. A desktop wake-up is 0.2.0 (AP-40). |
| **Q10** | The claim secret is "never printed or placed in env" (AP-22) yet the terminal answer needs a claim. | (a) The terminal client asks the daemon (`open` op) after the peer-uid check; the daemon issues a claim for `channel = terminal` and returns the secret over the socket. The client holds it in memory and sends it back in `answer`; a re-open revokes the unused earlier terminal claim of that request. (b) Pre-issue at delivery and let any local client fetch it. (c) No secret for the terminal; the answer relies on the socket peer uid alone. | **(a)**. (c) would leave the terminal as the one channel with no claim, against AP-20 and PRD 06 §4. |
| **Q11** | A non-TTY `approve`, `deny` or `pending` run. WBS 6.17: "non-TTY = structured JSON + exit 5". PRD 19 §2: "no TTY for a required confirmation" is 4 (`FAIL_CLOSED`). | (a) Exit 5 for a listing or a request that needs only a keypress, exit 4 when a typed confirmation or deny reason was required. (b) Always 5. (c) Always 4. | **(a)**: it reconciles both texts, because 5 means "nothing decided, still pending" and 4 means "a required confirmation could not be done". |
| **Q12** | What is the "action's short name" typed for an irreversible approval (AP-25)? | (a) `domain.verb`, for example `db.drop`. (b) The last 8 hex of the action identity. (c) The tool name. | **(a)**: it makes the approver read what is being done, and the agent cannot influence it (it comes from the normalizer). The 8 hex suffix stays on the card as AP-13 says. |
| **Q13** | Card detail the PRD leaves open: N for "last N calls", the length caps of untrusted strings, and the 0.1.0 source of blast radius and the session block (no freeze, resource model or counters exist yet, §2). | (a) N = 5; per-string cap 200 characters; arguments block cap 1,024 characters; blast radius `reversibility` from the declared or gate class only, everything else `unknown`; session tail from the ledger's recent decision records for the session, by `domain.verb` and tool. (b) Same caps, but the session block always `unknown` until a source exists. (c) Owner picks the numbers. | **(a)** |
| **Q14** | What does an escalation ladder mean when the only 0.1.0 channel is a local terminal and the store is single-principal (AP-79)? | (a) A tier is `{delay, roster, channels}`; on a terminal-only install a second tier widens the roster and re-lists the request marked "escalated". (b) The ladder is built and fully tested with test channels; a terminal-only install may configure more than one tier, and `doctor` warns that every tier reaches the same terminal. (c) Reject more than one tier unless a second answering channel is enabled. | **(b)**: it keeps the K21 validation and the 3 a.m. fixture real, and does not pretend a second person exists. |
| **Q15** | Flood semantics beyond the defaults (burst 20, 10 per minute, 30 s window): how the three buckets combine, what "trip" does, and what coalescing covers, and whether the producer's uid is also a bucket key (PRD 25: "uid in throttle buckets"). A plain token bucket with refill 10 per minute lets about 25 of 200 asks through in 30 s, not the 20 of J5. | (a) A request needs a token from each applicable bucket; an empty bucket trips that key for `window_s`, during which every new ask from the key is denied; the trip writes one event; after the window the bucket refills at `per_minute`. Coalescing is by `action_identity` only (the IN-63 dedup); similar asks with other arguments are counted in the digest, never merged into one request. (b) Plain token bucket, no trip state. (c) As (a), with coalescing by `(agent, tool, verb)` into one request. | **(a)**: it gives J5's 20 and 180. (c) would let one approval stand for different actions, which breaks binding. |
| **Q16** | Delivery retry numbers (AP-44 says "bounded retry"). | (a) 3 attempts per channel, backoff 1 s, 5 s, 25 s, then fail over. (b) 5 attempts, 1 s doubling. (c) Owner picks. | **(a)**, as config keys under `[bus]`. |
| **Q17** | Where does `ApprovalStore.append_event` write? PRD 15 gives the store `append_event` (gapless seq) and `export_session`, while I10 says one ledger. | (a) The SQLite driver has no event table: `append_event` appends to the ledger and returns its seq, and `export_session` reads the ledger by session. (b) The store keeps its own gapless transition journal next to the request row, and the ledger gets the same events through the commit protocol. | **(a)**: one place for events (I10), no second history to reconcile after a crash. |
| **Q18** | Where is the failed-attempt counter for claim lockout (PRD 06 §4: "per-claim attempt counters with lockout"), and what is the threshold? AP-21 says steps 1 to 5 only verify. | (a) A counter column on the claim row, written on failure (a write outside step 6, claim row only); lock the claim after 5 failures. (b) In-memory per process, reset on restart; lock after 5. (c) No counter; lockout from counting rejected-attempt events. | **(b)**, threshold 5. It keeps the "request state, answers and `used_at` unchanged" property exact. A 128-bit secret is not brute-forceable, so the counter limits noise, not guessing. |
| **Q19** | New reason codes and event types, and how the empty `approval.*.v1` payloads become typed. | Codes (§20.1): `request_invalid`, `channel_not_configured`, `request_cancelled`, `crash_recovered`, `claim_invalid`, `claim_scope_mismatch`, `confirmation_required`, `approval_store_unavailable`. Events: `approval.answer-rejected`, `approval.late-answer`, a job-loss event. The registered `late` reads "The approval arrived after the request expired"; the lost race (§12.4) also uses it, so its description widens to "The answer arrived after the request was resolved or expired" (a text change, no new code). Typing: (a) fill the open `approval.*.v1` payloads additively and regenerate the schemas; (b) add `v2` types, keeping `v1` empty. | Accept the codes and events as listed. **(a)** if `check_schema_changes.py` does not yet treat the approval schemas as shipped, else **(b)**. |
| **Q20** | Should the enforcer's read of an `approved` request cross-check the ledger commit marker, so a store row flipped by a same-user process is not enough? | (a) Yes: the allow is given only when the ledger holds the `approval.decided` record for the request and identity. (b) No: the store row decides. | **(a)**. It costs one ledger lookup per approved allow and turns a silent store edit into a detectable deny. It is detection against a same-user adversary, not prevention (§21). |
| **Q21** | Claim secret hashing and the `secrets/claims.key` file (PRD 14 §10a: "HMAC secret for claim derivation"). AP-22 says 128 random bits "stored as a hash". | (a) `secret_hash = HMAC-SHA256(claims.key, secret)`; the key is created `0600` on first use like `local-digest.key`. (b) Plain SHA-256, no key file. (c) Derive the secret from the key (conflicts with "128 random bits from the OS CSPRNG"). | **(a)**: a leaked database alone does not allow offline checking of guesses, and it uses the file the PRD already lists. |
| **Q22** | The dedup window of IN-63 ("the same `action_identity` and session inside the dedup window return the same request id"). The ledger's existing `dedup_window_seconds` (24 h) is a different thing. A consumed approval must not be returned for a new identical call. | (a) The window is the request's own life: a request matches while `now < expires_at`, in any state except `approved` and already consumed. After a human deny or a flood denial, an identical retry inside the window returns the same denied request and asks nobody again. (b) A new `[approval] dedup_window_s` key with a fixed default. (c) Reuse `[ledger] dedup_window_seconds`. | **(a)**: no new knob, and repeated asks cannot re-notify (K20). |
| **Q23** | Cancel triggers in 0.1.0 (AP-7 "never an orphaned pending request"). | (a) Explicit `cancel()` or the socket `cancel` op only. (b) (a) plus: a run or session end, including the abandoned sweep, cancels that run's pending requests. (c) (b) plus a producer socket disconnect. | **(b)**. It stops a human from being asked to approve an action whose agent is gone. A disconnect is too easy to cause to be a cancel trigger. |
| **Q24** | **Blocker.** Who is the "requester" for self-review (AP-24, PRD 23 §1) in 0.1.0? The only principal that can answer is the OS user who owns the store (the socket accepts only the daemon's uid), and the agent runs as that same user (AP-79; `run --user` is 0.1.1). If requester = that OS user, self-review denies **every** irreversible approval in 0.1.0. §12.5, §21. | (a) Requester = the agent run, not a person. In 0.1.0 the human at the TTY is never the requester, so self-review does not fire; the answer is recorded `self_review=not_applicable`, and the card and `docs/reference/channels.md` state that the agent and the approver share one OS user. The agent is kept from approving its own request by the claim and the TTY requirement (§13), not by self-review. (b) Requester = the OS user. Irreversible asks cannot be approved in 0.1.0; they always end `denied` or `expired`; this is written into the release notes and the Q1 fall-back moves to `external-send`. (c) Requester = the OS user, and 0.1.0 ships `self_review = "allowed"` as the default for irreversible classes in a single-principal store, recorded `self_review=allowed` on every answer. This amends AP-24's "denied by default". | **(a)**. (b) ships an approval stage that cannot approve the most important class. (c) changes a must requirement. (a) keeps AP-24 as written for 0.1.1, when `run --user` and other channels make the requester a different person, and states the 0.1.0 limit honestly. |
