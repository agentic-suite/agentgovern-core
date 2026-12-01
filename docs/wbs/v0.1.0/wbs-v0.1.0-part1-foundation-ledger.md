# WBS 0.1.0 — Part 1: Foundation & Ledger (0.1.0-M0–0.1.0-M1)

**BLUF:** **0.1.0-M0** builds the one package, the one command and the shared base every stage uses: RunContext, the canonical Action and Decision models, the agent registry and session model, the redactor, the clock, errors and exit codes, layered config, `doctor`, the three local processes and CI. **0.1.0-M1** builds the one ledger: the hash-chained envelope, sinks, checkpoints, signing and the trust store, the event registry and `agentgovern verify`. Everything later writes to these.

> **Standard exit criteria + closure apply to every milestone** — see the [index](wbs-v0.1.0-index.md): **design docs first (`.D0`)**, then implement one ticket at a time (test first), then close with **`.T` tests · `.C` coverage ≥ 95% · `.L` lint + `mypy --strict` · `.CR` review · `.D` docs + traceability · `.CI` commit and push to `feat-v0.1.0` · `.W` WBS checkpoint**.

---

## Milestone 0.1.0-M0 — Foundation, shared base & CLI — **Done (2026-12-01)**

**Goal:** one installable package (`pip install agentgovern-core`) with one `agentgovern` command, and the shared pieces that exist exactly once in the product: RunContext, Action, Decision, the agent registry and session model, the redactor, `Clock`/`TimeGuard`, the reason-code and exit-code registries, the JSON error envelope, layered strict TOML config, `doctor`, and the daemon / credential-service / supervisor process skeletons with owner-only sockets. A duplicate of any of these fails CI from this milestone on ([PRD 02](../../prd/02-architecture.md) §3 rule 1).

