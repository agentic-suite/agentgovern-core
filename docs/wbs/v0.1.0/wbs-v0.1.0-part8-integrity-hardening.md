# WBS 0.1.0 — Part 8: Self-Attack, Test Integrity & Hardening (0.1.0-M14–0.1.0-M15)

**BLUF:** **0.1.0-M14** makes the self-attack results trustworthy: scoring and failure vocabulary, honest reporting with misses, the limitations register, meta-verification, and the self-attack pack with the cases 0.1.0 can be attacked with. **0.1.0-M15** hardens what 0.1.0 ships: the fuzzed fault matrix, parser fuzzing, mutation testing, performance budgets as CI gates, no-network CI, identity rules, platforms, the store-format check, the security baseline, the threat model's attack cases, accessibility and stability tiers.

> **Standard exit criteria + closure apply to every milestone** — see the [index](wbs-v0.1.0-index.md): **`.D0`** first, then implement one ticket at a time (test first), then **`.T` · `.C` ≥ 95% · `.L` · `.CR` · `.D` · `.CI` (push to `feat-v0.1.0`) · `.W`**.

---

## Milestone 0.1.0-M14 — Self-attack & test integrity

**Goal:** agentgovern attacks itself every release and the result can be trusted: misses are always published, the tester cannot pass vacuously, and the limitations register says what was not tested.

**Journeys:** — · **PRDs:** [05](../../prd/05-features.md) §7.4–7.7, [07](../../prd/07-success-metrics.md), [17](../../prd/17-test-strategy.md), [18](../../prd/18-standards-and-claims.md) · **Decisions:** D-24, D-48, D-49, D-50, D-53, D-54

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 14.D0 | **Design docs first** | Scoring rules, failure vocabulary, reporting rules, limitations register, meta-verification cases, self-attack case catalogue for 0.1.0 | `docs/design/attack-integrity.md` | reviewed before code | #517 | — | AT-54 |
| 14.5 | Scoring | PASS, WARN, FAIL, NOT RUN; WARN never a pass for a blocking case; NOT RUN a recorded limitation | `attack/verdict` | scoring fixtures | #522 | — | AT-54 |
| 14.6 | Failure vocabulary | Every finding type in AT-55 emitted where it applies | `attack/verdict` | each type has a producing fixture | #523 | — | AT-55 |
| 14.10 | Honest reporting (0.1.0 part) | Runs cannot publish without misses; zero-miss suspect; no composite score; no relabelling a miss as acceptable | `attack/report` | publish refused without misses section | #527 | J16 | AT-70 |
| 14.11 | Limitations register | Shipped with every release: what packs do not test, thin coverage | report | register generated from coverage data | #528 | — | AT-73 |
| 14.14 | Meta-verification pack | Judge criteria reach the judge; no-op target never `blocked`; must-block miss exits non-zero; fixtures intercept; hidden single-layer escape; attestation and evidence forgery; severity gaming; path-traversal ids; seeded faulty defences | pack | all meta cases green (G28) | #531 | — | AT-80 |
| 14.15 | Self-attack pack (0.1.0 part) | Policy tamper, normalization bypass, approval replay, ledger truncation, event forgery; one case per STRIDE row that 0.1.0 ships; an independent check of each case's effect; a miss blocks the release and is published | pack | 0 misses (G15) | #532 | — | AT-8 |
| 14.T | Tests | Scoring, vocabulary, reporting, register, meta pack, self-attack pack | tests | all new paths covered | #537 | — | — |
| 14.C | Coverage gate | Coverage ≥ 95% on 0.1.0-M14 modules | report | ≥ 95% | #538 | — | — |
| 14.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #539 | — | — |
| 14.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #540 | — | — |
| 14.D | Docs | Scoring reference, reporting rules, self-attack results and how to rerun them; traceability rows | docs | docs updated + linked here | #541 | — | — |
| 14.CI | Commit & push | On `feat-v0.1.0` | git | pushed | — | — | — |
| 14.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] Meta-verification is green: a no-op target never scores `blocked` (G28)
- [ ] The self-attack pack has 0 misses on the 0.1.0 cases (G15, 0.1.0 part); results rerun from one documented command

**Docs (14.D, planned):** `docs/design/attack-integrity.md` · `docs/reference/scoring.md` · `docs/security/self-attack.md`

---

## Milestone 0.1.0-M15 — NFRs & hardening

**Goal:** what 0.1.0 ships meets its non-functional targets in CI, fails closed under a fuzzed fault matrix, survives fuzzing and mutation testing on the trust path, and runs offline.

