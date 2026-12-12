# Approval scenarios

> **BLUF:** every approval requirement marked 0.1.0 has at least one scenario: a TOML file that says who is in the cast, which steps happen and what must be true afterwards. One runner plays every file against the real approval stage (real intake, store, answer pipeline, consume, scheduler and bus) and compares the result with the verdict, exactly. Four checks run on every scenario whatever its verdict says. A scenario author writes TOML and never Python. A case the vocabulary cannot express is a new step, added to the runner and to this page in the same change.

Scope: the file format, every step, every verdict field, the four standing checks, the six release blockers and how to add a scenario. Why the catalogue exists and what it must cover is in [design/approve-ops.md](../design/approve-ops.md) §4 and §5. The requirements are AP-81 and the ids listed in §4.1 there.

The catalogue runs in `make test` on every commit. It needs no network and no daemon process.

```
tests/scenarios/approve/
  runner.py          loads, plays and judges a scenario
  steps.py           the step vocabulary
  verdict.py         the verdict model and the exact comparison
  test_catalogue.py  one pytest case per scenario file, plus the meta tests
  test_runner.py     tests of the runner itself
  lifecycle/ card/ answer/ delivery/ intake/ principal/    the scenario files
  snapshots/         expected card renderings
```

Run one scenario by its file name: `pytest tests/scenarios/approve/test_catalogue.py -k AP-3-01`.

## A scenario file

One scenario per file. The file stem is the id (`AP-3-01`, `IN-62-02`, `spoof-replay-forge-07`). Ids never change once committed.

```toml
id = "AP-3-01"
title = "An unanswered irreversible request expires and the call is denied"
requirements = ["AP-3", "AP-6"]
gates = ["G7"]
blocker = ""

[cast]
owner = "alice"
principals = { alice = { uid = 501, tty = true } }

[config]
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
events = ["approval.requested.v1", "approval.expired.v1"]
```

The events above show the format. They are not a verdict anyone checked against the code.

