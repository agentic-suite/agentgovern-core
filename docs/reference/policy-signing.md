# Policy signing

Policy files load only when enough trusted reviewers have signed them. Source: `src/agentgovern/decide/signing/` (`format.py`, `sign.py`, `verify.py`, `history.py`, `commands.py`) and `src/agentgovern/decide/policy/load.py`. Design: [design/decision-controls.md](../design/decision-controls.md) §5. Requirements: DE-85, G40 (unsigned policy never loads), D-74 (single-signer posture). PRD 06 §6a: signed policy is verified before what it covers is loaded.

> **BLUF:** the engine checks `policy.sig.toml` against the bytes of the policy files before it parses any of them. With too few valid signatures from trusted reviewers, the policy is refused. A running process keeps deciding with the last policy it accepted; with none, every call is denied `policy_unavailable`. A signature records who signed these bytes. It is not a barrier against an agent that runs as the same user and can run `agentgovern policy sign`. See [What a signature does not prove](#what-a-signature-does-not-prove).

## What is signed

The signature covers the policy files as one unit: `policy.toml`, `tools.toml` and every top-level `*.cedar` file in the policy root. It does not cover other files in the root (the loader ignores them), the shipped gate or the schema. A signature therefore survives an agentgovern upgrade, and the gate is covered by the release signature instead.

Adding, removing or changing any covered file, even a comment, changes the content and invalidates every signature. The shipped presets, used when the store has no policy files, need no signature (see [Which loads need a signature](#which-loads-need-a-signature)).

## `policy.sig.toml`

The signature file sits in the policy root, beside the files it covers.

```toml
format  = "agentgovern.policy-sig.v1"
content = "sha256:22e876e0cf690fe906e72b9c904c6d496dfc54c6ffaa4b21f9f1b5eee7bda74a"

[[signature]]
key_id    = "a3b39442ab0e0ab42e31216d22b04ce1d5262868bb1194830cb8080c3ba93e14"
alg       = "ed25519"
signed_at = "2026-12-11T00:11:23.006239Z"
sig       = "XfnuVwzKlmWgc1MwZ-6vkQE87aW_ihjiBxkrrp2isSC199IJv6I1JOZENZ-OlA6WT-I1rhNhG5xVe6r_1OgyAw"
```

(Throwaway key from a scratch store.)

- `content` is the digest of the canonical form of `{"kind": "policy", "files": [[name, sha256], ...]}` over the covered files, sorted by name.
- Each `[[signature]]` signs `{format, kind, content, key_id, alg, signed_at}` under the domain `agentgovern.sign.policy.v1`. `signed_at` is inside the signed subject, so it cannot be changed afterwards.
- `sig` is unpadded base64url. The only `alg` is `ed25519`.
- The file is TOML, read strictly. An unknown key, a value that is not text, a file that is not UTF-8 or is nested too deeply, makes the policy unsigned (`policy_unsigned`, also `policy_invalid`).
- The file is not part of the policy hash and is not an "extra" of the root. A link or a folder with that name is no signature: it is not followed.
- The kind is part of the signed subject. A later loader (rosters, stop and trigger config) can sign another kind with the same code (`verify_signed`).

## Reviewers, keys and trust

A reviewer is a person with a `policy` key. A key has one purpose; a `policy` key signs only policy. See [keys and trust](keys-and-trust.md).

Create a key with `agentgovern policy sign --new-key` (below). The private key stays in `<store>/secrets/` and is never printed.

A signature counts only when the key is trusted for the `policy` purpose. The trust comes from one of these, and only these:

| Source | Role |
|---|---|
| `$AGENTGOVERN_HOME/trust.toml`, else `~/.agentgovern/trust.toml` | The user overlay. The only trust file the loader reads. |
| `agentgovern policy verify --trust FILE` | A pin. It replaces the overlay for that command. The loader never takes a pin. |

The repo trust file, `<store>/trust.toml`, is **never** proof of a reviewer. A cloned repo and an agent can write it, so a key listed only there is `trust_untrusted_key` (`test_the_repo_trust_file_is_never_proof_of_a_reviewer`). When the store and the overlay are the same folder, as they are when `AGENTGOVERN_HOME` is the store, that one file is the overlay.

A trust entry for a policy key:

```toml
[[key]]
key_id     = "a3b39442ab0e0ab42e31216d22b04ce1d5262868bb1194830cb8080c3ba93e14"
purpose    = "policy"
signer     = "alice"
not_before = "2026-12-01T00:00:00.000000Z"
```

- **Distinct reviewers are distinct `signer` names.** Two keys under one `signer` count once (`test_the_same_signer_name_on_two_keys_counts_once`). Two keys under two names count twice. The same `key_id` listed twice in the signature file counts once.
- **A signature is judged at load time.** A key revoked or expired after it signed stops counting. A key whose `not_before` is still in the future is untrusted (`test_a_key_revoked_before_load_time_stops_working`, `test_a_key_not_yet_valid_at_load_time_is_untrusted`).
- A key trusted for another purpose, such as `release`, is untrusted for `policy`.
- A trust file that cannot be read trusts nothing, and the policy is refused.

### Where the public key is found

The verifier looks the key up as it does for the ledger: `<store>/keys/published/<key_id>.pub`, then the key's own `<store>/secrets/key-<key_id>.json`. Nothing publishes a policy key automatically. A reviewer who signs on another machine must have their public record in `keys/published/` of the store that loads the policy; until then the result is `signing_key_missing`. The key found must be the key named: `key_id` is the hash of the public key.

### How many reviewers

`[policy.signing] required_signers` is the count, default 2. See [configuration](configuration.md#policy).

| `required_signers` | Label |
|---|---|
| 1 | `single-signer` |
| 2 or more | `signed` |

Signed policy reads this number **only** from the defaults, the user config (`$AGENTGOVERN_HOME/config.toml`, else `~/.agentgovern/config.toml`) and the environment (`AGENTGOVERN_POLICY__SIGNING__REQUIRED_SIGNERS`). The project layer, which comes from a cloned repo, cannot lower it (`test_a_project_config_never_lowers_the_reviewer_count`). The system layer and command-line flags are not read either; no test covers those two. A user config that cannot be read refuses the policy with `policy_invalid`, and the event reports the default count of 2.

The number is the same whatever the posture: no preset sets it. The label is carried in the `policy-verified` event, in the `review` field of `policy-changed`, and in the output of `check`, `explain` and `policy verify`. It is not a field of the Decision (there is no `decision.v2`).

## Verification order

The loader reads each policy file's bytes once, checks them, and only then parses those same bytes. No file is decoded or parsed before the check passes (`test_no_policy_file_is_decoded_or_parsed_before_the_check_passes`, `test_the_checked_bytes_are_the_parsed_bytes`).

1. Compute `content` from the bytes.
2. Read and parse `policy.sig.toml`. Missing, empty of signatures, or unreadable: `policy_unsigned`.
3. `format` must be `agentgovern.policy-sig.v1`; otherwise `policy_invalid`.
4. The file's `content` must equal the computed digest; otherwise `policy_signature_invalid` (the files changed after signing).
5. For each signature (a repeated `key_id` counts once):
   - `alg` must be `ed25519` and `key_id` a safe identifier, else `policy_invalid`;
   - the public key must be found (`signing_key_missing`) and be the key named (`policy_signature_invalid`);
   - `signed_at` must be a UTC time (`policy_invalid`);
   - the signature must verify under the `policy` purpose (`policy_signature_invalid`);
   - the key must be trusted for `policy` now, by the overlay (`trust_untrusted_key`).
6. Count the distinct trusted `signer` names. Fewer than `required_signers` is `policy_under_signed`.

Every failure stops the load. The first failure's code is the one reported. A later good signature does not rescue an earlier bad one (`test_a_later_good_signature_does_not_rescue_an_earlier_bad_one`), and a file-level failure comes before a signature failure.

| Code | Exit | Meaning |
|---|---|---|
| `policy_unsigned` | 4 | No signature file, or it holds no signature or cannot be read. |
| `policy_invalid` | 2 | Wrong `format`, `alg`, key id or `signed_at`; or the reviewer count cannot be read. |
| `policy_signature_invalid` | 6 | A signature does not verify, or the files changed after signing. |
| `signing_key_missing` | 4 | The public key that signed cannot be found; or `policy sign` has no key. |
| `trust_untrusted_key` | 6 | A valid signature from a key the overlay or pin does not trust for `policy`. |
| `policy_under_signed` | 4 | Fewer distinct trusted reviewers than `required_signers`. |

These codes appear in `policy verify`, `check`, `explain` and the `policy-refused` event. The runtime deny reason is always `policy_unavailable`: the set of failure codes an agent can see is closed (see [refusals](refusals.md)).

## Which loads need a signature

| Case | What happens |
|---|---|
| The store has no policy files and never held signed policy | The shipped posture preset applies, unsigned. |
| Policy files exist and enough reviewers signed them | They load. `policy-verified` is written beside `policy-loaded`. |
| Policy files exist and the check fails | **Refused.** See [On refusal](#on-refusal). |
| Policy files were signed, then fail to load (a syntax error) | Not a refusal. It is a load failure: every call is denied `policy_unavailable`, with a `policy-load-failed` event. A signed but malformed policy never keeps an older one. |
| A store that has held signed policy now has no policy files | **Refused.** The preset is not applied in its place. Deleting the files is not a way round signing. |
| `check`, `posture diff`, golden replay, `policy init`, `explain` | They judge content only and never refuse. |

A store "has held signed policy" when a signed policy loaded in this process, or when its ledger holds a `policy-verified` record. Only the ledger is read for this, never a file or folder in the store, which an agent can write. A store with no ledger has no history. A ledger that is there and cannot be read fails closed: no policy is loaded (`tests/decide/test_signing_history.py`).

## On refusal

- A process that already holds a good policy **keeps it** and goes on deciding with it. The refused files are not loaded.
- A process with none held, such as the first load or a restart, denies every call `policy_unavailable`. The last good policy lives in memory only. After a restart with a refused policy there is no policy to fall back to.
- The loader queues one `policy-refused` event per distinct refused attempt, however often it reads the files. It does not queue `policy-loaded`.

```
agentgovern refused this action (policy_unavailable). No valid policy is loaded, so every action is refused. Ask the owner to fix the policy; agentgovern check names the problem. retryable=false
```

The `policy-refused` event ([events](events.md)) holds `root_kind`, `attempted`, `in_force`, `required_signers` and `errors`. A real one, from a store whose signature file was removed:

```json
{
 "attempted": {"hash": "sha256:c7f75a9ea3e7301987b2220c93a3ed83c080c59d30d239e66d6e6441164f8a2a", "version": "unverified"},
 "errors": [{"code": "policy_unsigned", "column": null, "file": "policy.sig.toml", "line": null,
             "message": "policy.sig.toml is missing, so the policy is not signed"}],
 "in_force": null,
 "required_signers": 1,
 "root_kind": "store"
}
```

- `attempted.version` is `"unverified"` and `attempted.hash` is the content digest: nothing is parsed before the check, so no version is known. For a store that held signed policy and now has no files, `attempted` is the preset's version and hash instead.
- `in_force` is the `{version, hash}` of the policy kept, or `null` when none is held.

A signed load writes `policy-verified`, with the label and who signed:

```json
{"content": "sha256:6d58...cfdec", "label": "single-signer", "policy": {"hash": "sha256:5277...6db5", "version": "demo-shadow-1"},
 "required_signers": 1, "signers": [{"key_id": "6f79...3a29", "signer": "alice"}]}
```

(Hashes shortened.) `policy-changed` then has `reviewed: true` and `review` set to the label. An unsigned load of changed policy keeps `reviewed: false`, `review: "unsigned"`.

## Commands

### `policy sign`

```
agentgovern policy sign [--policy PATH] [--key KEY_ID] [--new-key] [--dry-run] [--home PATH]
```

Signs the policy files as they are now and writes `policy.sig.toml`.

- It loads the policy first. A policy that does not load is refused (exit 2): a signature for a deny-all helps nobody. A root with no policy files has nothing to sign (exit 2).
- `--key KEY_ID` signs with that `policy` key. Without it, it uses the newest `policy` key. With no policy key at all, it exits 4 and says to use `--new-key`.
- `--new-key` creates a `policy` key, signs with it, and prints the public trust stanza. It never edits a trust file: add the stanza to `$AGENTGOVERN_HOME/trust.toml` yourself and set `signer` to the reviewer's name. `--key` and `--new-key` together exit 2.
- It replaces its own entry (same `key_id`), keeps other reviewers' current entries, and drops entries signed before the files changed. It prints each one it dropped, including its own old entry.
- An existing `policy.sig.toml` that cannot be read, has another `format`, or is a link or a folder is left alone and the command exits 2: replacing it could drop a reviewer's only signature.
- `--dry-run` prints what would be written and writes nothing. With `--new-key` it makes no key.
- The file is written to a temporary name and renamed, so a reader sees the old file or the new one. No key material is printed.

A real run, with throwaway keys in a scratch store (the trust file path is shortened):

```
$ agentgovern policy sign --new-key
created the policy signing key a3b39442ab0e0ab42e31216d22b04ce1d5262868bb1194830cb8080c3ba93e14
To trust it, add this to /tmp/scratch/home/trust.toml and set signer to the reviewer's name (agentgovern never edits a trust file):
[[key]]
key_id     = "a3b39442ab0e0ab42e31216d22b04ce1d5262868bb1194830cb8080c3ba93e14"
purpose    = "policy"
signer     = "<the reviewer's name>"
not_before = "2026-12-11T00:11:06.469037Z"

signed sha256:c39044f5e2be4cf15b40012b1ef9d08313cff5e29859db397b0966a14306947f with a3b39442ab0e0ab42e31216d22b04ce1d5262868bb1194830cb8080c3ba93e14
wrote ../policy/policy.sig.toml
Run agentgovern policy verify to see whether enough reviewers have signed.
```

A second reviewer signs the same files. Their run keeps the first signature:

```
kept the current signature by a3b39442ab0e0ab42e31216d22b04ce1d5262868bb1194830cb8080c3ba93e14
```

After a change to a covered file, signing again drops what is stale:

```
signed sha256:22e876e0cf690fe906e72b9c904c6d496dfc54c6ffaa4b21f9f1b5eee7bda74a with a3b39442ab0e0ab42e31216d22b04ce1d5262868bb1194830cb8080c3ba93e14
wrote ../policy/policy.sig.toml
dropped the signature by a3b39442ab0e0ab42e31216d22b04ce1d5262868bb1194830cb8080c3ba93e14: it signed files that have since changed
dropped the signature by 22703bf05c2d9b9012e6eb7bcba87d106f3d85ec0571cca58cd3cc196e63c3ae: it signed files that have since changed
```

The other reviewer must now sign the new content.

| Exit | When |
|---|---|
| 0 | Signed, or `--dry-run`. |
| 2 | Content that does not load, no policy files, an unreadable signature file, or `--key` with `--new-key`. |
| 4 | No policy key, or the named key is missing or is not a `policy` key. |

`init` and `policy init` never sign. After `agentgovern init --posture` or `policy init` writes policy files, the store denies every call until the owner runs `policy sign` and enough reviewers have signed.

### `policy verify`

```
agentgovern policy verify [--policy PATH] [--trust FILE] [--json] [--home PATH]
```

Runs the load-time check without loading the result into an engine. It prints the content digest, the required count and one line per signature.

```
$ agentgovern policy verify
policy root: ../policy
content: sha256:c39044f5e2be4cf15b40012b1ef9d08313cff5e29859db397b0966a14306947f
required signers: 2
signatures:
  alice  a3b39442ab0e0ab42e31216d22b04ce1d5262868bb1194830cb8080c3ba93e14  valid
  bob  22703bf05c2d9b9012e6eb7bcba87d106f3d85ec0571cca58cd3cc196e63c3ae  valid
result: signed
A signature proves these keys signed these bytes. It does not prove two different people signed, and a single key on the account an agent runs as does not stop that agent from signing.
It does not cover the shipped gate or the schema.
```

`result` is one of `signed`, `single-signer`, `under-signed`, `unsigned` or `invalid`. A failed check adds `reason: <code>: <message>`. A signature line's status is `valid`, `duplicate` (a repeated key id, counted once) or the code it failed with. With the file changed after signing:

```
result: invalid
reason: policy_signature_invalid: the policy files changed after they were signed: the signed content digest does not match
```

| Exit | Result |
|---|---|
| 0 | `signed` or `single-signer` |
| 4 | `unsigned`, `under-signed`, or a missing key |
| 6 | An invalid or untrusted signature, or changed files |
| 2 | A signature file of another format, or a `--trust` file that cannot be read |

`--json` prints one `agentgovern.policy-verify.v1` document (no schema file): `root`, `content`, `required_signers`, `result`, `exit`, `reason` (`null` or `{code, message}`), `signatures` (`signer`, `key_id`, `status`, `detail`), `files` (`path`, `sha256`) and `does_not_prove`.

`--trust FILE` is a pin. It is the only trust file read, so a reviewer can verify against their own anchor. The file must exist. A root with no policy files reports `unsigned` with `policy_unsigned`: there is nothing signed there, and the preset applies.

### `check` and `explain`

Both report the same state on one line and do not gate on it. `check` prints `signature: <state> (<why>)` as a note and still exits 0 for an unsigned policy. `explain` prints `signature: <state>` and has a `signature` field in its document. The state is `signed`, `single-signer`, `unsigned` or `unchecked`. `unchecked` means it could not be worked out, or there are no policy files. It never means fine. An under-signed or invalid policy shows as `unsigned`, because the loader refuses it.

```
../policy: note: signature: single-signer (1 of 1 required: alice)
../policy: note: signature: unsigned (policy_under_signed: 1 distinct trusted reviewer(s) signed (alice) where 2 are required; the loader refuses this policy)
```

## What signing unlocks in 0.1.0-M4

Loading only. A valid signature is what lets policy files load. It does not unlock anything else:

- `[gate] waive` is still refused.
- A tool declaration that lowers risk is still refused with `declaration_unsigned` (D-84).
- `[vocabulary.risk]` lowering is not wired to signing.

Rosters (M6) and stop and trigger config (0.1.1) have no loaders yet. They can sign another `kind` with `verify_signed` later.

## What a signature does not prove

- A signature proves that these keys signed these bytes. `single-signer` is a record of who signed, not a barrier. A key on the same OS account as the agent does not stop an agent that can run `agentgovern policy sign`.
- Two signatures prove two keys, under two `signer` names in the trust file, signed these bytes. They do not prove two different people did.
- The trust anchor is a file on the machine. Whoever can write `$AGENTGOVERN_HOME/trust.toml` or `config.toml` can add a reviewer or lower the count.
- The signature does not cover the shipped gate or the schema, or files in the root that the loader ignores.
- The last good policy is held in memory only. A restart with a refused policy denies everything.

## Related

- [Keys and trust](keys-and-trust.md): key files, trust file format, the `policy` purpose.
- [Reason codes](reason-codes.md) and [events](events.md): the codes and the `policy-verified` and `policy-refused` events.
- [Configuration](configuration.md#policy): `required_signers`.
- [Explain](explain.md) and [shadow mode](../guides/shadow-mode.md): a shadow policy is signed like any other.
- [Design](../design/decision-controls.md) §5.
