# Approval states

> **BLUF:** a request is created `pending` and ends in exactly one of five terminal states. Only `approved` is an allow. `approved` is reached by one route, the answer commit, which is a ledger transaction: an approval that cannot be recorded does not exist. Every other end is a deny, and holds even when the ledger is down. Expiry is true on every read, whether or not a scheduler runs. An approval is bound to the exact action and can be used once. This page is checked against `approve/lifecycle.py`, `scheduler.py`, `store/` and `answer.py`, not against the design. Where they differ, see [Differs from the design](#differs-from-the-design).

Scope: the state graph, illegal transitions, quorum, cancellation, crash recovery, lazy expiry, binding and single use, and the events each change writes. The documents are in [approval contract](approval-contract.md). Who may answer is in [channels](channels.md). Ladder moves and flood control are in [escalation and flood](escalation-and-flood.md). Background and reasons: [design/approve.md](../design/approve.md) §7 to §10. Requirements: AP-1 to AP-8, AP-23.

## The graph, version 1

`pending` is the only entry and the only state with edges. Five edges leave it. Nothing leaves a terminal state, and `pending` has no edge to itself.

| Edge | To | Taken by | Ledger event |
|---|---|---|---|
| `approve` | `approved` | The answer commit, when the quorum is met | `approval.decided`, `final = true`, `status = approved` |
| `deny` | `denied` | The answer commit of any valid deny, or crash recovery | `approval.decided`, `final = true`, `status = denied`, `reason_code` `deny_denied` or `crash_recovered` |
| `expire` | `expired` | The scheduler, or a read past the deadline (lazy expiry) | `approval.expired` |
| `cancel` | `cancelled` | The producer that raised the request, or the end of its run | `approval.cancelled` |
| `flood_deny` | `flood_denied` | Flood control, in the transaction that creates the request | none per request; one `approval.flood` per trip |

`delivered`, `warned` and `escalated` are events, not states. The graph version, `1`, is stored on each request, written into every transition event and recorded in the store's `meta` table. A store written by another graph version is refused at open (`approval_store_unavailable`).

`flood_denied` is the odd edge. A denied ask is stored once, already resolved, in the create transaction. It is never visible as `pending`, and the edge is not taken through `transition`.

**One function changes state.** `lifecycle.transition` reads the edge table, writes the resolution and the event with one compare-and-set on the store (`cas_status`), and returns whether this call won. The first caller wins and every other gets `False`. It is the only caller of `cas_status`. The `approve` edge is refused there: approval is reached only through the answer commit.

## Illegal transitions

An edge that is not in the table is refused. That is any edge out of a terminal state, any edge to a state the graph does not have, and the `approve` edge through `transition`. The call returns `False`, changes nothing, and writes `agentgovern.illegal-transition-rejected.v1`:

| Field | Value |
|---|---|
| `request_id`, `from`, `edge`, `graph_version` | the request, its state, the edge asked for, `1` |
| `caller` | `lifecycle`, `lazy-expiry`, `scheduler`, `producer`, `commit_answer` or `intake` |
| `why` | `the graph has no such edge`, or `approval is reached only by the answer commit` |

A request that is not found, and a race this call lost, also return `False` and write nothing. An event the ledger cannot take never breaks the caller.

Three things look like illegal transitions and are not:

- **An answer to a request that is no longer pending** stops at step 4 of the answer pipeline as `late`, with an `approval.late-answer` observation ([channels](channels.md#how-an-answer-is-accepted)).
- **A job redelivered against a resolved request** is a logged no-op in the bus consumer.
- **A cancel of a request that is already resolved** is an illegal edge, and does write the event above. The library `cancel()` then returns the stored resolution, and the socket `cancel` op refuses with `request_not_decisionable`.

## Timeout is deny on every path

- Every state that is not `approved` is a deny to the enforcer.
- `expire`, `cancel`, `flood_deny` and a human deny hold in the store when the ledger is down. The change and its event commit together in the store (the outbox). The event reaches the ledger when it can, in order. Callers try to flush it after each change, and the scheduler on each pass.
- `approved` needs the ledger. If the ledger cannot take the answer, nothing is approved and the request is denied (`crash_recovered`).
- A commit that lands after the deadline is not an approval. `prepare` refuses an answer at or past `expires_at` (`late`). An answer prepared before the deadline is committed by `finalize` even if the clock crosses the deadline in between: the decision was made under the commit lock and the ledger already holds it, so the store ends `approved` and agrees with the ledger. The deadline is enforced where an approval is used. `consume` denies `human_approval_timeout` once `now >= expires_at`, and nothing is consumed. `expire` and `cancel` take the same commit lock, so they cannot land between the commit marker and `finalize`.
- Effective time never goes back. The store reads time through one guard whose value is the later of the clock and a persisted high-water mark. A backward jump cannot extend a deadline, and a forward jump expires the request and cannot revive one, because terminal has no edges.
- A check that can allow (an answer, a claim, `consume`) fails closed when the guard cannot persist its mark. A check that can only expire or deny uses the in-memory mark instead.

## Quorum

A class is `critical` only when config says so (`[approval.class.<name>] critical = true`). It then needs 2 distinct approvers, and its tier-1 roster must have at least 2 distinct members, or intake refuses the class (`config_invalid`). Every other class needs one. A class with no roster set has one approver, the store owner ([channels](channels.md#who-may-answer-the-roster)), so a `critical` class needs a roster from a trusted layer.

- The first valid `deny` commits `denied` at once. A deny cannot be out-voted.
- With a quorum of 2, a first approve is committed to `answers` (an `approval.decided` record with `final = false`, `status = pending`) and the request stays `pending`. There is no half-approved state.
- The second approve from a different principal commits `approved`. Distinct principals are counted across all answers, whatever their ladder tier.
- A principal answers once. A second answer is refused at step 5 (`request_not_decisionable`).
- A quorum that is not met by the deadline is `expired`.

## Cancellation

`cancel(request_id, run_id)` takes the `cancel` edge only when `run_id` is the run that raised the request (`ctx.run_id`). Another run, or no such request, gets nothing: the library frame refuses `deny_request_unknown`, the socket op `request_not_decisionable`. The result is `cancelled` with `request_cancelled`, never an orphaned pending request.

The library `request.cancel()` and the socket `cancel` op are the producer's triggers. A run or session end is the other (Q23 (b)): when the intake pipeline ends a run, it cancels that run's pending requests, and only those (`ctx.run_id` is the ended run, or one of its subagent runs). The ends are a `SessionEnd` frame, a `SessionStart` that replaces the open run (resume, clear) and the abandoned sweep. The edge is the same `cancel`: `cancelled`, `request_cancelled`, one `approval.cancelled`. A cancel that fails is logged and never stops the end from being recorded; the request then expires at its deadline, which is a deny. Library mode ends runs only by the first two, because it runs no sweep. A request whose run never ends in the record (an `ask()` with a `ctx` that no hook frame opened) is cancelled only by `cancel()` or by its deadline.

## The answer commit and crash recovery

The commit is one ledger transaction around the store's change (`commit_answer`), taken under the store's commit lock, one at a time:

1. The request is read again. If it is not pending, the answer lost (`late`).
2. `prepare` makes the answer durable as pending and reserves the request in one write: the request must be pending and inside its deadline, hold no other reservation, and not have been answered by this principal. The reservation is the `tx_pending` column.
3. `approval.decided` is appended to the ledger. It is the commit marker, and the last record of the transaction. Its key is the answer's own id, so the two answers of a quorum are two transactions.
4. `finalize` applies the answer: `approved`, `denied`, or only logged in `answers` when the quorum is not met.

| Failure | Result |
|---|---|
| Another answer got there first, or the request is resolved or past its deadline | The answer is `late`. It is told who answered and when. Nothing changes. |
| The same principal answers again | `request_not_decisionable`. Nothing changes. |
| The append fails in process | The reservation is aborted. The request is `denied` with `crash_recovered`. |
| A crash after `prepare`, before the append | On the next start the prepared answer has no marker in the ledger, so it is aborted. `denied` with `crash_recovered`. |
| A crash after the append, before `finalize` | The marker is in the ledger, so recovery finalizes the answer. |

Recovery (`lifecycle.recover`) runs when the stage opens, before any request is served. It finishes or rolls back every prepared answer, then flushes the outbox. The approver's lost answer is not replayed: the agent has to ask again. A transient ledger fault therefore ends a request, which is the price of failing closed.

## Lazy expiry and timers

The deadline is an absolute instant, stored with the request and never changed. Warning and escalation instants are stored the same way and recomputed from the store on start. No monotonic reading is stored.

**Lazy expiry.** Every read that can lead to an allow checks the deadline itself: `get`, `consume`, `prepare`, a claim issue and answer step 4. A `pending` request past `expires_at` is moved to `expired` on that read and returned as expired. The scheduler only makes expiry timely and writes the event on time. It is never what makes expiry true, so the library mode, where no scheduler outlives the caller's process, is as safe as the daemon. `list_pending` does not list a request past its deadline.

**The scheduler.** One runs in the process that holds the store. The daemon runs it on its own thread. The library runs one pass after each frame. Each pass does three things:

| Timer | What fires |
|---|---|
| `expire` | The `expire` edge, then the event |
| `warn` | `approval.warned`, and one `warn` job for every enabled channel of the request's current tier. `warn_at` is `warning_s` before the deadline, never before creation, and absent when `warning_s` is 0. A warning is advisory and is not retried. |
| `escalate` | The ladder move ([escalation and flood](escalation-and-flood.md#tier-moves)) |

**Recovery on start.** A timer already past when the scheduler starts fires once, and its event carries `marker = scheduler-recovered`. "Once" is a compare-and-set: the state for expiry, and a per-timer fired column for warn and escalate. A request that is overdue at start is expired, not warned or escalated. A restart in the middle, or a second scheduler, cannot fire a timer twice.

**A clock the guard cannot persist.** The pass is `degraded`: only expiry runs, by the in-memory time.

## Binding and single use

An approval covers one exact action. The identity is `canonical.digest` of seven values, computed by the stage and never taken from a producer (a socket `create` that carries one is refused `request_invalid`):

`[tool, server, [domain, verb], args_digest, run_id, session_id, declaration digest or null]`

`args_digest` is the keyed digest of the unredacted arguments, so two different secrets that redact alike have different identities. For a request a producer made with `create`, the daemon computes that digest from the producer's `arguments` under the store key, and `consume` recomputes it from the `arguments` the producer sends again. The harness call id is not an input, so a retried call finds its approval. The card shows the last 8 hex characters.

`consume(request_id, action)` is what the enforcer calls for the call it is about to run. It allows for exactly one reason and denies for everything else. The checks run in this order:

| # | Check | Deny |
|---|---|---|
| 1 | The request exists (lazy expiry has run) | `deny_request_unknown` |
| 2 | Its identity equals the one computed from this call | `deny_action_identity_mismatch` |
| 3 | It is not still pending | `deny_request_pending` |
| 4 | It is `approved` | the stored reason: `deny_denied`, `human_approval_timeout`, `request_cancelled`, `flood_throttled` or `crash_recovered` |
| 5 | It was not already used | `request_not_decisionable` |
| 6 | `now < expires_at` | `human_approval_timeout` (the state stays `approved`; nothing is used) |
| 7 | The ledger holds the final `approved` `approval.decided` record for this request and identity | `request_not_decisionable` |
| 8 | The store's one atomic update wins: state `approved`, unused, identity equal, `now < expires_at` | `request_not_decisionable` |

A call that passes all eight is allowed once, `allow_approved`. Two retries at once cannot both run. An approved request that is never used ends at its deadline and cannot be used after it.

Check 7 is detection, not prevention. A row flipped by another process under the same OS user is a deny, not an allow, because the ledger has no matching record. See the limit in [channels](channels.md#the-limit-in-010).

## Events

All are written through the one ledger. Types are in [events.md](events.md).

| Event | Written when |
|---|---|
| `approval.requested` | A request is created. Not for an identical retry, and not for a flood-denied ask. |
| `approval.delivered`, `approval.delivery-failed` | Each delivery attempt, and the flood digest |
| `approval.warned` (v2) | At `warn_at` |
| `approval.escalated` (v2) | A ladder tier move |
| `approval.decided` | An answer commit (approve, deny, or a quorum answer that leaves the request pending), and the `crash_recovered` deny |
| `approval.expired` | The `expire` edge |
| `approval.cancelled` | The `cancel` edge |
| `approval.flood` (v2) | One per flood trip |
| `approval.answer-rejected` | An answer failed a step of the pipeline |
| `approval.late-answer` | An answer arrived after the request was resolved or expired |
| `approval.job-lost` | The bus lost a job (queue overflow, an unreadable job file, a failed publish or a job for an unknown request); written as `job-lost.v2` |
| `illegal-transition-rejected` | See above |

`approval.requested` carries `request_id`, `action_identity`, `class`, `tier`, `expires_at`, `reason_code`, `criticality`, `matched_rule` and `clamp`. `clamp` is `null`, or the producer's requested deadline, the one applied and the floor and ceiling when a producer deadline was moved.

The `approval.decided` of an answer also carries `answer_id`, `value`, `principal`, `channel`, `tier`, `claim_id`, `answered_at`, `reason_code`, and the fields `self_review`, `roster_version` and `assurance_tier`.

Events that name a request carry its run context, so `export_session` finds them by session.

## Differs from the design

| Where | Design | Code |
|---|---|---|
| Store tables (§8.2) | A `timers` table | There is none. The timers are columns of `requests`, with a fired column each for warn and escalate. |
| Expiry latch (§7.3, §10.3) | The scheduler wraps each deadline in an `ExpiryLatch` | Nothing in `approve/` uses it. Expiry is sticky because terminal has no edges and the time guard never goes back. |
| Commit key (§8.4) | `(approval.decided, request_id)` | `(approval.decided, answer_id)`, so each answer of a quorum is its own transaction. |
| Producer identity (§9.1) | Computed by the daemon from the keyed digest of the arguments; a producer-supplied one is refused | See [approval contract](approval-contract.md#differs-from-the-design). |
