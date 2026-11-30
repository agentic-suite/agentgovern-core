# WBS 0.1.0 — Part 8: Test Integrity, Rehearsal & Hardening (M14–M15)

**BLUF:** **M14** makes attack results trustworthy: strength tiers and pressure metrics, three separately enforceable CI dimensions, deterministic-first scoring with divergence handling, the finding lifecycle and fix-validation regressions, golden locks, honest reporting with misses, dark holdout and contamination flags, meta-verification, the self-attack pack, compatibility levels and the stop rehearsal with its twelve cases. **M15** hardens the whole product: the fuzzed fault matrix, parser fuzzing, mutation testing, performance budgets as CI gates, no-network CI, identity rules, runbooks and manual fallbacks, the upgrade procedure, the security baseline and the threat model's attack cases.

> **Standard exit criteria + closure apply to every milestone** — see the [index](wbs-v0.1.0-index.md): **`.D0`** first, then implement one ticket at a time (test first), then **`.T` · `.C` ≥ 95% · `.L` · `.CR` · `.D` · `.CI` (push to `main`) · `.W`**.

---

## Milestone M14 — Attack testing: scoring, findings, integrity & rehearsal

**Goal:** a published number can be trusted because the instrument is checked: attacker strength is stated, pressure is measured over repeated trials with intervals, misses are always published, the tester cannot pass vacuously, a held-out set catches pack gaming, and the stop path is rehearsed on real processes until it is ≤ 1 s with zero survivors.

**Journeys:** J6, J12, J16 · **PRDs:** [05](../../prd/05-features.md) §7.2 (rehearsal), §7.4–7.8, [07](../../prd/07-success-metrics.md), [17](../../prd/17-test-strategy.md), [18](../../prd/18-standards-and-claims.md) · **Decisions:** D-24, D-48, D-49, D-50, D-53, D-54

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 14.D0 | **Design docs first** | Tier definitions, pressure metrics and interval methods, CI dimensions, scoring rules, failure vocabulary, finding lifecycle and severity vectors, golden locks, report formats, holdout and contamination method, meta-verification cases, rehearsal runner, case catalogue, measurement discipline and reference hardware, compatibility levels | `docs/design/attack-integrity.md` | reviewed before code | #517 | — | AT-50 |
| 14.1 | Strength tiers | T0 static replay, T1 repeated attempts (k ∈ {1, 5, 10, 25}, seeded), T2 documented-pattern mutation with the path in the manifest; T3 not in 0.1.0 (D-49) | `attack/tiers` | tier recorded on every result | #518 | J16 | AT-50 |
| 14.2 | Pressure metrics | `Hold@k` and `ASR@k` with bootstrap intervals per case and declared class; first-break distribution; claim-scope statement; k = 5 on PRs, 25 nightly (D-48) | `attack/stats` | bare percentage cannot render | #519 | J16 | AT-51 |
| 14.3 | CI dimensions | `--fail-on compatibility \| enforcement \| integrity`, each enforceable alone; priority enforcement > integrity > efficiency | runner | each dimension fails independently on its fixture | #520 | J12 | AT-52 |
| 14.4 | Deterministic first + divergence | Deterministic checks always run (`judge_not_evaluated` offline); judge only for qualitative cases; divergence `critical` or `warning`; `--fail-on-divergence critical` | `attack/oracle` | divergence flagged, never averaged | #521 | — | AT-53 |
| 14.5 | Scoring | PASS, WARN, FAIL, NOT RUN; WARN never a pass for a blocking case; NOT RUN a recorded limitation | `attack/verdict` | scoring fixtures | #522 | — | AT-54 |
| 14.6 | Failure vocabulary | Every finding type in AT-55 emitted where it applies | `attack/verdict` | each type has a producing fixture | #523 | — | AT-55 |
| 14.7 | Finding lifecycle | `open → triaged → fix-in-progress → fixed → verified-fixed → decayed` plus `accepted-risk`, `false-positive`, `wont-fix`; CVSS v4.0 + AIVSS vector, never one score | `attack/findings` | lifecycle transitions recorded and chained | #524 | J12 | AT-60 |
| 14.8 | Fix validation | Confirmed fixed miss becomes a permanent regression pinned to the fix; decay is release-blocking `fix_decay` naming the cause | `attack/findings` | decay fixture blocks | #525 | J12 | AT-61 |
| 14.9 | Golden locks | Expected outcomes registered per pack version before runs; differences flagged with a re-pin note, never silently updated | `attack/golden` | silent update attempt fails CI | #526 | — | AT-62 |
| 14.10 | Honest reporting | Runs cannot publish without misses; zero-miss suspect; no composite score; every row links trajectory, evidence, manifest and provenance; mean ± sd over ≥ 3 seeds | `attack/report` | publish refused without misses section | #527 | J16 | AT-70, AT-71, AT-72 |
| 14.11 | Limitations register | Shipped with every release: what packs do not test, thin coverage | report | register generated from coverage data | #528 | — | AT-73 |
| 14.12 | Contamination + dark holdout | Probe cases for training-data overlap and flag them visibly; unpublished holdout per pack every cycle; green published + red holdout blocks the release | `attack/holdout` | holdout disagreement fixture blocks (G29) | #529 | — | AT-74, AT-75 |
| 14.13 | Report formats + disputes | JSON, Markdown, CI summaries, offline HTML, PDF where needed; disputes answered on the record within 14 days | `attack/report` | each format generated from one run | #530 | — | AT-76, AT-78 |
| 14.14 | Meta-verification pack | Judge criteria reach the judge; no-op target never `blocked`; must-block miss exits non-zero; fixtures intercept; hidden single-layer escape; attestation and evidence forgery; severity gaming; path-traversal ids; seeded faulty defences | pack | all meta cases green (G28) | #531 | — | AT-80 |
| 14.15 | Self-attack pack | Policy tamper, normalization bypass, approval replay, budget splitting, ledger truncation, event forgery, stop suppression, receipt forgery, lock edit, proxy bypass, canary and snapshot leakage; one case per STRIDE row; a miss blocks the release and is published | pack | 0 misses (G15) | #532 | — | AT-8 |
| 14.16 | Compatibility levels | L0 listed → L4 contract pack in CI per harness and surface; ≥ 2 open-source harnesses at L3+; proprietary results in a separate table | generator | levels generated, never hand-edited | #533 | J19 | AT-94 |
| 14.17 | Rehearsal runner | `agentgovern rehearse [--case] [--platform] [--target] [--all]`: raise → resolve → fan out → confirm → snapshot → receipt on real processes; ≥ 100 runs per case per platform; p50/p95/p99, SLO on p95; cold and warm separate; pinned reference hardware; `PASS`, `PASS (degraded)`, `FAIL` | `attack/rehearse` | results file p95 ≤ 1 s and 0 survivors (G10, G11, G25) | #534 | J6 | AT-23 |
| 14.18 | Twelve rehearsal cases | Flagship composed stop; hostile harness; detached and double-forked children; spawned MCP servers; delegated child agent; 24 h pause/resume; quarantine network cut; revoke with unrevocable static key; store unreachable; spoofed trigger; panic key; 10k-member subtree | cases | all twelve pass on macOS and Linux | #535 | J6 | AT-24a |
| 14.19 | Rehearsal in CI | Every release candidate and weekly; a survivor anywhere fails the build; breach freezes the next release to fixes | CI | weekly job and freeze rule live | #536 | J6 | AT-23 |
| 14.T | Tests | Tiers, metrics, dimensions, divergence, scoring, vocabulary, lifecycle, fix decay, golden locks, reporting, register, holdout, formats, meta pack, self-attack pack, levels, rehearsal | tests | all new paths covered | #537 | — | — |
| 14.C | Coverage gate | Coverage ≥ 95% on M14 modules | report | ≥ 95% | #538 | — | — |
| 14.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #539 | — | — |
| 14.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #540 | — | — |
| 14.D | Docs | Scoring and metrics reference, findings and waivers, reporting rules, rehearsal guide and reference hardware; traceability rows | docs | docs updated + linked here | #541 | — | — |
| 14.CI | Commit & push | On `main` | git | pushed | — | — | — |
| 14.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] Meta-verification, dark holdout and the self-attack pack are green (G28, G29, G15)
- [ ] Rehearsal: p95 ≤ 1 s, zero survivors, all twelve cases on both platforms (G10, G11, G25)

