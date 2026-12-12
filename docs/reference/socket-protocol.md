# Socket protocol

How a hook talks to the daemon: the frames, the replies, the deadlines, what happens when the daemon is busy or gone, and how spooled frames come back. Source: `src/agentgovern/intake/hookclient.py` (the client), `service/socket.py` (framing and server), `intake/server.py` (queue and drain), `intake/pipeline.py` (what a frame does), `service/daemon.py` (start and stop) and `intake/spool.py`. Design: [design/intake.md](../design/intake.md) §7 to §9. Requirements: IN-8, IN-12 to IN-14, X-6. Reason codes: [reason-codes.md](reason-codes.md#intake).

The protocol is version 1 and is not yet marked stable ([PRD 15 §5](../prd/15-interface-contracts.md)). The `ask` phase carries approvals: see [The `ask` phase](#the-ask-phase). It is experimental until it has a written stability commitment.

## Transport

- A Unix socket, `daemon.sock`, in the per-user runtime directory (`$XDG_RUNTIME_DIR/agentgovern/`, else `$TMPDIR/agentgovern-<uid>/`, else `/tmp/agentgovern-<uid>/`). The directory is `0700` and the socket `0600`.
- The server checks the peer uid on every connection. A peer that is not the owner is closed without a reply.
- At most 32 connections at once. A connection over the cap is closed, and the client sees EOF.
- A connection may carry more than one request. The server reads one frame, replies, and reads the next. It allows 10 s to read one frame and 5 s per read.

## Framing

A frame is a 4-byte big-endian length and then a UTF-8 JSON object, written in canonical form (sorted keys, no extra space).

- The body is at most 1 MiB (1,048,576 bytes). A length over the cap is not read: the server closes the connection with no reply. The client reports `frame_too_large` before it sends anything larger.
- The JSON may nest at most 64 levels.
- A body that is not valid JSON, not an object, too deep, with a `v` other than the integer `1`, or with an unknown phase gets an error reply with `socket_protocol_error`. The request `id` is echoed only if it is a string.

## Request

```json
{"v": 1, "id": "<hex>", "phase": "pre", "payload": { ... }}
```

| Field | Meaning |
|---|---|
| `v` | protocol version, the integer `1` |
| `id` | a string chosen by the client; echoed in the reply. The hook client uses 20 random hex characters |
| `phase` | `pre`, `post`, `event`, `ask`, `ping` or `reload` |
| `payload` | the phase's fields (below) |

`ping` has no payload and is answered `{"ok": true, "payload": {"pong": true}}`. `ask` is answered only by a daemon started with the approval service (below); a service without it answers `socket_protocol_error`, "phase not implemented in this release". `reload` is the daemon's control phase, sent by `agentgovern reload` (see [Policy reload](#policy-reload)); a service other than the daemon answers it `socket_protocol_error` the same way.

### Phases

The hook client picks the phase from the hook event:

| Phase | Hook events |
|---|---|
| `pre` | `PreToolUse` |
| `post` | `PostToolUse`, `PostToolUseFailure` |
| `event` | every other event, including one the client does not know |

### Payload of a hook frame

| Field | Type | Meaning |
|---|---|---|
| `adapter` | string | the adapter name; the daemon refuses a name that is not registered, or is not a hook adapter |
| `adapter_version` | string | the adapter version the client was built with |
| `mode` | `guard` or `record` | which kind of hook sent the frame |
| `observed_at` | integer, at least 0 | the hook's clock, in milliseconds |
| `raw` | object | the hook's stdin JSON, as received. It is untrusted: the adapter parses it and nothing in it is run |
| `spooled` | boolean | `true` only for a frame that went through the spool |
| `hook_answer` | object, optional | on a spooled guard frame, what the hook printed: `{stdout, exit, deny_reason}` |

`adapter`, `mode`, `observed_at` and `raw` are required. A frame that lacks one, or has a `phase` other than `pre`, `post` or `event`, is refused with `socket_protocol_error` and one `hook-error` record. Every hook frame needs a non-empty string `raw.session_id`; without one the frame becomes an `intake_adapter_failed` hook-error.

### Hook-error frame

When the hook fails, it reports the failure with `phase: "event"` and a `hook_error` object in place of `raw`:

```json
{"adapter": "claude_code", "adapter_version": "0.1.0", "mode": "guard", "observed_at": 1764000000000,
 "spooled": true,
 "hook_error": {"reason": "daemon_timeout", "harness": "claude_code", "event": "PreToolUse",
                "mode": "guard", "stage": "reply", "detail": null}}
```

`reason`, `harness` and `stage` must be non-empty strings and `mode` must be `guard` or `record`; `event` and `detail` are optional. The daemon records it once as `hook-error.v2` (the detail is redacted) and replies `{"ack": true, "seq": N}`. A malformed one is refused with `socket_protocol_error`.

## Reply

```json
{"v": 1, "id": "<the request id>", "ok": true, "payload": { ... }}
{"v": 1, "id": "<the request id>", "ok": false, "error": {"reason": "<code>", "message": "<text>"}}
```

| Request | Success payload |
|---|---|
| `pre`, guard mode | `{"answer": "<stdout text>", "exit": 0, "decision_ref": {"seq": N}}`. `answer` is empty for an allow, and for a deny it is the harness-native JSON (`hookSpecificOutput.permissionDecision: "deny"` with the refusal text). `seq` is `null` when the record was sampled out |
| `pre`, record mode | `{"ack": true, "seq": N}` (the call is decided and recorded; nothing is answered) |
| `post`, `event` | `{"ack": true, "seq": N}` |
| `reload` | see [Policy reload](#policy-reload) |

The append to the ledger happens before the reply, so an `ack` means the record is durable. In guard mode an error while recording a `pre` frame is not an `ok: false`: it is an `ok: true` reply carrying a deny answer (`audit_sink_error`, `intake_adapter_failed` or similar), because a guard hook must never be left with an allow.

Error replies the daemon gives:

| `reason` | When |
|---|---|
| `socket_protocol_error` | a malformed frame, version, phase or payload (see above) |
| `adapter_unknown`, `adapter_invalid` | the frame names an adapter that is not registered, or not a hook adapter |
| `intake_adapter_failed` | the adapter raised or could not classify the input, and the frame is not a guard `pre` frame |
| `audit_sink_error` | the record could not be written, and the frame is not a guard `pre` frame |
| `engine_unavailable` | the queue was full (`message: "busy"`), or the worker did not answer within 10 s |

A frame the pipeline refuses as malformed or unclassifiable writes one `hook-error` record, so that refusal is never silent.

## What the hook client does

The command is `<absolute python> -I -m agentgovern.intake.hookclient claude_code <guard|record> --store <path> --deadline-ms <n> --spool-max-bytes <n>`. `init` writes it into the harness settings with the values from `[capture]` (`hook_deadline_ms`, default 100; `spool_max_bytes`, default 64 MiB). The client reads no config and imports the standard library and a few small modules only, never pydantic.

1. Read stdin, at most 1 MiB. It must be a JSON object.
2. Build the frame, connect to `daemon.sock`, send it, and read the reply. The whole exchange, connect included, must finish inside `--deadline-ms`, counted from before connect. Connect and send each get the time that is left of that one deadline, so the worst case is the deadline, not twice it.
3. Guard mode: print `answer` and exit with `exit` (0 or 2). Record mode: the reply must be an ack (a refused frame is then spooled, not lost); print nothing and exit 0.

The client never prints an allow. A guard reply is accepted only if `answer` is empty or valid JSON with `hookSpecificOutput.permissionDecision` equal to `deny`, and `exit` is 0 or 2. Anything else is a failure.

### Failure

Any failure writes exactly one `hook-error` and, in guard mode, ends in a static deny.

| `reason` | Cause |
|---|---|
| `stdin_invalid` | bad command line, or stdin is not a JSON object |
| `frame_too_large` | stdin over 1 MiB, or the frame over the cap |
| `daemon_unreachable` | cannot connect, the connection closed without a reply, the runtime directory is unusable, or in record mode the daemon refused the frame |
| `daemon_timeout` | no reply inside the deadline |
| `intake_adapter_failed` | the reply was not valid, in guard mode the daemon gave `ok: false`, or the client itself raised |
| `spool_failed` | the frame could not be spooled: this is the reason recorded, and the original reason is in `detail`. If the error itself cannot be spooled either, the client writes one line to stderr instead |

What the client does on a failure, in order:

1. If a frame was built (and it is not `frame_too_large`), spool it. In guard mode the spooled copy carries `hook_answer` with the deny the hook gives and its `deny_reason` (`engine_unavailable`).
2. Report the failure. For `stdin_invalid` and `frame_too_large` the daemon is probably up, so the `hook-error` frame is sent to it first. Otherwise, or if that fails, it is spooled.
3. Guard mode prints the static deny (`engine_unavailable`, `retryable=true`) and exits 0. Record mode prints nothing and exits 0.

## Deadlines

| Deadline | Value | Where it applies |
|---|---|---|
| Hook reply deadline | 100 ms by default (`[capture] hook_deadline_ms`) | the client, from before it connects, for guard and record mode |
| Hook process timeout | 5 s, with `"onFailure": "block"` | Claude Code's settings entry for the guard hook; a backstop for a hook that cannot start or hangs |
| Worker wait | 10 s | a daemon connection thread waiting for the worker; then `engine_unavailable` |
| Frame read | 10 s per frame, 5 s per read | the server, against a client that sends slowly |

Hook process start-up is outside the decision budget.

## Backpressure

The daemon puts frames in a bounded queue (1024 by default) read by one worker, which owns the ledger. The worker handles one frame at a time, so records are appended in order.

When the queue is full:

- a `pre` frame in guard mode gets an immediate `ok: true` deny with `engine_unavailable`. The call is refused. The daemon spools the frame with that deny as its `hook_answer`, so the drain records the denial later. A frame it could not spool is counted (`spool_failed`) and has no record;
- every other frame gets `ok: false`, reason `engine_unavailable`, message `busy`. The hook then spools the frame (and writes a `hook-error`), and the drain replays it.

The daemon counts frames it refused as busy. It never drops a frame silently: a frame is recorded, answered with a refusal the hook acts on, or still in the spool.

## Spool

When the hook cannot get an answer, the frame goes to `<store>/spool/hook/` (mode `0700`, files `0600`).

- One file per frame, named `<observed_at as 13 digits>-<pid>-<20 hex>.frame`, holding one canonical frame body. It is written to a temporary file and published whole, so a reader never sees half a frame.
- The spool is bounded by `[capture] spool_max_bytes` (64 MiB by default). Before it writes, the hook deletes the oldest frames until the new one fits, and counts them in `dropped.json` (`count`, `first_observed_at`, `last_observed_at`). A frame bigger than the bound is not spooled, is counted as dropped, and the hook reports `spool_failed`. Concurrent hooks can overshoot the bound by one frame each.

### Drain

The daemon drains the spool at start and every 5 seconds, in `(observed_at, file name)` order.

- Each frame goes through the normal path with `recovered: true`. The record keeps the original `observed_at`. The envelope time is the time of the append, so the chain stays monotonic.
- A frame file is deleted only after its append is durable. If an append fails, the drain stops at that frame and keeps it and every later one, so order is kept.
- A spooled guard frame that carries `hook_answer` is recorded as a denial, with the reason the hook gave and `enforced_by: hook`, and is not decided again. When the daemon had already recorded a decision for that call that is not a denial (an allow whose reply reached the hook after its deadline), the denial is added under its own step, `pre.hook`, so the ledger shows both; a second replay is still written once. Any other spooled frame is decided now and recorded with `enforced_by: unknown`, because nobody answered it.
- A frame that cannot be parsed, or names an unknown adapter, is recorded as a `hook-error` and removed.
- A file whose name is not a spool frame name is left in place and reported as skipped.
- The drop counter becomes one `recording-gap` record with `cause: spool_overflow` and the dropped count, and then `dropped.json` is removed.

## The `ask` phase

Source: `src/agentgovern/intake/ask.py` (the service), `approve/channels/terminal.py` (the client). Design: [design/approve.md](../design/approve.md) §14.4, §12, §13.

The payload names an operation: `{"v": 1, "id": "<hex>", "phase": "ask", "payload": {"op": "<op>", ...}}`. The reply is `{"ok": true, "payload": {...}}` or `{"ok": false, "error": {"reason", "message"}}` with an approval reason code. The phase uses the same framing and the owner-only socket as every other phase. **Every op checks the peer uid again** (the connection's uid is the daemon's uid): a call whose peer is not the owner is refused, and a peer that is not the owner never gets a reply, as in [Transport](#transport). The service runs on the connection thread, not the worker.

| `op` | Payload fields | Reply payload |
|---|---|---|
| `create` | `request`: an `approval-request/1.0` object with the call's `arguments` and no `action_identity` | the `get` reply, and `request_id`. The daemon computes the keyed `args_digest` and the identity, and stores the arguments redacted. Refused `approval_store_unavailable` when the daemon has no approval intake wired, and `request_invalid` naming `action_identity` when the document carries one (§9.1) |
| `get` | `request_id` | `found`, `record` (the stored request, or `null`), `resolution` (`resolution/1.0`; `pending` and `unknown` are reads, not decisions), `now` |
| `wait` | `request_id`, `timeout_s` (at most 25) | the `get` reply after the request leaves `pending` or the time is up |
| `cancel` | `request_id`, `run_id` | the `get` reply. Refused `request_not_decisionable` unless the request is pending and `run_id` is the run that raised it |
| `pending` | none | `requests`: one row per pending request (`request_id`, `class`, `state`, `tier`, `created_at`, `expires_at`, `age_s`, `time_left_s`, `exact_time_left`, `action`, `tool_untrusted`, `identity_suffix`), `now`. `tool_untrusted` is request text, already escaped and capped |
| `open` | `request_id` | `record`, `claim`, `claim_id`, `expires_at`, `assurance`, `exact_time_left`, `now`. `exact_time_left` is true at the request's last ladder tier (AP-42): the card then shows whole seconds. Issues the terminal claim and revokes the earlier unused claim of the request's ladder tier. `claim` is `<claim_id>.<32 hex>`: the secret is in this reply and nowhere else. The client keeps it in memory. A channel that cannot answer is given none (`channel_not_configured`) |
| `answer` | `answer`: `{request_id, claim, action_identity, value, reason?, confirmation?}`; `tty`: `{path, owned}` | `resolution`, `now` |

`answer` is the only op that can change a decision, and it is a request, never a link: a GET cannot answer. There is no approver field: the principal is the OS user of the peer uid, accepted only when the client attests a TTY it owns (`tty.owned`). The daemon records the TTY and cannot verify it. A failure at the channel or the claim gets one uniform refusal (`claim_invalid`), whatever the cause. A typed confirmation (`confirmation`, the action's `domain.verb`) and a deny `reason` are checked for the classes that need them (`confirmation_required`) before the answer pipeline commits. The text of an answer ("approve", "yes") is never parsed.

### Producer requests and `consume`

A producer never sends or sees the keyed form of its arguments. `create` takes the `arguments` and the daemon computes the keyed `args_digest` (HMAC under the store key over the canonical form, so key order does not matter), then the `action_identity` from it. The stored request holds the identity and the redacted arguments only, so the identity cannot be recomputed without the store key (AP-2, I9).

A producer uses its approval with the `consume` library frame, which takes the `arguments` again:

```json
{"op": "consume", "observed_at": 1800000000000, "ctx": {...}, "action": {...}, "request_id": "req_<16 hex>", "arguments": {"sql": "drop table t"}}
```

The daemon recomputes the keyed digest from `arguments`, ignores the `args_digest` of `action`, and compares the identity with the stored one. The reply is `{outcome, reason_code, resolution}`. A difference in the arguments, or in the tool, action, run or session, is `deny_action_identity_mismatch`, and nothing is used up (G6). The same arguments after an approval allow once. `arguments` must be an object, or the frame is refused `socket_protocol_error`. A caller that sends no `arguments` gets the identity computed from the digest in `action`, as the library `ask` does.

## Daemon start and stop

`serve` is the one writer of the ledger. At start it recovers pending transactions, opens a coverage window, records the capture settings, binds the socket and drains the spool. It stops on SIGTERM or SIGINT: it stops taking connections, finishes the queue, writes the policy events still queued, and closes the coverage window (on a clean stop only).

## Policy reload

The daemon decides with its store's policy ([design/decide.md](../design/decide.md) §9.5). It reads the policy files again when their stat fingerprint changes, and writes `policy-loaded`, `policy-changed` (always `reviewed: false`) and `policy-load-failed` to the ledger before the decision that used the policy. At start it finds the last policy version in the ledger, so a policy changed while the daemon was stopped gives `policy-changed` on the first decision.

A forced reload reads the files whatever the fingerprint says. Two things ask for one:

- `agentgovern reload` sends `{"v": 1, "id": "<hex>", "phase": "reload", "payload": {}}`. The payload is empty.
- SIGHUP to the daemon queues the same frame. Nobody reads its reply.

The reload runs on the daemon's worker, between two frames, and its events are written before the reply. The reply payload:

| Field | Meaning |
|---|---|
| `reloaded` | `true`; `false` only when the daemon was started with a decider that reads no policy files |
| `loaded` | `true` when the policy loads, `false` when it does not (every call is then denied `policy_unavailable`) |
| `root` | the policy root that was read |
| `events` | the types of the policy events written, in order; empty when nothing changed |
| `policy` | `{version, hash, posture, packs}` of the policy in force, or of the files that failed |
| `code`, `errors` | when `loaded` is `false`: the deny reason, and the load errors (`file`, `line`, `column`, `code`, `message`), listed as the `policy-load-failed` event lists them (below) |
| `refused` | only when the ledger did not take the events: the reason (`audit_sink_error`, `store_full`, ...). The events stay queued and go with the next record |
| `config` | the daemon only: `same` when the config's `[policy]` and `[vocabulary]` have the digest of the settings in force, `changed` when they differ (a restart applies them), `unreadable` when the config cannot be read |

A reload of a policy that already failed the same way writes no second `policy-load-failed`. When the queue is full the reply is `engine_unavailable` (`busy`) and nothing is reloaded. When the policy source cannot be opened the reply is `engine_unavailable`. When the last policy version cannot be read from the ledger the reply is `audit_sink_error`, and every decision is refused `audit_sink_error` until that read succeeds (it is tried again before each decision). When the events cannot be written the reply still says what was read, with `refused` set.

`policy-load-failed` and the reply list the first 50 load errors, each message cut to 1000 characters, then one entry per code (`file`, `line` and `column` null) that counts the errors left out: `"750 more policy_invalid errors are not listed (800 errors in all); agentgovern check lists every one"`. `agentgovern check` lists every error.

A policy event the ledger refuses for good (`record_too_large`, `event_invalid`, `event_type_unregistered`) is not kept queued, where it would refuse every later decision. It is dropped, and a `recording-gap` stands in its place: `cause: "policy_event_refused"`, `event` (the type dropped), `reason` (the refusal) and `policy` (`{version, hash}` of the policy it was about). `verify` reports the ledger as incomplete. Any other failure leaves the events queued.

A decision made in another process (a library `decision` frame) names its policy. When the daemon holds another one it reads the files first, so the ledger explains that policy before the decision. When the files changed again before the frame arrived, no event of this ledger explains the policy the decision used; a `recording-gap` with `cause: "policy_not_recorded"` and `policy` (`{version, hash}`) is then written before the decision, once per policy, and `verify` reports the ledger as incomplete.

A reload reads policy files only. The `[policy]` and `[vocabulary]` settings stay the ones the daemon started with; reloading config arrives in 0.1.1.

`agentgovern reload` prints the load errors as `agentgovern check` does, the events written, the posture in force and the version in force. It exits 0 when the policy loads and `config` is `same`; 4 when the policy does not load (`policy_unavailable`), when the events were refused (the `refused` reason), when `config` is `changed` or `unreadable` (`config_ambiguous`), and 4 (`daemon_unreachable`) when no daemon answers. A library process (the SDK or the LangGraph guard writing its own ledger) has no reload channel: it reads a changed policy at its next decision.
