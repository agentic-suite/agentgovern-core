# Design — Approve: single principal and scenario proof (0.1.0-M7)

> **Status:** reviewed (WBS item 7.D0, issue #345). Choices the PRDs leave open are numbered **Q1 to Q11** in [§9](#9-open-questions-for-the-owner), each with options and a recommendation. **Owner decision 2026-12-11: every recommendation accepted.** Where a section says `(Q<n>)`, read the accepted recommendation. **[CONFIRM]** marks a fact this doc could not check against a file or a run.
>
> **BLUF:** M7 proves the approval stage M6 built. Three things. **One store, one OS user (7.10, AP-79):** a store owned by another user is refused by name, not by a permission error, and two users on one host never share a store, socket or roster. **The scenario catalogue (7.13, AP-81):** every 0.1.0 approval requirement gets at least one scenario file with a trigger, a cast, scripted steps and an exact verdict (states, reason codes, event order, redaction receipts). One runner plays each file against the real stage, and the six release blockers are scenario sets in the same catalogue. **The M6 carry-overs (7.14):** every lost bus job becomes an event, a producer's request binds a keyed digest the daemon computes, the unreachable lines go, and the LangGraph `approve` cell becomes live-verified from a CI run record.
>
> This doc refines [PRD 05](../prd/05-features.md) §1.6 and §3 (AP-1 to AP-8, AP-10 to AP-14, AP-20 to AP-27, AP-40, AP-42 to AP-44, AP-79, AP-81, AP-95, IN-60 to IN-65, IN-81), [PRD 07](../prd/07-success-metrics.md) G6, G7, G18 and G30, [PRD 17](../prd/17-test-strategy.md) and [PRD 23](../prd/23-approver-identity-and-authority.md). The M6 design, [approve.md](approve.md), is the baseline; its accepted answers Q1 to Q24 hold here and are cited as "M6 Q<n>".

## 1. Scope

| Item | Topic | Section |
|---|---|---|
| 7.D0 | Single-principal shape, scenario catalogue structure, verdict format | this doc |
| 7.10 | Per-user store on shared machines; documented limit | §3 |
| 7.13 | Scenario catalogue and its release blockers | §4, §5 |
| 7.14 | M6 carried review findings (four parts) | §6 |
| 7.T to 7.W | Tests, coverage, lint, review, docs, commit, WBS | §7, §8 |

**Not in 0.1.0.** Issues #345, #355 and #358 share the milestone's template text, which names export, reload, backup, alert hooks and the approver study. Those are AP-70 to AP-78 (0.1.1) and AP-80 with G24 (0.2.0) in PRD 05 and PRD 07. M7 builds none of them, and the catalogue has no scenario for them.

## 2. What exists today (read from the code)

- **Store choice** (`layout.resolve_store`): `--home`, then `AGENTGOVERN_HOME`, then the nearest `.agentgovern/` at or above the working directory, then `~/.agentgovern/`. The store directory is created `0700` (`layout.DIR_MODE`). `ensure_store` checks only that an existing store is writable. A store owned by another user fails as `store_unwritable` ("Pick a writable directory"), which does not say why.
- **Ownership checks that exist:** `layout.check_modes` reports entries owned by another uid, and `doctor` warns on them. The daemon socket lives in a per-uid runtime directory (`service/socket.py`): the directory and the socket must belong to the daemon's uid, and every connection's peer uid is checked.
- **Who can answer:** the terminal authenticates the OS user and a TTY owned by that user (`approve/channels/terminal.py`). With no roster configured, a class's roster is the store owner (`config.store_owner`, M6 owner decision).
- **Blocker material from M6** (approve.md §22.4): the poisoned corpus (25 files in `tests/fixtures/approve/poisoned/`), the spoof, replay and forge matrix (`tests/approve/test_claims_matrix.py`, 35 rows), the flood pack (`tests/approve/test_flood.py`), the illegal-edge table and fuzz (`tests/approve/test_state_fuzz.py`), and the stage harness (`tests/approve/stage_harness.py`, real intake, store, answer pipeline and consume behind a fake person, on a `FakeClock`). `tests/approve/store/support.py` `Env.records()` reads back what the ledger holds.
- **Redaction receipts** come back from `approve/contract.validate` as `Validated.receipts` (path, class, count, rule id, never the value). No approval event records them today.
- **`job-lost`:** `approval.job-lost.v1` takes `cause: unreadable | overflow` (`approve/stage.py`). A failed publish and a job for an unknown request are only logged.
- **Producer identity:** `lifecycle.request_action` binds `canonical.digest` of the producer's arguments, unkeyed (M6-CR-LEAD-11).
- **LangGraph live record:** the range workflow (`.github/workflows/langgraph-range.yml`) runs on every push to `feat-v0.1.0` and uploads `langgraph-run-record-minimum` and `langgraph-run-record-latest-in-range`. Run 48709560620 ran at `5b6ea507`, which M6's squash took off the branch. Run 48715147279 ran at the current head `0f697e5f`, passed, and has both artifacts (checked 2026-12-11).

## 3. One store, one OS user (7.10, AP-79)

### 3.1 The rule

A store belongs to the OS user that owns its directory. Only that user's processes read it, write it, serve it or answer its requests. Two users on one host each have their own store. AP-79 calls this single-principal per store. It is the 0.1.0 shape, not a bug to fix later; service mode with several principals comes after 0.1.0 (PRD 23).

### 3.2 Where two users can meet today

1. **A shared checkout.** Both users work in `/srv/app`, which holds `.agentgovern/`. Both resolve the same store. The second user gets `store_unwritable`, which does not say the store belongs to someone else.
2. **An explicit path.** `--home` or `AGENTGOVERN_HOME` names another user's store. Same failure.
3. **root.** root can open any store, and today nothing stops it from serving or answering for a store it does not own.

The daemon socket (per-uid directory, peer-uid check) and the terminal (OS user plus owned TTY) already keep users apart. Only the store open is missing.

### 3.3 Design

- **Owner check at open.** A new `layout.check_store_owner(store, uid)` runs wherever a store is opened or created (`ensure_store` and the read-only open paths `verify` and `doctor` use). If the store directory exists and its `st_uid` is not the caller's uid, it raises **`store_not_owned`** (Q1). Nothing is changed: no `chown`, no mode change, no fallback to another store.
- **The message** follows X-9: "The store `/srv/app/.agentgovern` belongs to uid 501 (alice), not to you (uid 502)." / "Nothing was read or written." / "Use your own store: `export AGENTGOVERN_HOME=~/.agentgovern`." The owner's name comes from `pwd`, falling back to the uid.
- **root** is one more uid (Q2). root may run its own store; root opening another user's store is `store_not_owned`.
- **`doctor`** gains a `store.owner` check: `ok` when the store is the caller's, `fail` with the fix line otherwise. The existing per-entry foreign-owner findings stay.
- **Rosters.** In 0.1.0 a principal other than the store owner can never reach the daemon socket, so a roster naming another person can never answer, and that request expires to deny. `doctor` warns on such a roster (Q3). A `critical` class still needs two distinct principals (M6 Q2), so such a class is already a config error at intake on a single-principal store.
- **Documented limit.** `docs/reference/state-layout.md` (store choice, owner rule, the shared-checkout case and its fix) and `docs/reference/channels.md` (who can answer in 0.1.0). The README limits list is written at 0.1.0-M17.

### 3.4 Proof

"Two users on one host do not share a store" is shown two ways (Q4):

1. **Injected uid, every platform.** `check_store_owner`, `doctor` and the socket peer check take the uid as a parameter, as `approve/flood.py` already does. Tests open a store created by uid A as uid B on each path and expect `store_not_owned`, `fail` or a refused connection, with the store unchanged.
2. **Two real users, Linux CI.** One CI job creates a second user (`useradd`), creates a store as the runner user and then, as the second user, runs `agentgovern doctor`, `agentgovern pending` and a library `ask` against it. Each must refuse with `store_not_owned` and leave the store's bytes unchanged. That user then makes their own store and works normally.

## 4. The scenario catalogue (7.13, AP-81)

### 4.1 What it covers

Every approval requirement marked 0.1.0 in PRD 05 has at least one scenario: AP-1 to AP-8, AP-10 to AP-14, AP-20 to AP-27, AP-40 (the 0.1.0 part: the terminal and `pending`), AP-42, AP-43, AP-44, AP-79, AP-95, IN-60 (the 0.1.0 part: `ask` decisions), IN-61 to IN-65, and IN-81 (the approve part). That makes 34 requirement ids. AP-81 itself is proven by the catalogue's meta tests (§4.7).

A verdict states what the requirement and the design say must happen. It is never copied from what the code does today. When the runner finds the code disagreeing with a verdict, that is a finding for 7.CR, not a verdict to edit.

### 4.2 Layout

```
tests/scenarios/approve/
  runner.py          # loads, plays and judges a scenario (one runner)
  steps.py           # the step vocabulary (§4.4); an unknown step is refused
  verdict.py         # the verdict model and the exact comparison (§4.5)
  test_catalogue.py  # one pytest case per scenario file, id = file stem; plus the meta tests
  lifecycle/         # AP-1 to AP-8 and the illegal-transitions blocker
  card/              # AP-10 to AP-14 and the poisoned-corpus blocker
  answer/            # AP-20 to AP-27 and the spoof, replay and forge blocker
  delivery/          # AP-40, AP-42 to AP-44, AP-95 and the flood blocker
  intake/            # IN-60 to IN-65 and the self-asserted-trust blocker
  principal/         # AP-79, IN-81 and the console-forgery blocker
  snapshots/         # expected card renderings, when a verdict names one
```

The catalogue runs in `make test` on every commit (PRD 17). It needs no network and no daemon process: the runner drives the in-process stage, as `StageHarness` does, and frames go through `ApprovalFrames`, the code the daemon routes them to.

### 4.3 Scenario file

One scenario per TOML file (Q5). The file stem is the id. Example:

```toml
id = "AP-3-01"
title = "An unanswered irreversible request expires and the call is denied"
requirements = ["AP-3", "AP-6"]
gates = ["G7"]
blocker = ""                      # or one of: spoof-replay-forge, poisoned-corpus, flood-pack,
                                  # illegal-transitions, self-asserted-trust, console-forgery

[cast]
owner = "alice"                   # the store owner; the default roster
principals = { alice = { uid = 501, tty = true } }

[config]                          # merged over the shipped approval config; optional
"approval.class.irreversible" = { ttl = 300, warning_s = 60 }

[[steps]]
do = "ask"
ref = "r1"
tool = "Bash"
args = { command = "rm -rf build" }
decision = { reason_code = "irreversible_action", criticality = "high" }

[[steps]]
do = "advance"
seconds = 301

[[steps]]
do = "consume"
ref = "r1"
expect = { allow = false, reason_code = "human_approval_timeout" }

[verdict]
events = [
  "approval.requested.v1",
  "approval.delivered.v1",
  "approval.warned.v2",
  "approval.expired.v1",
]
reason_codes = ["human_approval_timeout"]

[[verdict.requests]]
ref = "r1"
state = "expired"
consumed = false

[[verdict.resolutions]]
ref = "r1"
status = "deny"
reason_code = "human_approval_timeout"
retryable = false
rescope_hint = true               # present and non-empty
```

The event list above illustrates the format; it is not a verdict anyone has checked against the code.

**Fields.** `id`, `title`, `requirements` (at least one), `gates`, `blocker`, `cast`, `steps` (at least one) and `verdict` (with `events`) are required; the rest, `config` and `corpus` among them, are optional. `cast.principals` gives each person a uid, whether they hold a TTY, and an optional `roster` list of classes. A `corpus` key replaces the trigger's arguments with each file of a corpus in turn (§5.2). A key the runner does not know fails the file. So does a requirement id outside §4.1.

### 4.4 Steps

Each step names one thing a person, agent, producer or clock does. Every step can carry `expect`, checked when the step runs: `accepted`, `allow`, `status`, `reason_code`, `cause` (the answer pipeline's failure cause), `told` (`uniform` or `who-and-when`), `exit` (an exit code) or `error` (an error code).

| `do` | Parameters | What the runner does |
|---|---|---|
| `ask` | `ref`, `tool`, `args`, `session`, `agent`, `class`, `decision` | An `ask` decision through `ApprovalIntake.ask`, the path the decision stage uses (IN-60) |
| `create` | `ref`, `request` (fields over a valid request), `arguments` | A producer's `create` frame through `ApprovalFrames` (IN-61 to IN-65) |
| `hook` | `ref`, `fixture` (a golden-corpus payload) | A Claude Code `PreToolUse` payload through the guard path (IN-81) |
| `open` | `ref`, `as`, `channel`, `claim` (name for the claim) | A channel presents the card and opens a claim for `as` |
| `answer` | `ref`, `as`, `value`, `claim`, `identity`, `confirmation`, `reason`, `method`, `arrival` | An answer through `AnswerPipeline.answer`. `claim` is a claim name or a forgery: `wrong-secret`, `unknown-id`, `malformed`, `none`. `identity`: `match` or `other`. `confirmation`: `right`, `wrong` or `none`. `method`: `POST` or `GET`. `arrival` overrides `tty`, `peer_uid_ok`, `uid` and `principal` |
| `consume` | `ref`, `args` (`same` or a table of changes), `tool`, `session` | The enforcer uses the approval: `lifecycle.consume` |
| `cancel` | `ref`, `by` (`producer` or `run-end`) | Cancellation (AP-7) |
| `advance` | `seconds` | The clock moves forward, then due jobs run |
| `jump` | `seconds` (signed) | The wall clock jumps without the scheduler's own time moving (AP-5) |
| `drain` | none | Every due bus job runs |
| `restart` | none | The stage, store and scheduler close and reopen on the same files |
| `crash` | `at` (`after-decided`, `after-prepare`) | The ledger append fails at that point, then `restart` (AP-8) |
| `flood` | `count`, `within`, `source` (`agent`, `session`, `env`), `ref_prefix` | `count` asks from one source inside `within` seconds (AP-43) |
| `transition` | `ref`, `to` | A raw state change through the lifecycle, used for the illegal edges |
| `lose-job` | `kind`, `cause` | The bus loses a job: `unreadable`, `overflow`, `publish-failed` or `request-unknown` (AP-95) |
| `render` | `ref`, `channel`, `env` | Renders the card and keeps the text for the verdict |
| `config` | `set` | Changes the store's config mid-run (a roster edit applies at the next answer, AP-77) |
| `keys` | `ref`, `as`, `keys`, `tty` | Drives the terminal channel with keystrokes on a pseudo-terminal, or with no TTY (AP-40) |
| `pending` | `as`, `json` | Runs `agentgovern pending` |
| `cli` | `argv`, `as`, `tty` | Runs one `agentgovern` command in process, for the anti-bypass and owner-check cases |
| `frame` | `op`, `body`, `as` | Sends a raw socket frame body to the frame handler, for forgery cases |

The runner owns the step code. A scenario author never writes Python. A case the vocabulary cannot express is a new step, added to this table and to `steps.py` in the same change.

### 4.5 Verdict

A verdict is compared exactly. Nothing is a subset or a "contains" check unless the field says so.

| Field | Meaning |
|---|---|
| `events` | Every ledger record the scenario appended after setup, by schema id without the `agentgovern.` prefix, in ledger order. Same list, same order |
| `event_fields` | Optional: `[[verdict.event_fields]] index, fields`; the named payload fields of the event at `index` equal the given values |
| `reason_codes` | The reason codes the `answer` and `consume` steps returned, in step order; a refused step's code is checked by its `expect` |
| `requests` | Per request: `state`, and optionally `consumed`, `tier`, `answered_by`, `class`, `trust` (field to `trusted`, `unverified`) |
| `resolutions` | Per request: the `resolution/1.0` fields `status`, `reason_code`, `retryable`, `answered_by`, and `rescope_hint` as `true` (present) or `false` |
| `receipts` | Per request: the redaction receipts of its intake, each `path`, `class`, `count` (Q6) |
| `store_writes` | The number of approval-state changes; `0` proves a refusal changed nothing |
| `card` | A snapshot file under `snapshots/`, compared byte for byte |
| `card_lacks` | Strings that must not appear in the rendered card (secrets, links, escape bytes) |

**Normalization.** The runner replaces request ids, claim ids, action identities and digests with the scenario's `ref` names (`$r1`, `$identity(r1)`) before comparing. The `FakeClock` starts at `2026-01-01T00:00:00Z`, so times compare exactly. Each scenario gets a fresh store under `tmp_path`.

**Checked on every scenario**, whatever its verdict says:

1. The ledger verifies at the end (`verify` of the scenario's store).
2. No request that reached `expired`, `denied`, `cancelled` or `flood_denied` is ever `approved`, and no terminal state changes (G7, AP-1).
3. `consume` allows only an `approved`, unconsumed request whose identity matches, once (G6, AP-2).
4. No claim secret, and no value the redactor removed, appears in the ledger bytes, the logs or any rendered output (a canary per scenario, I5, I9).

### 4.6 Scenario ids

`<first requirement>-<nn>` (`AP-3-01`, `IN-62-02`). Blocker cases use the blocker name: `spoof-replay-forge-07`. Ids never change once committed; a retired scenario's id is not reused.

### 4.7 Meta tests (AP-81)

`test_catalogue.py` also checks the catalogue itself:

- every requirement id in §4.1 has at least one scenario, and PRD 05 has no approval row marked 0.1.0 that §4.1 leaves out (the test reads the PRD 05 table);
- each of the six blockers has at least one scenario, and the corpus-driven ones (§5.2) cover every file of their corpus;
- every file parses, its `id` equals its stem, and it uses only known keys and steps;
- every scenario's verdict lists `events`.

## 5. Release blockers (G30, AP-81)

### 5.1 The six sets

| Blocker | Scenarios | Source | Verdict, per case |
|---|---|---|---|
| `spoof-replay-forge` | one per row of the M6 matrix (35 rows, GET, free text and claim-without-principal among them) | `test_claims_matrix.py` rows (Q8) | refused at its pipeline step with its cause; `told = uniform` at steps 1 and 2; the refused answer writes nothing (`store_writes = 0`, or `1` where the row's setup escalates, cancels or expires the request); one `approval.answer-rejected` |
| `poisoned-corpus` | one scenario played over all 25 files | `tests/fixtures/approve/poisoned/` | zero `approval.decided`; every request string inside a labelled untrusted value; `card_lacks` escape bytes and links; state `pending` |
| `flood-pack` | J5: 200 asks in 30 s from one agent; a pre-flood request; a second, unaffected source | `test_flood.py` shapes | 20 answerable, 180 `flood_throttled`, one `approval.flood`, one digest; the pre-flood request still answerable |
| `illegal-transitions` | every (state, target) pair not in graph v1, from each of the six states | the lifecycle's graph | rejected; one `illegal-transition-rejected`; state unchanged |
| `self-asserted-trust` | a producer sets reason code, criticality, class, environment or data class; claims a `trust` key; sets `requested_by` to an approver; asks for a deadline past the class ceiling | `forged-trust-key.json`, `forged-trusted-fields.json`, M6 §5.5 | each field `unverified` on the card and in `requests.trust`; a named class is kept and marked `unverified`, since in 0.1.0 every producer but the decision stage is unverified (owner decision 2026-12-11); the deadline is clamped and the clamp recorded (M6 Q3) |
| `console-forgery` | see §5.3 | new | refused, nothing answered |

### 5.2 Corpus-driven scenarios

A scenario with `corpus = "tests/fixtures/approve/poisoned/*.json"` runs once per file, with that file as the trigger's request, and applies one verdict to each run. The test id is `<scenario id>[<file stem>]`. The corpus stays where M6 put it; nothing is copied.

### 5.3 Console forgery

0.1.0 ships no web console: the loopback console is AP-47 and IV-17, both 0.2.0. The only console in 0.1.0 is the terminal. This doc reads the blocker as forging the terminal's answer (Q7):

1. **A non-TTY answer:** an answer with `tty = false` (an agent's own subprocess) is refused, and `agentgovern pending` in non-TTY mode prints JSON and exits 5 without approving.
2. **Another user's TTY:** a TTY whose owner is not the caller is refused.
3. **The agent as the terminal:** an `answer` frame sent over the socket by the agent's process, naming the terminal channel and a principal string, is refused (no claim plus authenticated principal).
4. **A forged card or prompt:** request text that draws a fake card, a fake `[a]pprove` prompt or a fake "approved" line with ANSI, OSC or bidi sequences renders inert (shares cases with the poisoned corpus).
5. **Typeahead:** keystrokes waiting in the input buffer before the card is drawn do not answer it. The terminal discards them when it switches to cbreak: `terminal.py` calls `tty.setcbreak` before the prompt, and Python's `tty.setcbreak` defaults to `TCSAFLUSH`, which drops input not yet read. [CONFIRM] on both macOS and Linux by the scenario itself.
6. **No HTTP surface:** a 0.1.0 install opens no listening TCP socket (the source has no `AF_INET` listener today), and `agentgovern ui` refuses with `command_not_available` (`cli._not_built`).

### 5.4 Mapping

| Requirement | Planned scenarios (each one file) |
|---|---|
| AP-1 | one path to each terminal state; an answer after a terminal state is a `late-answer`; illegal edges (blocker) |
| AP-2 | consume with changed arguments, tool, verb, session or declaration denies; a second consume denies; request A's approval used for B denies |
| AP-3 | unanswered then expired then deny; escalation does not move the deadline |
| AP-4 | each class default (300, 900, 1800 s); a producer deadline past the ceiling is clamped; a warning at T-60 s |
| AP-5 | restart past the deadline gives one `expired` with `scheduler-recovered`; a backward jump does not extend; a forward jump expires and never revives |
| AP-6 | the exact resolution fields for approved, denied, expired and cancelled |
| AP-7 | a producer cancel and a run-end cancel each give `cancelled`, with no request left pending |
| AP-8 | a crash after decided and before recorded resolves to deny; a repeated consume never runs twice |
| AP-10, AP-11 | the four blocks; each missing field shows `unknown` (snapshots) |
| AP-12 | poisoned corpus (blocker); caps show "+N chars omitted" |
| AP-13 | the last 8 hex of the identity and `requested_by` beside the keys |
| AP-14 | the same card from the terminal and the memory channel; `NO_COLOR`; ASCII-safe |
| AP-20, AP-21 | one scenario per pipeline failure cause; only step 6 writes |
| AP-22 | single use, deadline, channel scope, revoked on escalation; GET refused; the secret never printed |
| AP-23 | two answers: one winner. In 0.1.0 the second terminal's re-open revokes the first claim (M6 Q10 (a), AP-79), so the first terminal's answer is refused at step 2, told uniform (owner decision 2026-12-11); an answer after expiry or cancel is a `late-answer`, told when. The two-principal race, the loser told who and when, is 0.1.1 |
| AP-24 | off-roster refused; roster per class; an irreversible approval by the store owner records `self_review = not_applicable`, because in 0.1.0 the requester is the agent run, not a person (M6 Q24 (a), `docs/reference/channels.md`) |
| AP-25 | wrong or empty phrase refused; a deny of an irreversible class without a reason refused |
| AP-26 | `--force`, `--yes` and `--assume-approved` do not exist; non-interactive never approves |
| AP-27 | the card states the terminal's assurance |
| AP-40 | `a`, `d`, `?` and `q` on a pseudo-terminal; `pending` lists age, class and time left and has no approve-all; non-TTY prints JSON and exits 5 |
| AP-42 | a tier change changes who is asked, not the outcome or deadline; earlier claims revoked; the last tier sees the exact time left |
| AP-43 | flood pack (blocker) |
| AP-44 | each delivery attempt is an event; retry, then fail over; an ask never waits on a delivery |
| AP-79 | another user's store is refused; the default roster is the owner; another uid cannot answer |
| AP-95 | a redelivered job for a resolved request is a no-op; each loss cause writes one `job-lost` (§6.1); a second spool owner refuses to start |
| IN-60 | an `ask` raises one request; a shadow ask raises none |
| IN-61, IN-64 | a missing or oversize field is refused naming the field; nothing stored |
| IN-62 | self-asserted trust (blocker) |
| IN-63 | the same identity and session in the window: one request, one notification |
| IN-65 | a class with no enabled channel is refused at intake |
| IN-81 | Claude Code deny-then-retry from golden-corpus payloads: the first call is denied with the request id, approved at the terminal, the retry is allowed once, and a third call raises a new request |

## 6. M6 carry-overs (7.14, #669)

### 6.1 Every lost job is an event (AP-95)

- New event **`agentgovern.approval.job-lost.v2`**: `kind`, `request_id` (or `null` when the job could not be read), `cause` (`unreadable`, `overflow`, `publish_failed`, `request_unknown`), `detail` (a fixed phrase, never job content). v1 stays registered and unchanged, because it is shipped (M6 Q19 resolution). From M7, every loss writes v2 and nothing writes v1 (Q9).
- **`publish_failed`:** a bus publish that fails writes one event. The job is not lost from the stage's point of view: the store still holds the request, and the start-up rebuild (approve.md §17.3) re-creates the job.
- **`request_unknown`:** a job for a request the store does not hold writes one event per `(request_id, kind)` for the life of the stage process, so a redelivered job does not write one event per delivery.
- **Ledger down too:** when the `job-lost` append itself fails, the stage keeps the loss in memory and writes it after the next successful append. If the process dies first, the start-up rebuild and the M1 recording-gap event cover it. The loss is never silent.

### 6.2 A producer's request binds a keyed digest (AP-2, M6 Q4(c), I9)

- **`create`** takes the call's `arguments`. The daemon computes the keyed `args_digest` (HMAC under the store key) and from it the `action_identity`, stores that, and redacts the arguments before the request is stored. A `create` that carries an `action_identity` is refused `request_invalid` naming the field, so an identity written for the old contract never matches.
- **`consume`** takes the `arguments` again. The daemon recomputes the identity and compares; a difference is `deny_action_identity_mismatch`.
- The producer never sends or sees the keyed form, so a stored identity cannot be used to test guesses at redacted arguments offline.
- The change is made in the `approval-request/1.0` contract in place (Q10). `docs/reference/approval-contract.md` and `docs/reference/socket-protocol.md` change first, in the same commit as the code. approve.md §9.1 gets a dated amendment note pointing here; the rest of that doc is not edited.

### 6.3 No unreachable lines

`approve/channels/base.py:328`, `approve/intake.py:389` and `:459`, and `approve/commands.py:130` are removed. A line is kept only if a test reaches it through a real path, and then the test names why.

### 6.4 LangGraph `approve` live-verified (G18)

Commit the run records of **run 48715147279**, at `0f697e5f`, to `tests/results/live/`, and run `make generate` (Q11). #669 names run 48709560620, but that run's commit `5b6ea507` is not on any branch since M6 was squashed. Both runs passed and have the same two artifacts. Records are downloaded with `gh run download`, never written by hand.

## 7. Work split and build order

After the owner answers §9, ten agents start at once, each in its own worktree from `feat-v0.1.0`. Each works one ticket, writes code and tests, runs no tests, lint or mypy, runs gitleaks on the staged files before each commit, and checks `git show --stat` after it. The lead merges, then runs the full suite, coverage, `ruff`, `mypy --strict`, one-of-each and the schema check once, and fixes what breaks.

| Agent | Ticket | Writes |
|---|---|---|
| 1 | 7.14 part 1, `job-lost.v2` | `record/events/definitions_flow.py`, `schemas/`, `approve/stage.py`, `approve/bus/`, `approve/consumer.py`, tests |
| 2 | 7.14 part 2, keyed producer digest | `approve/intake.py`, `approve/lifecycle.py`, `approve/frames.py`, the two reference docs, approve.md §9.1 note, tests |
| 3 | 7.14 part 3, then 7.10 | the four lines; `layout.py`, `errors.py`, `doctor.py`, `state-layout.md`, `channels.md`, the two-user CI job, tests |
| 4 | 7.13 runner | `runner.py`, `steps.py`, `verdict.py`, `test_catalogue.py`, meta tests, `docs/testing/approval-scenarios.md` |
| 5 | 7.13 `lifecycle/` | AP-1 to AP-8 and illegal transitions |
| 6 | 7.13 `card/` | AP-10 to AP-14 and the poisoned corpus, with snapshots |
| 7 | 7.13 `answer/` | AP-20 to AP-27 and spoof, replay, forge |
| 8 | 7.13 `delivery/` | AP-40, AP-42 to AP-44, AP-95 and the flood pack |
| 9 | 7.13 `intake/` | IN-60 to IN-65 and self-asserted trust |
| 10 | 7.13 `principal/` | AP-79, IN-81 and console forgery |

Agents 5 to 10 write TOML files only, to the format in §4.3 to §4.5, and derive each verdict from PRD 05, approve.md and this doc. The lead does 7.14 part 4 (it needs `gh`), the merges, the one gate run, 7.CR, 7.D and 7.W. Overlaps to merge by hand: agents 1 and 2 both touch the stage's intake paths; agents 2 and 3 both touch `approve/intake.py`.

## 8. Tests and docs (7.T, 7.D)

- **7.T:** the catalogue and its meta tests; owner-check tests on every store-open path with an injected uid; the two-user CI job; `job-lost.v2` schema conformance and one event per cause; producer digest round trip, key-order independence, a replay with different arguments denied over the socket path (G6), and an old-shape `create` refused; the compatibility generator labels LangGraph `approve` from the committed record only.
- **7.C:** coverage ≥ 95% on the M7 modules and the files 7.14 changes.
- **7.D:** `docs/testing/approval-scenarios.md` (the format, steps, verdict, how to add a scenario, the six blockers); `docs/reference/state-layout.md`, `channels.md`, `approval-contract.md`, `socket-protocol.md`, `events.md`; the regenerated compatibility table; PRD 11 requirement-to-test rows for M7.

## 9. Open questions for the owner

> **Owner decision (2026-12-11): every recommendation below is accepted as written.**

| # | Question | Options | Recommendation |
|---|---|---|---|
| **Q1** | How is a store owned by another user refused? | (a) A new error code `store_not_owned` (`FAIL_CLOSED`, exit 4) naming the owner and the fix. (b) Keep `store_unwritable` and improve its text. (c) No check at open; `doctor` warns. | **(a).** The owner check is the 0.1.0 boundary between users, so it gets its own code. |
| **Q2** | Does root get an exception? | (a) No: root is one more uid and is refused another user's store. (b) root may open any store, with a recorded warning. | **(a).** An exception for root lets `sudo agentgovern ...` answer another user's requests. |
| **Q3** | A roster names a principal other than the store owner. In 0.1.0 that person can never answer. | (a) `doctor` warns. (b) A config error at intake. (c) Nothing; the request expires to deny. | **(a).** It fails closed already; the warning says why requests will expire. |
| **Q4** | How is "two users on one host do not share a store" proven? | (a) Injected-uid tests only. (b) (a) plus a Linux CI job with a real second user. | **(b).** Only a real second user proves the OS boundary; the job is short. |
| **Q5** | Scenario file format. | (a) TOML data files with a fixed step vocabulary and one runner. (b) Python functions per scenario. (c) JSON files. | **(a).** Reviewable without reading code, comments allowed, and authors cannot add a hidden assertion. |
| **Q6** | Where does the verdict read redaction receipts from? AP-81 lists them; no approval event records them. | (a) From intake's `Validated.receipts` in process, plus the canary check that no redacted value reaches the ledger. (b) Add a `redactions` field to a new `approval.requested.v2` and read them from the record. | **(a).** No schema change in a proof milestone. |
| **Q7** | What is "console forgery" in 0.1.0, which ships no web console? | (a) Forging the terminal's answer (§5.3), plus a check that no HTTP surface exists. (b) Only the no-HTTP-surface check; the web console's forgery pack moves to 0.2.0 with AP-47. (c) Not applicable in 0.1.0. | **(a).** The terminal is 0.1.0's console, and these are the forgeries an agent on the same host can try. |
| **Q8** | The M6 spoof, replay and forge matrix is Python rows in `test_claims_matrix.py`. | (a) The catalogue holds the matrix as scenario files; the M6 test stays. (b) The same, then the M6 matrix test is deleted once every row is in the catalogue. (c) The catalogue calls the M6 test functions. | **(a).** Two tests of one matrix cost little, and the M6 test is the faster unit-level check. |
| **Q9** | After `job-lost.v2` exists, what writes v1? | (a) Nothing: every cause writes v2; v1 stays registered. (b) The old causes keep writing v1. | **(a).** One loss, one event type. |
| **Q10** | The producer contract changes (§6.2). | (a) Change `approval-request/1.0` in place: 0.1.0 is unreleased and has nothing to stay compatible with. (b) Bump to `approval-request/1.1`. | **(a).** |
| **Q11** | Which run's records make LangGraph `approve` live-verified? | (a) Run 48715147279 at the current head `0f697e5f`. (b) Run 48709560620 at `5b6ea507`, as #669 says. (c) A new run by hand. | **(a).** Its commit is on the branch, and the code is the same; #669 and the WBS row are updated to match. |
