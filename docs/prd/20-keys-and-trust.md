# PRD 20 — Keys and Trust

> **BLUF:** agentgovern signs with persistent keys that have ids, purposes and rotation records, and verifies against a trust store that fails closed. A signature that cannot be attributed is labelled "integrity only", never passed off as attribution. Signing keys are separate from the credentials agentgovern brokers for agents.

## 1. Key purposes

| Purpose | Signs | Holder |
|---|---|---|
| `ledger` | Ledger checkpoints, segment seals | The local installation |
| `executor` | Stop confirmations made by the built-in fallback executors | The local installation (labelled `attestation: self`) |
| `layer` | Confirmations from a composed layer that signs its own cuts | That layer |
| `webhook` | Outbound approval and event webhooks (HMAC, with a rotation-safe secret id) | The local installation |
| `pack` | Rule packs and attack packs | The publisher |
| `attestation` | Attack-run results and attestations (`agentgovern/attack-result/v1`), waivers | The installation or organization running the tests |
| `release` | Release artifacts and attestations ([PRD 24](24-schemas-release-supply-chain.md)) | The project, separate from all others |
| `policy` | Policy signature files (`policy.sig.toml`): reviewer signatures that let a policy load (DE-85, D-74) | Each reviewer, trusted only from the user overlay or a pin |

## 2. Requirements

| ID | Requirement | Priority |
|---|---|---|
| K1 | Each key has a `key_id` (fingerprint), creation time and purpose. | must |
| K2 | Every signed artifact records `key_id`, `alg` and `attestation: keyed \| self`. | must |
| K3 | Self-attested signatures are reported as "integrity only (self-attested)", never as attribution. | must |
| K4 | Key rotation: a rotation record signed by the old and new key, written to the ledger. | must |
| K5 | Trust store: accepted `key_id`s per purpose with validity windows; the verifier fails closed on an unknown key. | must |
| K6 | Keys live in the OS keychain or a `0600` file; never in the ledger, telemetry or config. | must |
| K7 | Default algorithm Ed25519. Stop confirmations may use SSHSIG through the system `ssh-keygen`; HMAC-SHA256 only where `ssh-keygen` is missing, and labelled so. | must |
| K8 | Verification keys are published as files (`keys/published/<signer>.pub`), old keys kept, so old signatures stay verifiable. | must |
| K9 | A key that is lost: evidence it signed stays verifiable; a new key epoch is stated in later bundles; verification without the key reports "signed by key X, key unavailable", not "invalid". | must |
| K10 | Hosted key custody (cloud KMS, hardware-backed keys) behind one `Signer` protocol. | should |
| K11 | Key revocation: a revoked `key_id` fails verification for artifacts signed after the revocation time. | should |

## 3. Protocol

```python
class Signer(Protocol):
    key_id: str
    purpose: Literal["ledger", "executor", "layer", "webhook", "pack", "attestation", "release", "policy"]
    alg: Literal["ed25519", "sshsig-ed25519", "hmac-sha256"]
    def sign(self, data: bytes) -> bytes: ...

class TrustStore(Protocol):
    def accepts(self, key_id: str, purpose: str, at: datetime) -> bool: ...
```

## 4. What verification reports

| Result | Meaning |
|---|---|
| `verified (keyed)` | Chain intact; signature from a trusted key valid at signing time |
| `integrity only (self-attested)` | Chain intact; signature cannot be attributed |
| `untrusted key` | Signature valid, but the key is not in the trust store; counts as failing |
| `key unavailable` | Signed by a known key id whose public key is not present |
| `invalid` | Chain or signature fails |

## 5. Open

- How the trust store is distributed (per repo, per organization, per host) — [PRD 10](10-decisions.md).
- A key-loss runbook.
