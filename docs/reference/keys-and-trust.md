# Keys and trust

> **BLUF:** `agentgovern` signs ledger checkpoints and segment seals with an Ed25519 key that `init` creates in `secrets/`. What it writes itself is labelled `self`: it proves the chain was not edited since signing, and nothing about who wrote it. A signature is labelled `keyed` only if a `trust.toml` lists the key. An unknown key fails closed. This page is checked against `src/agentgovern/record/sign/`, `install.py` and `layout.py`, not against the design. Where they differ, see [Differs from the design](#differs-from-the-design).

Scope: keys, signing, trust files, rotation. How `verify` reports the results is in [verify.md](verify.md#results). The shape of checkpoints and seals is in [ledger-format.md](ledger-format.md). Background and reasons: [design/ledger.md](../design/ledger.md) §11. There is no `key` command in 0.1.0: rotation and trust files are a library call and a hand-edited file. The one command that makes a key is `agentgovern policy sign --new-key`, which makes a `policy` key.

## Keys

One key, one purpose. A key never signs for another purpose.

| Purpose | Built in 0.1.0 |
|---|---|
| `ledger` | Yes. Signs checkpoints, segment seals and the rotation of its own key. |
| `executor`, `layer`, `webhook`, `pack`, `attestation`, `release` | Type level only: the purpose is accepted, enforced and keyed in the trust file. Later milestones use them. |
| `policy` | Added in 0.1.0-M4 for signed policy (4.11, DE-85). Signs `policy.sig.toml`. Reviewer keys are trusted only from the user overlay or a pin. See [Policy keys](#policy-keys) and [policy signing](policy-signing.md). |

The only algorithm is `ed25519`. Other values are reserved and refused (`bad_signature`).

### key_id

`key_id` is the lowercase hex `sha256` of the raw 32-byte public key: 64 hex characters. It matches `[a-zA-Z0-9_-]+`, so it is safe in a path. A key whose id does not match its public key is refused on load.

### Storage

Both files are in `<store>/secrets/` (the directory is `0700`). Neither is ever overwritten.

| File | Holds | Mode |
|---|---|---|
| `key-<key_id>.pem` | The private key, PKCS8 PEM, no passphrase | `0600` |
| `key-<key_id>.json` | The public record: `{key_id, alg, purpose, created_at, public_key}`, plus `purpose_sig` | `0600` |
| `key-<key_id>.pending` | Only while a rotation is unfinished (see [Rotation](#rotation)) | `0600` |

`purpose_sig` is the key's own signature over its `key_id`, `purpose` and `created_at`, under the domain `agentgovern.key.purpose.v1`. An edited purpose or creation time makes the record unreadable. It is not part of the published record or of `key_id`.

`public_key` is unpadded base64url of the raw key. Only the canonical text form of base64url is accepted, for keys and signatures. `created_at` is `YYYY-MM-DDTHH:MM:SS.ffffffZ`. The private key is never written to the ledger, config, telemetry or a log, and a signer object cannot be printed, copied or pickled.

Loading a private key is refused (`signing_key_missing`, exit 4) if `secrets/` is not mode `0700` or is a link, if the file is missing, a link, not a plain file or not mode `0600`, if either is owned by another user, or if the file is not an Ed25519 key or does not match its `key_id`.

A key that exists but cannot be used never falls back to unsigned checkpoints or to an older key. A key whose record is missing or unreadable (its purpose is then unknown) stops all signing that picks the newest key: restore it from a backup, or move its files out of `secrets/`. `doctor` reports it under `keys.ledger`, and `init` does not make another key while it is there. With no `ledger` key at all, checkpoints are written unsigned.

The OS keychain is not built. It would sit behind the `Signer` protocol.

### Creating the key

`agentgovern init` creates one `ledger` key if the store has none. It asks for consent like every other `init` write, and prints that it will create the key without printing it. The key is created without a signer name, so what it signs is `self`.

`uninstall` never removes a key. Only the files listed in the install manifest are removed, and the key files are not in it. `secrets/` stays behind.

### Policy keys

A `policy` key is a reviewer's key for signed policy. It is made by `agentgovern policy sign --new-key`, which creates the key in `secrets/`, signs the policy with it and prints a `[[key]]` trust stanza with `purpose = "policy"`. The command never edits a trust file and never prints key material. `init` does not make a `policy` key.

Policy keys differ from `ledger` keys in three ways:

- **Trust.** A `policy` key counts only when `$AGENTGOVERN_HOME/trust.toml` (the user overlay) or a pin lists it for the `policy` purpose. The repo `<store>/trust.toml` is never read for policy, because an agent can write it.
- **Time.** A policy signature is judged at load time, not at `signed_at`. A key revoked or expired since it signed stops counting.
- **Names.** Two reviewers are distinct when their trust entries have distinct `signer` names, not when their key ids differ.

The signing input is in [Subjects](#subjects). Everything else is in [policy signing](policy-signing.md).

### Publishing

A published key is the public record, written as JSON to `<store>/keys/published/<key_id>.pub` (`0600`, directory private). It is never overwritten and never deleted, so old signatures stay verifiable. Writing the same record again does nothing. Writing a different record for an existing `key_id` is refused (`init_conflict`).

Publishing happens at rotation. `init` does not publish, and neither does `policy sign`. Until then the verifier on the same machine finds the public key in the key's own `.json` file. A reviewer on another machine needs their public record in `keys/published/` of the store that loads the policy.

### Resolving a public key

To verify a signature, `verify` turns a `key_id` into a public key by looking in this order:

1. `keys/published/<key_id>.pub`.
2. `secrets/key-<key_id>.json` (public half only; no private file is opened).
3. Keys introduced by valid rotation records earlier in the ledger.

A `key_id` that is not a safe identifier is never turned into a path. If nothing is found, the result is `key unavailable` (exit 7), not `invalid`. A published file that is there but unusable gives `invalid`. To verify on another machine, copy `keys/published/` with the ledger.

## Signing

### Signing input

Every signature covers:

```
domain || 0x0A || canonical_bytes(subject)
```

`domain` is `agentgovern.sign.<purpose>.v1`, for example `agentgovern.sign.ledger.v1`. `canonical_bytes` is the same canonical encoding the ledger uses. The signature is stored as unpadded base64url in `sig`.

Domain separation: a signer refuses to sign any input that does not start with its own purpose's domain, or with the rotation domain. A `ledger` signature cannot verify as any other purpose.

### Subjects

| Artifact | Signed subject |
|---|---|
| Checkpoint | `{seq, head_hash, count, at, key_id, alg, attestation}` |
| Segment seal | `{id, first_seq, last_seq, head_hash, anchor_prev, sealed_at, key_id, alg, attestation}` |
| Key rotation | `{purpose, old_key_id, new_key_id, new_public_key, alg, rotated_at}` under `agentgovern.sign.rotation.v1` |
| Policy signature | `{format, kind, content, key_id, alg, signed_at}` under `agentgovern.sign.policy.v1`, one per reviewer, in `policy.sig.toml` |

`key_id`, `alg` and `attestation` are inside the signed subject, so the label cannot be edited without breaking the signature. `sig` is added next to them in the checkpoint or seal file.

The signer is the store's newest `ledger` key (by `created_at`).

### Keyed, self and unsigned

| Label | Meaning | Needs the trust file |
|---|---|---|
| `self` | This installation made the key and nobody vouches for it. Proves the chain was not edited since signing. Never read as attribution. | No. Never consulted. |
| `keyed` | The key is listed in a trust file under a signer name, so the signature can be attributed. | Yes. Always checked again by the verifier. |
| `unsigned` | The artifact has no signature, no `key_id`, no `alg`. Valid, and labelled, only in a store that has never signed. | No |

A store with a `ledger` key or any signed checkpoint or seal must be signed: there an unsigned one is `invalid` (`bad_signature`).

A `self` result never consults the trust file, so revocation does not apply to it: a signature made with a revoked key and labelled `self` still reads `integrity only (self-attested)`. It never claims who signed. To make revocation count, require `keyed` results (design §11.4).

The label is decided at signing time by whether the signer was configured with a name. The verifier does not trust the label: it repeats the decision from the trust file. A `keyed` claim that the trust file does not support is `untrusted key`, which fails (exit 6). The writer opens the ledger with no signer name, so every checkpoint and seal that `agentgovern` writes itself is `self`. `keyed` is produced only by a library caller that passes a signer name.

All results, with their text and exits, are in [verify.md](verify.md#results).

## The trust file

A trust file lists the keys a verifier accepts. Without one, a `keyed` claim is always `untrusted key`.

### Locations

| File | Path | Role |
|---|---|---|
| Repo | `<store>/trust.toml` | Committed with the store. |
| User overlay | `$AGENTGOVERN_HOME/trust.toml`, else `~/.agentgovern/trust.toml` | Per user. |
| Pin | `agentgovern verify --trust <file>` | Replaces both. The only file read. |

Rules:

- The overlay only adds entries. It cannot remove or narrow a repo entry. Because entries add up, an overlay entry can accept a key for longer than the repo entry does, for example past the repo's `not_after`.
- A revocation in either file wins.
- A pinned file must exist. A missing repo file or overlay is an empty list.
- If the repo and the overlay are the same path, it is read once.
- A file that cannot be read as UTF-8, is not valid TOML, or breaks a rule below is an error (`config_invalid`, exit 2). It is never an empty store.
- The report names the file that vouched for each key (`trust_file`).

For policy signatures the table above differs: only the user overlay and a pin are read, and only `policy verify` takes a pin. The repo file is never proof of a reviewer. See [policy signing](policy-signing.md#reviewers-keys-and-trust).

A committed trust file in a cloned repo is input from whoever wrote the repo. It can introduce a key that signs a forged ledger. Read `trust_file` in the report, or pin a file you chose with `--trust`. Self-attested results do not depend on the trust file.

### Format

Only `[[key]]` tables are allowed. Unknown fields are refused.

```toml
[[key]]
key_id     = "e86e357325f06933aec0ff9bc592d1b0e78ea4fc3d7902fce2c1b4a765f28cb0"
purpose    = "ledger"
signer     = "release-bot"
not_before = "2025-12-01T00:00:00.000000Z"
not_after  = "2027-01-01T00:00:00.000000Z"   # optional
revoked_at = "2026-09-01T00:00:00.000000Z"   # optional
```

| Field | Required | Rule |
|---|---|---|
| `key_id` | yes | A safe identifier: the 64 hex characters in the name of `secrets/key-<id>.json`, or `key_id` in a report. |
| `purpose` | yes | One of the purposes in the [Keys](#keys) table. |
| `signer` | yes | A non-blank name. This is who the signature is attributed to. |
| `not_before` | yes | UTC time. |
| `not_after` | no | UTC time, not before `not_before`. |
| `revoked_at` | no | UTC time. |

Times are `YYYY-MM-DDTHH:MM:SS.ffffffZ` text or a TOML offset date-time. A bare date or a date-time without an offset is refused.

### Validity and revocation

`accepts(key_id, purpose, at)` is true only if an entry has that key and purpose, `at` is inside its window, and no entry for that key in either file has a `revoked_at` at or before `at`.

- `not_before` and `not_after` are both inclusive.
- Revocation is by time. An artifact signed at or after `revoked_at` fails. One signed before it still verifies. The `revoked` vector tests this.
- If several files revoke the same key, the earliest `revoked_at` counts.
- An unknown key, a purpose the key is not listed under, or a time that cannot be read is not accepted.
- `at` is the checkpoint's `at`, the seal's `sealed_at`, or the rotation's `rotated_at`.

## Rotation

Rotation replaces a key. It is a library call (`rotate_key`) in 0.1.0. It does this, in order:

1. Opens the old key (the newest of the purpose, or the one named). With none, it fails with `signing_key_missing` before anything is created.
2. Creates the new key, marked pending. A pending key left by an earlier attempt is used instead.
3. Publishes both public keys.
4. Appends one `agentgovern.key.rotated.v1` record with `ctx: null`. Only `rotate_key` writes this type; a caller's append is refused (`event_type_reserved`).
5. Removes the pending mark.

No key is deleted. A pending key does not sign and cannot be retired, so if the append fails the old key goes on signing. Run rotation again to finish. If the process dies between steps 4 and 5, the old key goes on signing until the rerun, which appends the same link a second time.

### The record

```
payload = { purpose, old_key_id, new_key_id, new_public_key, alg, rotated_at, sig_old, sig_new }
```

`sig_old` and `sig_new` cover the same bytes: the first six fields, under `agentgovern.sign.rotation.v1`. The old key introduces the new one, and the new key has accepted the role. Both must verify, or the record is `invalid`.

A record is also `invalid` if a field is missing or of the wrong type, `alg` is not `ed25519`, `purpose` is unknown, `rotated_at` is not a UTC time, the two key ids are equal or unsafe, or `new_public_key` is not the key named by `new_key_id`. If the old public key cannot be found, it is `key unavailable`.

### After a rotation

- New checkpoints are signed by the new key (it is the newest `ledger` key). A ledger that is already open must be reopened, or use the signer the rotation returns.
- Rotation does not edit `trust.toml`. To make the new key `keyed`, list it. List the old key too, with a window that covers `rotated_at`: in a keyed ledger, or when the trust file names the old or new key, the rotation record itself is judged with the trust file, and the old key must be accepted at `rotated_at`.
- The old key stops being accepted for any checkpoint or seal made at or after `rotated_at`, whatever its window says. Before `rotated_at` it still verifies. The `rotation` and `rotation-superseded` vectors test this.
- A verifier that holds only the first key can walk the rotation records to later keys, because each record carries the next public key. `verify` does this for keys that it cannot find elsewhere.
- The library's chain walk (`verify_rotation_chain`) refuses a change of purpose, a `rotated_at` that does not increase, and a key that comes back. An exact repeat of the last link is accepted.

### Lost keys

Evidence signed by a lost private key stays verifiable if its public key is present (published or in the sidecar). If only the `key_id` is known, the result is `key unavailable`, not `invalid`. Do not delete `keys/published/` or the `.json` sidecars. Rotation needs the old private key: it cannot rotate away from a lost key. `[CONFIRM]` the key-loss runbook: PRD 20 §5 lists it as open, and no code covers it.

## Differs from the design

[design/ledger.md](../design/ledger.md) is background. Where the code departs from it, this page follows the code.

| Topic | Design | Code |
|---|---|---|
| Publishing | The public half is written to `keys/published/` | Only rotation publishes. `init` does not; the verifier falls back to `secrets/key-<id>.json` |
| `keyed` signing | Decided by whether the signer is configured as a named signer | No code path sets a signer name. The writer always signs `self` |
| Rotation of an untrusted old key | Rejected | Not rejected when written. Labelled `untrusted key` when verified |
| Trust entries | `{key_id, purpose, signer, not_before, not_after, revoked_at?}` | Same fields. Unknown fields are refused, `signer` must not be blank, `not_after` must not precede `not_before` |
| Rotation record judged by the trust file | The old key must be trusted at `rotated_at` | The same. In the CLI a trust store is always supplied, so the record is never `self` there |
| Retired key | Accepted for checkpoints made before `rotated_at` | The same, and refused at or after it. Applies to checkpoints and seals |
| Algorithms | `ed25519`; SSHSIG and HMAC reserved | Only `ed25519` |
| Keychain | File only in 0.1.0 | The same |
