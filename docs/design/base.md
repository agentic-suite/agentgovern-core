# Design — Shared base (0.1.0-M0)

> **Status:** reviewed 2026-11-30 (WBS item 0.D0, issue #179). The owner accepted the recommended answer to every question in §15.
>
> **BLUF:** one distribution (`agentgovern-core`), one import (`agentgovern`), one command (`agentgovern`). M0 builds the pieces that exist exactly once and that every later stage imports: RunContext, Action, Decision, the agent registry and session model, the redactor, the clock, the exit-code and reason-code registries, the error envelope, layered strict config, `doctor`, the process skeletons with owner-only sockets, store layout, logging, the canonical vocabulary and CI. A second copy of any of them fails CI from M0 on.
>
> This doc refines [PRD 02](../prd/02-architecture.md), [PRD 14](../prd/14-data-model.md), [PRD 15](../prd/15-interface-contracts.md), [PRD 19](../prd/19-cli-exit-codes-errors-config.md), [PRD 12](../prd/12-non-functional-requirements.md) and [PRD 16](../prd/16-versioning-and-compatibility.md). It does not contradict them. Where the PRDs left a choice open, the choice is marked **Decided** and listed in [§15 Design decisions](#15-design-decisions-accepted-2026-11-30). The PRD and WBS changes these decisions need were made in the same commit.

## 1. Scope

| In M0 | Not in M0 (later milestone) |
|---|---|
| Package, console script, `python -m agentgovern` | Ledger, sinks, signing (M1) |
| Command registry with every PRD 19 §1 group stubbed | Real command behaviour beyond `--help`, `--version`, `doctor`, `init`/`uninstall` skeleton, `redact` |
| RunContext, Action, Decision models + JSON Schemas + canonical encoding | Normalizer (M2), Cedar evaluation (M3) |
| Agent registry + session model | Credential sessions, `agentgovern run` enrollment (0.1.1) |
| `Clock`, `TimeGuard`, `FakeClock` | Approval scheduler (M6) |
| Redactor core, `agentgovern redact`, canary harness | Privacy modes and the egress self-test gate (M11) |
| Exit-code and reason-code registries, error envelope | Per-stage codes beyond those PRD 19 lists |
| Layered strict config + digest | `config explain` output polish, `reload` |
| `doctor` framework + first checks | Hook, daemon, chain, channel checks (M1, M2, M6) |
| Daemon, credential service, supervisor entry points + sockets | What each process actually serves (M2 onward; credentials and stop are 0.1.1) |
| Store layout + file modes | Contents of each store directory |
| Structured logging | — |
| Canonical vocabulary (13 domains, 60+ verbs) | Dispatcher parsing (M2) |
| CI and quality gate, duplicate-piece check | Fuzzing, mutation, performance gates (M15) |

## 2. Package layout

Distribution name `agentgovern-core`; import name `agentgovern`; console script `agentgovern`. One wheel and one sdist.

```
pyproject.toml
src/agentgovern/
  __init__.py      public API, loaded lazily (see §2.2)
  __main__.py      python -m agentgovern  → cli.main()
  py.typed
  _version.py      __version__, pinned semconv version
  context.py       RunContext, ULID, traceparent
  action.py        Action, canonical vocabulary loader, tool-name normalization tables
  decision.py      Decision (own module — see §2.1)
  canonical.py     canonical JSON encoding + sha256 digests (own module — see §2.1)
  redact.py        the one redactor
  clock.py         Clock, SystemClock, FakeClock, TimeGuard, Deadline
  errors.py        exit-code registry + resolver, reason-code registry, AgentgovernError, envelope
  config.py        layered strict TOML config, digest
  registry.py      agent registry, session model
  layout.py        store resolution, directory creation, file modes (own module)
  log.py           structured logging (own module)
  doctor.py        check contract, check registry, runner
  cli.py           command registry, argparse wiring, main()
  data/
    vocabulary.toml   canonical domains, verbs, baseline risk
    confusables.txt   pinned Unicode confusables subset (§11)
  service/
    __init__.py
    socket.py      owner-only Unix socket server/client, framing, peer-credential check
    daemon.py      daemon entry point
    credentials.py credential-service entry point (skeleton only in 0.1.0)
    supervisor.py  supervisor entry point (skeleton only in 0.1.0)
  intake/ decide/ approve/ enforce/ record/ investigate/ attack/ testing/
                   empty packages with a docstring naming the milestone that fills them
schemas/           generated JSON Schemas (agentgovern.context.v1 …), committed
tests/
```

### 2.1 Refinements to PRD 02 §2

PRD 02 §2 lists the top-level modules. M0 adds four small modules so that no module grows past ~800 lines (PRD 12 §7) and no piece lives in two places:

| Module | Why it is separate | Owner of |
|---|---|---|
| `decision.py` | PRD 02 lists no home for Decision; putting it in `action.py` couples the normalizer and the evaluator's output | The one Decision model |
| `canonical.py` | Canonical encoding is used by Action (`args_digest`), config (digest), registry (agent id) and the ledger (M1); it must exist once | The one canonical encoder |
| `layout.py` | Store resolution and file modes are used by config, logging, registry, daemon and `doctor` | The one store layout |
| `log.py` | Logging must go through the redactor and exist once | The one logger setup |

**Decided.** These are additions to PRD 02's list, not changes to it.

The source tree uses the `src/` layout so tests always run against the installed package.

### 2.2 Import weight (prepares BX-11 / GB6, M2)

`import agentgovern` must stay under 200 ms with fewer than 15 base dependencies (D-78). M0 sets the rule now so M2 does not have to undo it:

- `agentgovern/__init__.py` exports the public names through a module-level `__getattr__` that imports on first use.
- `cli.py`, `service/`, `doctor.py` and every extra are never imported by `import agentgovern`.
- A test asserts that `import agentgovern` loads none of `argparse`, `agentgovern.cli`, `agentgovern.service` or `agentgovern.doctor`. (The full import-time cap is measured in M2, item 2.25.)

### 2.3 Dependencies

Base install, per PRD 12 §1: the standard library, `pydantic>=2`, `opentelemetry-api`, `cryptography`, a Cedar binding. M0 uses only the standard library and `pydantic`. `opentelemetry-api`, `cryptography` and Cedar are added by the milestone that first imports them (M11, M1, M3), so the dependency list never carries an unused entry.

CLI: `argparse` only (PRD 12 §1). TOML: `tomllib` only.

Extras use the distribution name: `agentgovern-core[langgraph]` (PRD 16 §4a). The install hint printed when an extra is missing is `pip install 'agentgovern-core[<extra>]'`. (PRD 02 §2 writes `agentgovern[x]`; see open question Q1.)

## 3. Processes and sockets (D-18, 0.11)

Three processes per user, all started from the one command:

| Process | Entry point | Started by | 0.1.0 behaviour |
|---|---|---|---|
| Daemon | `agentgovern serve` → `service.daemon:main` | the user, `init --service`, or a hook on first contact (M2) | Answers a `ping` frame in M0; intake → decide → record from M2 |
| Credential service | `service.credentials:main` | the daemon, on demand | Skeleton: binds its socket, answers `ping`, holds nothing. Real work is 0.1.1 (D-9 left 0.1.0) |
| Supervisor | `service.supervisor:main` | `agentgovern run -- <cmd>` | Skeleton: owns the child's process group, answers `ping`, survives daemon death. Stop work is 0.1.1 |

Rules:

1. Each process has its own socket. None trusts another's claims without the socket's OS authentication (PRD 06 §2).
2. The supervisor has no runtime dependency on the daemon. Killing the daemon leaves every supervisor running (acceptance for 0.11).
3. A library caller (`import agentgovern`) runs decide, approve and record in process and starts no daemon (PRD 02 §5, BX-11).

### 3.1 Socket location and protection

**Decided:** sockets live in a per-user runtime directory, not in the store:

- `$XDG_RUNTIME_DIR/agentgovern/` when set (Linux), else `$TMPDIR/agentgovern-<uid>/` (macOS), created `0700`.
- Names: `daemon.sock`, `credentials.sock`, `sup-<run_id>.sock`.

Why not the store: AF_UNIX paths are capped at 104 bytes on macOS and 108 on Linux, and project store paths can exceed that. PRD 14 §10a has no socket directory. See Q2.

Protection, in order, on every accepted connection:

1. Directory `0700`, socket `0600`, set at bind with a restrictive `umask`, checked after bind.
2. Peer credential check: the peer's uid must equal the server's uid. Linux: `SO_PEERCRED`. macOS: `LOCAL_PEERCRED` (`getpeereid` semantics). A mismatch closes the connection and logs a redacted warning.
3. A stale socket file is removed only after a failed `connect` proves no process is listening.

Acceptance test: a second OS user cannot connect (CI runs this on Linux with a second user; on macOS the peer-uid check is unit-tested with a faked uid).

### 3.2 Framing (the start of PRD 15 §5 "daemon socket protocol")

**Decided:**

```
frame   = length:uint32 big-endian  ||  body:canonical JSON (UTF-8)
body    = { "v": 1, "id": <ULID>, "phase": "pre"|"post"|"event"|"ask"|"ping",
            "ctx": RunContext|null, "payload": {...} }
reply   = { "v": 1, "id": <same ULID>, "ok": true,  "payload": {...} }
        | { "v": 1, "id": <same ULID>, "ok": false, "error": <error envelope §6.3> }
```

- Max frame 1 MiB (aligned with the 256 KiB approval-request cap and IN-7 record limits; exact limits set in M2). An over-size length prefix closes the connection without reading the body.
- An unknown `v` or `phase` gets an `ok: false` reply with a registered reason code; nothing is half-processed.
- M0 implements `ping` only. `pre`, `post`, `event`, `ask` are reserved here and defined in `docs/design/intake.md` (M2).
- The protocol is published as **experimental** (PRD 15 §5).

## 4. Shared models (0.7)

All models are pydantic v2, `frozen=True`, `extra="forbid"` on input we create, and **unknown fields preserved** on input we read from a later version (PRD 16 §2). Each has a JSON Schema generated into `schemas/` and committed; CI fails when the generated schema differs from the committed one.

### 4.1 Canonical encoding (`canonical.py`)

PRD 12 §4 and PRD 14 §8: sorted keys, UTF-8, no insignificant whitespace, defined number format.

**Decided:** RFC 8785 (JSON Canonicalization Scheme) rules, restricted further:

- Integers only in any hashed or digested structure. Floats are rejected by the encoder with a clear error. Money is `Decimal` serialized as a string. Durations are integer milliseconds.
- Strings are encoded as given, with no Unicode normalization. Normalization is the normalizer's job (M2), not the encoder's; changing bytes inside the encoder would make `args_digest` disagree with what the tool received.
- `None` encodes as `null`; absent and `null` are different and both are allowed.
- Output: `bytes`. Digest: `"sha256:" + hex(sha256(bytes))`.

One function each: `canonical_bytes(obj) -> bytes`, `digest(obj) -> str`. Nothing else in the package calls `json.dumps` for hashed data (enforced by the duplicate-piece check, §13.2). See Q3.

### 4.2 RunContext (`agentgovern.context.v1`, PRD 14 §1)

Fields exactly as PRD 14 §1. Notes:

- `run_id`: ULID (D-37). Generated by `context.new_ulid(clock, rng)`. Implemented in house (48-bit ms timestamp from `Clock` + 80 random bits, Crockford base32); no dependency. The random source is injectable so `FakeClock` + a fixed seed gives byte-identical runs (PRD 12 §4).
- `harness`: `{name: enum, version: str | null}`. The enum lists the PRD 14 values; unknown names are rejected.
- `project`: absolute, `realpath`-normalized path string.
- `labels`: `dict[str, str]`, redacted like payloads before any write.
- `traceparent`: validated against the W3C format; invalid → `null` with a log line, never a crash.
- No global state: a RunContext is passed explicitly (PRD 02 §3 rule 7). There is no "current context" module variable. (A `contextvars` convenience may be added by the SDK in M2; it would wrap, not replace, explicit passing.)

### 4.3 Action (`agentgovern.action.v2`, PRD 14 §2)

Fields exactly as PRD 14 §2. Notes:

- `action: {domain, verb}` must exist in the canonical vocabulary (§11). An Action with an unknown pair can be constructed only as `{domain: "unknown", verb: "unknown"}`, which the evaluator denies (IN-2).
- `arguments`: the **redacted** copy. `args_digest`: `digest(unredacted canonical arguments)`. The constructor takes the raw arguments, computes the digest, runs the redactor and stores only the redacted copy; the raw value is never stored on the object. One factory: `Action.build(...)`. Direct construction with a caller-supplied `args_digest` is allowed only for reading records back (`Action.model_validate`).
- `producer: {kind, name, version}`; `kind` is the IN-6 enum; unknown kinds rejected.
- `result` is optional and filled post-execution (M2).
- MCP `tools/call` maps 1:1 (PRD 14 §2); the mapping function lives in `intake/` (M2), not here.

### 4.4 Decision (`agentgovern.decision.v1`, PRD 14 §3)

Fields exactly as PRD 14 §3. M0 defines the model, enums (`outcome`, `criticality`, `enforced_by`, `record_phase`) and the combination order constant `stop > deny > ask > rate_limit > redact > allow` as data. The combining function and everything that fills a Decision are M3.

PRD 14 lists `enforced_by` as `hook · proxy · credentials · stop · none` and `record_phase` as `pre · post`, while WBS item 1.11 says both are `unknown` when not observed. **Decided:** add `unknown` to both enums now (additive) and make it the default, so M1 does not need a schema bump. See Q4.

### 4.5 Model invariants tested in M0

- Golden canonical encodings for each model (fixed fixtures → fixed bytes → fixed digest).
- Schema round trip: model → JSON → model is identity; model → JSON Schema validates the JSON.
- The normalizer (M2) and evaluator (M3) import the same `Action` class: asserted by the duplicate-piece check.

## 5. Agent registry and session model (0.8, D-17, D-59)

### 5.1 Agent id

1. An explicit name (config `[agent] name` or SDK argument) always wins. It must match `^[a-zA-Z0-9_.:-]{1,128}$`.
2. Otherwise `agent_id = "<harness>:" + first 16 hex of sha256(...)` over harness, project path and executable path (D-59).

D-59 does not fix the byte encoding of the three inputs. **Decided:** `sha256(canonical_bytes([harness, project_realpath, executable_realpath]))`. Since agent ids persist in every ledger, this encoding is tier 0 once 0.1.0 ships. See Q5.

### 5.2 Registry entry (`agentgovern.agent.v1`, PRD 14 §1a)

Fields as PRD 14 §1a. In 0.1.0 `runs[]` and `credential_sessions[]` stay empty (0.1.1). `status` starts `probation`; probation reporting is after 0.1.0 (D-35), but the field exists.

Storage: **Decided** SQLite (stdlib, WAL) at `registry/registry.db`, written only through `registry.py`, with `get_or_create(agent_id, …)` as the only creation path so two intake paths seeing one agent produce one entry (acceptance for 0.8). Store internals are tier 3 (PRD 16 §3).

### 5.3 Session model (IN-9a)

- `session_id`: the harness's own id (Claude Code session id, LangGraph `thread_id`) when there is one; else a generated ULID. Never rewritten.
- `run_id`: one ULID per agent execution; `parent_run_id` links subagents.
- Approvals (M6), credential sessions and stops (0.1.1) take `session_id` and `run_id` from the RunContext and nowhere else. There is no second session type.

## 6. Errors, exit codes and reason codes (0.3, 0.4)

All in `errors.py`, PRD 19 §2–§4.

### 6.1 Exit-code registry

- One `IntEnum ExitCode` with 0–7 and the PRD 19 outcome codes 10–16. Codes 17–29 are reserved, registered when first used. Codes are never renumbered (tier 0).
- `CAPABILITY_TABLE`: the PRD 19 "outcome → exit code per capability" table as data in code. The docs table (`docs/reference/exit-codes.md`) is generated from it; a test fails if the committed doc differs.

### 6.2 Resolver

`resolve(codes: Iterable[ExitCode]) -> ExitCode`:

- Empty → `OK`.
- `USAGE` or `INTERNAL` present → that code; they end the run before any outcome. If both are present, **Decided:** `INTERNAL` wins, since an internal error means the usage check itself may be wrong.
- Otherwise worst wins: `INTEGRITY > FAIL_CLOSED > INCOMPLETE > DENIED > outcome codes > PENDING > OK`.
- Among outcome codes PRD 19 gives no order. **Decided:** each outcome code is registered with an explicit rank (e.g. `ATTACK_CRITICAL_MISS` above `ATTACK_MISSED`); no two share a rank. See Q6.
- Every ordered pair is tested (acceptance for 0.3).

### 6.3 Reason-code registry and error envelope

- One registry: `ReasonCode(code: str, stage: Stage, exit: ExitCode, summary: str)`. Stage is `decide · approve · credentials · stop · record · setup · cli`.
- 0.1.0 registers every code PRD 19 §4 lists (including those whose features ship in 0.1.1, since reason codes are additive and listing them early costs nothing), plus the setup and CLI codes M0 itself needs (e.g. `config_invalid`, `config_unknown_key`, `config_ambiguous`, `store_mode_loose`, `socket_peer_rejected`, `extra_missing`). Using an unregistered code raises at import time in tests (acceptance for 0.4).
- Envelope with `--json`, printed on stderr:

```json
{"error": {"code": 4, "name": "FAIL_CLOSED", "reason": "config_invalid",
           "message": "<three sentences>", "hint": "<exact command>", "docs": "<url or path>"}}
```

PRD 19 §3 fixes `{code, reason, message, hint, docs}`. **Decided:** `code` is the integer exit code, and `name` is added (additive) for readability. See Q7.

- Messages follow the three-sentence rule (X-9): what happened · what is true now · what to do next. `AgentgovernError(reason, what, now, next_cmd)` builds them, so the rule is enforced by the constructor, not by review.
- Every message passes through the redactor before printing. A canary secret placed in an error's inputs never appears in output (acceptance for 0.4).

## 7. Config (0.5, PRD 19 §5)

### 7.1 Layers

`defaults < system (/etc/agentgovern/config.toml) < user ($AGENTGOVERN_HOME/config.toml) < project (.agentgovern/config.toml) < environment (AGENTGOVERN_*) < flags`.

- TOML read with `tomllib`. Defaults live in code (pydantic field defaults), matching the PRD 19 defaults table.
- Every key is declared as a pydantic model field with a type and default; `extra="forbid"` makes an unknown key an error (fail closed, exit `USAGE`, reason `config_unknown_key`, naming file and key).
- Environment mapping, **Decided:** `AGENTGOVERN_<SECTION>__<KEY>` (double underscore between levels), e.g. `AGENTGOVERN_POLICY__POSTURE=strict`. Values parsed as TOML scalars. Reserved non-config variables (`AGENTGOVERN_HOME`, `AGENTGOVERN_POLICY_PATH`) are excluded from the mapping. See Q8.
- Provenance: every effective value records `{layer, file, key}`. Line numbers: `tomllib` does not report them; **Decided** a best-effort line locator for `config explain`, never used for decisions.

### 7.2 Fail closed

- Invalid TOML, a type error, an unknown key or a tampered file → refuse to start with exit 2 and a three-sentence message.
- Ambiguity refuses to start (PRD 19 §5). In M0 the only ambiguity is store resolution (§8.1); backend ambiguity arrives with credentials (0.1.1).
- Secrets are never config. A field typed as a credential accepts only a reference (`ref:…`). The redactor runs over every config value before it is logged or shown; a value that matches a secret shape is rejected with `config_secret_literal`.

### 7.3 Which sections M0 declares

WBS 0.5 used to say that every PRD 19 §5 section is declared in M0. PRD 16 §2 says new config keys "arrive with the version that reads them", and an unknown key is an error. Declaring a 0.1.1 section (`[credentials]`, `[stop]`) in 0.1.0 means a user can set keys that do nothing. **Decided:** declare only the sections 0.1.0 reads; the rest arrive with their release. See Q9; WBS 0.5 now says this.

### 7.4 Digest

`config_digest = digest(effective_config_as_dict)` using §4.1. Stable across key order (acceptance for 0.5). Recorded in the ledger at run start from M1 on.

## 8. Store layout and file modes (0.12, PRD 14 §10a, RE-6)

### 8.1 Which store

PRD 02 §5: `.agentgovern/` in a project, or `$AGENTGOVERN_HOME` for the user. **Decided** resolution, in order:

1. `--home <path>` flag.
2. `AGENTGOVERN_HOME`.
3. The nearest `.agentgovern/` directory at or above the working directory.
4. `~/.agentgovern/`.

The resolved store and why it was chosen are shown by `doctor`. See Q10.

### 8.2 Creation and modes

- Directories from PRD 14 §10a are created lazily by the milestone that uses them, except `config.toml`, `logs/` and `registry/`, which M0 creates.
- Every directory `0700`, every file `0600`, set at creation with `os.open(..., 0o600)` and `os.mkdir(..., 0o700)` under a restrictive umask, then verified with `stat`.
- Existing loose modes are **reported**, never changed (RE-6): `doctor` reports `warn` with a `fix` line giving the exact `chmod`.
- All path components derived from identifiers match `^[a-zA-Z0-9_-]+$` before use (PRD 14 §11).

### 8.3 Init backup directory

`uninstall` must restore every file `init` touched byte for byte (X-2). **Decided:** a new store directory `install/` holding `manifest.json` (each path, prior digest, prior mode, or "did not exist") and the prior bytes. This adds a directory to PRD 14 §10a. See Q11.

## 9. Clock and TimeGuard (0.9, AP-5)

```python
class Clock(Protocol):
    def now(self) -> datetime: ...        # aware UTC
    def monotonic_ns(self) -> int: ...

class SystemClock(Clock): ...             # the only place that reads the wall clock
class FakeClock(Clock): ...               # settable, jumpable, for tests and determinism
```

`TimeGuard` turns raw clock readings into safe deadline checks:

- **Wall-time high-water mark.** `TimeGuard` keeps the highest wall time it has seen, persisted in the store. Effective now = `max(clock.now(), high_water)`. A backward jump (at runtime or across a restart) therefore never moves effective time back, so it never extends a deadline.
- **Monotonic cross-check while running.** A `Deadline(at: datetime)` also records `monotonic_ns` at creation. It is expired when effective now ≥ `at`, **or** when monotonic elapsed ≥ `at − created_at`. This catches a backward wall jump inside one process even before the high-water mark matters.
- **Expired is sticky.** Once a check returns expired, the caller records a terminal state; a later forward or backward jump never revives it. `Deadline.expired()` is a pure check; the stickiness lives in the state machines that call it (M6), and M0 provides the tested helper.
- **Persisted form** is the absolute UTC instant only. Monotonic readings are never persisted (they do not survive a reboot).
- No wall-clock read outside `clock.py` (`datetime.now`, `time.time`, `datetime.utcnow`): enforced by the duplicate-piece check. Durations use `monotonic_ns`.

Acceptance (0.9): property tests over random jump sequences: no backward jump extends any deadline; no forward jump revives an expired one.

## 10. Redactor core (0.10, RE-40)

One redactor in `redact.py`; everything that writes, renders, logs, exports or emits calls it (PRD 06 §3).

- **Rules** are data: `{id, class, pattern, validator?}`. Classes for 0.1.0: API keys (common provider prefixes), bearer tokens, JWTs, PEM private keys, connection strings with credentials, AWS/GCP/Azure credential shapes, generic high-entropy assignments (`password=…`, `secret=…`), and PII classes (email, phone, credit card with Luhn check, IBAN). The exact rule list is written in the 0.10 ticket from these classes.
- **Placeholders** are typed: `secret:aws-key[redacted]`; repeated in one field → `[redacted x2]` (RE-40).
- **Receipts:** `{field_path, class, count, rule_id}`. Never the value, never a hash of the value (a hash of a short secret is guessable).
- **Structured input:** walks dicts and lists, redacting string leaves; keys whose names are secret-shaped (`password`, `token`, `authorization`, …) have their values fully masked regardless of pattern.
- **Bounded time:** patterns are written without catastrophic backtracking and tested against a ReDoS corpus; the 4 KB ≤ 0.5 ms target (PRD 12 §3) is measured in M15.
- **CLI:** `agentgovern redact [--preview]` filters stdin to stdout. WBS 0.10 also names `--mode`, but privacy modes are M11 (RE-41). **Decided:** M0 ships `redact` and `--preview`; `--mode` arrives with M11. See Q12.
- **Canary harness:** a corpus of fake secrets of every class, each carrying a unique marker. Test: run every corpus item through every output path that exists in M0 (errors, logs, config display, `doctor`, `redact`) and assert zero markers in output.

## 11. Canonical vocabulary (0.17, IN-2, IN-4, D-32)

- `data/vocabulary.toml`: 13 domains (`fs, shell, http, db, git, email, cloud, secrets, iam, payment, approval, search, notify`) and 60+ verbs, each with a baseline risk.
- Baseline risk uses the Decision `criticality` scale (`none · low · med · high · critical`), so there is one risk scale in the product.
- Organization overrides: a config section **Decided** `[vocabulary]` with `disabled_domains = [...]` and `[vocabulary.risk] "db.drop" = "critical"`. Lowering a risk through config is allowed in M0 data terms; making it require a signed policy change is D-84 and arrives with tool declarations (M2) and signing (M4).
- Tool-name normalization tables: case fold, whitespace collapse, and a confusables map. **Decided:** vendor a pinned subset of Unicode TR39 `confusables.txt` (Latin, Cyrillic, Greek, fullwidth forms), with its version and Unicode licence noted. The normalization function itself is M2 (2.1); M0 ships the tables and tests that every confusable fixture maps to its ASCII skeleton. See Q13.

## 12. CLI, `doctor`, `init`, logging

### 12.1 Command registry (0.2)

- One registry: `Command(path: tuple[str, ...], help: str, handler, flags, writes: bool, read: bool)`. `argparse` parsers, shell completions (bash, zsh, fish) and man pages are generated from it.
- Every group and command in PRD 19 §1 is registered in M0. **Decided:** a command not yet built has working `--help`; running it prints "not available in 0.1.0; planned for <release>" and exits 2 (`USAGE`) with reason `command_not_available`. It never pretends to succeed. See Q14.
- Duplicate command paths fail a test (acceptance for 0.2).
- Common flags are registered once with their scope rules (PRD 19 §1): `--json` only on read commands, `--yes` only on setup and destructive record commands and never on approvals, `--dry-run` on anything that writes.
- `agentgovern --version` prints the package version and the pinned OTel GenAI semconv version (acceptance for 0.1).

### 12.2 `doctor` (0.13, X-3)

```python
@dataclass(frozen=True)
class CheckResult:
    id: str; status: Literal["ok", "warn", "fail"]; detail: str; fix: str | None
```

- Checks are registered with an `order` and run in order; a check never raises (an exception becomes `fail` with `internal` detail).
- `--json` prints a schema-versioned document; `--explain` adds why each check exists.
- Exit code: PRD 19 §6 says only "non-zero on any fail". **Decided:** 4 (`FAIL_CLOSED`) for any `fail`; 0 otherwise, including `warn`.
- M0 checks: `config.loads`, `store.resolved`, `store.writable`, `store.modes`, `store.disk_free`, `sockets.dir_modes`, `clock.skew` (compares wall time to the persisted high-water mark; no network), `python.version`, `os.supported`.
- Every detail and fix passes through the redactor.

### 12.3 `init` / `uninstall` skeleton (0.14, X-2)

- `init` builds a plan (list of `{path, action: create|modify, diff}`) before writing anything and prints it.
- `--dry-run` prints the plan and writes nothing.
- No TTY and no `--yes` → print the plan, write nothing, exit 4 (`FAIL_CLOSED`, reason `confirmation_required`).
- Every write first saves the prior bytes to `install/` (§8.3). `uninstall` restores them byte for byte and removes what `init` created.
- Profiles `solo`, `team`, `compliance`, `ci` are config presets; in M0 they select config defaults only. Harness hook installation is M2.

### 12.4 Logging (0.15)

- stdlib `logging`, one JSON-lines formatter in `log.py`, file `logs/agentgovern.log`, `RotatingFileHandler` 10 MB × 5.
- Every message and field is passed through the redactor; no payloads at INFO.
- Control characters and newlines in any field are escaped (log-injection test).

## 13. CI and quality gate (0.16, X-13)

### 13.1 Jobs

| Job | What |
|---|---|
| lint | `ruff check` + `ruff format --check`, zero violations |
| types | `mypy --strict` over `src/` and `tests/` |
| test | `pytest` with coverage ≥ 95% (branch coverage), matrix Python 3.11 / 3.12 / 3.13 × `ubuntu-latest` / `macos-latest` |
| one-of-each | duplicate-piece check (§13.2) |
| schemas | regenerate `schemas/` and generated docs; fail on diff |
| dco | every commit has `Signed-off-by` |
| secrets | secret scanning on the diff |
| no-network | skeleton job running the test suite with networking disabled (filled in M15) |

All actions are pinned by commit SHA. Dependencies are hash-pinned. **Decided** tooling: `hatchling` as build backend; `uv` to compile hash-pinned lock files for CI (`requirements/ci.txt` with `--generate-hashes`); `gitleaks` for secret scanning. See Q15.

`make setup | lint | typecheck | test | cov` wrap the same commands CI runs.

### 13.2 Duplicate-piece check (G20 starts here)

An AST scan of `src/agentgovern/` that fails when:

- a class named `RunContext`, `Action`, `Decision`, `ExitCode`, `ReasonCode`, `Config`, `Clock`, `Redactor` is defined outside its home module;
- `tomllib` is imported outside `config.py`;
- `datetime.now`, `datetime.utcnow`, `time.time` are called outside `clock.py`;
- `json.dumps` with `sort_keys` is used outside `canonical.py`;
- `sys.exit` is called with a literal outside `cli.py`;
- a regex compiled in `redact.py`'s rule table appears elsewhere (a second redactor).

Acceptance: a planted duplicate fails the check (a test plants one in a temp tree).

## 14. Testing plan for M0 (0.T)

| Area | Tests |
|---|---|
| Config | precedence matrix (every layer pair), unknown key fails, ambiguity refuses, digest stable across key order, secret literal rejected |
| Exit codes | every ordered pair through `resolve`, docs table generated |
| Reason codes / envelope | registry completeness, envelope schema, three-sentence constructor, canary never in output |
| Models | golden canonical encodings, schema round trip, `args_digest` over unredacted args while stored args are redacted |
| Registry | same inputs → same id, explicit name wins, two paths → one entry |
| Clock | jump property tests, high-water persistence across restart |
| Redactor | canary corpus zero leaks, receipts carry no values, ReDoS corpus bounded |
| Sockets | modes, peer-uid rejection, framing limits, stale socket handling, supervisor survives daemon kill |
| Layout | modes at creation, loose modes reported not changed, path-identifier check |
| doctor | ok / warn / fail fixture per check, never prints a secret |
| init | byte-for-byte restore, non-TTY writes nothing, `--dry-run` writes nothing |
| Logging | newline and control-char injection neutralized, canary never logged |
| Vocabulary | every verb has a risk, confusable fixtures map to skeletons |
| One of each | planted duplicate fails |

Tests name the requirement ids they cover (`@pytest.mark.req("X-1")`), which feeds PRD 11 traceability in 0.D.

## 15. Design decisions (accepted 2026-11-30)

These questions were open in the PRDs. The owner accepted the recommended answer to each one on 2026-11-30.

| # | Question | Decision | Ticket |
|---|---|---|---|
| Q1 | PRD 02 §2 writes the install hint as `agentgovern[x]`; PRD 16 and PRD 04 use `agentgovern-core[x]`. Which is right? | `agentgovern-core[x]`; PRD 02 §2 fixed | 0.1 |
| Q2 | Sockets in a runtime dir (`$XDG_RUNTIME_DIR` / `$TMPDIR`) instead of the store, because of the 104-byte AF_UNIX limit on macOS? | Yes; noted in PRD 14 §10a | 0.11 |
| Q3 | Canonical number format: RFC 8785, with floats banned from hashed data and money as decimal strings? | Yes | 0.7 |
| Q4 | Add `unknown` to the `enforced_by` and `record_phase` enums now? | Yes (additive) | 0.7 |
| Q5 | D-59 byte encoding: `sha256(canonical JSON array [harness, project, executable])`? | Yes; recorded in PRD 10 D-59 | 0.8 |
| Q6 | Order among outcome exit codes 10–29: explicit rank per code? And `INTERNAL` beats `USAGE`? | Yes, both | 0.3 |
| Q7 | Error envelope `code`: integer exit code, plus an added `name`? | Yes | 0.4 |
| Q8 | Env var mapping `AGENTGOVERN_<SECTION>__<KEY>`? | Yes | 0.5 |
| Q9 | Declare all PRD 19 §5 config sections in 0.1.0 (WBS 0.5), or only those 0.1.0 reads (PRD 16 §2)? | Only those 0.1.0 reads; WBS 0.5 amended | 0.5 |
| Q10 | Store resolution order and default user store `~/.agentgovern/`? Should a project `.agentgovern/` beat `AGENTGOVERN_HOME`? | Flag > env > project > `~/.agentgovern/` | 0.12 |
| Q11 | Add `install/` (init backups) to the store layout? | Yes; added to PRD 14 §10a | 0.14 |
| Q12 | `agentgovern redact --mode` in M0, or added with privacy modes in M11? | M11; M0 ships `redact` and `--preview`; WBS 0.10 and 11.1 amended | 0.10 |
| Q13 | Vendor a pinned TR39 confusables subset? | Yes | 0.17 |
| Q14 | Unimplemented commands: exit 2 with `command_not_available`, naming the release? | Yes | 0.2 |
| Q15 | Tooling: `hatchling`, `uv` for hash-pinned locks, `gitleaks`? | Yes | 0.1, 0.16 |

## 16. Docs this milestone produces (0.D)

`docs/reference/cli.md` · `docs/reference/exit-codes.md` (generated) · `docs/reference/reason-codes.md` (generated) · `docs/reference/configuration.md` · `docs/reference/state-layout.md` · `docs/guides/development.md` · traceability rows in [PRD 11](../prd/11-traceability.md).