**Journeys:** J1 (install part) · **PRDs:** [02](../../prd/02-architecture.md), [12](../../prd/12-non-functional-requirements.md), [14](../../prd/14-data-model.md), [16](../../prd/16-versioning-and-compatibility.md), [19](../../prd/19-cli-exit-codes-errors-config.md) · **Decisions:** D-1, D-2, D-3, D-14, D-15, D-17, D-18, D-37, D-59

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 0.D0 | **Design docs first** | Package layout (PRD 02 §2), process model (daemon, credential service, supervisor) and socket protocol, RunContext / Action / Decision / registry models, exit-code resolver and precedence, error envelope, config layering and strictness, `doctor` check contract, CI matrix | `docs/design/base.md` | reviewed before any code | #179 | — | X-1 |
| 0.1 | Scaffold & identity | `pyproject.toml` for `agentgovern` (Python 3.11–3.13), `agentgovern` console script and `python -m agentgovern`, `py.typed`, `make setup / lint / typecheck / test / cov`, Apache-2.0, CODEOWNERS, SECURITY, DCO | packaging | `pip install -e .` works; `agentgovern --version` prints the version and pinned semconv | #180 | J1 | X-5, X-13 |
| 0.2 | Command registry + CLI skeleton | One command registry for the full command map in PRD 19 §1 (every group stubbed with `--help`), common flags (`--json`, `--plain`, `--no-color`, `--dry-run`, `--yes` scope rules), shell completions and man pages generated from the registry; command names unique | CLI | `agentgovern --help` lists every group; a duplicate command name fails a test | #181 | — | X-1, X-9 |
| 0.3 | Exit-code registry + resolver | Codes 0–7 and 10–29 (PRD 19 §2) with `resolve(outcomes) → code` implementing the precedence; per-capability mapping table loaded from code; table generated into docs | `errors.py` | every precedence pair tested; docs table generated, never hand-edited | #182 | — | X-1 |
| 0.4 | Reason-code registry + error envelope | One registry of reason codes (PRD 19 §4) with stage tags; JSON error envelope `{error: {code, reason, message, hint, docs}}` on stderr with `--json`; three-sentence message style; no secret in any message | `errors.py` | unknown reason code is a test failure; envelope schema-validated; secret canary never appears | #183 | — | X-1, X-9 |
| 0.5 | Layered strict config | TOML via `tomllib`; layers defaults < system < user < project < `AGENTGOVERN_*` < flags; every PRD 19 §5 section that 0.1.0 reads declared with types and defaults (PRD 19 defaults table); sections for later releases arrive with the release that reads them (PRD 16 §2); unknown key = error; ambiguity refuses to start; config digest computed | `config.py` | precedence matrix tested; unknown key fails closed; digest stable across key order | #184 | — | X-1, D-30 |
| 0.7 | RunContext + Action + Decision models | Pydantic models and JSON Schemas for `agentgovern.context.v1`, `agentgovern.action.v1`, `agentgovern.decision.v1` (PRD 14 §1–3), canonical encoding (sorted keys, UTF-8, fixed number format), `args_digest` over unredacted canonical arguments | `context.py`, `action.py` | golden canonical encodings; schema round-trip; normalizer and evaluator import the same Action type | #186 | — | IN-1, IN-6, IN-7 |
| 0.8 | Agent registry + session model | `agentgovern.agent.v1` entries; deterministic agent-id derivation (D-59); explicit names win; one `session_id`/`run_id` model shared by hooks, approvals, credentials and stops; ULID run ids (D-37) | `registry.py` | same inputs give the same id; two paths seeing one agent produce one entry | #187 | — | IN-9, IN-9a |
| 0.9 | `Clock` + `TimeGuard` | Injectable clock; monotonic durations; absolute UTC instants for deadlines; a backward jump never extends a deadline, a forward jump never revives an expired item; `FakeClock` for tests | `clock.py` | clock-jump property tests pass | #188 | — | AP-5, X-6 |
| 0.10 | Redactor core (0.1.0 part) | One redactor: secret shapes (API keys, bearer tokens, private keys, connection strings, cloud credentials) and PII classes, typed placeholders, receipts (field path, class, count, rule id), stdin/stdout filter `agentgovern redact`, `redact --preview` (`--mode` arrives with privacy modes in 11.1); canary harness | `redact.py` | canary corpus: zero values leak; receipts never contain values | #189 | — | RE-40 |
| 0.11 | Process skeletons + sockets | Daemon, credential service and per-run supervisor as entry points; owner-only (`0600`) per-user sockets; framing and phases of the daemon socket protocol (PRD 15 §5); supervisor survives daemon death | `service/` | a second user cannot connect; killing the daemon leaves supervisors running | #190 | — | X-1, D-18 |
| 0.12 | Store layout + file modes | On-disk layout (PRD 14 §10a) created on first run; directory `0700`, files `0600`; loose existing modes reported, not changed | layout | modes asserted at creation; `doctor` reports a loose mode | #191 | — | RE-6 |
| 0.13 | `doctor` framework | Ordered checks `{id, status, detail, fix}`, `--json`, `--explain`, non-zero on any `fail`; first checks: config, store, file modes, sockets, clock skew, Python and OS | `doctor` | each check has a fixture for ok / warn / fail; never prints a secret | #192 | — | X-3 |
| 0.14 | Consent-first `init` / `uninstall` (skeleton) | Prints every file it will write; `--dry-run` diff; no TTY and no `--yes` writes nothing; `uninstall` restores prior files byte for byte; profiles `solo`, `team`, `compliance`, `ci` | CLI | byte-for-byte restore test; non-TTY writes nothing | #193 | J1 | X-2 |
| 0.15 | Structured logging | JSON lines, redacted, no payloads at INFO, rotation 10 MB × 5, log-injection sanitization | logging | newline injection neutralized; canary never logged | #194 | — | X-9 |
| 0.16 | CI & quality gate | `ruff`, `mypy --strict`, `pytest`, coverage ≥ 95%, DCO, actions pinned by SHA, hash-pinned dependencies, secret scanning, Python 3.11–3.13 × macOS/Linux matrix, no-network job skeleton, duplicate-piece check (one Action, Decision, ledger, redactor, config, exit table) | GitHub Actions | CI green on `feat-v0.1.0`; a planted duplicate fails the check | #195 | — | X-13, X-5 |
| 0.17 | Canonical vocabulary | 13 domains and 60+ verbs with baseline risk (D-32), organization overrides, Unicode-confusable normalization tables | `action.py` data | every verb has a risk; confusable fixtures normalize | #196 | — | IN-2, IN-4 |
| 0.T | Tests | Config precedence and fail-closed, exit-code precedence, envelope, models and canonical encoding, registry ids, clock jumps, redactor canary, sockets, layout modes, `doctor`, `init` restore | tests | all new paths covered | #197 | — | — |
| 0.C | Coverage gate | Coverage ≥ 95% on 0.1.0-M0 modules | report | ≥ 95% | #198 | — | — |
| 0.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #199 | — | — |
| 0.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #200 | — | — |
| 0.D | Docs | CLI reference, exit codes, reason codes, configuration, state layout, development guide; traceability rows in [PRD 11](../../prd/11-traceability.md) | docs | docs updated + linked here | #201 | — | — |
| 0.CI | Commit & push | On `feat-v0.1.0` | git | pushed; `git show --stat` checked | — | — | — |
| 0.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Status:** every work item above is done and its issue closed (#179–#201); `.CI` pushed to `feat-v0.1.0` (head `83d71d32`); `.W` checkpoint in the [index](wbs-v0.1.0-index.md#checkpoints).

**Exit criteria**

- [x] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed (1200 tests, 98.62%, CI green)
- [x] `pip install agentgovern-core` gives one `agentgovern` command listing the full command map; names are unique (checked with `pip install -e .`; PyPI publish is 0.1.0-M17)
- [x] Exit-code precedence and the per-capability table are tested; invalid config fails closed
- [x] The duplicate-piece check is live in CI (gate G20, M0 part)

**Docs (0.D, planned):** [`docs/design/base.md`](../../design/base.md) · [`docs/reference/cli.md`](../../reference/cli.md) · [`docs/reference/exit-codes.md`](../../reference/exit-codes.md) · [`docs/reference/reason-codes.md`](../../reference/reason-codes.md) · [`docs/reference/configuration.md`](../../reference/configuration.md) · [`docs/reference/state-layout.md`](../../reference/state-layout.md) · [`docs/guides/development.md`](../../guides/development.md)

---

## Milestone 0.1.0-M1 — Ledger, signing & event registry — **Done (2026-11-30)**

**Goal:** the one tamper-evident ledger every stage writes to: the canonical envelope with the hash over `payload_digest` (D-11), single writer with crash-safe append, JSON Lines and SQLite sinks with capability flags, checkpoints and continuous verification, recording-gap events, the rejects store, signed checkpoints with key rotation and a trust store, the event registry with published schemas, and `agentgovern verify`.

**Journeys:** J10 (verify part), J18 (chain part), J20 (verifier part) · **PRDs:** [14](../../prd/14-data-model.md) §8, [20](../../prd/20-keys-and-trust.md), [22](../../prd/22-evidence-completeness.md), [24](../../prd/24-schemas-release-supply-chain.md) · **Decisions:** D-11, D-25, D-44

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 1.D0 | **Design docs first** | Envelope and canonical encoding, hash coverage, genesis rule, lock and crash safety, sink capability flags, checkpoint and segment format, signing purposes, trust store, event registry and schema policy, verify report | `docs/design/ledger.md` | reviewed before code | #202 | — | RE-1 |
| 1.1 | Envelope + chain | `{seq, ts, type, ctx, payload, payload_digest, prev_hash, hash, tombstone}`; hash over `{seq, ts, type, ctx, payload_digest, prev_hash}`; all-zero genesis | `record/ledger` | golden chain vectors; a tombstoned record still verifies | #203 | J18 | RE-1 |
| 1.2 | Single writer + crash safety | Advisory lock with owner pid and stale-lock detection; crash-safe append; a second writer fails fast with `ledger.locked` | ledger writer | `kill -9` mid-write verifies to the last complete record | #204 | — | RE-2 |
| 1.3 | Sinks + capability flags | JSON Lines (default) and SQLite WAL sinks; capability flags `single_writer`, `atomic_issue`, `cluster_safe`; unsupported configuration refused at load; Postgres behind `[postgres]` declared, not built | sinks | conformance vectors pass on both sinks; unsupported flag refused | #205 | — | RE-3 |
| 1.4 | Transactions for the flow | Atomic append with issuance (for 0.1.0-M8) and with approval commit (for 0.1.0-M6): one transaction API | ledger API | crash between parts commits all or nothing | #206 | — | RE-4 |
| 1.5 | Store format version | Genesis `{"format": 1}`; unknown future version rejected naming it; frozen-store fixture harness for every release | format | unknown version refused; frozen fixture read and verified | #207 | — | RE-5 |
| 1.6 | Checkpoints + continuous verify | Checkpoint every 1000 records; incremental verify after each append; periodic full verify; break flips health | ledger | a seeded edit is caught within one append | #208 | — | RE-7 |
| 1.7 | Recording-gap events | On start, a previous daemon's stale tail yields a chained `recording-gap` record; none on first start or clean stop | ledger | crash fixture produces exactly one gap record | #209 | — | RE-8 |
| 1.8 | Rejects store | Undecodable input to an owner-only, bounded rejects store, chained envelope, referenced from `hook-error`; `agentgovern rejects list \| inspect \| requeue \| clear`; `--raw` needs confirmation and writes `store-access` | `rejects` | never exported; requeue is idempotent | #210 | — | RE-9 |
| 1.9 | `agentgovern verify` | Offline recompute; first bad seq named; gaps, tombstones, purges listed; `--run <id>` joins by RunContext; exits `INTEGRITY` on a break | CLI | conformance vectors (valid, tampered, tombstoned, purged, gap, checkpoint) give the expected verdicts | #211 | J10 | RE-10 |
| 1.10 | Recorder-state records | `recorder-installed`, `-uninstalled`, `config-changed`, `privacy-mode-changed`, `retention-changed`, `export-configured`, `coverage-window-open/close` | events | each fires once per real change; rapid repeats coalesce | #212 | — | RE-13 |
| 1.11 | Record phase + `enforced_by` fields | `record_phase: pre \| post` and `enforced_by` on every decision record; unknown when not observed | schema | a denial without phase evidence is `unknown` | #213 | J22 | RE-13a |
| 1.12 | Signing keys | Ed25519 keys with `key_id`, creation time and purpose (PRD 20 §1); storage in OS keychain or `0600` file; never in ledger or config | `record/sign` | key never appears in any record; purpose enforced | #214 | — | RE-20 |
| 1.13 | Signed checkpoints + labels | Checkpoint signatures with `key_id`, `alg`, `attestation: keyed \| self`; self-attested reported as "integrity only" | signer | verify output distinguishes keyed and self | #215 | — | RE-21 |
| 1.14 | Rotation + trust store | Rotation records signed by old and new key; per-repo trust store with user overlay (D-44); unknown key fails closed; `key unavailable` result | trust store | every verification result in PRD 20 §4 has a fixture | #216 | — | RE-22 |
| 1.16 | Event registry + schemas | `agentgovern.<event>.v<N>` registry; JSON Schemas with resolvable `$id`; immutable events; corrections are new events; registry of every event in RE-31 and RE-32 | `schemas/` | an unregistered type is rejected | #218 | — | RE-30, RE-31, RE-32 |
| 1.17 | Schema stewardship | Changelog per schema; CI fails a schema change without changelog and version bump; conformance suite for emitters and consumers | CI check | planted unversioned change fails CI | #219 | — | RE-35 |
| 1.18 | Authorization taxonomy | `authorization.source` values (`human-once` … `unknown`) with derivation fixtures; never inferred from `outcome=ok` | schema + fixtures | a classifier approval is never recorded as human | #220 | J11 | RE-33 |
| 1.19 | Idempotent intake keys | `(session_id, span_id, step_type)` dedup with a window that survives restart; content-and-time fallback | ledger intake | redelivered frame appends nothing | #221 | — | IN-8 |
| 1.T | Tests | Chain vectors, crash safety, lock, sinks, checkpoints, gaps, rejects, verify verdicts, keys, rotation, trust store, registry, stewardship, dedup | tests | all new paths covered | #222 | — | — |
| 1.C | Coverage gate | Coverage ≥ 95% on 0.1.0-M1 modules | report | ≥ 95% | #223 | — | — |
| 1.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #224 | — | — |
| 1.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #225 | — | — |
| 1.D | Docs | Ledger format, verify report, keys and trust, event registry, schema policy; traceability rows | docs | docs updated + linked here | #226 | — | — |
| 1.CI | Commit & push | On `feat-v0.1.0` | git | pushed | — | — | — |
| 1.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [x] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed (2937 tests, CI green)
- [x] Every conformance vector gives its expected verdict on both sinks; a seeded edit is detected (gate G13, M1 part)
- [x] Every signing result in PRD 20 §4 is produced by a fixture; self-attested never reads as attribution
- [x] Every event type in RE-31/RE-32 is registered with a schema and changelog

**Docs (1.D):** [`docs/design/ledger.md`](../../design/ledger.md) · `docs/reference/ledger-format.md` · `docs/reference/verify.md` · `docs/reference/keys-and-trust.md` · `docs/reference/events.md` · `schemas/`

**Status:** every work item above is done and its issue closed (#202–#216, #218–#226); `.CI` pushed to `feat-v0.1.0` (head `6af07ccb`); `.W` checkpoint in the [index](wbs-v0.1.0-index.md#checkpoints).

---

Part 1 green ⇒ the shared base and the ledger exist; proceed to [Part 2 (0.1.0-M2–0.1.0-M3)](wbs-v0.1.0-part2-intake-decide.md).
