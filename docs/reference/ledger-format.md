# Ledger format

> **BLUF:** the ledger is one hash chain of records. Every record is one envelope, `agentgovern.event.v1`, stored as one line of canonical JSON. The hash covers six fields and never the payload, so a payload can be nulled (a tombstone) without breaking the chain. JSON Lines and SQLite store the same bytes, so one verifier and one set of vectors serve both. This page is checked against the code in `src/agentgovern/record/ledger/`, not against the design. Where they differ, see [Differs from the design](#differs-from-the-design).

Scope: the on-disk format as built. How `verify` reports it is in [verify.md](verify.md), and keys, signatures and the trust store are in [keys-and-trust.md](keys-and-trust.md). Background and reasons: [design/ledger.md](../design/ledger.md). Event types: [events.md](events.md). Schema rules: [schema-policy.md](schema-policy.md).

## Envelope

One shape for every record. All nine fields are always present.

| Field | Type | Hashed | Rule |
|---|---|---|---|
| `seq` | integer, 0 or more | yes | Contiguous from 0. The writer assigns it. |
| `ts` | string | yes | `YYYY-MM-DDTHH:MM:SS.ffffffZ` ([ts text](#ts-text)) |
| `type` | string | yes | Non-empty. A registered `agentgovern.<event>.v<N>` at write time. |
| `ctx` | object or `null` | yes | A RunContext, or `null` ([ctx rule](#ctx-rule)) |
| `payload` | object or `null` | no | An object while live. `null` only after a tombstone. |
| `payload_digest` | `sha256:<64 hex>` | yes | Digest of the (already redacted) payload object |
| `prev_hash` | `sha256:<64 hex>` | yes | `hash` of record `seq - 1`; all zeros for `seq` 0 |
| `hash` | `sha256:<64 hex>` | n/a | Digest of the six hashed fields |
| `tombstone` | `null` or `{reason, at, hold_checked}` | no | Set only on a record whose payload was nulled |

Digest text is `sha256:` followed by 64 lowercase hex characters. Nothing else is accepted.

### Exact hash coverage

```
payload_digest = digest(payload)
hash           = digest({seq, ts, type, ctx, payload_digest, prev_hash})
```

`digest` is SHA-256 of the canonical bytes of the value, written as `sha256:<hex>`. The code names the six fields in one place, `HASHED_FIELDS` in `envelope.py`. Verification recomputes `hash` from those six fields of the stored record, never from the stored `hash`.

`payload` and `tombstone` are not hashed. They are checked separately:

- A record with `tombstone: null` must have an object `payload` whose digest equals `payload_digest`.
- A record with a `tombstone` must have `payload: null`.

### Canonical encoding

One encoder, `canonical.canonical_bytes`, writes every hashed byte and every stored line.

| Rule | Detail |
|---|---|
| Base | RFC 8785 (JCS) rules, restricted |
| Keys | Sorted by UTF-16 code unit; must be strings |
| Whitespace | None |
| Output | UTF-8, strings as given, no Unicode normalization |
| Integers | Written exactly, whatever their size |
| Floats | Refused (`FloatNotAllowedError`). Use an integer or a decimal string. |
| `Decimal` | One form: a JSON string, plain positional digits, normalized, no exponent. `1.50` and `1.5` both give `"1.5"`; `-0` gives `"0"`. |

A stored line is `canonical_bytes(record)` followed by `\n`. A verifier parses the line to a plain dict and hashes that dict. It never goes through a model, because a model could add defaults or drop unknown fields. Unknown fields in `ctx` and `payload` are kept.

### Genesis

- `seq` 0 must be a record of type `agentgovern.ledger.genesis.v1`.
- The ledger writes it. `Ledger.open` appends it when it opens an empty store, before any caller record, so every opener (`open_ledger` included) gets the same record 0. It carries the clock reading of that open and is not asked of the registry hook. A caller that appends the genesis type is refused with `genesis_reserved` and nothing is written.
- `prev_hash` is `sha256:` followed by 64 zeros (`GENESIS_PREV`).
- `payload` is exactly `{"format": N}` with `N` an integer. Any other key is a break. `tombstone` must be `null`.
- `ctx` is `null` in every shipped fixture (the genesis type allows it).

Chain break kinds for a bad genesis: `genesis_invalid` (wrong type, `prev_hash`, payload shape or non-integer format) and `store_format_unsupported` (unknown `format`).

### ts text

`ts` is hashed as text, so its form is part of the format: `YYYY-MM-DDTHH:MM:SS.ffffffZ`. Always UTC, always six fractional digits, always `Z`. Anything else is an `invalid_record` break.

The writer reads the clock once per append and stamps every record in a batch with that one value. A `ts` earlier than the previous record's is a warning (`ts_regression`), never a break: the chain does not authenticate time.

### ctx rule

`ctx` is a RunContext object, or `null`. The registry decides which event types may use `null` (`ctx_nullable`, the "`ctx` may be null" column in [events.md](events.md)). The ledger's own events (genesis, tombstoned, purged, recording gap, hook error, store access, key rotated) all allow `null`.

What the code enforces:

| Where | Check |
|---|---|
| Verifier (`chain.py`) | `ctx` is an object or `null`. It does not look at the event type. |
| Registry (`Registry.check_ctx`) | `null` is refused for a type that did not opt in. |
| Writer (`Ledger.append`, `append_batch`) | Calls `check_ctx` when the ledger uses the default registry. A refusal is `event_invalid` and nothing is written. |

`check_ctx` accepts a mapping that validates as a RunContext, or `null` for a type that opted in. A float anywhere in `ctx` or `payload` is refused (`event_invalid`).

### Writer rules that shape the bytes

- The type must be registered, or the append fails with `event_type_unregistered` and writes nothing.
- The genesis type is refused (`genesis_reserved`): the ledger writes it, not the caller.
- `ledger.tombstoned`, `session.purged`, `recording-gap` and `key.rotated` are the ledger's own: a caller's append is refused (`event_type_reserved`).
- With the default registry (what `open_ledger` uses unless the caller injects an `is_registered` hook), the `ctx` rule and the payload are checked before anything is written. `Registry.check_ctx` and `Registry.normalize_payload` run first; an invalid event is refused with `event_invalid`, naming the type. Unknown payload fields are kept. With an injected `is_registered` hook (tests with ad-hoc types) only the type name is checked.
- A decision record (the six types in `DECISION_EVENT_TYPES`) is normalized, not refused, when it lacks `record_phase` or `enforced_by`: it is stored with `unknown` for each missing one, so the stored payload and its digest carry them. A value the producer did give is never changed, and a wrong value is refused. No other default is added to any payload.
- The redactor runs over the payload, and over `ctx.labels`, before the digest is taken. The digest is of what is stored.
- A line longer than `4 x max_record_bytes` bytes is refused with `record_too_large`. `[capture] max_record_bytes` defaults to 262144, so the ceiling is 1048576.
- A batch is one sink write. If any record in it is refused, none is written.

## Tombstones

A tombstone nulls one payload and leaves every `hash` valid, because the hash covers `payload_digest`.

A tombstoned record has `payload: null` and `tombstone: {reason, at, hold_checked}`. `reason` is text, `at` is text, `hold_checked` is a boolean. The verifier requires only that the three keys exist. The fixtures set `at` to the `ts` of the naming event; the code does not enforce that.

A tombstone is valid only if a later event names it:

| Event type | Payload | Names |
|---|---|---|
| `agentgovern.ledger.tombstoned.v1` | `{seq, reason, hold_checked}` | the record at `seq` |
| `agentgovern.session.purged.v1` | `{seqs, reason, session_id?}` | every record in `seqs` |

The naming event must have a higher `seq` than the record it names. A tombstone with no such event is `tombstone_without_event`, an integrity break: otherwise anyone with disk access could null a payload and set the field.

The sink side is one operation, `replace_line(seq, line)`, atomic on both sinks. JSON Lines rewrites the segment through a temp file and rename. SQLite runs one `UPDATE` in a transaction.

### `Ledger.tombstone(seq, reason, hold_checked)`

Two steps, in this order, under the writer lock:

1. Append `agentgovern.ledger.tombstoned.v1` with payload `{seq, reason, hold_checked}` (`ctx` null). It is a normal hashed record.
2. Replace record `seq` in the sink: `payload` becomes `null` and `tombstone` becomes `{reason, at, hold_checked}`, where `reason` and `hold_checked` are the event's and `at` is the event's `ts`.

A crash between the two leaves the event and a live payload, which verifies as intact. The next `Ledger.open` finishes the nulling: it reads the ledger once, and for each `tombstoned` event whose target is not yet tombstoned it writes the same bytes step 2 would. Running it again changes nothing. The reverse order could leave a tombstone with no event, which verify reports as `tombstone_without_event`. The writer's own replace does not trip the tripwire: the monitor takes its baseline again after the replace, while an edit made by anyone else still changes it.

Refused with `tombstone_refused` (exit 2, nothing written): a `seq` that does not exist, the genesis (verify reads the store format from its payload), an event that names other records (`ledger.tombstoned`, `session.purged`: verify reads `seq` and `seqs` from the payload), and a record that is already tombstoned. Recovery skips an event that is malformed, that names a record at or after itself, or whose target is one of those.

`session.purged` is not written by the ledger in 0.1.0. The event type and the `purged` vector exist; the purge, retention and hold logic that applies tombstones in bulk arrives in 0.1.1 (design §3.6).

## Store layout

The ledger lives in `<store>/ledger/`. Directories are `0700` and files `0600`. Files are created with `O_CREAT | O_EXCL | O_NOFOLLOW`, then the mode is checked. A wrong mode stops with `store_mode_loose`. See [state-layout.md](state-layout.md) for the store itself.

The sink is chosen by `[ledger] sink`: `jsonl` (the default) or `sqlite`. `postgres` is declared and not built in 0.1.0. A sink must declare it is single-writer, or the ledger refuses to start (`ledger_unsupported`).

### JSON Lines layout

```
ledger/
  seg-00000001.jsonl            one record per line, canonical bytes + "\n"
  seg-00000001.seal.json        written when the segment is sealed
  seg-00000002.jsonl            the next segment
  checkpoints/
    cp-000000000999.json        one file per checkpoint, 12-digit seq
  torn/
    <after>-<16 hex>.bin        a saved incomplete final line
  writer.lock                   the writer lock
```

| Item | Rule |
|---|---|
| Segment name | `seg-` + 8 digits + `.jsonl`. The first is `seg-00000001`, created empty on first open. |
| Order | Segments are read in name order. Appends go to the last one. |
| Addressing | By position: line `n` across all segments is record `n`. A damaged ledger can still be read. |
| Chain across files | One chain. The first record of a new segment has `prev_hash` equal to the last record of the one before. |
| Write | One `write` on an `O_APPEND` descriptor, then `fsync`. `durability = "per-record"` is the only mode. |
| Torn tail | Bytes after the last `\n` are not a record. Readers skip them. |
| Torn file name | `<after>-<16 hex>.bin`. `<after>` is the `seq` of the last complete record, or `none`. The 16 hex are the first 16 hex characters of the digest of the fragment's hex text. |
| Seal | `seg-<id>.seal.json`, written once. |
| Checkpoint | `checkpoints/cp-<seq>.json`, written once. |

**Torn tail on start.** The writer does one repair and only one. If the last line is incomplete, it saves the fragment under `torn/`, truncates the segment to the last complete record and syncs. Any other damage (a complete line that does not parse, a hash mismatch, a `seq` gap) is never repaired. The writer goes `stopped` and refuses appends.

### SQLite layout

One file, `ledger/ledger.db`, in WAL mode with `synchronous=FULL`. `-wal` and `-shm` files hold record data too, so they must be regular `0600` files, never links.

| Table | Columns | Holds |
|---|---|---|
| `records` | `seq INTEGER PRIMARY KEY`, `line BLOB NOT NULL` | The same canonical line as JSON Lines, without the newline |
| `segments` | `id TEXT PRIMARY KEY`, `body BLOB NOT NULL` | Segment seals |
| `checkpoints` | `seq INTEGER PRIMARY KEY`, `body BLOB NOT NULL` | Checkpoints |
| `meta` | `key TEXT PRIMARY KEY`, `value TEXT NOT NULL` | `format` (the store format version, as text) |

- Hashes and the chain are never computed in SQL. SQLite gives atomic multi-row commit and nothing more.
- A batch is one `BEGIN IMMEDIATE` transaction.
- A segment is a logical range of `records`. Rotation writes only the seal.
- A crash leaves WAL replay, which restores the last committed transaction. There is no torn record.
- Readers that do not hold the writer lock (`read_sidecars`, `doctor`) open the database read-only. `ledger.db` wins over JSON Lines files when both exist.

### Lock file

`writer.lock` is one advisory `flock` (exclusive, non-blocking) held for the life of the writer. The kernel drops it when the process dies, so `kill -9` never blocks the next start. A second writer fails at once with `ledger_locked` (exit 4), naming the owner. There is no wait and no retry.

The file holds canonical JSON:

| Key | Value |
|---|---|
| `pid` | writer process id |
| `started_at` | [ts text](#ts-text) of the start |
| `state` | `running`, or `stopped` after a clean close |
| `host` | host name |

The lock is stale when the new writer has the `flock` and the file still says `running`. The pid is not checked (it may be reused). The kernel lock is the authority. A start that fails after recovery puts the previous content back, so the next start still sees the stale lock.

## Checkpoints and seals

Both are sidecars, not chain records. The chain never depends on them, and verification cross-checks each one against the chain. Both are write-once. Writing the same body again is a no-op; a different body at the same key stops the writer (`chain_broken`).

Bodies are canonical JSON. Optional fields that are absent are left out. Extra fields are refused when a body is read.

### Checkpoint

Written when `(seq + 1)` is a multiple of `[ledger] checkpoint_every` (default 1000).

| Field | Type | Rule |
|---|---|---|
| `seq` | integer, 0 or more | the record this checkpoint is at; also the key |
| `head_hash` | digest | `hash` of record `seq` |
| `count` | integer, 1 or more | must equal `seq + 1` |
| `at` | ts text | `ts` of record `seq` |
| `attestation` | `self` or `keyed` | `self` while unsigned |
| `sig`, `key_id`, `alg` | strings, optional | added when the checkpoint is signed |

Where it is stored: `checkpoints/cp-<seq, 12 digits>.json` (JSON Lines), or a `checkpoints` row (SQLite).

### Segment seal

Written when the open segment holds `[ledger] segment_checkpoints` checkpoints (default 10) or 64 MiB, whichever comes first. Rotation happens after the batch that reached the limit, at a checkpoint record. The next segment file is created first, then the seal is written.

| Field | Type | Rule |
|---|---|---|
| `id` | 8 digits | segment id; also the key |
| `first_seq`, `last_seq` | integers | the range the segment holds |
| `head_hash` | digest | `hash` of record `last_seq` |
| `anchor_prev` | digest | `hash` of record `first_seq - 1`; all zeros for segment 1 |
| `sealed_at` | ts text | when it was sealed |
| `attestation` | `self` or `keyed` | `self` while unsigned |
| `sig`, `key_id`, `alg` | strings, optional | added when the seal is signed |

Where it is stored: `seg-<id>.seal.json` next to the segment (JSON Lines), or a `segments` row (SQLite).

The signed subject, key rules and results are in [keys-and-trust.md](keys-and-trust.md).

### What the cross-check can break

Beyond the chain's own breaks, the audit reports: `checkpoint_head_mismatch`, `checkpoint_count_mismatch`, `chain_shorter_than_checkpoint`, `segment_head_mismatch`, `segment_anchor_mismatch`, `segment_range_mismatch`, `segment_missing`, `chain_shorter_than_seal`, and one `checkpoint_invalid` or `segment_invalid` for each unreadable sidecar. Losing a sidecar is not caught by the chain; only an anchor held elsewhere would show it.

## Store format version

| Rule | Detail |
|---|---|
| Current | `STORE_FORMAT = 1`. This build reads `{1}` (`SUPPORTED_FORMATS`). |
| Where it lives | The genesis payload `{"format": N}`, and `meta.format` on SQLite |
| Newer build, older store | Reads it. |
| Older build, newer store | Refuses: `store_format_unsupported`, exit 4, naming the version. |
| Rewriting | Never. A refused store is not changed. |
| What counts | An integer. A boolean or a text that is not digits is refused. |

The check lives in `format.py` and runs when a sink opens (JSON Lines: the first stored record; SQLite: `meta.format` and record 0) and in the chain's genesis step.

### Frozen stores

Each release commits one store of its format under `tests/frozen/<version>/`, with a `jsonl/` and a `sqlite/` copy. Later builds must keep reading it. The 0.1.0 store has 11 records (`seq` 0 to 10): genesis, decisions, a recording gap, a tombstoned record and the event that names it.

```
uv run python -m tests.frozen.generate 0.1.0      # refuses to overwrite an existing store
```

`tests/test_frozen_stores.py` checks that each frozen store reads and verifies through its sink, verifies in place read-only, holds the same records in both sinks, and regenerates byte for byte.

## Recording gap

A `agentgovern.recording-gap.v1` record marks a span in which nothing was recorded after an unclean stop. The writer appends it as its first record after start-up.

| Payload field | Value |
|---|---|
| `from` | `ts` of the last record |
| `to` | ts text of now |
| `last_seq` | `seq` of the last record |
| `cause` | `unclean-stop` |
| `torn_tail` | `{bytes, digest}`, or `null` |
| `previous_pid` | pid from the stale lock, or `null` |

When it is written:

| Situation | Gap? |
|---|---|
| Empty ledger, first start, or clean stop | no |
| A torn tail was recovered | yes, whatever the age |
| Stale lock and the last record is older than `[ledger] gap_threshold_seconds` (default 5) | yes |
| Stale lock and a restart inside the threshold | no |

`torn_tail.digest` is the digest of the saved fragment's hex text. A ledger with a gap is intact but not complete.

## Rejects store

Undecodable input is kept as raw bytes outside the ledger. The ledger holds only evidence that a reject exists.

```
<store>/rejects/
  <id>.bin       the raw bytes
  <id>.json      metadata
```

| Item | Rule |
|---|---|
| `<id>` | A ULID, taken from the filename. Oldest first is ULID order. |
| Modes | `0700` directory, `0600` files |
| Metadata keys | `id`, `received_at`, `source`, `size`, `digest`, `reason`, `requeued_seq`; plus `dropped: true` or `status: "requeued"` when they apply |
| `digest` | Canonical digest of the bytes' base64 text |
| Bad metadata | A file that cannot be parsed, whose `id` differs from its filename, or whose `digest` is not a digest is reported, skipped and left in place. |
| Write order | The `hook-error` record is chained first, then `<id>.bin`, then `<id>.json` atomically. A crash in between leaves a record without a whole entry, never an entry without a record. |
| Bounds | 64 MiB of live bytes, 1000 live entries and 1000 stubs (defaults; no config keys yet) |
| Eviction | Oldest entry loses its bytes. A `{dropped: true}` stub stays. A `store-access` record `evicted` is chained first. |
| Too big alone | An input over the byte bound is recorded as a stub only. |
| Stub pruning | Past the stub bound the oldest stubs are removed. A `store-access` record `pruned` is chained first. |
| Orphans | A `.bin` with no metadata, or whose entry is a stub, is removed by the next stored reject. A `store-access` record `orphan-removed` is chained first. |
| Export | Never. `is_exportable` is false for anything under `rejects/`, by resolved path and by file identity. |

Chained records:

| Event | Payload | When |
|---|---|---|
| `agentgovern.hook-error.v1` | `{reject_id, size, digest, reason}` | a reject is stored |
| `agentgovern.store-access.v1` | `{reject_id, action}` | `evicted`, `pruned`, `orphan-removed`, `raw-inspect` or `requeue` |
| `agentgovern.store-access.v1` | `{action: "clear", count, digests, reason}` | `rejects clear`; over 500 entries it is split into several records in one batch |

Requeue is idempotent: the entry keeps its `requeued_seq`, and a second call returns it and appends nothing.

Trade-off: the `digest` in these records is a hash of the raw, unredacted bytes, so someone who can read the ledger can confirm a guess at a short or predictable input, although design §3.3 says digests of unredacted values are not stored.

## Dedup index

`<store>/index/dedup.sqlite` is a derived cache of idempotent intake keys. It is safe to delete. The chain is the source of truth, so a restart never depends on the file.

| Item | Rule |
|---|---|
| Table `dedup` | `key TEXT PRIMARY KEY`, `seq INTEGER`, `hash TEXT`, `ts REAL`; index on `ts` |
| Mode | `0600`, never through a link |
| Where the key lives | In the record's payload, as `intake` |
| Key | `(session_id, span_id, step_type)` |
| Redacted key parts | When redaction would change the stored `intake` fields, `intake.ref` (a keyed digest of the raw fields) is the key |
| Fallback | With no `span_id`: `(session_id, step_type, content_digest, 1 s bucket)`, only for event types the caller lists; any other type is refused |
| Window | `[ledger] dedup_window_seconds`, default 86400. A redelivery after the window appends again. Older rows are deleted on every append and never rebuilt. |
| On open | The window is read back from the chain. The index is replaced unless its rows are exactly what the records say (missing, tampered, stale or ahead rows included). |
| Same key twice in the window | The first record wins |

The `intake` payload field is `{session_id, span_id, step_type}`, or for the fallback `{session_id, span_id: null, step_type, content_digest, bucket}`, plus `ref` and `caller` when they apply. A payload with its own `intake` field is recorded, with that value nested as `intake.caller`. A redelivered frame inside the window appends nothing and returns the first record's `seq` and `hash`. A tombstoned record has no payload, so its key is not remembered after a restart.

**Keyed digests.** `content_digest` and `ref` are `hmac-sha256:<hex>` over canonical bytes, keyed by 32 random bytes in `<store>/secrets/local-digest.key` (`0600`, never in the ledger). A plain digest of an unredacted value is never stored, since a short secret could be guessed from it. `content_digest` covers the whole payload as the caller gave it. If the key file is lost, a new one is made, and a redelivery of a frame keyed by `ref` or `content_digest` appends again. The recorder-state field `value_mac` uses the same key.

**Fallback limits.** Which event types may use the fallback is a set the caller passes in this release, not a registry flag. The bucket is the whole second, so identical frames either side of a second boundary both append. Age is read from the wall clock, so a forward clock jump larger than the window drops every key early.

## Conformance vectors

Published under `schemas/vectors/ledger/<name>/`. Each directory holds two files:

| File | What |
|---|---|
| `ledger.jsonl` | The records, one canonical line each |
| `expected.json` | The verdict a verifier must reach |

`uv run python -m tests.ledger_vectors` regenerates them from a fixed clock (start `2026-01-01T00:00:00Z`) and no randomness. `expected.json` is written from a hand-stated spec, never from the verifier's output. Run each vector through the chain check, then compare every field.

`expected.json` keys: `intact`, `breaks` and `warnings` (lists of `[seq, kind]`), `first_bad_seq`, `tombstones`, `purges`, `gaps` (lists of `seq`), `complete` (`no` when a gap exists, else `unknown`), `exit`, `note`. The `unregistered-type` vector adds `registered_types`: the registry to check against.

| Vector | Shows | Breaks `[seq, kind]` | Other | Exit |
|---|---|---|---|---|
| `valid` | genesis plus 11 events | none | `intact` | 0 |
| `tampered-payload` | payload edited; digest and hash untouched | `[5, payload_mismatch]` | | 6 |
| `tampered-hashed-field` | `ts` edited; hash untouched | `[4, hash_mismatch]` | warning `[4, ts_regression]` | 6 |
| `reordered` | records 3 and 4 swapped | `[3, prev_hash_mismatch]`, `[3, seq_duplicate]`, `[4, prev_hash_mismatch]`, `[4, seq_gap]`, `[5, prev_hash_mismatch]`, `[5, seq_gap]` | warning `[3, ts_regression]`; first bad 3 | 6 |
| `deleted-middle` | record 5 removed | `[6, prev_hash_mismatch]`, `[6, seq_gap]` | first bad 6 | 6 |
| `tombstoned` | payload of 4 nulled, named by a later `ledger.tombstoned` | none | tombstones `[4]` | 0 |
| `tombstone-forged` | tombstone set on 4, no naming event | `[4, tombstone_without_event]` | tombstones `[4]` | 6 |
| `purged` | a `session.purged` names two tombstoned records | none | tombstones `[3, 4]`, purges `[12]` | 0 |
| `gap` | a `recording-gap` record | none | gaps `[6]`, `complete: no` | 7 |
| `unknown-format` | genesis `{"format": 2}` | `[0, store_format_unsupported]` | first bad 0 | 4 |
| `unregistered-type` | a type the registry does not know | none | warning `[7, unregistered_type]` | 0 |

Exit codes: 0 `OK`, 4 `FAIL_CLOSED`, 6 `INTEGRITY`, 7 `INCOMPLETE` ([exit-codes.md](exit-codes.md)). A break never stops the scan: one edit reports one break, and later gaps and tombstones are still listed. Both sinks must give the same verdict for every vector.

The checkpoint, torn-tail, truncation and signature vectors are listed in [verify.md](verify.md#conformance-vectors).

## Differs from the design

[design/ledger.md](../design/ledger.md) is background. Where the code departs from it, this page follows the code.

| Topic | Design | Code |
|---|---|---|
| Torn file name | `torn/<after_seq>-<unix>.bin` | `torn/<after_seq or none>-<16 hex of digest>.bin` |
| `RecoveryReport` | `(torn_bytes, torn_digest, after_seq)` | `(torn_bytes, saved_to)`; the digest is computed when the gap is written |
| Gap on torn tail | A stale lock with a torn tail | A torn tail alone is enough |
| Checkpoint and seal fields | Seal: `sig?`, `key_id?` | Both bodies also carry `alg?` and `attestation` (`self` default) |
| Tombstone targets | Not stated | The genesis and the events that name tombstoned records are refused (`tombstone_refused`), because the verifier reads their payloads |
| Dedup fallback opt-in | Registry flag `idempotent_fallback` on the type | The caller passes a list of types when it opens intake |
| Rejects bounds | Config keys "added when built" | Constants in `rejects.py`; no config keys |
| `valid` vector | 2500 records, 2 checkpoints | 12 records, no checkpoints |
| Vector directory | `ledger.jsonl`, optional `checkpoints/`, `keys/`, `trust.toml`, `expected.json` | `ledger.jsonl` and `expected.json`; `tampered-rewrite` and the signature vectors also carry `checkpoints/`, `keys/` and `trust.toml` |
| Vectors | 19 listed, including `tampered-rewrite`, `truncated-vs-checkpoint`, signature and `torn-tail` vectors | 14 ledger vectors and 10 signature vectors; this page lists the 11 first built, [verify.md](verify.md#conformance-vectors) lists all |
