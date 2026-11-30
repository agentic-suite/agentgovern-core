# PRD 16 — Versioning & Compatibility

> **BLUF:** agentgovern starts at 0.1.0. From then on, everything other people depend on (schemas, events, reason codes, exit codes, CLI, config, contracts, store formats) changes additively within a major version, and anything stored by a released version stays readable and verifiable forever.

## 1. Package versions

- SemVer. During 0.x, a minor release may break the library API with a written note; it may **not** break stored data, exported evidence, exit codes or reason codes.
- One package, one version: there is no version skew between stages.

## 2. What is versioned, and how

| Surface | Rule |
|---|---|
| JSON Schemas (Action, Decision, approval, credential contracts, receipt, evidence, results, events) | `schema_version` / `event_version` in SemVer; additive = minor; breaking = major with a deprecation window and dual-write; unknown fields tolerated and preserved |
| Event types | `agentgovern.<event>.v<N>`; a new version is a new type; old types stay readable |
| Reason codes | Additive only; never repurposed |
| Exit codes | Additive only; never renumbered ([PRD 19](19-cli-exit-codes-errors-config.md)) |
| CLI | Commands and flags are additive within a major; removal needs a deprecation release |
| Config | Additive; an unknown key is an error, so new keys arrive with the version that reads them |
| Extension contracts | Additive; a breaking change needs a major version |
| Store and ledger format | A format version in the genesis record; newer binaries read older stores or refuse loudly; downgrade refuses loudly; nothing is silently rewritten |
| Receipts and evidence bundles | A bundle from any released version verifies forever with any later verifier |

## 3. Stability tiers

| Tier | What | Rule |
|---|---|---|
| 0 Immutable | Receipt and evidence schemas and their semantics, ledger chain semantics, exit codes, reason codes, event shapes | Additive only; a breaking change needs a new schema id and a new reader, and old artifacts verify forever |
| 1 Stable | Library API (`evaluate`, `ask`, `stop`, `prove`), CLI commands and flags, extension contracts, trigger and approval config formats, pack formats | SemVer; removal only through deprecation |
| 2 Compatible | Config file layout, metric names and labels, log fields | Additive within a major |
| 3 Internal | Store internals, segment layout, scheduler internals | May change; shipped with tested state upgrades |

Tiers 0 and 1 are treated as stable from 0.1.0, even before 1.0.

## 4. Deprecation and support

- **Deprecation:** announce in release notes, a `doctor` warning and the docs, with the replacement and a date → support both for at least two minor releases → remove with a major-version note. Nothing is removed silently.
- **Never deprecated:** reading and verifying any receipt, bundle or ledger ever produced; the manual stop fallback.
- **Support windows:** latest minor fully supported; earlier minors get security fixes until the next major plus three months.
- **Platforms:** macOS current and the two before it; Linux distributions with cgroup v2.

## 5. Tests that hold this

- A frozen store, bundle and receipt from each release is read, verified, replayed and exported in CI.
- A schema change without a changelog entry and version bump fails CI.
- A golden set of `--json` outputs is diffed on every change.

## 6. Pinned external standards

OTel GenAI semconv, OCSF, IETF AAT, Agent Trace, MCP spec revision, AuthZEN and CycloneDX versions are pinned and stated in output; drift jobs open an issue when upstream moves. A claim cites the exact revision it was tested against.
