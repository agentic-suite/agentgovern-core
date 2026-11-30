# PRD 24 — Schemas, Release and Supply Chain

> **BLUF:** agentgovern publishes its schemas as a public contract and ships every release signed, with provenance, SBOM and a generated compatibility table. A security product that cannot prove its own build is not credible.

## 1. Schemas

- Every shape in [PRD 14](14-data-model.md) and every event type has a JSON Schema under `schemas/` with a resolvable `$id`, generated from the models, never hand-copied.
- Each schema has a changelog; CI fails a schema change without a changelog entry and version bump ([PRD 16](16-versioning-and-compatibility.md)).
- Published conformance vectors (`schemas/vectors/`) for the ledger, bundles and receipts with an expected-verdict table that every verifier runs.
- A proposal process for new event types; a public registry listing.

## 2. Each release ships

| Artifact | Detail |
|---|---|
| Wheel and sdist | One package |
| Signatures | Sigstore (keyless) for the package, packs, attestations and the standalone verifier |
| Provenance | SLSA build provenance (target L2, then L3) |
| SBOM | SPDX or CycloneDX |
| Agent BOM | CycloneDX AI-BOM of what agentgovern itself depends on |
| Compatibility table | Harness / framework × stage × version × evidence label, generated from CI |
| Benchmarks | Results files for every published number |
| Attack results | Launch packs and the self-attack pack, misses included |
| Standards coverage matrix | Regenerated from pack and test tags |
| Release notes | What changed, what broke (with a note), known limits |
| Verification keys | Published key files, old keys kept; includes the keys of enforcement layers that sign confirmations |
| Attack attestation | Signed `agentgovern/attack-result/v1` for the release's own run |
| Limitations register | What the release does not test, cover or claim |
| Rehearsal numbers | p50 / p95 / p99 per platform with the hardware note; per-phase histograms |
| Revoke-time numbers | From the CI job on the release commit |
| Approver study result | The pre-registered card set and its results |
| Adapter version matrix | Every adapter, its tested version range and evidence label |
| Supported schema ids | Every schema id this release reads and writes |
| Deprecations | What is deprecated, the replacement and the removal date |
| Security audit | Findings and their status |
| Distribution | PyPI package and the `npx agentgovern` launcher |

`agentgovern release verify` checks signatures, provenance and SBOM of an installed or downloaded release.

## 3. Build hygiene

- Dependencies hash-pinned; CI workflow actions pinned by SHA; Dependabot and secret scanning on.
- DCO sign-off on every commit; CODEOWNERS; no contributor licence agreement that allows relicensing.
- `security.txt`, coordinated disclosure with SLAs, and a CVE and advisory path.
- Parsers (reference grammar, JSON contracts, pack files) are fuzzed before release.
- OpenSSF Scorecard and Best Practices badge (passing, then silver).
- NIST SSDF (SP 800-218) practices; OWASP ASVS L2 as the target for agentgovern's own local surfaces.
- A release is cut only when the gate in [PRD 07](07-success-metrics.md) is green.

## 4. Packs

Rule packs and attack packs are semver'd, signed on release, and listed in a signed, read-only index; a signature failure rejects the index. Deprecated packs stay visible with a note; they are never silently removed.
