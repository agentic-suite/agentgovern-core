# Verify

> **BLUF:** `agentgovern verify` recomputes the whole ledger offline and prints one report, `agentgovern.verify.v1`. It takes no lock, writes nothing and never trusts the writer. The report keeps three verdicts apart: `intact`, `complete` and `leak_free`. It exits 0 when the chain is intact and nothing is missing, 6 on a break or a failed signature, 7 when something is missing, and 4 when the store cannot be read. This page is checked against `src/agentgovern/record/verify.py`, `cli.py`, `schemas/agentgovern.verify.v1.json` and the vectors in `schemas/vectors/`, not against the design. Where they differ, see [Differs from the design](#differs-from-the-design).

Scope: the command, its report and its exit codes. The on-disk format is in [ledger-format.md](ledger-format.md). Keys, signatures and the trust file are in [keys-and-trust.md](keys-and-trust.md). Exit codes and reason codes: [exit-codes.md](exit-codes.md), [reason-codes.md](reason-codes.md). Background and reasons: [design/ledger.md](../design/ledger.md) §13.

## Usage

```
agentgovern verify [--run <id>] [--no-children] [--trust <file>] [--json] [--plain] [--home <dir>]
```

| Flag | Effect |
|---|---|
| `--run <id>` | Fills the `run` block of the report with the records of that run id and its child runs (joined through `ctx.parent_run_id`). The whole chain is still verified. |
| `--no-children` | With `--run`, leave out child runs. |
| `--trust <file>` | Pin the trust file. It is the only trust file read: the repo file and the user overlay are ignored. A missing or unparseable file exits 2. |
| `--json` | Print the report as one JSON document (canonical key order). |
| `--plain` | Print one `key=value` fact per line. Ignored with `--json`. |
| `--home <dir>` | The store directory itself (not its parent). It wins over `AGENTGOVERN_HOME`, a project `.agentgovern/` and `~/.agentgovern/`, in that order of precedence. |

The store is read from `<store>/ledger/`. If `ledger.db` is there, it is read. Otherwise the `seg-*.jsonl` files are read in name order. A store holding both is a break (`store_mixed`, exit 6). Checkpoints and seals are read from the same place. Public keys are looked up under the store (see [keys-and-trust.md](keys-and-trust.md#resolving-a-public-key)).

`--run` is a filter on the report, not a partial check. A run id that no record carries exits 2 (`identifier_invalid`) and prints no report, unless the ledger itself fails: then the report is printed with `run` null, a `run_not_found` warning and the ledger's exit code. A store or user trust file that cannot be parsed works the same way: exit 2 when the ledger verifies, otherwise the report with the error on stderr. A `--trust` file that cannot be parsed always exits 2. `--no-children` without `--run` does nothing.

## What it checks

One streaming pass over the stored lines, then a cross-check against the sidecars. A break never stops the scan: every problem found is listed.

| Check | Break kind or result | Exit |
|---|---|---|
| A line parses as an envelope, with no unknown field, within 64 MiB, and is byte for byte its canonical form | `invalid_record` | 6 |
| `seq` is contiguous from 0 | `seq_gap` (missing), `seq_duplicate` | 6 |
| `prev_hash` is the previous `hash` | `prev_hash_mismatch` | 6 |
| `hash` recomputed from the six covered fields | `hash_mismatch` | 6 |
| A live payload matches `payload_digest` | `payload_mismatch` | 6 |
| A tombstone is well formed, and a later `ledger.tombstoned` or `session.purged` event names it | `tombstone_invalid`, `tombstone_without_event` | 6 |
| Genesis is valid and its `format` is supported | `genesis_invalid` (6), `store_format_unsupported` (4) | 6, 4 |
| Each checkpoint names a record that exists, with the same hash and `count = seq + 1` | `checkpoint_head_mismatch`, `checkpoint_count_mismatch`, `chain_shorter_than_checkpoint` | 6 |
| Each segment seal matches its range, head hash and anchor, and a segment file exists | `segment_head_mismatch`, `segment_anchor_mismatch`, `segment_range_mismatch`, `segment_missing`, `chain_shorter_than_seal` | 6 |
| A checkpoint or seal file can be read | `checkpoint_invalid`, `segment_invalid` (6), `store_unreadable` (4); reported with `seq` null | 6, 4 |
| Checkpoint, seal and rotation signatures | One label each, see [Results](#results) | 0, 6, 7 |
| Recording gaps | `gaps` lists the seq of each `recording-gap` record | 7 |
| A partial last line (torn tail) | `truncated_tail`; the intact prefix is still checked | 7 |
| Coverage windows open and close in turn | `coverage_window_unclosed`, `coverage_window_not_open` (shown in `warnings`) | 7 |
| Event types are registered | warning `unregistered_type` | 0 |
| `ts` never goes backwards | warning `ts_regression` | 0 |

Notes:

- Tombstones and purges are listed, never counted as breaks, when the naming event exists.
- A SQLite ledger has no torn tail: a transaction is whole or absent.
- A rewrite with recomputed hashes passes the chain checks. Only a checkpoint or seal taken earlier can see it. The break is then `checkpoint_head_mismatch`, and the report cannot name one record. `window` gives the span: the edit lies after `after_seq` (the last earlier checkpoint that still matches, or `null` for the start) and at or before `through_seq`.
- A checkpoint file that was deleted is not detected. Only an anchor held somewhere else would show it.
- A ledger with no complete record (empty, or only a partial line) is unreadable: exit 4, no report.
- Coverage: `recorder_state` lists every recorder-state record (`recorder-installed`, `-uninstalled`, `config-changed`, `privacy-mode-changed`, `retention-changed`, `export-configured`, `coverage-window-open`, `coverage-window-close`). Only the two window kinds drive `complete`.
- With the real registry, `unregistered_type` warns for any type the build does not know. The conformance vectors use `agentgovern.decision.v1`, which the registry does not list, so the CLI shows one warning per decision record when run on them. The tests inject their own registry.

## The report

`--json` prints `agentgovern.verify.v1`. The schema is `schemas/agentgovern.verify.v1.json`. The report holds seq, type, hashes, key ids and counts. It never holds a payload.

| Field | Type | Meaning |
|---|---|---|
| `schema` | `"agentgovern.verify.v1"` | Constant. |
| `ledger_id` | string or `null` | First 16 hex characters of the genesis `hash`. |
| `format` | integer or `null` | The genesis `format`. |
| `records` | integer | Complete records read. |
| `range` | `{first_seq, last_seq}` | Both `null` only if nothing was read. |
| `head_hash` | string or `null` | `hash` of the last record. |
| `verdicts` | object | See [Verdicts](#verdicts). |
| `signature_result` | enum | The headline, see [Results](#results). |
| `first_bad_seq` | integer or `null` | Lowest `seq` among breaks that have a position. A sidecar problem has none. |
| `breaks` | array | `{seq, kind, detail, window}`. `seq` is `null` for a sidecar problem. `window` is `{after_seq, through_seq}` for `checkpoint_head_mismatch`, else `null`. |
| `checkpoints` | array | One per checkpoint: `{seq, result, label, key_id, alg, attestation, trust_file, matches_chain, reason}`. |
| `segments` | array | One per seal: `{id, first_seq, last_seq, result, label, key_id, alg, attestation, trust_file, matches_chain, reason}`. |
| `rotations` | array | One per `key.rotated` record: `{seq, result, label, old_key_id, new_key_id, reason}`. |
| `gaps` | integer array | `seq` of each `recording-gap` record. |
| `tombstones` | integer array | `seq` of each tombstoned record. |
| `purges` | integer array | `seq` of each `session.purged` record. |
| `recorder_state` | array | `{seq, kind, key, config_digest}`; `key` and `config_digest` may be `null`. |
| `truncated_tail` | object or `null` | `{bytes, after_seq}` for a partial last line. |
| `warnings` | array | `{seq, kind, detail}`, ordered by `seq`. Chain warnings, unregistered types and coverage problems. |
| `run` | object or `null` | Only with `--run`: `{id, include_children, run_ids, records, first_seq, last_seq, types}`. `types` counts records by type. |
| `not_covered` | string array | Always: an action that bypasses every hook, the proxy and the credential layer is not recorded. |
| `forensic_statement` | string | See [Forensic statement](#forensic-statement). |
| `exit` | 0, 4, 6 or 7 | The process exit code. |

`checkpoints[].trust_file` names the trust file that vouched for the key. It is set only when the label is `keyed`. `matches_chain` says whether the checkpoint or seal agrees with the chain. It does not say anything about the signature.

### Verdicts

| Verdict | Values | Rule |
|---|---|---|
| `intact` | `yes`, `no` | `yes` when there is no break at all, including sidecar breaks. |
| `complete` | `yes`, `no`, `unknown` | `no` if there is a gap, a torn tail or a coverage problem. `yes` only if the chain is intact, at least one coverage window was recorded, and no problem was found. Otherwise `unknown`. It is never `yes` without ground truth. |
| `leak_free` | `not_checked` | Always. `verify-privacy` is 0.1.1. |
| `checkpoints` | `yes`, `no`, `none` | `no` if a checkpoint or seal does not match the chain or a sidecar could not be read. Otherwise `none` if there are no checkpoints, else `yes`. |

The three verdicts are never merged into "verified". A ledger with no coverage window, such as the `valid` vector, is `intact: yes` and `complete: unknown`.

## Results

Every checkpoint, segment seal and rotation record gets one label. The headline `signature_result` is the weakest of them, never the strongest. If the chain, a checkpoint or a seal does not verify (a break that exits 6), the headline is `invalid`. When the only breaks are unreadable or unsupported (exit 4), a failing result is kept and nothing positive is claimed: `unsigned`. With nothing to check it is `unsigned`.

| Result (PRD 20 §4) | Label | Produced when | Exit |
|---|---|---|---|
| `invalid` | `bad_signature` | The signature does not match the subject, a signature field is missing or altered, the algorithm is unknown, the public key does not match the `key_id`, or a rotation lacks a valid signature from either key. Also the headline for any break. | 6 |
| `untrusted key` | `untrusted_key` | The signature is valid, `attestation` is `keyed`, and no trust file accepts the key for `ledger` at signing time. Fails. | 6 |
| `key unavailable` | `key_unavailable` | The `key_id` is known and the public key is not present. | 7 |
| `unsigned` | `unsigned` | No signature, no `key_id`, no `alg`, in a store that has never signed. Valid and labelled. | 0 |
| `integrity only (self-attested)` | `self` | The signature verifies and `attestation` is `self`. Never consults the trust file. Never attribution. | 0 |
| `verified (keyed)` | `keyed` | The signature verifies, `attestation` is `keyed`, and a trust file accepts the key at signing time. | 0 |

Order, weakest first: `invalid`, `untrusted key`, `key unavailable`, `unsigned`, `integrity only (self-attested)`, `verified (keyed)`. The same text is used in every output format.

Rules worth knowing:

- A claim of `keyed` with the signature stripped is `invalid`, not `unsigned`.
- A store with a ledger key, or with any signed checkpoint or seal, must be signed: an unsigned checkpoint or seal in it is `invalid`.
- A checkpoint or seal is judged at its own time: `at` for a checkpoint, `sealed_at` for a seal.
- A key that a rotation record retired is not accepted for anything at or after `rotated_at`, whatever its trust window says. This applies to checkpoints and seals. Only a rotation record whose result is `verified (keyed)` or `integrity only (self-attested)` retires a key.
- A rotation record is judged with the trust file when any checkpoint or seal claims `keyed`, or a trust entry names its old or new key. Its old key must then be accepted at `rotated_at`, else `untrusted key`. Otherwise it is `integrity only (self-attested)`.
- Keys introduced by a valid rotation record can verify later checkpoints, even if no published file exists.
- The writer signs every checkpoint with the store's newest `ledger` key and no signer name, so what `agentgovern` writes itself is `self`. `keyed` appears only when a library caller names a signer. See [keys-and-trust.md](keys-and-trust.md#keyed-self-and-unsigned).

## Exit codes

The exit is the worst of every outcome, through `errors.resolve` ([exit-codes.md](exit-codes.md#precedence)). Nothing in `verify.py` writes a literal.

| Exit | Name | When |
|---|---|---|
| 0 | `OK` | No break, no failing signature, nothing missing. Warnings, tombstones and purges do not change it. |
| 2 | `USAGE` | Unknown `--run` id or an unparseable trust file while the ledger verifies, or a `--trust` file that is missing or cannot be parsed. No report. |
| 4 | `FAIL_CLOSED` | The store cannot be read, holds no complete record, or has a format this build does not know (`store_format_unsupported`). |
| 6 | `INTEGRITY` | Any chain, checkpoint or seal break, or a signature that is `invalid` or `untrusted key`. |
| 7 | `INCOMPLETE` | A recording gap, a torn tail, a coverage window never closed or opened, or `key unavailable`. |

Precedence: 6 over 4 over 7 over 0. A tampered ledger that also has a gap exits 6. Exit 1 is an unexpected internal error. Exit 2 and 1 end the run before any result.

The exit 4 and 2 errors above that have no report print a three-sentence error instead (what happened, what now, what next).

## Forensic statement

Every report carries `forensic_statement`. It says what the chain proves and what it does not.

- Always: the chain proves append-order integrity relative to what the verifier holds. It does not prove that an attacker with disk access did not rewrite the chain before a checkpoint was anchored outside their reach, nor that an unrecorded action did not happen.
- With no checkpoint and no seal, it adds: nothing anchors the chain, so a rewrite with recomputed hashes would not be detected.
- Otherwise it adds how many checkpoints and seals were checked, that a self-attested signature proves the file was not changed since it was signed by whoever held the key and nothing more, that a deleted checkpoint file is not detected, and that records after the last one a checkpoint or seal covers can be removed without detection.

A coverage window still open at the end of the ledger is the warning `coverage_window_open`. It does not change `complete` or the exit: the recorder may still be running.

## Output formats

Human text starts with `agentgovern verify: exit <n> (<NAME>)`, then the three verdicts, the headline, the record range, the ledger id, and the lists above. Gaps, tombstones and purges are always printed. The `not covered` and `forensic statement` lines end it.

`--plain` prints exactly these lines, in this order, with lists joined by commas:

`intact`, `complete`, `leak_free`, `checkpoints`, `signature_result`, `records`, `first_bad_seq`, `breaks` (`<seq>:<kind>`), `gaps`, `tombstones`, `purges`, `truncated_tail` (bytes), `warnings` (`<seq>:<kind>`), `exit`.

## Conformance vectors

The vectors in `schemas/vectors/` are the contract. Each directory has `ledger.jsonl` and `expected.json`. Signature vectors and `tampered-rewrite` also carry `checkpoints/`, `keys/published/` and `trust.toml` as needed. `exit` is the exit the report must give.

### Ledger vectors

| Vector | What it is | Breaks (seq, kind) | Other verdicts | Exit |
|---|---|---|---|---|
| `valid` | genesis and 11 events | none | `complete` unknown | 0 |
| `tampered-hashed-field` | `ts` edited, hash untouched | `[4, hash_mismatch]` | warning `[4, ts_regression]` | 6 |
| `tampered-payload` | payload edited, digest and hash untouched | `[5, payload_mismatch]` | none | 6 |
| `tampered-rewrite` | record 5 edited and every later hash recomputed | `[7, checkpoint_head_mismatch]`, `[11, checkpoint_head_mismatch]`, both with window `after_seq` 3 | `signature_result` invalid; first bad 7 | 6 |
| `reordered` | records 3 and 4 swapped | `[3, prev_hash_mismatch]`, `[3, seq_duplicate]`, `[4, prev_hash_mismatch]`, `[4, seq_gap]`, `[5, prev_hash_mismatch]`, `[5, seq_gap]` | warning `[3, ts_regression]`; first bad 3 | 6 |
| `deleted-middle` | record 5 removed | `[6, prev_hash_mismatch]`, `[6, seq_gap]` | first bad 6 | 6 |
| `truncated-vs-checkpoint` | chain ends at seq 8, a checkpoint names seq 11 | `[11, chain_shorter_than_checkpoint]` | `signature_result` invalid; first bad 11 | 6 |
| `tombstoned` | payload of 4 nulled, named by a later event | none | tombstones `[4]` | 0 |
| `tombstone-forged` | tombstone on 4, no naming event | `[4, tombstone_without_event]` | tombstones `[4]` | 6 |
| `purged` | a `session.purged` names two tombstoned records | none | tombstones `[3, 4]`, purges `[12]` | 0 |
| `gap` | a `recording-gap` record | none | gaps `[6]`, `complete` no | 7 |
| `torn-tail` | last line cut mid-record | none | `truncated_tail` 33 bytes, `complete` no, `signature_result` unsigned | 7 |
| `unknown-format` | genesis `{"format": 2}` | `[0, store_format_unsupported]` | first bad 0 | 4 |
| `unregistered-type` | a type the registry does not know | none | warning `[7, unregistered_type]` | 0 |
| `valid-checkpointed` | 2500 records of a registered type, checkpoints at 999 and 1999 | none | `signature_result` unsigned | 0 |

### Signature vectors

Each has a checkpoint `cp-000000000011.json` (and `cp-000000000004.json` where two are shown). "Per item" is the result of that file or record.

| Vector | What it is | Per item | Headline | Exit |
|---|---|---|---|---|
| `checkpoint` | signed by a trusted, published key | checkpoint 11: `verified (keyed)` | `verified (keyed)` | 0 |
| `self-attested` | `attestation` self, no trust store involved | checkpoint 11: `integrity only (self-attested)` | `integrity only (self-attested)` | 0 |
| `unsigned` | no signature | checkpoint 11: `unsigned` | `unsigned` | 0 |
| `bad-signature` | the signed subject was changed | checkpoint 11: `invalid` | `invalid` | 6 |
| `untrusted-key` | valid signature, key not in `trust.toml` | checkpoint 11: `untrusted key` | `untrusted key` | 6 |
| `key-unavailable` | `key_id` known, public key absent | checkpoint 11: `key unavailable` | `key unavailable` | 7 |
| `revoked` | `revoked_at` falls between the two checkpoints | checkpoint 4: `verified (keyed)`; checkpoint 11: `untrusted key` | `untrusted key` | 6 |
| `rotation` | rotation signed by both keys; old key before it, new key after | rotation at 6, checkpoints 4 and 11: all `verified (keyed)` | `verified (keyed)` | 0 |
| `rotation-bad-signature` | the rotation lacks a valid signature from the new key | rotation at 6: `invalid`; checkpoint 11: `verified (keyed)` | `invalid` | 6 |
| `rotation-superseded` | the retired key signed a checkpoint made after `rotated_at` | rotation at 6: `verified (keyed)`; checkpoint 11: `untrusted key` | `untrusted key` | 6 |

Both sinks must give the same verdict for every ledger vector.

## Differs from the design

[design/ledger.md](../design/ledger.md) is background. Where the code departs from it, this page follows the code.

| Topic | Design | Code |
|---|---|---|
| Command line | `verify [--run] [--trust] [--json]` | Also `--no-children`, `--plain` and `--home` |
| Report fields | The sketch in §13.3 | Adds `head_hash`, `verdicts.checkpoints`, `segments`, `rotations`, `exit`; checkpoint entries add `label`, `matches_chain`, `reason` |
| Coverage problems | `complete` is `no` only for gaps, a torn tail or broken windows | The same, and the problem is also listed in `warnings` and gives exit 7 |
| Rotation of an untrusted old key | A rotation whose old key is not the trusted key is rejected | Nothing is rejected at write time. The record is labelled `untrusted key` when verified |
| Forensic statement | One text | Two variants: with and without anchors |
| `--run` | A filter on the report | The same. An unknown id exits 2 and prints no report while the ledger verifies |
| Sidecar breaks | Not stated | A checkpoint or seal that cannot be read is a break with `seq` null, and does not count towards `first_bad_seq` |