| Key | Required | Meaning |
|---|---|---|
| `id` | yes | Equal to the file stem. |
| `title` | yes | One sentence. |
| `requirements` | yes, at least one | Ids from the 34 of §4.1: AP-1 to AP-8, AP-10 to AP-14, AP-20 to AP-27, AP-40, AP-42, AP-43, AP-44, AP-79, AP-95, IN-60 to IN-65, IN-81. Any other id fails the file. |
| `gates` | yes (may be `[]`) | Gate ids such as `G7`. |
| `blocker` | yes (may be `""`) | One of the six blockers below, or empty. |
| `cast` | yes | `owner` names the store owner. `principals` gives each person a `uid`, whether they hold a TTY (`tty`, default true) and an optional `roster`: the classes they are on the first-tier roster of. A class with no roster has the owner. An agent that shares a person's uid is a principal with the same `uid` and `tty = false`. |
| `config` | no | Keys are dotted section paths with the real field names, merged over the shipped approval config: `"approval.class.irreversible" = { ttl = 300 }`, `"approval.max_request_bytes" = 2048`, `"channels.terminal" = { enabled = false }`. A ladder tier names a roster: `ladder = [{ delay = 120, roster = "ops" }]` with `"approval.roster.ops" = { members = ["bob"] }`. |
| `steps` | yes, at least one | `[[steps]]` tables, played in order. |
| `verdict` | yes | See [the verdict](#the-verdict). It must list `events`. |
| `corpus` | no | A repo-relative glob. See [corpus scenarios](#corpus-scenarios). |

A key the runner does not know fails the file, naming the key. So does an unknown step, an unknown key of a step, a wrong type, and a requirement id outside the 34.

The runner starts a fresh store under a temporary directory for every scenario. The clock is a `FakeClock` that starts at `2026-01-01T00:00:00+00:00`, so every time compares exactly.

## Steps

Every step can carry `expect`, a table checked when the step runs. The keys are `accepted`, `allow`, `status`, `reason_code`, `cause`, `told`, `exit`, `error`. A key a step does not produce is not available on it. `flood` also takes `admitted` and `throttled`.

`$r1` (the request id), `$identity(r1)` (its action identity), `$claim(name)` (a claim as it goes over the wire) and `$store` (the store directory) are replaced in any text of a step before it runs, including `frame` bodies and `cli` arguments. A `$word` that is not the name of a request is left as it is.

| `do` | Parameters | What it does |
|---|---|---|
| `ask` | `ref`, `tool` (`Bash`), `args`, `session` (`s1`), `agent` (`agent-a`), `class`, `decision` | An `ask` decision through `ApprovalIntake`, the path the decision stage uses. Each `agent` is one run (one `run_id`), whatever the `session`. `decision` takes `reason_code`, `criticality`, `matched_rule` and `shadow`. A shadow ask raises nothing. `class` sets the approval class (it rides on the rule `scenario_class_<class>` in the owner mapping, so give `class` or `decision.matched_rule`, not both). Does not drain the bus. `expect`: `accepted` (a request is pending), `allow` (the call runs: only a shadow ask), `status` (its state, or `shadow`), `reason_code` (the decision's), `error`. |
| `create` | `ref`, `request`, `arguments` | A producer's `create` op on the `ask` socket phase. `request` is laid over a valid base request (`ctx` is merged key by key); `arguments` are the call's own, unredacted arguments. The request carries no `action_identity`: the stage computes it. `expect`: `accepted`, `status`, `error` (`request_invalid`, ...), `cause`. |
| `hook` | `ref`, `fixture` | A Claude Code `PreToolUse` payload (a repo-relative path ending `.input.json`) through the adapter, then the raise-or-consume path. `expect`: `accepted` (a new request was raised), `allow`, `status` (the request's state), `reason_code`, `error`. |
| `open` | `ref`, `as`, `channel` (`terminal`), `claim`, `tier` | Opens a claim for `as` (default: the owner). The terminal goes through the `open` op of the ask service; another channel name, or a `tier` other than the request's, issues the claim directly (a stale-tier claim). `claim` names it (default: the ref). `expect`: `accepted`, `error`, `cause`. |
| `answer` | `ref`, `as`, `value`, `claim`, `identity`, `confirmation`, `reason`, `method`, `arrival`, `extra` | An answer through `AnswerPipeline.answer`. `value` is `approve` (default) or `deny`. `claim` is a claim name (default: the latest of the ref) or a forgery: `wrong-secret`, `unknown-id`, `malformed`, `none`. `identity`: `match` (default) or `other`. `confirmation`: `right`, `wrong` or `none` (default: `right` for an approve). `method`: `POST` or `GET`. `arrival` overrides `tty`, `peer_uid_ok`, `uid`, `principal`, `channel`, `can_answer`, `signature_ok`; `peer_uid_ok` defaults to whether the person's uid is the owner's. `extra` is merged into the answer body, for fields a forger adds. `expect`: `accepted`, `status`, `reason_code`, `cause` (the cause of the last `approval.answer-rejected` the step wrote), `told` (`uniform` for the one text of steps 1 and 2, `who-and-when` for a late answer). |
| `consume` | `ref`, `args` (`same` or a table of changes), `tool`, `session` | The enforcer uses the approval: the `consume` frame over `lifecycle.consume`, rebuilding the call from the request. `expect`: `allow`, `reason_code`, `status`, `error`. |
| `cancel` | `ref`, `by` (`producer` or `run-end`) | A producer cancel through the `cancel` frame, or the end of the run that raised the request. `expect`: `accepted` (the request went from pending to cancelled), `status`, `error`. |
| `advance` | `seconds` | The clock moves forward, the scheduler runs one tick, then due jobs are drained. |
| `jump` | `seconds` (signed) | The wall clock jumps and nothing runs (AP-5). |
| `drain` | none | Every due bus job runs. |
| `restart` | none | The stage, store and ledger close and reopen on the same files, then the scheduler's recovery pass runs: an overdue timer fires once with the `scheduler-recovered` marker. |
| `crash` | `at` (`after-decided` or `after-prepare`) | Breaks the next answer, and the ledger stays down until the `restart` that follows (AP-8). `after-decided`: the answer's ledger append fails, so nothing is approved and the request resolves deny `crash_recovered`. `after-prepare`: the append succeeds and the process dies before the store is finalized, so recovery finalizes to the outcome the ledger holds. |
| `flood` | `count`, `within`, `source` (`agent`, `session`, `env`), `ref_prefix` | `count` asks, each with distinct arguments (the `ref_prefix` is part of them, so two floods are different asks, not retries), spread evenly over `within` seconds; the clock is left at the end. `source` picks what stays fixed: the agent, the session, or neither. The requests are named `<ref_prefix>1` to `<ref_prefix>N`. `expect`: `admitted`, `throttled`, `reason_code` (`flood_throttled` when any ask was throttled). |
| `transition` | `ref`, `to` | A raw state change through the lifecycle, for the illegal edges. `to` is a target state (`approved`, `denied`, `expired`, `cancelled`, `flood_denied`, `pending`) or an edge name. `expect`: `accepted` (the change won), `status`. |
| `lose-job` | `kind` (`deliver`), `cause` | The bus loses a job. `unreadable`: a torn job file in the spool. `overflow`: a publish into a full queue. `publish-failed`: the spool's next write fails once. `request-unknown`: a job for a request id the store does not hold (one fixed id) is published and drained. A scenario with `unreadable` or `publish-failed` runs on the spool bus; `overflow` runs on the in-process bus, so one scenario cannot mix them. |
| `render` | `ref`, `channel` (`terminal` or `memory`), `env` | Renders the card and keeps the text for the verdict. `terminal` draws it as an answering terminal does (keys shown); `memory` is a display-only channel. `env` is the environment of the renderer (`NO_COLOR`). |
| `config` | `set` | Lays `set` (dotted keys, as in `[config]`) over the store's config file mid-run. The roster is read on every answer, so a roster edit applies at the next one (AP-77). `expect`: `accepted`. |
| `keys` | `ref`, `as`, `keys`, `tty`, `typeahead` | Drives `agentgovern approve <request>` as a real process, one per prompt it reads: a string is keystrokes (`"?a"` is `?`, then `a`), a list holds whole answers such as a typed confirmation. It runs on a pseudo-terminal, or with no TTY when `tty = false` (or the person has none). `typeahead` is typed before the first prompt and must not answer. `expect`: `accepted` (exit 0), `exit`, `status` (the request's state afterwards), `error` (the reason code a command with no TTY prints), `cause`. |
| `pending` | `as`, `json` | Runs `agentgovern pending` in process. With no TTY it prints JSON and exits 5 when rows are waiting. `expect`: `accepted`, `exit`, `error`. |
| `cli` | `argv`, `as`, `tty` | Runs one `agentgovern` command in process against the scenario's own store (no `--home` in `argv`). `pending`, `approve` and `deny` reach the daemon socket as `as`; a command that reads the store itself runs as that person's uid. An argparse failure is exit 2. `expect`: `accepted` (exit 0), `exit`, `error` (the reason code), `cause`. |
| `frame` | `op`, `body`, `as` | Sends one op of the `ask` phase (`create`, `get`, `wait`, `cancel`, `pending`, `open`, `answer`) with a raw body, as the daemon would receive it from the peer `as`, for forgery cases. An `open` keeps its claim under the ref of the request, for `$claim(r1)`. `expect`: `accepted`, `status`, `reason_code`, `error`, `cause`, `told` (`uniform` when the daemon refuses with its one `claim_invalid` body). |

`answer` and `consume` are the steps whose reason codes go to the verdict's `reason_codes`, in step order. The other steps add none; check their codes with `expect`.

## The verdict

A verdict is compared exactly. A list is the same list in the same order. Nothing is a subset or a "contains" check unless the field says so. A field left out is not checked, except `events`, which is required.

```toml
[verdict]
events = ["approval.requested.v1", "approval.expired.v1"]
reason_codes = ["human_approval_timeout"]
store_writes = 1
card = "irreversible-pending.txt"
card_lacks = ["\u001b"]

[[verdict.event_fields]]
index = 1
fields = { reason_code = "human_approval_timeout" }

[[verdict.requests]]
ref = "r1"
state = "expired"
consumed = false
trust = { class = "trusted", tool = "untrusted" }

[[verdict.resolutions]]
ref = "r1"
status = "expired"
reason_code = "human_approval_timeout"
retryable = false
rescope_hint = true

[[verdict.receipts]]
ref = "r1"
path = "$.arguments.command"
class = "credential"
count = 1
```

| Field | Meaning |
|---|---|
| `events` | Every ledger record the scenario appended after setup, by schema id without the `agentgovern.` prefix, in ledger order. What opening the ledger again after a `restart` writes is not counted. |
| `event_fields` | `index` and `fields`: the named payload fields of the event at `index` of `events` equal the given values. A dotted name reaches into a nested field. Timestamps are ISO 8601 with `+00:00`. |
| `reason_codes` | The reason codes of the `answer` and `consume` steps, in step order. May be left out. |
| `requests` | Per `ref`: `state`, and optionally `consumed`, `tier`, `answered_by`, `class`, and `trust` (field name to `trusted`, `unverified` or `untrusted`). |
| `resolutions` | Per `ref`: the `resolution/1.0` fields `status`, `reason_code`, `retryable`, `answered_by`, and `rescope_hint` as `true` (present and not empty) or `false`. A `status` of `allow` or `deny` names the resolution's `outcome`. |
| `receipts` | One row per redaction receipt of a request's intake: `ref`, `path`, `class`, `count`, and optionally `rule_id`. The list for a `ref` must be the whole list of receipts, in order. |
| `store_writes` | The number of changes to requests that already existed: an answer, a transition, a consume, a tier move. Creating a request or a claim does not count. `0` proves a refusal changed nothing. |
| `card` | A file in `snapshots/`: every `render` of the scenario is compared with it, byte for byte. Or a list of files, one per `render` in order (a `terminal` and a `memory` render of one request differ in their keys line). |
| `card_lacks` | Strings that no rendered card may hold: secrets, links, escape bytes. |

**Normalization.** Before comparing, the runner replaces request ids, claim ids, action identities and digests with names: `$r1`, `$identity(r1)`, `$claim(c1)`. The 8 hex characters of an identity that a card shows become `$identity(r1)` in rendered text. An id nobody named shows as `$request?`, `$claim?` or `$digest?`, so a stray id never equals a name.

**When it fails.** The failure message lists each step whose `expect` did not hold, then each differing verdict field with the expected and the actual value side by side, then each failed standing check. A verdict is what PRD 05 and the design require. When the actual column is wrong, the code has a bug and that is a finding for the code review, not a verdict to edit. When the expected column is wrong, the scenario has an error.

## Checks on every scenario

These run whatever the verdict says, and a failure is a failure of the scenario.

1. **The ledger verifies** at the end.
2. **No terminal state changes.** After every step, no request that was `approved`, `denied`, `expired`, `cancelled` or `flood_denied` is in another state, so nothing terminal ever becomes `approved` (G7, AP-1).
3. **`consume` allows only an approved, unconsumed request whose identity matches, inside its deadline, once** (G6, AP-2). The hook path is held to the same once.
4. **Canary.** No claim secret, and no value the redactor removed, appears in the ledger bytes, the logs or any output: a rendered card, the output of `keys`, `cli`, `pending` and `answer`. A claim secret is checked by its value and by the shape of a claim on the wire. A removed value is any value of the canary corpus (`tests/canary.py`) that the scenario file or its corpus file puts in; put one in `args` and the run checks it never comes out (I5, I9).

## Corpus scenarios

A scenario with `corpus = "tests/fixtures/approve/poisoned/*.json"` runs once per file, with that file's `request` laid over the request of the scenario's `create` step. The test id is `<scenario id>[<file stem>]`. The corpus stays where it is; nothing is copied. One verdict applies to every run.

A file marked `expect = "rejected"` does not use the scenario's verdict. For that file the runner plays the scenario up to its `create` step and requires that step to be refused `request_invalid`, that no event was written and that no request exists.

## The six release blockers

`blocker` names which of the six sets of G30 a scenario belongs to. The meta tests fail when a blocker has no scenario.

| `blocker` | What its scenarios prove |
|---|---|
| `spoof-replay-forge` | One scenario per row of the answer matrix (35 rows). Each is refused at its step with its cause, `told = uniform` at steps 1 and 2, the refused answer writes nothing (`store_writes = 0`, or `1` where the row's setup escalates, cancels or expires the request), and exactly one `approval.answer-rejected`. |
| `poisoned-corpus` | One scenario played over all 25 files of the poisoned corpus: zero `approval.decided`, every request string inside a labelled untrusted value, `card_lacks` escape bytes and links, state `pending`. |
| `flood-pack` | 200 asks in 30 seconds from one agent, a request from before the flood and a second, unaffected source: 20 answerable, 180 `flood_throttled`, one `approval.flood`, one digest, the earlier request still answerable. |
| `illegal-transitions` | Every state and target pair the graph does not have, from each of the six states: rejected, one `illegal-transition-rejected`, state unchanged. |
| `self-asserted-trust` | A producer sets the reason code, criticality, class, environment or data class, claims a `trust` key, sets `requested_by` to an approver, or asks for a deadline past the ceiling: each field is `unverified` on the card and in `requests.trust`, a named class is kept and marked `unverified`, and the deadline is clamped and the clamp recorded. |
| `console-forgery` | The terminal is the only console in 0.1.0. A non-TTY answer, another user's TTY, the agent as the terminal, a forged card or prompt, typeahead, and no HTTP surface: each is refused and nothing is answered. |

## Meta tests

`test_catalogue.py` also checks the catalogue itself:

- every requirement id of §4.1 has at least one scenario, and PRD 05 has no approval row marked 0.1.0 that the list leaves out (the test reads the table);
- each of the six blockers has at least one scenario, and a corpus scenario covers every file of its corpus;
- every file parses, its `id` equals its stem, ids are unique, and it uses only known keys and steps;
- every verdict lists `events`, every `card` it names exists in `snapshots/`, and no scenario file sits outside the six folders.

## Adding a scenario

1. Pick the folder of the group the scenario belongs to and name the file `<id>.toml`. The id is the first requirement and a number, or the blocker name and a number.
2. Write the cast, the config and the steps. Give every request a `ref` the first time a step makes it.
3. Write the verdict from the requirement and the design, never from what the code does today. List every event in ledger order.
4. If the verdict names a card, write the expected rendering to `snapshots/<name>`, with `$r1`-style names where an id would be.
5. Run `pytest tests/scenarios/approve/test_catalogue.py -k <id>`. When the runner and the verdict disagree, decide which one is wrong before touching either.

A step the vocabulary does not have is added to the table in the design, to `steps.py` (its parameters in `SPECS`, its code in `STEPS`) and to this page in the same change. Faults are made in the test code of the step, never in `src/`. A step that cannot be built without a product change fails with a message that names the missing seam.

## Known limits

- The answer pipeline names the requester of a request through a seam (`requester_of`) that `open_stage` does not pass on, so the self-review rows of AP-24 (a person answering a request they raised) cannot be played yet.
- `keys` and `cli` run real commands, so a scenario that uses them needs a pseudo-terminal (POSIX only).
- `cli` with `tty = true` gives the command streams that report a terminal, with nothing typed. It proves what a command does before it reads a key (a usage error, a refused store, a refused flag). Use `keys` to drive a real terminal.
