# Design — Ledger, signing & event registry (0.1.0-M1)

> **Status:** reviewed 2026-11-30 (WBS item 1.D0, issue #202). The owner accepted every recommendation in [§17](#17-open-questions-decide) as the decision on 2026-11-30. M1 code may start.
>
> **BLUF:** one ledger, one writer. Every record is one envelope `agentgovern.event.v1`. The hash covers `{seq, ts, type, ctx, payload_digest, prev_hash}` and never the payload, so a tombstone leaves the chain verifiable (D-11). A kill at any byte leaves a ledger that verifies to its last complete record. JSON Lines and SQLite store the same canonical lines, so one verifier and one set of conformance vectors serve both sinks. Checkpoints every 1000 records are signed by a purpose-bound Ed25519 key; a verifier fails closed on an unknown key and labels a self-attested signature "integrity only". Every event type is registered with a JSON Schema. `agentgovern verify` recomputes everything offline and never trusts the writer.
>
> This doc refines [PRD 14](../prd/14-data-model.md) §8, [PRD 20](../prd/20-keys-and-trust.md), [PRD 22](../prd/22-evidence-completeness.md), [PRD 24](../prd/24-schemas-release-supply-chain.md) §1 and [PRD 05](../prd/05-features.md) §5.1–5.3 (RE-1 to RE-35) and IN-8. It does not contradict them. Where a PRD leaves a choice open, the choice is marked **[DECIDE]** and listed in [§17](#17-open-questions-decide) with a recommendation. Where this doc only fills in detail a PRD implies, it says **Proposed**. Both wait for review. [Design base](base.md) (M0, reviewed) is the baseline: the pieces it made once are reused here, never copied (invariant I10).

## 1. Scope

| In M1 | Not in M1 (later milestone) |
|---|---|
| Envelope, canonical encoding, hash chain, genesis, store format version (1.1, 1.5) | What each stage writes into `payload` (M2 onward) |
| Single writer, lock, crash-safe append, torn-tail handling (1.2) | Daemon socket `event` frames that carry records to the writer (M2) |
| Sinks and capability flags: JSON Lines, SQLite; Postgres declared only (1.3) | A built Postgres sink (declared; later release) |
| Transaction API for the flow (1.4) | The approval commit (M6) and credential issuance (0.1.1) that use it |
| Checkpoints, segments, continuous verify (1.6) | Archive and sealed-segment export, RFC 3161 tokens (RE-24, RE-25, 0.2.0) |
| Recording-gap events, recorder-state events, `record_phase` and `enforced_by` (1.7, 1.10, 1.11) | Coverage reconciliation, `agentgovern coverage` (PRD 22 §3) |
| Rejects store and `agentgovern rejects` (1.8) | Hook-side spool (IN-14, M2) |
| `agentgovern verify` and its report (1.9) | Evidence bundles and the standalone zipapp verifier (M11, RE-70 to RE-72) |
| Signing keys, signed checkpoints, rotation, trust store (1.12 to 1.14) | Stop-confirmation and layer signing (RE-23, 0.1.1); pack and release signing |
| Event registry, schemas, stewardship, authorization taxonomy (1.16 to 1.18) | Event payload content of stages that do not exist yet; the rebuildable query index (RE-15, M12) |
| Idempotent intake keys (1.19) | Retention, purge and hold logic that applies tombstones (RE-50 to RE-53, 0.1.1) |

The WBS has no item 1.15. This doc does not invent one.

### 1.1 Where each 1.D0 topic is answered

| Topic in the 1.D0 "What" | Section |
|---|---|
| Envelope and canonical encoding | [§3](#3-envelope-and-canonical-encoding) |
| Hash coverage, tombstones | [§3.3](#33-hash-coverage-never-the-payload-d-11), [§3.6](#36-tombstones) |
| Genesis rule, store format version | [§3.7](#37-genesis-and-the-store-format-version) |
| Lock and crash safety | [§5](#5-single-writer-lock-and-crash-safety) |
| Sink capability flags | [§4](#4-sinks-and-capability-flags) |
| Transaction API | [§6](#6-transactions-for-the-flow-14) |
| Checkpoint and segment format | [§8](#8-checkpoints-segments-and-continuous-verify) |
| Recording-gap events, recorder state | [§7](#7-recording-gaps-and-recorder-state) |
| Rejects store | [§9](#9-rejects-store) |
| Idempotent intake keys | [§10](#10-idempotent-intake-keys-in-8) |
| Signing purposes, keys, rotation, trust store | [§11](#11-keys-signing-rotation-and-the-trust-store) |
| Event registry and schema policy, authorization taxonomy | [§12](#12-event-registry-schema-policy-and-authorization-taxonomy) |
| Verify report | [§13](#13-verify-and-its-report) |
| Module layout, work split | [§2](#2-module-layout), [§16](#16-work-split-and-dependencies) |

## 2. Module layout

### 2.1 The choice

PRD 02 §2 puts ledger, sinks, signing and segments under a `record/` stage package. The WBS names `record/ledger` and `record/sign` as deliverables. M0 built a flat `src/agentgovern/` for the pieces that exist once (base §2.1) and left `record/` as an empty package. **Proposed:** the ledger is stage code, so it goes in `record/`; the flat modules stay flat and are imported, never copied. `record/` gets three subpackages and two modules, so parallel work touches separate directories:

```
src/agentgovern/record/
  __init__.py        docstring only; no eager imports (base §2.2)
  ledger/
    __init__.py      public: Ledger, open_ledger, Envelope, Capabilities
    envelope.py      Envelope model, hash_of(), payload_digest(), GENESIS_PREV, ts text
    chain.py         pure verification of a record stream (no I/O, no models; raw dicts)
    sink.py          Sink protocol, Capabilities, requirements check, sink registry
    jsonl.py         JSON Lines sink (default)
    sqlite.py        SQLite WAL sink
    lock.py          WriterLock (advisory lock, owner pid, stale detection)
    writer.py        Ledger: append, transaction, health, recovery, gap detection
    checkpoint.py    Checkpoint and Segment models, cadence, tripwire
    dedup.py         idempotent intake keys
  sign/
    __init__.py      public: Signer, TrustStore, sign_checkpoint, verify_signature
    keys.py          key generation, key_id, storage (keychain or 0600 file)
    signer.py        Signer implementations (Ed25519) and domain-separated signing input
    trust.py         trust store: load, overlay, accepts()
    rotation.py      rotation record build and verify
  events/
    __init__.py      public: registry, resolve(type)
    registry.py      the one event registry; type grammar; schema loader
    authz.py         authorization.source taxonomy and derivation fixtures
    definitions.py   one entry per event type (RE-31, RE-32, RE-13, RE-8, ...) with its schema
  verify.py          the offline verifier, report model, exit-code mapping
  rejects.py         rejects store and its CLI handlers
```

It reuses, and must not duplicate (base §13.2):

| Need | Existing module and name |
|---|---|
| Canonical bytes and digests | `canonical.canonical_bytes`, `canonical.digest` (floats rejected, `FloatNotAllowedError`); `canonical.sorted_json` only for unhashed output |
| `ctx` | `context.RunContext`, `context.new_ulid`, `valid_traceparent` |
| Time | `clock.Clock`, `SystemClock`, `FakeClock`, `TimeGuard` (the one wall-clock reader) |
| Errors | `errors.AgentgovernError`, `ExitCode`, reason-code registry |
| Config | `config.Config.ledger` (already has `checkpoint_every`, `durability`); `config` stays the only TOML reader |
| Paths and modes | `layout.resolve_store`, `ensure_dir`, `create_file`, `write_file_atomic`, `make_private_dir`, `safe_identifier`, `store_subpath`, `check_modes` |
| Redaction | `redact.DEFAULT`, `Redactor.value()` (structured redaction with receipts) |
| Schemas | `schemas.generated_schemas`, `write_schemas`, `_model.Model` (`SCHEMA_ID`, strict write, tolerant read) |
| Agent and session | `registry.AgentRegistry` is not touched by the ledger |

### 2.2 Edits to flat M0 files

M1 must edit a few shared files. They are small and are listed so that parallel work does not collide ([§16](#16-work-split-and-dependencies)):

| File | Edit | Owner item |
|---|---|---|
| `errors.py` | New reason codes ([§13.5](#135-new-reason-codes)), registered once | 1.1 (all of them, up front) |
| `config.py` | Extend `Ledger` with the keys M1 reads ([§5.6](#56-config-keys)) | 1.2 |
| `layout.py` | Add `keys` to `STORE_DIRS` if Q14b is accepted; a `user_store()` helper | 1.14 |
| `schemas.py` | Generate the event schemas next to the shared ones | 1.16 |
| `cli.py` | One `handler=` per command, each pointing at a lazy import in `record/` | 1.8, 1.9 |
| `doctor.py` | `ledger.chain`, `ledger.lock`, `ledger.modes`, `keys.*` checks | 1.6, 1.12 |
| `scripts/check_one_of_each.py` | Rules: `hashlib.sha256` only in `canonical.py` and `sign/keys.py`; `json.dumps` of ledger lines only in `ledger/envelope.py` via `canonical`; `ed25519` only under `record/sign/` | 1.1, 1.12 |

## 3. Envelope and canonical encoding

### 3.1 Fields (PRD 14 §8)

One envelope shape, `agentgovern.event.v1`. A record on disk is its canonical JSON (one line in JSON Lines).

| Field | Type | Hashed | Notes |
|---|---|---|---|
| `seq` | int from 0 | yes | Contiguous. The writer assigns it; callers never do |
| `ts` | string | yes | RFC 3339 UTC from `TimeGuard.now()`. Fixed text form in [§3.4](#34-timestamp-text) |
| `type` | string | yes | `agentgovern.<event>.v<N>`; must be registered at write ([§12](#12-event-registry-schema-policy-and-authorization-taxonomy)) |
| `ctx` | RunContext dict or null | yes | Stored exactly as hashed ([§3.5](#35-ctx)) |
| `payload` | object, or null after tombstoning | **no** | Redacted before the digest is taken |
| `payload_digest` | `sha256:<hex>` | yes | `canonical.digest(payload)` |
| `prev_hash` | `sha256:<hex>` | yes | `hash` of `seq-1`; all-zero for `seq 0` |
| `hash` | `sha256:<hex>` | n/a | `canonical.digest({seq, ts, type, ctx, payload_digest, prev_hash})` |
| `tombstone` | null or `{reason, at, hold_checked}` | **no** | Set only by a later hashed event ([§3.6](#36-tombstones)) |

PRD 14 §12 invariants 1 and 2 are the contract: `hash` covers exactly those six fields, and `prev_hash(N) = hash(N-1)`.

### 3.2 Canonical encoding

The one encoder is `canonical.canonical_bytes` (base §4.1): RFC 8785 rules, sorted keys by UTF-16 code unit, UTF-8, no whitespace, integers only, `Decimal` as a normalized string, no Unicode normalization. The ledger adds nothing to it and calls nothing else for hashed data.

Consequences the registry must honor ([§12.3](#123-schema-policy)):

- **No floats in any `payload` or `ctx`.** `canonical` raises `FloatNotAllowedError`. Event schemas use integers (milliseconds, micro-units) or decimal strings (money, scores). A schema with `"type": "number"` that allows non-integers fails the registry check.
- **A record is stored as canonical bytes.** The line written to disk is `canonical_bytes(envelope) + b"\n"`. A second run under `FakeClock` with a fixed seed gives a byte-identical ledger (PRD 12 §4).
- **Verification works on the parsed JSON, never on a model.** The verifier parses a line to a plain dict and hashes that dict. A pydantic round trip could add defaults or drop unknown fields and change the bytes. Unknown fields in `ctx` and `payload` are preserved (PRD 16 §2).

### 3.3 Hash coverage: never the payload (D-11)

```
payload_digest = digest(payload)                                   # redacted payload, canonical
hash           = digest({seq, ts, type, ctx, payload_digest, prev_hash})
```

- The hash covers `payload_digest`, so nulling the payload (tombstone, erasure, retention) never changes any `hash`. This is why RE-53 can erase content and keep the chain.
- `payload` and `tombstone` are **not** hashed, so a verifier checks them separately ([§13.2](#132-algorithm)): a non-tombstoned payload must match its `payload_digest`; a tombstoned record must have `payload: null`.
- **Redaction precedes the digest** (I9, RE-40). `Ledger.append` runs `redact.DEFAULT` over `payload` and `ctx.labels` before it computes `payload_digest`; the digest is of what is stored. The redactor is idempotent on its own placeholders, so a caller that already redacted loses nothing. The digest of an unredacted value is never stored, since a digest of a short secret is guessable.
- **Payload object, never a bare value.** A live record has `payload` as an object (`{}` at minimum). `null` means tombstoned.

### 3.4 Timestamp text

`ts` is hashed as a string, so its text form is part of the format and is tier 0 once shipped. **[DECIDE Q2]** Recommended: `YYYY-MM-DDTHH:MM:SS.ffffffZ`, always six fractional digits, always `Z`. The writer takes the time from one `TimeGuard.now()` call per append, so a backward clock jump never lowers it (base §9). The verifier reports a `ts` that goes backwards as a warning, not a break: `ts` is the writer's claim and the chain does not authenticate it (PRD 22 §5).

### 3.5 `ctx`

`ctx` is `RunContext.model_dump()` (`context.py`), stored exactly as hashed. Events with no run (genesis, recording gaps, recorder state, key rotation) have no RunContext. PRD 14 §8 types `ctx` as RunContext. **[DECIDE Q4]** Recommended: `ctx` is `null` for system events and the registry says which event types may do so; this needs a one-line amendment to PRD 14 §8. The alternative, a synthetic RunContext with a reserved `run_id`, would invent a fake agent.

### 3.6 Tombstones

PRD 14 §8 and §12 invariant 2: tombstoning nulls `payload` and sets `tombstone`; the tombstoning is itself a later hashed event (`ledger.tombstoned`, RE-32; `session.purged`).

- The ledger exposes one operation, `Ledger.tombstone(seq, reason, hold_checked)`, which appends the `ledger.tombstoned` event first, then replaces the payload in the sink under the writer lock, atomically (PRD 21 §2 rule 4). M1 builds the operation and its fixtures because verify and the "tombstoned" and "purged" vectors need it; retention, purge and holds (RE-50 to RE-53) call it in 0.1.1.
- Order matters for crash safety: event first, payload nulling second. A crash between them leaves the payload intact and the event present; the next start finishes the nulling (idempotent). The reverse order would leave a tombstone with no event, which the verifier reports as a break (below).
- **Verifier rule.** A record with a non-null `tombstone` must have `payload: null`, and a later `ledger.tombstoned` or `session.purged` event must name its `seq`. A tombstone with no such event is an `INTEGRITY` failure, kind `tombstone_without_event`: otherwise anyone with disk access could null a payload and set the field, and nothing in the chain would show it. **[DECIDE Q9]** confirms severity.

### 3.7 Genesis and the store format version

- Record `seq 0` is the genesis. `prev_hash` is the all-zero hash. **[DECIDE Q1]** Recommended text: `sha256:` followed by 64 zeros, the same shape as every other digest, so `prev_hash` has one type.
- `type` is a registered event type. **[DECIDE Q3]** Recommended: `agentgovern.ledger.genesis.v1`. `payload` is exactly `{"format": 1}` (WBS 1.5); `ctx` follows Q4.
- `format` is the store format version, an integer. The reader supports a fixed set (`{1}` now). An unknown value is refused, naming it: reason `store_format_unsupported`, exit 4. A newer binary reads an older store; an older binary refuses a newer one; nothing is rewritten silently (PRD 16 §2).
- **Ledger id** (PRD 14 §11: `agentgovern:ledger:<id>#<seq>`). **Proposed:** `<id>` is the first 16 hex characters of the genesis `hash`. It needs no extra field and cannot collide with another ledger's genesis.
- **Frozen-store fixtures (RE-5).** Each release adds a frozen store of its format under `tests/frozen/<version>/`; CI reads it, verifies it and (from M11) replays and exports it. 0.1.0 adds the first one.

### 3.8 Record size

`[capture] max_record_bytes` (default 65536, already in `config.py`) bounds a record. IN-7 says an over-limit record is truncated with a visible marker `{field, original_bytes, rule}` and still recorded; that truncation happens at intake because only intake knows the fields. **[DECIDE Q17]** The ledger must also hold a hard ceiling so a buggy emitter cannot write a gigabyte line. Recommended: the ledger refuses a canonical record above `4 × max_record_bytes` with reason `record_too_large` (fail closed, a `hook-error` is recorded instead).

## 4. Sinks and capability flags

### 4.1 Contract (RE-3)

A sink stores canonical lines and serves them back in order. It does no hashing and no verification: `chain.py` does that for every sink, which is why one set of vectors covers both ([§14](#14-conformance-vectors-and-fixtures)). Indicative protocol (names are tested, not frozen):

```python
@dataclass(frozen=True)
class Capabilities:
    single_writer: bool   # the sink cannot be safely written by two writers; the writer lock is mandatory
    atomic_issue: bool    # a ledger append and a participant change can commit all-or-nothing (§6)
    cluster_safe: bool    # safe with writers on more than one host

class Sink(Protocol):
    capabilities: Capabilities
    def open(self, ledger_dir: Path) -> None: ...
    def tip(self) -> Tip | None: ...                          # (seq, hash) of the last complete record
    def recover(self) -> RecoveryReport: ...                  # torn tail; called with the lock held
    def append(self, lines: Sequence[bytes], *, sync: bool) -> None: ...   # contiguous, one durable write
    def read(self, first_seq: int = 0, last_seq: int | None = None) -> Iterator[bytes]: ...
    def replace_line(self, seq: int, line: bytes) -> None: ...             # tombstone; atomic
    def fingerprint(self) -> Fingerprint: ...                 # tripwire input (§8.4)
    def close(self) -> None: ...
```

### 4.2 The flags, and refusal at load

The core derives what a configuration **requires** and compares it with what the sink **declares**. Any shortfall refuses to start (`ledger_unsupported`, exit 4, naming the flag), at config load, never at first append.

| Requirement | Derived from | Needs |
|---|---|---|
| One writer | always | `single_writer` honored by the lock ([§5](#5-single-writer-lock-and-crash-safety)) |
| Atomic commit with an external change | any flow that uses [§6](#6-transactions-for-the-flow-14) (approval commit in M6, credential issuance in 0.1.1) | `atomic_issue` |
| Writers on more than one host | a service or store configuration that names more than one host (none exists in 0.1.0) | `cluster_safe` |

| Sink | `single_writer` | `atomic_issue` | `cluster_safe` | Status |
|---|---|---|---|---|
| `jsonl` (default) | true | true (via the intent protocol, §6) | false | built |
| `sqlite` (WAL) | true | true (same protocol) | false | built |
| `postgres` | true | true | true | **declared, not built**: selecting it refuses with `ledger_unsupported`, "the postgres sink is not built in 0.1.0" |

**[DECIDE Q5]** Both built sinks claiming `atomic_issue` follows from the intent protocol in §6, which does not depend on the sink. If the owner prefers the flag to mean "the sink commits the participant in the same engine transaction", only SQLite claims it and the JSONL sink would refuse flows that need it. The conformance tests include a fake sink with every flag false to prove the refusal.

The `[postgres]` config section is **not** declared in 0.1.0: base §7.3 declares only sections the release reads, and an unknown key is an error. `[ledger] sink = "postgres"` is accepted as a value and refused by the capability check with the message above.

### 4.3 JSON Lines sink

- Files: `ledger/seg-<id>.jsonl`, `<id>` zero-padded to eight digits (`seg-00000001`); matches `^[a-zA-Z0-9_-]+$` ([§8.2](#82-segments)). Mode `0600` via `layout.create_file`.
- One record is one line: canonical bytes, then `\n`. A batch is written with a single `os.write` on an `O_APPEND` descriptor, then `os.fsync` (durability `per-record`, the only mode in 0.1.0; modes `per-checkpoint` and `on-idle` are RE-12, 0.2.0).
- Reading is streaming; a line is never held after it is hashed (50,000 records/s verify target, PRD 12 §3).
- A line that does not end in `\n` at end of file is a **torn tail** ([§5.4](#54-torn-tail)). A complete line that does not parse is not a torn tail; it is damage.

### 4.4 SQLite sink

- One file `ledger/ledger.db` in WAL mode, `synchronous=FULL`. Table `records(seq INTEGER PRIMARY KEY, line BLOB NOT NULL)` holds the **same canonical line** the JSON Lines sink stores, so the verifier reads identical bytes from either sink. Tables `segments` and `checkpoints` hold their JSON the same way; `meta(key, value)` holds `format`.
- Hash and chain are never computed in SQL. SQLite supplies atomic multi-row commit, nothing more.
- Existing sidecar and mode checks in `registry._check_sidecars` and `_create_db_file` solve the same problem (`-wal`, `-shm` files at `0600`); the sink reuses that pattern. If a shared helper is cleaner, move it to `layout.py`; do not copy it.
- Tombstoning is an `UPDATE` of the line inside one transaction.

### 4.5 Sink conformance

Every vector in [§14](#14-conformance-vectors-and-fixtures) is loaded into each sink and verified through `Sink.read`; the verdict must be identical (acceptance for 1.3). A fake sink with all flags false proves refusal at load.

## 5. Single writer, lock and crash safety

### 5.1 Who writes

The daemon is the one writer for a store (PRD 02 §5). A library caller that runs record in process (PRD 02 §5, BX-11) is also a writer and takes the same lock. A CLI command that must append while the daemon runs (for example `rejects requeue`, `rejects inspect --raw`) cannot take the lock; **[DECIDE Q18]** Recommended: in M1 it fails fast with `ledger_locked`, and M2 routes such appends through the daemon socket's `event` frame (base §3.2).

### 5.2 The lock (RE-2)

- File `ledger/writer.lock`, mode `0600`, holds JSON `{pid, started_at, state: "running" | "stopped", host}`.
- The writer takes an exclusive, non-blocking `fcntl.flock` on it. The kernel drops the lock when the process dies, so a `kill -9` never leaves a lock that blocks the next start.
- **A second writer fails fast.** `flock` fails → read the file → raise `AgentgovernError` with reason `ledger_locked` (exit 4), message naming the owner pid and `started_at`, hint naming the command to stop it. No waiting, no retry loop. **[DECIDE Q11]**: WBS 1.2 and the issue write `ledger.locked`; reason codes are snake_case ([PRD 19](../prd/19-cli-exit-codes-errors-config.md) §4), so the registered code is `ledger_locked`.
- **Stale-lock detection.** After acquiring the lock, the writer reads the previous content. `state: "running"` read by a writer that now holds the `flock` means the previous writer died without a clean stop: the lock is stale. The pid is not checked (it may be reused, M1-CR-CORE-04); the kernel lock is the authority.
- A clean stop writes `state: "stopped"` before releasing. First start, and a start after a clean stop, are both not stale.
- `flock` is unreliable on network filesystems. `doctor` warns when the store is on one (`ledger.lock`), and `cluster_safe` is false for both built sinks.
- The lock is held for the life of the writer, not per append. Retention and tombstoning run inside the writer (PRD 21 §2 rule 4).

### 5.3 Append algorithm

Under the lock, for one record (or one batch):

1. Take `now` from `TimeGuard`; redact `payload` and `ctx.labels`; resolve `type` in the registry (unregistered → `event_type_unregistered`, nothing appended).
2. Compute `payload_digest`, then `hash` from the in-memory tip `(seq, hash)`.
3. **Tip check:** compare the in-memory tip with `sink.tip()` first. A mismatch means someone wrote behind the writer: health `stopped`, reason `chain_broken`, nothing appended.
4. `sink.append(lines, sync=True)`; on success advance the in-memory tip.
5. Return the stored envelope(s).

A failed append (disk full, I/O error) raises `audit_sink_error` or `store_full` (both already registered, `errors.py`), advances nothing and flips health. The record is not retried in the background: the caller decides, and a visible gap is recorded when the sink works again ([§7](#7-recording-gaps-and-recorder-state)). Recording failure never changes a decision by itself (PRD 06 §1); it raises a gap and flips health to `degraded`.

### 5.4 Torn tail

After `kill -9` mid-write, the JSON Lines file may end with a partial line.

- **Read side (verify, read-only).** The verifier ignores bytes after the last `\n`, verifies everything before it, and reports `truncated_tail: {bytes, after_seq}`. The records before it are intact; completeness is `no` ([§13.4](#134-exit-codes)).
- **Write side (writer start, under the lock).** `sink.recover()` copies the fragment to `ledger/torn/<after_seq>-<unix>.bin` (owner-only, never exported, never deleted by M1), truncates the segment to the last complete record, fsyncs, and returns `RecoveryReport(torn_bytes, torn_digest, after_seq)`. The gap record ([§7.1](#71-recording-gap-17)) carries the byte count and digest. **[DECIDE Q8]**: truncating on start is what RE-2 needs (the next append must follow a complete record), but RE-11 (`verify --repair`) is 0.2.0. Recommended: the writer truncates **only** an incomplete final line, always after saving it aside; any other damage (a complete line that does not parse, a hash mismatch, a `seq` gap) is never repaired by the writer: it refuses to append, health `stopped`, reason `chain_broken`.
- **SQLite.** A crash leaves WAL replay, which restores the last committed transaction; there is no torn record. `recover()` returns an empty report.
- Fixtures: kill at every byte offset of the last line (property test); kill between a record and its checkpoint file; kill between `fsync` and the in-memory tip update.

### 5.5 Health

States (RE-7, RE-66): `recording | degraded | stopped`, each with a reason.

| State | Meaning | Examples |
|---|---|---|
| `recording` | Chain intact, appends work | normal |
| `degraded` | Appends work, a problem is visible | a torn tail was recovered; an open gap; slow fsync; a sealed-segment fingerprint changed but the segment still verifies |
| `stopped` | The writer refuses appends | tip mismatch; chain break in the verified span; sink unwritable; lock lost |

**[DECIDE Q12]** Which breaks are `degraded` and which are `stopped`. PRD 05 RE-7 says "degraded or stopped at once". Recommended: any failed hash or `prev_hash` check, any tombstone-without-event, and any tip mismatch is `stopped`; everything else above is `degraded`. A `stopped` ledger is read by `doctor` and `agentgovern verify`; what a stage does when record is `stopped` is its own fail-closed rule (PRD 06 §1), not decided here.

### 5.6 Config keys

Per base §7.3, only keys M1 reads are added to `[ledger]` in `config.py`. Already present: `checkpoint_every = 1000`, `durability = "per-record"`. **Proposed additions:** `sink = "jsonl"`, `segment_checkpoints` (Q6), `gap_threshold_seconds` (Q7), `full_verify_every` (Q13), `dedup_window_seconds` (Q15). Defaults appear in [PRD 19](../prd/19-cli-exit-codes-errors-config.md) §5 only for the first two; the rest are new and go into the config reference (1.D).

## 6. Transactions for the flow (1.4)

RE-4: credential resolution, issuance and ledger append in one transaction (0.1.1); approval answer commit and ledger append in one transaction (M6). PRD 14 §12 invariant 3 (an approval resolves only with a matching `action_identity`) depends on the answer and its record never disagreeing after a crash.

### 6.1 The API

```python
with ledger.transaction(participant=approvals_store, key=("approval.decided", request_id)) as tx:
    tx.stage(approvals_store.prepare(...))      # participant writes a PENDING change, durably, in its own engine
    tx.append(type="agentgovern.approval.decided.v1", ctx=ctx, payload={...})
# exit: ledger append is the commit point; then participant.finalize(tx_id)
```

`Participant` is a small protocol: `prepare(tx_id) -> None` (durable, invisible to readers), `finalize(tx_id)`, `abort(tx_id)`, `pending() -> Iterable[(tx_id, key)]`.

### 6.2 Protocol and recovery

1. The ledger allocates `tx_id`; the participant makes its change durable as **pending**.
2. The ledger appends the transaction's records in one write and one fsync. **The ledger append is the commit point.**
3. The participant is told to finalize. A crash here leaves the participant pending and the record present.
4. **Recovery** runs at writer start, before the first append, with the lock held: for each pending change, look up the ledger record by its key `(type, domain id)`; present → `finalize`; absent → `abort`. Domain ids (`request_id`, claim id, reference) are already in the event payloads, so no envelope field is added.
5. Result: a crash at any point commits both parts or neither (acceptance for 1.4).

**Several records in one transaction.** They are written in one contiguous write, but a torn tail could keep a prefix of the batch. **[DECIDE Q10]** Recommended: the *last* record of a transaction is its commit marker, recovery keys off that record, and every record in the batch is independently meaningful as a standalone event (no half-valid state). A flow that cannot meet this uses one record per transaction.

On the SQLite sink the participant may share the database file and use one SQLite transaction; the protocol above is the same for every sink so the flow code does not branch (see Q5).

## 7. Recording gaps and recorder state

### 7.1 Recording gap (1.7)

RE-8: on start, if a previous daemon was running and the last record is older than a threshold, a `recording-gap` record spans the outage.

- "A previous daemon was running" is the stale-lock signal of [§5.2](#52-the-lock-re-2) (`state: "running"`, owner dead). First start (no lock file) and clean stop (`state: "stopped"`) yield no gap.
- Written by the new writer as its first append after recovery, chained like any record. Type per Q3 (recommended `agentgovern.recording-gap.v1`), `ctx: null`. Payload: `{from: <ts of last record>, to: <ts now>, last_seq, cause: "unclean-stop", torn_tail: {bytes, digest} | null, previous_pid}`.
- **[DECIDE Q7]** the threshold: recommended default 5 seconds (`[ledger] gap_threshold_seconds`). A restart faster than that is not a meaningful outage; a stale lock with a torn tail is always a gap regardless of the threshold.
- Exactly one gap record per unclean stop (acceptance for 1.7). The gap is idempotent across a crash during the gap write itself: the next start sees the same stale lock and last record, and finds the earlier gap record already present (same `last_seq`), so it writes none.
- Other gap classes in PRD 22 §3 (`gap:rejected`, `gap:hook-not-installed`, and so on) belong to `coverage` (M12), not here. The verify report lists every `recording-gap` record it finds.

### 7.2 Recorder-state records (1.10, RE-13)

Events: `recorder-installed`, `recorder-uninstalled`, `config-changed`, `privacy-mode-changed`, `retention-changed`, `export-configured`, `coverage-window-open`, `coverage-window-close`. Each fires once per real change; rapid repeats coalesce. M1 defines the schemas and the emit helper `ledger.emit_state_change(kind, key, old, new)`; the emitters (installer, config reload, privacy, retention, export) call it in their milestones.

- **Coalescing rule. Proposed:** changes with the same `(kind, key)` inside a 1-second window within one process become one record carrying the first `old` and the last `new`; a change whose `new == old` is not recorded.
- Never a secret: `config-changed` carries the key, old and new value after redaction, plus `config_digest` (base §7.4). The redactor masks secret-shaped keys regardless of pattern.
- `coverage-window-open/close` bracket the periods in which recording was on (PRD 22 §2). They are written by the writer at start (open) and clean stop (close) with the effective config digest. A window with no close, followed by an open, is the stale-lock gap of §7.1.
- RE-31 lists `recorder-config-changed` and RE-13/RE-32 list `config-changed`. **[DECIDE Q3]** whether these are one event; recommended: one type, `agentgovern.config-changed.v1`.

### 7.3 `record_phase` and `enforced_by` (1.11, RE-13a)

Every decision record carries `record_phase: pre | post` and `enforced_by: hook | proxy | credentials | stop | none`, each with the extra value `unknown` when not observed. `decision.py` already holds the enums with `unknown` added (base §4.4, Q4 there). The registry schema for the decision events requires both fields and defaults them to `unknown`. A denial with no phase evidence is `unknown`, never inferred (I3; PRD 22 §4). The ledger stores them as payload fields; it does not compute them.

## 8. Checkpoints, segments and continuous verify

### 8.1 Checkpoints (PRD 14 §8, RE-7)

```
checkpoint = { seq, head_hash, count, at, sig?, key_id?, alg?, attestation: keyed | self }
```

- Written every `checkpoint_every` records (default 1000) at the moment `seq + 1` is a multiple of it. `count = seq + 1`; `head_hash` is `hash` of record `seq`; `at` is `ts` text of that record.
- **[DECIDE Q16]** Storage. PRD 14 §8 defines the shape but not where it lives. Recommended: a sidecar file `ledger/checkpoints/cp-<seq, 12 digits>.json` (SQLite: the `checkpoints` table), **not** a chain record. A sidecar can carry a signature over the very `head_hash` it names, which a chain record cannot (it would have to hash its own signature). The chain never depends on a sidecar, and verify cross-checks every sidecar against the chain. Losing a sidecar is detected only by an anchor held elsewhere (PRD 08 K9; the digest export is RE-25, 0.2.0); the verify report states this.
- Checkpoint files are write-once (`layout.create_file`, `O_EXCL`); a differing file at the same `seq` is an `INTEGRITY` failure.
- Signing: [§11.4](#114-signed-checkpoints-113). An unsigned checkpoint is valid and labelled `unsigned` (Q19).

### 8.2 Segments

```
segment = { id, first_seq, last_seq, head_hash, anchor_prev, sealed_at, sig?, key_id? }
```

- A segment is a JSON Lines file (SQLite: a logical range). `anchor_prev` is the `hash` of the record just before `first_seq` (all-zero for segment 1), so a later segment is anchored to its predecessor's head even when the predecessor is archived away (RE-24, 0.2.0). `head_hash` is the `hash` of `last_seq`.
- **[DECIDE Q6]** Rotation. PRD 14 §8 gives the shape only. Recommended: seal and rotate at a checkpoint boundary once the open segment holds `segment_checkpoints` checkpoints (default 10, so 10,000 records) or 64 MiB, whichever comes first. A seal writes `ledger/seg-<id>.seal.json` (write-once) and starts the next file; the first record of the new segment has `prev_hash` equal to the old `anchor` head, so the chain is one chain across files.
- A segment seal carries a `ledger`-purpose signature (PRD 20 §1: `ledger` signs "checkpoints, segment seals").
- A sealed segment is never modified except by an atomic tombstone replace ([§3.6](#36-tombstones)), which changes no hashed field.

### 8.3 Continuous verification (RE-7)

Four layers, from cheap to full:

| Layer | When | Cost | Catches |
|---|---|---|---|
| Tip check | before every append | O(1) | Someone wrote behind the writer |
| Record check | after every append | O(1) | A write that did not land as computed (re-hash the stored line) |
| Span check | at every checkpoint | ≤ 1000 records | Edits within the last span; also compares the new head with the previous checkpoint |
| Full verify | at start and every `full_verify_every` (**[DECIDE Q13]**, recommended 1 hour or 100,000 records, whichever first; and `doctor` on demand) | linear | Everything else |

A break at any layer flips health ([§5.5](#55-health)), records a `chain_broken` log line and surfaces to `doctor`.

### 8.4 "A seeded edit is caught within one append" (1.6 acceptance)

An edit to an old, sealed segment cannot be found by an O(1) check that reads only the tail. **[DECIDE Q14]** Proposed reading: the **tripwire**. Each append compares `sink.fingerprint()` (JSON Lines: size, mtime and inode of every segment file; SQLite: `PRAGMA data_version`, row count and max `seq`) with the value after the last verification. Any change to a sealed segment triggers an immediate re-verify of that segment and flips health on mismatch, so the seeded edit is caught at the next append. The test is: edit bytes in a sealed segment, perform one append, assert health is no longer `recording`.

The tripwire is a monitoring aid, not a security boundary: an attacker who restores `mtime` defeats it. The security boundary is the offline verify against a checkpoint, and an anchored checkpoint for rewrites before anchoring (PRD 22 §5; K9). The report says so ([§13.6](#136-forensic-statement)).

## 9. Rejects store

RE-9: undecodable input goes to a bounded, owner-only rejects store, referenced from a `hook-error` record, never exported.

- Directory `rejects/` (`0700`, files `0600`; already in `layout.STORE_DIRS`). Entry id: a ULID (`context.new_ulid`), the file `rejects/<id>.bin` holding the raw bytes plus `rejects/<id>.json` metadata `{id, received_at, source, size, digest, reason}`.
- **Chained envelope.** The write goes through the ledger: a `hook-error` record (IN-13; type per Q3) carries `{reject_id, size, digest, reason}`, so the existence of a reject is chained evidence; the raw bytes are not in the ledger.
- **Bounded.** Total size and entry count are capped (defaults **Proposed**: 64 MiB, 1000 entries; `[ledger]`-adjacent keys added when built). When full, the oldest entry's bytes are dropped and replaced by a `{dropped: true}` metadata stub and a visible marker record, never silently (compare IN-14).
- **Never exported.** The evidence and export paths have a test that no rejects file is reachable.
- **Commands (PRD 19 §1, already stubbed):** `rejects list` and `rejects inspect <id>` read. `rejects inspect <id> --raw` shows unredacted bytes only after confirmation and writes a `store-access` record (RE-14 is 0.2.0, but WBS 1.8 and the PRD 19 §1 common-flags table require this one now). `rejects requeue <id>` re-submits the bytes to intake and is **idempotent**: the entry is marked `requeued` with the new record's `seq`, and a second requeue returns that `seq` without appending. `rejects clear` is destructive: `--yes`, a count, a reason, and a chained record of the count and digests, never the bytes.
- All metadata and `list` output pass through the redactor; `--raw` is the only unredacted path.

## 10. Idempotent intake keys (IN-8)

A re-delivered frame keyed `(session_id, span_id, step_type)` appends nothing, and the dedup window survives a restart.

- **Where the key lives.** The ledger envelope has no key field and PRD 14 §8 fixes it. **Proposed:** intake-written events carry `intake: {session_id, span_id, step_type}` in their payload (their registry schemas require it), so the key is recoverable from the chain itself.
- **Index.** A derived store `index/dedup.sqlite` (derived, safe to delete: PRD 14 §10a) holds `key → seq` for the window. At writer start, if it is missing or its last `seq` is behind the tip, it is rebuilt by scanning the ledger back through the window. So "survives restart" never depends on the index file.
- **Atomicity.** The check and the append happen under the writer lock in one step: key present → return the existing `seq` and append nothing; absent → append, then index. A crash after the append and before the index write is repaired by the start-up catch-up above.
- **Window.** **[DECIDE Q15]** recommended 24 hours (`dedup_window_seconds`); a frame redelivered after the window appends again (no `redelivered` marker is added; the chain stays simple).
- **Fallback when `span_id` is absent.** WBS 1.19: "content-and-time fallback". **Proposed:** key `(session_id, step_type, payload_digest, ts bucket)` with a 1-second bucket, applied only when `span_id` is absent, and only to event types whose registry entry marks them `idempotent_fallback: true`.

## 11. Keys, signing, rotation and the trust store

### 11.1 Purposes and what M1 builds

PRD 20 §1 lists seven purposes: `ledger`, `executor`, `layer`, `webhook`, `pack`, `attestation`, `release`. The signing facility is one (`record/sign/`, PRD 02 rule 1). M1 builds it for the `ledger` purpose end to end and for all purposes at the type level: `Signer.purpose` is the `Literal` of PRD 20 §3, the trust store keys on purpose, and the signing input is domain-separated per purpose. `executor`, `layer`, `webhook`, `pack`, `attestation`, `release` are exercised by later milestones; the **purpose is enforced now** (acceptance for 1.12): a `ledger` key cannot sign for another purpose, and the trust store refuses a key for a purpose it is not listed under.

### 11.2 Keys (1.12, K1, K6, K7)

- Algorithm Ed25519 via the `cryptography` package, added to the dependencies by M1 (base §2.3). SSHSIG through `ssh-keygen` (PRD 06 §7) is for stop confirmations (0.1.1); HMAC-SHA256 only where `ssh-keygen` is missing, labelled so (K7). Both are reserved `alg` values; M1 implements `ed25519`.
- `key_id` is the lowercase hex `sha256` of the raw 32-byte public key (**[DECIDE Q20]**, with signature encoding). It matches `^[a-zA-Z0-9_-]+$`, so it is safe in paths. A key record: `{key_id, alg, purpose, created_at, public_key}`.
- **Storage (K6).** The private key lives in the OS keychain or in a `0600` file `secrets/key-<key_id>.pem` (`layout.create_file`, never overwritten). It is never in the ledger, telemetry, config or a log; the canary test asserts it. **[DECIDE Q21]** how the keychain is reached: a `keyring` dependency (base deps must stay under 15, D-78), a `security`/`secret-tool` subprocess (PRD 06 §7 does not list it among permitted subprocesses), or `0600` file only in 0.1.0 with the keychain behind the `Signer` protocol (K10). Recommended: file only in 0.1.0, keychain as the next addition.
- **Creation.** **[DECIDE Q22]** PRD 19 §1 has no key command. Recommended: `init` creates the installation's `ledger` key (consent-first like every `init` write, X-2) and records `recorder-installed`; rotation is a library call in 0.1.0 with no new CLI command, and a `key` command group is proposed for PRD 19 §1 only if the owner wants it.
- **Publication (K8).** The public half is written to `keys/published/<key_id>.pub` in the store and never deleted; old keys stay so old signatures verify. `keys` is not in `layout.STORE_DIRS` or PRD 14 §10a today. **[DECIDE Q14b]**: add it (as base Q11 added `install/`).
- **Lost key (K9).** Evidence signed by a lost key stays verifiable if its public key is present; if only the `key_id` is known, the result is `key unavailable`, not `invalid`. The key-loss runbook is a PRD 20 §5 open item and belongs in the 1.D reference docs, not here.

### 11.3 Signing input

Every signature covers `domain || 0x0A || canonical_bytes(subject)`, where `domain` is `agentgovern.sign.<purpose>.v1` (for example `agentgovern.sign.ledger.v1`). The domain prevents a signature made for one purpose or subject type from verifying as another. Signatures are stored as unpadded base64url. Every signed artifact records `key_id`, `alg` and `attestation: keyed | self` (K2, RE-21), inside the signed subject, so the label cannot be changed afterward without breaking the signature.

### 11.4 Signed checkpoints (1.13)

- Subject: `{seq, head_hash, count, at, key_id, alg, attestation}`. The signature is added as `sig`.
- **`attestation: keyed`** means the key is listed in a trust store under an identity (a named signer) and the signature can be attributed to it. **`attestation: self`** means the key was generated by this installation and is not in any trust store as an attributable signer: it proves nothing about who wrote the chain. The label is decided at signing time by whether the signer was configured as a named signer, and is repeated by the verifier from the trust store ([§11.6](#116-verification-results-prd-20-4)); the verifier never trusts the label alone.
- A self-attested result is always reported "integrity only (self-attested)", in every output format, never as attribution (K3, RE-21).
- **No key, no signature.** If no `ledger` key exists, checkpoints are written unsigned. **[DECIDE Q19]** Recommended: `init` always creates a key (Q22), so unsigned checkpoints occur only on a store that predates a key, and the report labels them `unsigned`.
- Segment seals ([§8.2](#82-segments)) are signed the same way.

### 11.5 Rotation and the trust store (1.14)

**Rotation record** (K4): a ledger event (type per Q3, recommended `agentgovern.key.rotated.v1`, `ctx: null`):

```
payload = { purpose, old_key_id, new_key_id, new_public_key, alg, rotated_at,
            sig_old, sig_new }
```

Both signatures cover `canonical_bytes({purpose, old_key_id, new_key_id, new_public_key, alg, rotated_at})` under the domain `agentgovern.sign.rotation.v1`. Verification requires **both** to be valid. A rotation whose `old_key_id` is not the currently trusted key for that purpose at `rotated_at` is rejected. After rotation, checkpoints are signed by the new key; the old key stays published and accepted for checkpoints made before `rotated_at`. A rotation can be chained back to a trusted root key; a verifier given only the newest key and the ledger can walk the rotation records to the first key.

**Trust store** (K5, D-44): the set of `{key_id, purpose, signer, not_before, not_after, revoked_at?}` accepted by a verifier. `TrustStore.accepts(key_id, purpose, at) -> bool` (PRD 20 §3) is true only when an entry matches the purpose and `at` falls inside the validity window.

- **Per repo, committed**, with an optional **user overlay** (D-44). **[DECIDE Q14c]** Locations and merge rule. Recommended: `<store>/trust.toml` for the repo (next to `config.toml`) and `$AGENTGOVERN_HOME/trust.toml` for the user overlay, read through `config.py`'s TOML path (the one TOML reader). Overlay entries **add**; they never remove or narrow a repo entry; `revoked_at` in either wins. The verifier names which file accepted the key in the report, so attribution can be reviewed.
- **Honest limit.** A committed trust file inside a cloned repo is attacker-controlled input (compare M0-CR-13). It can introduce a key that signs a forged ledger. The defense is that the report states which trust file vouched for the key, and `agentgovern verify --trust <file>` pins a trust file the reader chose. Self-attested results never depend on the trust store.
- **Unknown key fails closed:** a key not in the store gives `untrusted key`, which counts as failing (PRD 20 §4, exit 6).
- **Revocation (K11, `should`).** **[DECIDE Q23]** whether 0.1.0 enforces `revoked_at`. The WBS 1.14 does not list it. Recommended: the file format carries `revoked_at` now; enforcement (artifacts signed after it fail) is built in M1 because the check is one comparison and its absence would make the field dead.

### 11.6 Verification results (PRD 20 §4)

| Result (exact PRD 20 text) | Produced when | Exit |
|---|---|---|
| `verified (keyed)` | Chain intact; the checkpoint signature verifies; the key is accepted for `ledger` at signing time; `attestation: keyed` | 0 |
| `integrity only (self-attested)` | Chain intact; the signature verifies; `attestation: self`, or the signer is not attributable | 0 |
| `untrusted key` | Signature valid, key not accepted by any trust store, or not accepted for this purpose, or outside its validity window. Counts as failing | 6 |
| `key unavailable` | Signed by a known `key_id`, public key not present | 7 |
| `invalid` | The chain fails, or a signature fails, or the signed subject or label changed | 6 |
| *(extension)* `unsigned` | Chain intact; the artifact carries no signature (Q19) | 0, labelled |

When several results apply, the report's headline is the weakest, never the strongest: `invalid` > `untrusted key` > `key unavailable` > `unsigned` > `integrity only (self-attested)` > `verified (keyed)`. Per-checkpoint results are listed beneath it. The exit codes follow PRD 19 §2 (record row: integrity or signature failure 6; `key unavailable` 7; verified 0).

## 12. Event registry, schema policy and authorization taxonomy

### 12.1 The registry (1.16, RE-30)

- One registry, `record/events/registry.py`. An entry: `{type, event, version, schema_id, schema, since, deprecated?, system: bool (may have ctx: null), idempotent_fallback: bool}`.
- **Type grammar.** `agentgovern.<event>.v<N>` where `<event>` is one or more dot-separated lowercase segments of `[a-z0-9-]`, and `N` is a positive integer without leading zeros: `^agentgovern\.[a-z][a-z0-9-]*(\.[a-z][a-z0-9-]*)*\.v[1-9][0-9]*$`. This admits `agentgovern.approval.decided.v1` and `agentgovern.recording-gap.v1`. A new version is a new type; old types stay readable (PRD 16 §2).
- **Rejection.** `Ledger.append` with an unregistered `type` raises `event_type_unregistered` and appends nothing (acceptance for 1.16). The **verifier** does not need the registry to verify a hash: an unregistered type in a stored record (a newer writer) is listed `unregistered_type`, never a break, so old binaries still verify new ledgers (PRD 16 §2, §3 tier 0).
- **Contents.** Every event in RE-31 (12 types), RE-32 (the flow events), RE-13 (recorder state), and the ledger's own events (genesis, recording gap, key rotated, hook-error, store-access, `ledger.tombstoned`, `session.purged`) is registered with a schema in M1, with `since` naming its release. RE-32 marks `credential.*`, `stop.*` and `trigger.*` as 0.1.1; they are registered in M1 so the registry is complete and later releases add no type, but their schemas are marked `since: 0.1.1` and `payload` stays minimal until their milestone fills it (it may be tightened additively only, PRD 16 §2).
- **Immutability.** Events are immutable. A correction is a new event that references the corrected `seq` (RE-30), never an edit.

### 12.2 Schemas

- Generated from models, never hand-copied (PRD 24 §1): `record/events/definitions.py` holds one pydantic model per event (subclasses of `_model.Model`, `SCHEMA_ID = "agentgovern.<event>.v<N>"`), and `schemas.generated_schemas` emits `schemas/<id>.json`. The existing generator already does this for the four shared schemas.
- **[DECIDE Q24]** `$id`. RE-30 requires a resolvable `$id`; the committed schemas today use the bare id (`"$id": "agentgovern.action.v1"`, `schemas.py`). A resolvable form needs a published base URL, which PRD 24 does not name. Recommended: keep the bare id as the stable name and add a `$id` URL once a documentation host exists; the registry resolves by bare id offline in the meantime.
- The envelope itself has a schema, `schemas/agentgovern.event.v1.json`, with `payload` typed by `type`.

### 12.3 Schema policy

- **Stewardship (1.17, RE-35).** Additive changes are minor versions of a schema; breaking changes are a new major type with a deprecation window and dual write. A changelog per schema, `schemas/CHANGELOG.<id>.md` (**Proposed**), has one entry per schema change.
- **CI check.** `scripts/check_schema_changes.py` compares generated schemas to the committed ones and to the changelog: a schema that differs without a new changelog entry and version bump fails CI. A planted unversioned change fails the check (acceptance for 1.17). This extends the existing generated-file check (`make generate` then diff).
- **Conformance suite.** For emitters: every registry entry must produce a valid example. For consumers: published vectors under `schemas/vectors/` ([§14](#14-conformance-vectors-and-fixtures), PRD 24 §1) with an expected-verdict table that every verifier runs.
- **Numbers.** The no-floats rule of [§3.2](#32-canonical-encoding) is a registry check: a schema that permits a non-integer number fails.
- A proposal process for new event types (PRD 24 §1) is a docs item (1.D), not code.

### 12.4 Authorization taxonomy (1.18, RE-33)

One versioned taxonomy for the authorization source of every tool call: `human-once`, `human-remembered`, `rule`, `classifier`, `hook`, `bypass`, `not-required`, `denied`, `unknown`. Stored as `authorization: {source, taxonomy: 1, ...}` in the payload of the events that record a tool call's outcome.

- `denied` carries who denied: `{source: "denied", by: policy | human | classifier | stop | system}` (RE-33 says "with who denied"). **[DECIDE Q25]** the exact `by` set.
- `human-remembered` carries the grant id (PRD 23 §3). `human-once` carries the approval request id.
- **Never inferred from `outcome=ok`** (RE-33). The derivation function takes explicit evidence and returns `unknown` when evidence is missing. A table of derivation fixtures (input evidence → source) is the acceptance test: a classifier approval is never recorded as `human-once`; absent evidence is `unknown`.
- **[DECIDE Q25]** DE-83 (0.1.1) uses `authorization.source=manifest`, which is not in RE-33's list. Because the taxonomy is versioned and additive, adding `manifest` is a minor taxonomy bump. Recommended: leave it out of taxonomy 1 and add it with DE-83.

## 13. Verify and its report

### 13.1 Inputs and posture

`agentgovern verify [--run <id>] [--trust <file>] [--json]` (PRD 19 §1; stubbed in `cli.py`). It reads the store (either sink, through `Sink.read`) or, for the same code path, a directory of vectors. It never takes the writer lock and never trusts the writer: it recomputes every hash from the stored bytes, and reads signatures against the trust store, not the running daemon's opinion (security note in the issue). It works with the daemon stopped, killed or compromised.

### 13.2 Algorithm

Streaming, over raw parsed dicts (no models), ≥ 50,000 records/s (PRD 12 §3). For each record in order:

1. Parse the line. A complete line that does not parse, or lacks a field, is `invalid_record` (a break at that `seq` position).
2. `seq` equals the expected value (0 first, then +1; for a segment starting later, `first_seq` from its seal). Else `seq_gap` or `seq_duplicate`.
3. `prev_hash` equals the previous record's `hash` (all-zero at `seq 0`). Else `prev_hash_mismatch`.
4. Recompute `hash` from the six covered fields. Else `hash_mismatch`.
5. If `tombstone` is null: `payload` is an object and `digest(payload) == payload_digest`. Else `payload_mismatch` (the payload was edited without the digest, or the digest without the hash, which step 4 would also catch).
6. If `tombstone` is set: `payload` is null, and a later `ledger.tombstoned` or `session.purged` event names this `seq` (Q9). Else `tombstone_without_event`.
7. Genesis (`seq 0`): `type` is the genesis type, `payload == {"format": N}` with a supported `N`. Else `store_format_unsupported` (exit 4) or `genesis_invalid`.
8. Cross-check each checkpoint file against the chain: the record at `checkpoint.seq` exists and has `hash == head_hash`; `count == seq + 1`; the signature verifies ([§11](#11-keys-signing-rotation-and-the-trust-store)). A mismatch is `checkpoint_head_mismatch`. A checkpoint beyond the chain's last record is `chain_shorter_than_checkpoint` (a truncation), which is `invalid`.
9. Segments: each seal's `first_seq`, `last_seq`, `head_hash`, `anchor_prev` match the chain.
10. Collect: gaps (`recording-gap` records), tombstones, purges, recorder-state records, `unregistered_type`, `ts` regressions (warnings), `truncated_tail` ([§5.4](#54-torn-tail)).

**First bad seq.** The lowest `seq` for which steps 1 to 6 fail. A **rewrite with recomputed hashes** passes steps 2 to 4 everywhere after the edit; it is caught only by a checkpoint or an anchor held outside the writer's reach (step 8). Then `first_bad_seq` is the checkpoint's `seq` and the report gives the window `(previous good checkpoint seq, this seq]`: it cannot name a single record, and says so.

`--run <id>` selects every record whose `ctx.run_id` equals the id, and joins its child runs through `parent_run_id` (RE-10: "joins every record of a run by RunContext"). **[DECIDE Q26]** whether `--run` includes child runs; recommended yes, with `--no-children` to turn it off. The chain is always verified in full: a run is a **filter on the report**, not a partial verification, because a run's records are only trustworthy if the whole chain is.

### 13.3 The report (`agentgovern.verify.v1`)

Generated JSON Schema, committed; `--json` prints it; the human format shows the same fields. The three PRD 22 §1 verdicts are separate fields and are never collapsed into "verified":

```json
{
  "schema": "agentgovern.verify.v1",
  "ledger_id": "…", "format": 1, "records": 12000, "range": {"first_seq": 0, "last_seq": 11999},
  "verdicts": {
    "intact": "yes | no",
    "complete": "yes | no | unknown",
    "leak_free": "not_checked"
  },
  "signature_result": "verified (keyed) | integrity only (self-attested) | untrusted key | key unavailable | invalid | unsigned",
  "first_bad_seq": null, "breaks": [{"seq": 0, "kind": "…", "detail": "…", "window": null}],
  "checkpoints": [{"seq": 999, "result": "…", "key_id": "…", "alg": "ed25519", "attestation": "self", "trust_file": null}],
  "gaps": [], "tombstones": [], "purges": [], "recorder_state": [],
  "truncated_tail": null, "warnings": [],
  "run": null,
  "not_covered": ["an action that bypasses every hook, the proxy and the credential layer is not recorded"],
  "forensic_statement": "…"
}
```

- `intact`: no break in steps 1 to 9. `complete`: `yes` only when there are no gaps, no truncated tail and coverage windows are continuous; `unknown` when there is no ground truth, never "100%" (PRD 22 §3); `no` otherwise. `leak_free` is `not_checked` in 0.1.0: `verify-privacy` is 0.1.1 (RE-43), and the field says so rather than staying silent.
- Gaps, tombstones and purges are listed on the first page of both formats (RE-71).
- Every report carries the `not_covered` line (PRD 22 §4: "every verify report says so") and the forensic statement.
- No record content, no payload, no secret appears in the report; seq, type, hashes, key ids and counts only.
- `--plain` prints one fact per line (PRD 19 §7).

### 13.4 Exit codes

Resolved through `errors.resolve` (base §6.2), never a literal in `verify.py`:

| Outcome | Exit | Basis |
|---|---|---|
| Verified (keyed), or integrity only (self-attested), or unsigned, with `complete: yes` | 0 | PRD 19 §2 record row; PRD 20 §4 |
| Any break, `invalid`, `untrusted key`, `tombstone_without_event`, chain shorter than a checkpoint | 6 `INTEGRITY` | PRD 19 §2; RE-10 |
| Gaps, `key unavailable`, missing archive | 7 `INCOMPLETE` | PRD 19 §2 record row |
| Truncated tail (the intact prefix verifies) | 7 | **[DECIDE Q27]** PRD 19 does not list it; recommended 7, same as a gap: the result is partial |
| Unknown future store format, unreadable store, store missing | 4 `FAIL_CLOSED` | **[DECIDE Q27]** PRD 19 "store down: 4"; reason `store_format_unsupported` or `store_unreadable` |
| Bad arguments, unknown `--run` | 2 `USAGE` | PRD 19 §2 |

When several apply, the worst wins (`INTEGRITY` > `FAIL_CLOSED` > `INCOMPLETE`, PRD 19 §2).

### 13.5 New reason codes

PRD 19 §4 lists `audit_sink_error`, `chain_broken`, `store_full`, `redaction_self_test_failed` for Record. M1 needs more. All are registered once, up front, in `errors.py` (a single edit, item 1.1), additive only (PRD 16 §2). **[DECIDE Q11]** names and exit codes; recommended:

| Code | Exit | Meaning |
|---|---|---|
| `ledger_locked` | `FAIL_CLOSED` | Another writer holds the ledger lock |
| `ledger_unsupported` | `FAIL_CLOSED` | The configured sink cannot guarantee a required capability |
| `store_format_unsupported` | `FAIL_CLOSED` | The ledger format version is unknown to this build |
| `store_unreadable` | `FAIL_CLOSED` | The ledger could not be read |
| `event_type_unregistered` | `USAGE` | The event type is not in the registry |
| `record_too_large` | `FAIL_CLOSED` | A record exceeds the hard size ceiling (Q17) |
| `signing_key_missing` | `FAIL_CLOSED` | A key needed to sign is not present |
| `verify_incomplete` | `INCOMPLETE` | Verification ran but is partial: gaps, a truncated tail or `key unavailable` |
| `trust_untrusted_key` | `INTEGRITY` | A signature is from a key no trust store accepts |
| `reject_not_found` | `USAGE` | The rejects entry does not exist |

### 13.6 Forensic statement

Every report and (later) bundle states what the chain proves and what it does not (PRD 22 §5): it proves append-order integrity relative to what a verifier holds; it does not prove that an attacker with disk access did not rewrite the chain before a checkpoint was anchored outside their reach (K9), nor that an unrecorded action did not happen. A self-attested checkpoint proves the file was not changed since it was signed by whoever held the key, nothing more.

## 14. Conformance vectors and fixtures

Published under `schemas/vectors/ledger/<name>/` (PRD 24 §1, RE-72), generated by one script from `FakeClock` and a fixed seed so they are reproducible, committed, and run by every verifier (this one, the standalone verifier in M11). Each directory has the records (`ledger.jsonl`), optional `checkpoints/`, `keys/` and `trust.toml`, and `expected.json` (verdicts, `first_bad_seq`, `signature_result`, exit code).

| Vector | What it shows | Expected |
|---|---|---|
| `valid` | 2500 records, 2 checkpoints | intact, exit 0 |
| `tampered-payload` | payload edited, digest and hash untouched | `payload_mismatch` at its `seq`, exit 6 |
| `tampered-hashed-field` | `ts` or `ctx` edited | `hash_mismatch`, exit 6 |
| `tampered-rewrite` | one record edited and every later hash recomputed | caught only by `checkpoint_head_mismatch`; window reported, exit 6 |
| `reordered`, `deleted-middle`, `truncated-vs-checkpoint` | `prev_hash`, `seq` gap, chain shorter than a checkpoint | named, exit 6 |
| `tombstoned` | a payload nulled with its event | intact, tombstone listed, exit 0 |
| `tombstone-forged` | `tombstone` set, no event | `tombstone_without_event`, exit 6 |
| `purged` | session purge marker with tombstones | intact, purges listed |
| `gap` | a `recording-gap` record | intact, `complete: no`, exit 7 |
| `checkpoint` | signed checkpoint, rotation, trusted key | `verified (keyed)` |
| `self-attested` | signature by a key in no trust store, `attestation: self` | `integrity only (self-attested)`, exit 0 |
| `untrusted-key`, `key-unavailable`, `bad-signature` | the remaining PRD 20 §4 rows | exits 6, 7, 6 |
| `torn-tail` | last line cut mid-record | intact prefix, `truncated_tail`, exit 7 (Q27) |
| `unknown-format` | genesis `{"format": 2}` | refused naming 2, exit 4 |
| `unregistered-type` | a type this build does not know | intact, warning, exit 0 |

**Fixtures that are not vectors:** `kill -9` at every offset of the last line; two writers; stale lock; transaction crash points (before prepare, between prepare and append, between append and finalize); frozen store of format 1; the recording-gap crash fixture; the canary scan of every file the ledger and signer write (no key, no payload secret); the rejects-store non-export test.

**Every verification result in PRD 20 §4 is produced by a fixture** (1.14 acceptance): the table above is the checklist; a test fails if a result string has no vector.

## 15. Security and privacy summary

| Rule | How this design meets it |
|---|---|
| I1 fail closed | Unknown key, unknown format, unregistered type, second writer, tip mismatch all refuse; none degrades to "allow" |
| I3 honest `unknown` | `record_phase`, `enforced_by`, `authorization.source`, `complete` have `unknown`; never inferred |
| I5 agents never hold secrets | Private keys live in the keychain or `secrets/` at `0600`; the agent has no path to either |
| I8 tamper-evident | Chain, checkpoints, signed seals; recomputed offline |
| I9 redaction before persistence | `append` redacts before the digest; the rejects store holds raw bytes only under `0600`, never exported |
| I10 one of each | One encoder, one clock, one redactor, one layout, one registry, one signer, one verifier; enforced by `check_one_of_each.py` ([§2.2](#22-edits-to-flat-m0-files)) |
| Verification never trusts the writer | `verify` reads files, recomputes, ignores health |

Stability tiers (PRD 16 §3): the envelope, hash rule, genesis, event shapes, exit codes and reason codes are tier 0 (immutable once 0.1.0 ships). Segment layout and file names are tier 3 with tested state upgrades. The `ts` text form, genesis `prev_hash` text, key id derivation and signing domains are tier 0 because they feed hashes or signatures; hence Q1, Q2 and Q20 want an answer before code.

## 16. Work split and dependencies

Strict order is only the first step. After **1.1**, three lanes run in parallel with separate directories. Items marked **solo** touch a shared flat file ([§2.2](#22-edits-to-flat-m0-files)) and should be merged in the order given.

```
1.D0 ──► 1.1 (envelope + chain + Sink protocol + MemorySink + ALL reason codes + vector helper)
            │
            ├── Lane W (writer)    1.3 sinks ─┐
            │                      1.2 writer+lock (against MemorySink) ─┴─► 1.4 ─► 1.7 ─► 1.19
            │                      1.5 format version (needs 1.3 jsonl for genesis read)
            │                      1.6 checkpoints (needs 1.2 writer, 1.3)
            │                      1.8 rejects (needs 1.2, 1.16)
            ├── Lane E (events)    1.16 registry ─► 1.17 stewardship, 1.18 authz, 1.11 phase fields, 1.10 recorder state (needs 1.2)
            └── Lane S (signing)   1.12 keys ─► 1.13 signed checkpoints (needs 1.6) ─► 1.14 rotation + trust (needs 1.16 for the event type)
        Lane V (verify)            1.9a chain verify (needs 1.1 + 1.3 read path) ─► 1.9b checkpoint + signature results (needs 1.13, 1.14)
```

| Item | Depends on | Directory it owns | Shared-file edits | Can run with |
|---|---|---|---|---|
| 1.1 Envelope + chain | 1.D0 | `record/ledger/envelope.py`, `chain.py`, `sink.py` (protocol, `MemorySink`) | `errors.py` (all M1 reason codes), `check_one_of_each.py` | nothing (everything waits on it); **1.12 may start now** since it needs only `canonical`, `layout`, `errors` |
| 1.12 Signing keys | 1.D0 (1.1 for reason codes) | `record/sign/keys.py`, `signer.py` | `check_one_of_each.py`, `doctor.py` | 1.1, Lane W, Lane E |
| 1.3 Sinks | 1.1 | `record/ledger/jsonl.py`, `sqlite.py` | none | 1.2, 1.16 |
| 1.2 Writer + lock | 1.1 (uses `MemorySink`; swaps in 1.3's sinks) | `record/ledger/lock.py`, `writer.py` | `config.py` (`[ledger]` keys) | 1.3, 1.16, 1.12 |
| 1.16 Event registry | 1.1 | `record/events/registry.py`, `definitions.py` | `schemas.py` | 1.2, 1.3, 1.12 |
| 1.5 Format version | 1.3 (jsonl), 1.1 | `record/ledger/envelope.py` (genesis), `tests/frozen/` | none | 1.6, 1.17 |
| 1.6 Checkpoints + continuous verify | 1.2, 1.3 | `record/ledger/checkpoint.py` | `doctor.py` | 1.4, 1.17, 1.18 |
| 1.9a Verify (chain) | 1.1, 1.3 read path | `record/verify.py` (chain part), `schemas/vectors/` | `cli.py` (one handler) | 1.2, 1.16, 1.12 |
| 1.4 Transactions | 1.2, 1.3 | `record/ledger/writer.py` (transaction part) | none | 1.6, 1.17 |
| 1.7 Recording gap | 1.2, 1.16 | `record/ledger/writer.py` (recovery part) | none | 1.4, 1.13 |
| 1.17 Schema stewardship | 1.16 | `scripts/check_schema_changes.py`, `schemas/CHANGELOG.*` | CI workflow | 1.18, 1.10, 1.11 |
| 1.18 Authorization taxonomy | 1.16 | `record/events/authz.py` | none | 1.17, 1.10, 1.11 |
| 1.11 Phase + `enforced_by` | 1.16 | `record/events/definitions.py` (decision events) | none | 1.17, 1.18 |
| 1.10 Recorder-state records | 1.16, 1.2 | `record/events/definitions.py` (recorder events), `writer.py` (`emit_state_change`) | none | 1.17, 1.18 |
| 1.13 Signed checkpoints | 1.12, 1.6 | `record/sign/signer.py` (checkpoint subject), `checkpoint.py` (sig field) | none | 1.7, 1.8, 1.19 |
| 1.8 Rejects store | 1.2, 1.16 | `record/rejects.py` | `cli.py` (handlers) | 1.13, 1.14, 1.19 |
| 1.19 Idempotent keys | 1.2, 1.16 | `record/ledger/dedup.py` | `config.py` | 1.8, 1.13, 1.14 |
| 1.14 Rotation + trust store | 1.12, 1.13, 1.16 | `record/sign/rotation.py`, `trust.py` | `layout.py` (Q14b), `config.py` | 1.8, 1.19 |
| 1.9b Verify (signatures) | 1.9a, 1.13, 1.14 | `record/verify.py` (signature part) | none | 1.8, 1.19 |

Collision rules for parallel agents:

1. **1.1 registers every new reason code in `errors.py` up front** (§13.5), so no later item edits `errors.py`.
2. `writer.py` is shared by 1.2, 1.4, 1.7 and 1.10; run them one after another, or split the file as `writer.py` (append and health), `transaction.py`, `recovery.py` (add those names to the layout if the owner prefers parallel work there). **Proposed:** split now, so 1.4 and 1.7 own `transaction.py` and `recovery.py`.
3. `definitions.py` is shared by 1.10, 1.11 and 1.16. **Proposed:** one file per family (`definitions_security.py`, `definitions_flow.py`, `definitions_recorder.py`, `definitions_ledger.py`); 1.16 creates the empty four with the registry, and each later item fills one.
4. `cli.py`: each CLI item adds exactly one `handler=` line pointing to a lazy import; merge in the order 1.9a, 1.8.
5. 1.T, 1.C, 1.L, 1.CR, 1.D, 1.CI, 1.W are standing items after all of the above ([WBS](../wbs/v0.1.0/wbs-v0.1.0-part1-foundation-ledger.md)).

**Critical path:** 1.1 → 1.2 → 1.6 → 1.13 → 1.14 → 1.9b. Everything else hangs off it.

## 17. Open questions [DECIDE]

Each is a choice the PRDs leave open or a PRD-visible change. **Decided 2026-11-30:** the owner accepted every recommendation below as the decision. Q1, Q2, Q3, Q4, Q20 and Q24 fix hashed or signed bytes or published ids (tier 0) and are frozen from 0.1.0. The PRD 14 §8 amendment (Q4) is made with this review; the PRD 19 §4 amendment (Q11) lands with 1.1, which registers the reason codes. Where the body of this doc says **[DECIDE Qn]** or "Recommended", read it as decided.

| # | Question | Decision (accepted 2026-11-30) | Affects |
|---|---|---|---|
| Q1 | Text form of the all-zero genesis `prev_hash` | `sha256:` + 64 zeros | 1.1 |
| Q2 | Text form and precision of `ts` (it is hashed) | `YYYY-MM-DDTHH:MM:SS.ffffffZ`, six digits, `Z` | 1.1 |
| Q3 | Event type names for items PRD 05 requires but RE-31/RE-32 do not list (genesis, recording gap, hook-error, store-access, key rotated), and whether RE-31 `recorder-config-changed` and RE-13/RE-32 `config-changed` are one event | `agentgovern.ledger.genesis.v1`, `agentgovern.recording-gap.v1`, `agentgovern.hook-error.v1`, `agentgovern.store-access.v1`, `agentgovern.key.rotated.v1`; one `agentgovern.config-changed.v1` | 1.1, 1.7, 1.8, 1.10, 1.14, 1.16 |
| Q4 | `ctx` for events with no run (PRD 14 §8 says RunContext) | `null`, per-type opt-in in the registry; amend PRD 14 §8 | 1.1, 1.16 |
| Q5 | Do both built sinks claim `atomic_issue` (via the intent protocol of §6)? | Yes | 1.3, 1.4 |
| Q6 | Segment rotation point | At a checkpoint boundary after 10 checkpoints (10,000 records) or 64 MiB | 1.6 |
| Q7 | Recording-gap threshold (RE-8 says "a threshold") | 5 seconds; a stale lock with a torn tail is always a gap | 1.7 |
| Q8 | May the writer truncate a torn tail on start (RE-11 repair is 0.2.0)? | Yes, only an incomplete final line, saved aside first; any other damage stops the writer | 1.2 |
| Q9 | Severity of a tombstone with no `ledger.tombstoned` / `session.purged` event | `INTEGRITY` (exit 6) | 1.1, 1.9 |
| Q10 | Multi-record transactions | Allowed; the last record is the commit marker; each record is standalone-valid | 1.4 |
| Q11 | Names and exit codes of new reason codes, including `ledger_locked` for the brief's `ledger.locked` (reason codes are snake_case) | The table in §13.5; amend PRD 19 §4 | 1.1 |
| Q12 | Which failures are `degraded` and which `stopped` | Chain, tombstone and tip failures `stopped`; everything else `degraded` | 1.6 |
| Q13 | Cadence of the periodic full verify | At start, then every hour or 100,000 records | 1.6 |
| Q14 | Reading of "a seeded edit is caught within one append" | The stat-fingerprint tripwire (§8.4), plus span check at checkpoints | 1.6 |
| Q14b | Add `keys` to the store layout (PRD 14 §10a, `layout.STORE_DIRS`) for published public keys | Yes | 1.12, 1.14 |
| Q14c | Trust store file names, locations and overlay merge rule (D-44) | `<store>/trust.toml` plus `$AGENTGOVERN_HOME/trust.toml`; overlay adds only; revocation in either wins; `--trust <file>` pins | 1.14 |
| Q15 | Dedup window and the content-and-time fallback key | 24 h; `(session_id, step_type, payload_digest, 1 s bucket)` only for types that opt in | 1.19 |
| Q16 | Where checkpoints live | Sidecar files and a table, not chain records | 1.6, 1.13 |
| Q17 | Hard record-size ceiling in the ledger (IN-7 truncation is at intake) | Refuse above `4 × max_record_bytes` with `record_too_large` | 1.1 |
| Q18 | Appends by CLI commands while the daemon holds the lock | Fail fast `ledger_locked` in M1; route through the socket in M2 | 1.8 |
| Q19 | Unsigned checkpoints | Valid, labelled `unsigned`, exit 0; `init` always creates a key | 1.13 |
| Q20 | `key_id` derivation and signature text encoding | Hex `sha256` of the raw public key; unpadded base64url | 1.12 |
| Q21 | How the OS keychain is reached in 0.1.0 | `0600` file only; keychain behind the `Signer` protocol in a later release | 1.12 |
| Q22 | How keys are created and rotated without a `key` command in PRD 19 §1 | `init` creates the `ledger` key; rotation is a library call; no new command | 1.12, 1.14 |
| Q23 | Enforce `revoked_at` (K11 is `should`) in 0.1.0 | Yes | 1.14 |
| Q24 | Resolvable `$id` for schemas (RE-30) with no published host | Keep the bare id now; add the URL when a host exists | 1.16 |
| Q25 | The `by` values of `authorization.source = denied`; and `manifest` (DE-83) in taxonomy 1 | `policy`, `human`, `classifier`, `stop`, `system`; add `manifest` with DE-83 | 1.18 |
| Q26 | Does `verify --run` include child runs through `parent_run_id` | Yes, `--no-children` to turn off | 1.9 |
| Q27 | Verify exit codes PRD 19 does not cover: torn tail; unknown format or unreadable store | Torn tail 7; unknown format or unreadable 4 | 1.9 |

## 18. Docs this milestone produces (1.D)

[`docs/reference/ledger-format.md`](../reference/ledger-format.md) · [`docs/reference/schema-policy.md`](../reference/schema-policy.md) · [`docs/reference/verify.md`](../reference/verify.md) · [`docs/reference/keys-and-trust.md`](../reference/keys-and-trust.md) · [`docs/reference/events.md`](../reference/events.md) (generated from the registry) · `schemas/` · traceability rows in [PRD 11](../prd/11-traceability.md). Tests name the requirement ids they cover (`@pytest.mark.req("RE-1")`).
