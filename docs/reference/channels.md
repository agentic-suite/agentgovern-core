# Approval channels

> **BLUF:** a channel carries a request card to a human and, if it can answer, carries the answer back. 0.1.0 builds one: the terminal. It is pull, not push: the human runs `agentgovern pending` and answers there. An answer passes six checks in a fixed order, and the first failure stops it with one uniform error. The terminal's assurance is the OS user plus a TTY (T1). It does not stop a process that runs as the same OS user as the approver, and in 0.1.0 the agent and the approver share one OS user (Q24). This page is checked against `approve/channels/`, `answer.py`, `claims.py`, `guard.py` and `intake/ask.py`, not against the design. Where they differ, see [Differs from the design](#differs-from-the-design).

Scope: the channel contract, the assurance table, the terminal channel, keys, `pending`, non-TTY exits, the roster, claims, the answer pipeline, the socket `ask` ops and the limit. The states are in [approval states](approval-states.md). The ladder and flood control are in [escalation and flood](escalation-and-flood.md). Command flags are in [cli.md](cli.md#approval-commands-built-in-m6). Wire format of the socket is in [socket-protocol.md](socket-protocol.md). Background and reasons: [design/approve.md](../design/approve.md) §12 to §14, §21. Requirements: AP-20 to AP-27, AP-40.

## The channel contract

A channel is a class with these members (`approve/channels/base.py`).

| Member | Meaning |
|---|---|
| `name` | The channel name used in config (`terminal`) |
| `can_answer` | `True` if a human can answer through it. A display-only channel is `False`. |
| `assurance` | The assurance string of the channel, shown on the card |
| `await deliver(card, claim)` | Shows the card. Returns a `Delivery` that says delivered or failed, with a cause. It never raises for a delivery failure. |
| `authenticate(raw, peer)` | Only for a channel that answers. Proves who sent the raw answer, before anything in it is parsed. Returns the authenticated sender or `None`. |

Rules:

- `authenticate` runs before parsing. A display-only channel is never asked: `authenticate_answer` treats it as a failed authentication.
- A channel never decides. It carries the card out and the answer in; the answer pipeline decides.
- A delivery failure is an event (`approval.delivery-failed`), not an error to the caller. Retry and failover are in [escalation and flood](escalation-and-flood.md#delivery-retry-and-failover).
- `MemoryChannel` is the test fake. `check_channel` is the conformance helper that a new channel has to pass.

## Assurance by channel

| Channel | Answers | Tier | Release |
|---|---|---|---|
| `terminal` | yes | T1, "terminal (OS user + TTY, T1)" | 0.1.0 |
| `desktop` | no (a notice that points to the terminal) | T2 | 0.2.0 |
| `webhook` | yes | none | 0.1.1 |
| `chat` | yes | T3 | after 0.1.0 |
| `ci` | no | none | 0.1.1 |

Only `terminal` is built. A class that names any other channel in `channels` is refused (`channel_not_configured`). The `channels` command lists them ([cli.md](cli.md#approval-commands-built-in-m6)).

## Who may answer: the roster

A roster is a named list of OS user names. Each class names its tier-1 roster, and each ladder tier names its own. Rules:

- The roster is read from trusted config on every answer, never cached. A change takes effect on the next answer, in both directions (AP-23).
- A principal that is not on the roster of the request's **current tier** is refused (`off_roster`).
- Rosters are read only from the defaults, the system file, the user config and the environment (Q7). The project layer, which an agent can write, never adds an approver.
- A class with no approver at all cannot be answered. Intake refuses it.
- A `critical` class needs 2 distinct approvers. See [quorum](approval-states.md#quorum).

**Default roster (owner decision 2026-12-10, AP-79).** When a class sets no roster, its roster is the one OS user who owns the store. That is the daemon's user, and it is the principal the terminal authenticates. This is the single-principal store of AP-79. A roster set in a trusted layer replaces the default, and the project layer cannot add anyone. Keys are in [configuration.md](configuration.md#approval). `[CONFIRM]` The default is built in parallel to this page. The code at `519ea377` refuses a class with no roster (`config_invalid`), so verify this paragraph against the merged code.

### Who can answer in 0.1.0

Only the store owner. One store belongs to one OS user (AP-79; [state-layout.md](state-layout.md#one-store-one-os-user)). The daemon's socket lives in that user's own runtime directory and accepts only connections from that uid, and the terminal authenticates the OS user and a TTY that user owns. A command run by any other user, root included, is refused with `store_not_owned` before it reaches the daemon.

So a roster that names a person other than the store owner cannot work in 0.1.0: that person can never reach the daemon, and a request that waits on them expires to deny. A `critical` class needs two distinct principals, which a single-principal store cannot give. `agentgovern doctor` warns about such a roster in the `approve.roster` check and says which names it found. Name the store owner on the roster, or remove the others. Several approvers sharing one daemon come after 0.1.0.

Self-review: the requester of a request is the agent run, never the human at the terminal. The self-review check therefore does not fire in 0.1.0 (`self_review = not_applicable` on the answer record).

## The terminal channel

The terminal is pull. `deliver` writes nothing to any TTY. A request becomes visible when a human runs `agentgovern pending`, which reads the store through the `ask` socket phase and shows each request as a card.

**Principal.** The principal is the OS user name of the peer uid of the socket (`principal_name`). If the uid has no name, it is `uid:<n>`. The daemon checks the peer uid on every op and fails closed on a mismatch.

**TTY.** The client reports its terminal as `{path, owned}`, where `owned` says the TTY belongs to the user. The daemon cannot verify that report. An answer from a client with no TTY on both stdin and stdout is refused as `confirmation_required` (exit 4) or `human_approval_required` (exit 5).

**Keys.** The card shows the keys only for a pending request on a channel that can answer.

| Key | Action |
|---|---|
| `a` | Approve. For an `irreversible` class, first asks for the typed confirmation. |
| `d` | Deny. Asks for a reason, which must not be blank. |
| `?` | Show the detail of the card |
| `q` | Leave the request pending |

Any other key does nothing, including an escape sequence. The key legend is `a approve, d deny, ? detail, q leave pending`.

In the list view of `pending`: a number opens that row, `r` refreshes and `q` quits. There is no approve-all and no bulk key.

**Typed confirmation.** For a request of the `irreversible` class (a fixed set; the class name is not configurable), approval needs the typed text `domain.verb` of the action. It is compared exactly, with no trimming and no case folding. A deny always needs a non-blank reason. The stored record keeps a digest of the reason, never the text.

**Guard (no bypass).** There is no flag, key or environment variable that approves without a human at a TTY (AP-25). The CLI has no `--yes`, `--force`, `--all`, `--as` or `--principal`, and `tests/approve/test_cli_no_bypass.py` fails if one appears. A structured answer carries only `request_id`, `claim`, `action_identity`, `value` and, optionally, `reason` and `confirmation`. It has no principal field, so a caller cannot name who answered.

## Non-TTY behaviour and exit codes

| Command | In a TTY | Without a TTY, or with `--json` |
|---|---|---|
| `pending` | Interactive list | Prints `approval-pending/1.0` JSON. Exit 5 if any request is pending, 0 if none. |
| `approve <id>`, `deny <id>` | The card and the keys | Prints JSON. Exit 5, or 4 if a typed confirmation or a deny reason was needed. Nothing is answered. |
| `approve`, `deny` on a resolved request | n/a | Prints the resolution and exits with its code (0 approved, 3 any other) |
| any of the above with `--dry-run` | n/a | Prints "would open ..." and exits 0 |
| `channels --json` | n/a | Prints the `channels/1.0` document |
| `conformance approvals` | n/a | Prints `approval-conformance/1.0`. Exit 0, or 14 on a finding. |

An interrupt (`KeyboardInterrupt`) in the interactive flow exits 5 and leaves the request pending. Exit codes are in [exit-codes.md](exit-codes.md).

## How an answer is accepted

An answer is accepted only by the `AnswerPipeline`, in six steps. The first failure stops it. Nothing after a failed step runs.

| # | Step | Failure cause |
|---|---|---|
| 1 | Channel authenticity: the sender is who the channel says | `bad_signature`; for a terminal client with no TTY, `confirmation_required` |
| 2 | The claim is valid: known, unused, for this request, tier and channel, and not locked out | `claim_invalid` |
| 3 | Binding: the answer names the request's own action identity, and the claim's scope matches | `claim_scope_mismatch`, `deny_action_identity_mismatch` |
| 4 | State and deadline: the request is pending and inside its deadline | `late` |
| 5 | Principal: on the roster of the current tier; not self-review; not a repeat; typed confirmation or deny reason given | `off_roster`, `self_review`, `request_not_decisionable` (a repeat principal), `confirmation_required` |
| 6 | Commit: the answer commit under the store's lock ([approval states](approval-states.md#the-answer-commit-and-crash-recovery)). The commit step checks again under the lock; the claim is consumed after the commit. | a lost race is `late` |

**Uniform failure.** A failure at step 1 or 2 returns one outward error, `claim_invalid`, with the text "The answer could not be accepted". It does not say whether the id, the secret or the channel was wrong. A step-2 check accepts a claim that is past its deadline, so step 4 can report the true cause, `late`.

**Observation.** Each failure writes `approval.answer-rejected` with `step`, `cause`, optionally `request_id`, `claim_id` and `channel`, and `principal` for step 3 and later. A lost race writes `approval.late-answer` as well. The text of a deny reason or of an argument is never put in an event.

**Provenance.** The `approval.decided` record carries `self_review`, `roster_version` and `assurance_tier` ([approval states](approval-states.md#events)).

### Claims

A claim is the capability to answer one request on one channel and tier. It is not a login and not a secret the agent holds.

| Property | Value |
|---|---|
| Form | `cl_<12 hex>`, plus a 16-byte secret. Wire form `<claim_id>.<32 hex>`, 48 characters. |
| Storage | Only `HMAC-SHA256(secrets/claims.key, secret)`. The key is created with mode 0600 on first use. The secret is never stored. |
| Compare | Constant time. An unknown id is compared against a dummy hash, so the time does not tell a known id from an unknown one. |
| Scope | One request, one channel, one tier. |
| Life | Single use. `expires_at` equals the request's deadline. A ladder move revokes the claims of the earlier tier. |
| Lockout | 5 failed attempts per claim id lock it. A success clears the count. The count is in memory and resets on restart. |

## The socket `ask` ops

The `ask` phase of the daemon socket ([socket-protocol.md](socket-protocol.md)) has these ops. Every op checks the peer uid again and fails closed.

| Op | Does |
|---|---|
| `create` | Raises a request from a whole `approval-request/1.0` object. Nothing in it is trusted. Its `action_identity` must equal the one computed from the document, else `request_invalid`. |
| `get` | Reads one request as a resolution |
| `wait` | Waits for a request to resolve, up to 25 s, checking every 0.2 s. A longer wait is the client's own loop. |
| `cancel` | Withdraws a request, only for the run that raised it |
| `pending` | Lists the pending requests |
| `open` | Revokes the earlier unused terminal claim for the request's tier, issues a terminal claim. Returns the record, the claim, its expiry and the channel's assurance. A request that is not pending is refused (`request_not_decisionable`). |
| `answer` | Authenticates the sender, checks typing for a valid claim holder, then runs the answer pipeline |

An unknown op is `socket_protocol_error`. `AskClient` is the client used by the CLI and the library.

The `ask` CLI command is registered and has no handler in 0.1.0. `ask` is internal.

## The limit in 0.1.0

The terminal's assurance is the OS user and a TTY. The client attests the TTY itself, and the daemon cannot verify the attestation. In 0.1.0 the agent and the approver run as the **same OS user** (Q24). A process of that user can open its own pseudo-terminal, connect to the socket as that user and answer, and the TTY check does not stop it. The same user can also change the store file and the ledger directly. This is stated on every card:

> limit: the agent and the approver share one OS user; the TTY check does not stop a process running as that user

What the design does against it in 0.1.0:

- Claims are issued only at `open`, and only for the terminal channel and the current tier. The agent never receives one through any frame.
- An approval counts only if the ledger holds its final `approval.decided` record ([approval states](approval-states.md#binding-and-single-use)). A flipped store row alone is a deny.
- A typed confirmation is required for the `irreversible` class.

The same user can also void the approver's claim. `open` takes no TTY attestation, and a re-open revokes the earlier unused claim of that request (Q10), so a process of that user that calls `open` makes the approver's answer fail as `revoked_claim`. Nothing is approved by it; the approver opens the request again. A TTY check on `open` would not stop it, for the reason above (owner decision 2026-12-11, M7-CR-5).

What stops it: OS-user separation. Run the agent as another user (`run --user`). That is the 0.1.1 and later answer, together with the T2 and T3 channels.

## Differs from the design

| Where | Design | Code |
|---|---|---|
| Library TTY card (Q9) | A library script that waits in a TTY may render its own card | `wait_sync` renders nothing. |
| `pending` with no rows (Q11) | Exit 5 | Exit 0 when nothing is pending, 5 when something is. |
| `ask` command (§17) | Internal | Registered with no handler. |
| Critical class (Q2) | `tier = "critical"` | A boolean `critical` on the class. |
