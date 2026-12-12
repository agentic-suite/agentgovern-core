# Escalation and flood control

> **BLUF:** a class can name a ladder of tiers. Each tier is a roster and the channels that reach it, and starts at a fixed delay after the request is created. The request moves one tier at a time, and the move revokes the old tier's claims. Expiry always wins over a move. Flood control is a separate guard in front of the store: four token buckets. An ask that finds the agent or session bucket empty is denied `flood_throttled` and trips that key for a window, with one event and one digest per trip. The environment and uid buckets only cap total volume and never trip. Neither feature changes who may approve or what the deadline is. This page is checked against `approve/escalation.py`, `flood.py`, `scheduler.py`, `bus/`, `config.py` and `doctor.py`, not against the design. Where they differ, see [Differs from the design](#differs-from-the-design).

Scope: the ladder config, tier moves, the doctor preview, flood buckets, the trip and the digest, and the job bus that delivers both. Keys are in [configuration.md](configuration.md#approval). The states are in [approval states](approval-states.md). Channels and rosters are in [channels](channels.md). Background and reasons: [design/approve.md](../design/approve.md) §15, §16, §8.5. Requirements: AP-42, AP-43, AP-44, AP-95.

## The ladder

```toml
[approval.roster.buddy]
members = ["alice"]
[approval.roster.oncall]
members = ["carol"]

[approval.class.irreversible]
roster = "buddy"

[[approval.class.irreversible.ladder]]
delay = 120
roster = "oncall"
channels = ["terminal"]
```

| Part | Rule |
|---|---|
| Tier 1 | The class's own `roster` and `channels`. It starts at creation. |
| Later tiers | `[[approval.class.<name>.ladder]]`, each with `delay`, `roster` and `channels` |
| `delay` | Seconds from creation of the request (not from the previous tier). Positive and strictly increasing, or the config does not load. |
| `channels` | Defaults to `["terminal"]` |
| Where it is read from | The trusted layers only (Q7). A project file cannot add a tier, a roster or a channel. |

**Default roster (owner decision 2026-12-10, AP-79).** A class or tier with no roster set uses the one OS user who owns the store, which is the daemon's user and the principal the terminal authenticates. A roster set in a trusted layer replaces it, and the project layer cannot add anyone. So a class with no ladder and no roster has exactly one tier and one approver. A ladder of several tiers that all use the default roster has the same person at each tier. The check below then passes, and the move only changes which channels are tried. `[CONFIRM]` The default is built in parallel to this page. The code at `519ea377` refuses a tier with no roster (`config_invalid`), so verify this paragraph against the merged code.

**Checks when a class is used.** `ApprovalRouting.validate` runs when a class is used for an ask, not when config loads. It fails closed:

| Check | A failure |
|---|---|
| The class exists | `config_invalid` |
| Every tier has a roster with at least one member | `config_invalid` |
| Every tier has an enabled channel that can answer | `channel_not_configured` |
| A `critical` class has at least 2 distinct members in its tier-1 roster | `config_invalid` |
| The last tier starts before the class `ttl` | `config_invalid` |

A project file that sets a shorter `ttl` does not make a ladder invalid. The tiers that start at or after the deadline are dropped at run time.

## Tier moves

The scheduler holds one `escalate` timer for the next tier. `tier_starts` is `created_at + delay` for each tier that starts before `expires_at`.

When the timer fires, `escalate` moves the request **one tier**, never more, even if the scheduler was down for several delays:

1. One store transaction (`advance_tier`) sets the new tier, revokes the unused claims of the old tier, sets a fresh unfired `escalate` timer for the tier after, and queues the event. It never changes `state`, `resolution` or `expires_at`.
2. `approval.escalated` (v2) is written with `request_id`, `from_tier`, `to_tier`, `revoked_claim_ids` and `roster_version`. A move made by recovery also carries `marker = scheduler-recovered`.
3. A `deliver` job is published for the first enabled channel of the new tier.

Rules:

- **Expiry wins.** A tier whose start is at or after the deadline is not entered, and its timer is retired. A request that is overdue at start is expired, not escalated.
- **No claim is issued at escalation.** The old tier's claims are revoked. The new tier's approver gets a claim when the terminal `open` op runs ([channels](channels.md#the-socket-ask-ops)).
- **The roster follows the tier.** An answer is checked against the roster of the current tier. A principal of an earlier tier is refused after the move (`off_roster`).
- **Quorum is across tiers.** Distinct principals are counted over all answers.
- **The last tier sees the exact time left (AP-42).** `shows_exact_time_left` is true when the request is at the last tier it can reach, and only when that is past tier 1 (a request that can only reach tier 1 has no ladder to be the last of). The card then reads `time left: <n> s` (whole seconds from `expires_at` and the store's clock) instead of minutes and seconds. The daemon's `ask` service works this out from the class ladder and returns `exact_time_left` in the `open` reply and in each `pending` row; the terminal card and the `pending` list print it, and the bus consumer's card does the same.
- **Known gap.** A crash between `mark_fired` and the move loses that one escalation. The module says so. The deadline still applies, so the request cannot stay open.

## The doctor preview

`agentgovern doctor` has the check `approve.ladder` (`check_approval_ladder`). It validates every class that has a ladder with the checks above, then previews the ladders.

| Result | When |
|---|---|
| ok, with the preview | At least one class has a ladder and all are valid. The preview lists each ladder. |
| ok, "no approval class has an escalation ladder" | No class has a ladder. Every ask stays at tier 1. |
| warn | Every tier of a ladder reaches only the terminal (Q14 (b)), so an escalation asks the same place again |
| warn | The config does not load, so no preview was made |
| fail | Validation of a class with a ladder fails: a roster that is undefined or empty, no channel that can answer, or a last tier that starts after the deadline |

The check reads the trusted layers only. See [cli.md](cli.md#agentgovern-doctor).

## Flood control

Flood control stops one source from filling the approver's queue. It runs inside the request-create transaction, before any event or job.

**Buckets.** One ask needs a token from each of four buckets:

| Key | Scope |
|---|---|
| `agent:<id>` | The agent |
| `session:<id>` | The session |
| `env:<name>` | The environment |
| `uid:<uid>` | The OS user of the daemon. In 0.1.0 this is the global bucket, because every producer runs as the daemon's user. |

The agent and session buckets are **narrow**: they trip. The environment and uid buckets are **broad**: every source of the user shares them, so they cap total volume and never trip, and they never block another source.

| Key | Default | Meaning |
|---|---|---|
| `[approval.flood] burst` | 20 | Tokens a full agent or session bucket holds |
| `[approval.flood] per_minute` | 10 | Agent and session refill rate |
| `[approval.flood] window_s` | 30 | How long a tripped agent or session key stays held |
| `[approval.flood] env_burst` | 100 | Tokens a full environment bucket holds |
| `[approval.flood] env_per_minute` | 50 | Environment refill rate |
| `[approval.flood] uid_burst` | 100 | Tokens a full uid bucket holds |
| `[approval.flood] uid_per_minute` | 50 | Uid refill rate |

A token is 60,000,000 integer units, and the refill is integer arithmetic, so there is no float drift. Token counts and the update time are stored in the `buckets` table. A restart therefore does not give a fresh burst. The refill is capped at the burst.

**Trip.**

1. An ask that finds an agent or session bucket empty trips that key (and the other if it is also empty) for `window_s`.
2. That ask, and every new ask that needs a held key, is stored once as `flood_denied` with `flood_throttled`. It is in the store with its own `request_id`, never visible as pending. A denied ask takes no token.
3. A key that is not held is unaffected. An ask for another agent or session goes through if none of its buckets is empty, even in the same environment and for the same uid.
4. After the window the bucket refills from its end, and a later trip is a new trip.

**Volume cap.** When the agent and session buckets admit an ask but the environment or uid bucket is empty, the ask is denied `flood_throttled` and stored `flood_denied`. Nothing is held: no trip, no `approval.flood` event, no digest, and the next ask goes through as soon as the bucket has a token. Only an ask the agent and session buckets admit spends a token from the environment and uid buckets, so one looping agent spends 20 of the 100 and cannot block a 20-request bulk change from another agent.

Not throttled:

- An identical ask is a dedup hit on the live request ([approval contract](approval-contract.md#how-a-request-is-made)). It takes no token.
- A request raised before the trip stays pending and can still be answered and used. A trip does not touch it.
- A flood-denied ask found again is that same denied request.

**One event per trip.** `approval.flood` (v2) carries `key`, `keys`, `trip_id`, `burst`, `per_minute`, `window_s` and `at`. It is queued in the outbox with the create transaction, so a trip is never lost when the ledger is down. A flood-denied request writes no `approval.requested` and no delivery job. With no bus the ask is still denied and the one event still written.

**One digest per trip.** A `digest` job is queued with `not_before` at the end of the window. It is delivered as `approval.delivered` with `kind = digest`, and the claim on the trip is made after that event is appended, under the store's commit lock. A ledger that is down therefore leaves the digest unclaimed and the redelivered job writes it; a claimed digest is never written again. It carries counts only:

| Field | Content |
|---|---|
| `denied` | Number of denied asks in the window |
| `distinct` | Number of distinct actions |
| `top` | The top 5 (agent, action) pairs with counts. The most it tracks is 1,000 identities and 20 pairs, and a pair is cut to 80 characters because the tool name is the agent's own text. |
| `keys`, `window_s` | The held keys and the window |

The digest never carries arguments, text or ids of denied requests. A restart queues an unclaimed digest again at start (`republish_digests`), and the claim keeps it to once.

## The job bus

Delivery, warnings and digests travel as jobs on a bus. Both buses carry the same five jobs.

| Job | Handled by |
|---|---|
| `deliver` | The channel: shows the card |
| `warn` | The channel: a warning, advisory and not retried |
| `digest` | Writes the flood digest event |
| `escalate`, `expire` | No consumer handler. The scheduler does the work, and the job is acknowledged and logged. |

| Bus | Behaviour |
|---|---|
| `InProcBus` | A bounded queue (default 1,024). An overflow is a loss and writes `approval.job-lost.v2` with cause `overflow`. It does not survive a restart. |
| `SpoolBus` | One file per job in `spool/jobs`, with a `done/` directory. The job is on disk before it is visible. A single owner holds `locks/jobs.lock`; a second owner refuses to start (`bus_locked`). A job is at most 4,096 bytes. An unreadable job file is a loss (`unreadable`), and so is a publish that fails (`publish_failed`). |

`consume_once` makes every job idempotent. A request in a terminal state, a stale tier or a delivery already made is a no-op. An unknown request is a loss (`request_unknown`), written once per request and job kind while the stage runs. A `digest` is handled even when the request is terminal. A redelivered job after a crash changes nothing.

### Delivery retry and failover

Per job, from `[bus]` config: 3 attempts, with waits of 1, 5 and 25 seconds. A job that fails all attempts fails over to the next enabled channel of the same tier. When no channel is left, delivery is exhausted. The request stays pending, and the deadline still applies. Each attempt writes `approval.delivered` or `approval.delivery-failed`.

The jobs of a live request are rebuilt from the store when the stage opens (`_rebuild_jobs`), so a lost spool is not a lost approval.

## Differs from the design

| Where | Design | Code |
|---|---|---|
| Flood keys (§16.2) | Three: agent, session, environment | Four. `uid:<uid>` is added. Only agent and session trip; environment and uid cap volume (owner decision 2026-12-10). |
| Flood event (§16.3) | `approval.flood` | `agentgovern.approval.flood.v2`. `warned` and `escalated` are also `v2`. |
| Claims at escalation (§15.2) | The move issues claims for the new tier | None. The move revokes the old tier's claims, and `open` issues new ones. |
| Critical class (Q2) | `tier = "critical"` | A boolean `critical` on the class |
| Config section | `[approvals.flood]` in the `flood.py` docstring | `[approval.flood]` is the key |
| Roster default | Not in the design | The store owner, see above |