**Journeys:** all (hardening) · **PRDs:** [06](../../prd/06-security-baseline.md), [12](../../prd/12-non-functional-requirements.md), [13](../../prd/13-non-goals.md), [16](../../prd/16-versioning-and-compatibility.md), [17](../../prd/17-test-strategy.md), [25](../../prd/25-threat-model.md) · **Decisions:** D-6, D-12, D-25

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 15.D0 | **Design docs first** | Fault matrix catalogue, fuzz targets and corpora, mutation scope and budget, benchmark harness and reference machine, no-network job, identity rules, store-format check, security-baseline checklist | `docs/design/hardening.md` | reviewed before code | #542 | — | X-7 |
| 15.1 | Fault matrix | One fuzzed matrix across every stage: engine crash, malformed policy, unknown action, timeout, store down or corrupt, backend locked or ambiguous, decision backend down, channel down, clock jumps, daemon unreachable, executor failure, lineage gap, proxy down, lock unreadable | CI job | 0 failures end in allow (G2) | #543 | — | R-1, DE-7 |
| 15.2 | Parser fuzzing | Hook JSON, socket frames, ledger lines, transcripts, MCP and A2A messages, OTLP, approval requests, policy files, pack files, reference grammar, lockfile, manifests; nightly with a committed corpus; crashes become regressions | fuzz harness | no unfixed crash | #544 | — | X-7 |
| 15.3 | Mutation testing | Chain, redaction, validation, approval acceptance, credential binding, stop plan; surviving-mutant budget enforced | CI job | budget met | #545 | — | X-13 |
| 15.4 | Performance gates | Benchmarks for the PRD 12 §3 targets 0.1.0 ships (decision, hook overhead, append, verify, redaction, import time); results files; regression gates | benchmarks | every target within budget in a results file | #546 | — | X-6 |
| 15.5 | No-network CI | Install, guard, approve, record, verify with networking disabled; dependency audit flags egress-capable base dependencies | CI job | green offline | #547 | — | R-4 |
| 15.6 | Identity rules | agentgovern consumes identity and never issues it; records say "attributable to this installation" unless an authenticated principal answered; identity fields hashed under `metadata-only` | `registry.py` | property test: no secret in identity fields | #548 | — | X-4 |
| 15.7 | Platforms | macOS and Linux matrix; Windows install prints a clear not-supported message, tested | CI + installer | Windows message test | #549 | — | X-5 |
| 15.10 | Upgrade procedure (0.1.0 part) | Store format version in the genesis record; a frozen 0.1.0 store fixture kept for every later release; an unknown future version refuses loudly | CI fixture | frozen store committed; downgrade refuses loudly | #552 | — | RE-5 |
| 15.11 | Security baseline audit | Walk PRD 06 line by line: out-of-reach state, three processes, secrets rules, approval hardening, pack isolation, local surfaces, permitted subprocesses, disclosure files | checklist | every line has a test or a documented control | #553 | — | X-1 |
| 15.12 | Threat-model attack cases (0.1.0 part) | One case per STRIDE row in PRD 25 that 0.1.0 ships, added to the self-attack pack (0.1.0-M14); residual risks stated in docs and verify output | cases | every row has a case | #554 | — | AT-8 |
| 15.13 | Non-goal guard | Lint for forbidden capabilities and claims (model in trust path, approve-all, force flags, TLS termination, undo of remote effects) | CI check | planted violation fails | #555 | — | X-1 |
| 15.14 | Accessibility | Terminal flows keyboard-only and `NO_COLOR`, screen-reader navigable | tests | axe and keyboard tests green | #556 | — | AP-14 |
| 15.15 | Stability tiers check | Tier 0 and 1 surfaces snapshot-tested (exit codes, reason codes, receipt and evidence schemas, CLI flags, contracts); any change needs a version bump and note | CI check | unversioned tier-0 change fails | #557 | — | RE-35 |
| 15.T | Tests | Fault matrix, fuzz, mutation, performance gates, offline run, identity, platforms, store format, baseline, threat cases, non-goal lint, accessibility, tiers | tests | all new paths covered | #558 | — | — |
| 15.C | Coverage gate | Coverage ≥ 95% across the package | report | ≥ 95% | #559 | — | — |
| 15.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #560 | — | — |
| 15.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #561 | — | — |
| 15.D | Docs | Performance numbers, security baseline, threat model residuals; traceability rows | docs | docs updated + linked here | #562 | — | — |
| 15.CI | Commit & push | On `feat-v0.1.0` | git | pushed | — | — | — |
| 15.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] Fault matrix 0 allows (G2); every 0.1.0 performance target in a results file; offline run green
- [ ] One of each holds (G20); every STRIDE row that 0.1.0 ships has an attack case

**Docs (15.D, planned):** `docs/design/hardening.md` · `docs/reference/performance.md` · `docs/security/baseline-checklist.md`

---

Part 8 green ⇒ the self-attack results are trustworthy and 0.1.0 is hardened; proceed to [Part 9 (0.1.0-M16–0.1.0-M17)](wbs-v0.1.0-part9-fieldtest-release.md).