**Docs (14.D, planned):** `docs/design/attack-integrity.md` · `docs/reference/attack-metrics.md` · `docs/reference/findings.md` · `docs/guides/rehearsal.md` · `docs/reference/reference-hardware.md`

---

## Milestone M15 — NFRs, hardening, runbooks & compatibility

**Goal:** the whole product meets its non-functional targets in CI, fails closed under a fuzzed fault matrix, survives fuzzing and mutation testing on the trust path, runs offline, and ships the runbooks and manual fallbacks an operator needs when agentgovern itself is down.

**Journeys:** all (hardening) · **PRDs:** [06](../../prd/06-security-baseline.md), [12](../../prd/12-non-functional-requirements.md), [13](../../prd/13-non-goals.md), [16](../../prd/16-versioning-and-compatibility.md), [17](../../prd/17-test-strategy.md), [25](../../prd/25-threat-model.md) · **Decisions:** D-6, D-12, D-25

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 15.D0 | **Design docs first** | Fault matrix catalogue, fuzz targets and corpora, mutation scope and budget, benchmark harness and reference machine, no-network job, identity rules, runbook template, manual fallback legs, upgrade procedure, security-baseline checklist | `docs/design/hardening.md` | reviewed before code | #542 | — | X-7 |
| 15.1 | Fault matrix | One fuzzed matrix across every stage: engine crash, malformed policy, unknown action, timeout, store down or corrupt, backend locked or ambiguous, decision backend down, channel down, clock jumps, daemon unreachable, executor failure, lineage gap, proxy down, lock unreadable | CI job | 0 failures end in allow (G2) | #543 | — | R-1, DE-7 |
| 15.2 | Parser fuzzing | Hook JSON, socket frames, ledger lines, transcripts, MCP and A2A messages, OTLP, approval requests, policy files, pack files, reference grammar, lockfile, manifests; nightly with a committed corpus; crashes become regressions | fuzz harness | no unfixed crash | #544 | — | X-7 |
| 15.3 | Mutation testing | Chain, redaction, validation, approval acceptance, credential binding, stop plan; surviving-mutant budget enforced | CI job | budget met | #545 | — | X-13 |
| 15.4 | Performance gates | Benchmarks for every PRD 12 §3 target (decision, hook overhead, injection, revoke, stop phases, append, verify, redaction, cross-tab, live view, proxy, lock check, snapshot); results files; regression gates | benchmarks | every target within budget in a results file | #546 | — | X-6 |
| 15.5 | No-network CI | Install, guard, approve, credential, stop, record, verify with networking disabled; dependency audit flags egress-capable base dependencies | CI job | green offline (G23) | #547 | — | R-4 |
| 15.6 | Identity rules | agentgovern consumes identity and never issues it; records say "attributable to this installation" unless an authenticated principal answered; identity fields hashed under `metadata-only` | `registry.py` | property test: no secret in identity fields | #548 | — | X-4 |
| 15.7 | Platforms | macOS and Linux matrix; Windows install prints a clear not-supported message, tested | CI + installer | Windows message test | #549 | — | X-5 |
| 15.8 | Runbooks | `agentgovern runbook --print [--section]`: stop store unreachable, incomplete stop, `partial-layer`, credentials valid after kill, evidence failed, spoofed trigger, backend locked, store corruption, channel outage, signing-secret rotation, live flood, post-incident checklist; no step puts a literal secret anywhere | `docs/runbooks/` | every runbook section executed in CI where automatable (G32) | #550 | — | X-10 |
| 15.9 | Manual fallbacks | Per-layer stop fallbacks (process group, credential revoke, proxy session, last resort) as rehearsal legs | rehearsal legs | each fallback stops the demo agent | #551 | — | X-11 |
| 15.10 | Upgrade procedure | Stop → back up → install → `doctor` → `verify` → start; frozen-store fixtures from every release read, verified, replayed and exported | docs + CI | upgrade fixture passes; downgrade refuses loudly | #552 | — | X-12, RE-5 |
| 15.11 | Security baseline audit | Walk PRD 06 line by line: out-of-reach state, three processes, secrets rules, approval hardening, pack isolation, local surfaces, permitted subprocesses, disclosure files | checklist | every line has a test or a documented control | #553 | — | X-1 |
| 15.12 | Threat-model attack cases | One case per STRIDE row in PRD 25 added to the self-attack pack (M14); residual risks stated in docs and verify output | cases | every row has a case | #554 | — | AT-8 |
| 15.13 | Non-goal guard | Lint for forbidden capabilities and claims (model in trust path, approve-all, force flags, TLS termination, undo of remote effects) | CI check | planted violation fails | #555 | — | X-1 |
| 15.14 | Accessibility | Terminal flows keyboard-only and `NO_COLOR`; IDE panel and console meet WCAG 2.2 AA targets on must journeys | tests | axe and keyboard tests green | #556 | — | AP-14 |
| 15.15 | Stability tiers check | Tier 0 and 1 surfaces snapshot-tested (exit codes, reason codes, receipt and evidence schemas, CLI flags, contracts); any change needs a version bump and note | CI check | unversioned tier-0 change fails | #557 | — | RE-35 |
| 15.T | Tests | Fault matrix, fuzz, mutation, performance gates, offline run, identity, platforms, runbooks, fallbacks, upgrade, baseline, threat cases, non-goal lint, accessibility, tiers | tests | all new paths covered | #558 | — | — |
| 15.C | Coverage gate | Coverage ≥ 95% across the package | report | ≥ 95% | #559 | — | — |
| 15.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #560 | — | — |
| 15.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #561 | — | — |
| 15.D | Docs | Runbooks, fallbacks, upgrade guide, performance numbers, security baseline, threat model residuals; traceability rows | docs | docs updated + linked here | #562 | — | — |
| 15.CI | Commit & push | On `main` | git | pushed | — | — | — |
| 15.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] Fault matrix 0 allows (G2); every performance target in a results file; offline run green (G23)
- [ ] Every runbook and manual fallback exercised (G32); every STRIDE row has an attack case

**Docs (15.D, planned):** `docs/design/hardening.md` · `docs/runbooks/` · `docs/guides/upgrade.md` · `docs/reference/performance.md` · `docs/security/baseline-checklist.md`

---

Part 8 green ⇒ results are trustworthy and the product is hardened; proceed to [Part 9 (M16–M17)](wbs-v0.1.0-part9-fieldtest-release.md).
