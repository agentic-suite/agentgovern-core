# WBS 0.1.0 — Part 9: Field Tests & Release (0.1.0-M16–0.1.0-M17)

**BLUF:** **0.1.0-M16** runs the **field tests**: the platform × harness × stage matrix on real stacks (not fixtures) for Claude Code and LangGraph, every 0.1.0 journey end to end, the self-attack pack on field machines, and the **hand-maintained field-test report** (never written by automation). **0.1.0-M17** is **release readiness**: the full release gate, the security audit, the docs and claims audit, the release artifacts, first-run evidence on a clean machine, PyPI and the **`v0.1.0` tag**.

> **Standard exit criteria + closure apply to every milestone** — see the [index](wbs-v0.1.0-index.md): **`.D0`** first, then implement, then **`.T` · `.C` ≥ 95% · `.L` · `.CR` · `.D` · `.CI` (push to `feat-v0.1.0`) · `.W`**.

---

## Milestone 0.1.0-M16 — Field tests

**Goal:** exercise agentgovern on **real stacks** across macOS and Linux × Claude Code and a LangGraph agent × guard, approve and record, run every 0.1.0 journey (J2, J3, J4, J5, J13, J22) end to end, run the self-attack pack with witnesses, and record per-case verdicts (PASS / WARN / FAIL / NOT RUN) in a **hand-maintained report**.

**Journeys:** the 0.1.0 journeys (field validation) · **PRDs:** [04](../../prd/04-users-and-cujs.md), [07](../../prd/07-success-metrics.md), [17](../../prd/17-test-strategy.md), [18](../../prd/18-standards-and-claims.md)

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 16.D0 | **Field-test plan + matrix** | Platform × harness and framework (Claude Code, LangGraph) × stage (guard, approve, record) × hook-surface matrix; per-case steps; verdict classes; evidence-capture rules; which journeys each case covers | `docs/field-test/0.1.0/FIELD_TEST_PLAN.md` | matrix reviewed before running | #563 | all | IN-81 |
| 16.1 | Matrix definition | Name every case: supported, expected-degraded (`partial-layer`, `enforced_by: none`) and not-supported, per platform and harness | matrix | matrix complete and honest | #564 | all | IN-80 |
| 16.2 | Journey runs | Execute every 0.1.0 journey on a clean machine per platform, networking disabled except export journeys; capture decisions, approvals and evidence bundles | run artifacts | each journey has an artifact | #565 | all | X-2 |
| 16.3 | Harness verification runs | LangGraph live for guard and approve; Claude Code fixture-verified on the golden corpus, not run live (design Q24); results feed the compatibility table | run records | LangGraph live rows backed by run ids; Claude Code rows `fixture-verified` (G18, 0.1.0 part) | #566 | J3 | IN-81 |
| 16.6 | Attack runs on real stacks (0.1.0 part) | The self-attack pack (0.1.0 cases) on the field machines with witnesses | results files | 0 self-attack misses on the 0.1.0 cases (G15, 0.1.0 part) | #569 | — | AT-8 |
| 16.8 | Field-test report (hand-maintained) | Written from the runs: per-case verdicts, notes, found-issues table; marked `HAND-MAINTAINED`; automation may never write, regenerate or delete it | `docs/field-test/0.1.0/FIELD_TEST_REPORT.md` | committed and hand-maintained | #571 | all | IV-19 |
| 16.T | Tests | Field cases re-expressed as regression tests where automatable | tests | automatable cases in the suite | #573 | — | — |
| 16.C | Coverage gate | Coverage ≥ 95% (unchanged) | report | ≥ 95% | #574 | — | — |
| 16.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #575 | — | — |
| 16.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #576 | — | — |
| 16.D | Docs | Field-test plan and report, self-attack results linked | docs | docs updated + linked here | #577 | — | — |
| 16.CI | Commit & push | On `feat-v0.1.0` | git | pushed | — | — | — |
| 16.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] Every supported matrix case passes; degraded and not-supported rows are honest
- [ ] Every 0.1.0 journey passes (G1, 0.1.0 part); the self-attack pack meets its gate on real machines
- [ ] The field-test report is committed and **hand-maintained**; no open blocker

---

## Milestone 0.1.0-M17 — Release readiness (tags `v0.1.0`)

**Goal:** the release gate. Verify every gate in [PRD 07](../../prd/07-success-metrics.md) whose Release column names 0.1.0, and the index release gate; publish the stated limits of 0.1.0 ([PRD 09 §3](../../prd/09-roadmap.md)); run the security audit, audit docs and claims against the claims ledger, produce and sign every release artifact in [PRD 24](../../prd/24-schemas-release-supply-chain.md), capture first-run evidence, publish to PyPI and **tag `v0.1.0`** on 2026-12-15.

**Journeys:** — (release) · **PRDs:** [07](../../prd/07-success-metrics.md), [09](../../prd/09-roadmap.md), [16](../../prd/16-versioning-and-compatibility.md), [18](../../prd/18-standards-and-claims.md), [24](../../prd/24-schemas-release-supply-chain.md) · **Decisions:** D-16

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 17.D0 | **Release plan** | Version pin, gate checklist, artifact list, signing and provenance steps, PyPI publish, rollback | `docs/release/0.1.0/RELEASE_PLAN.md` | reviewed before release | #578 | — | — |
| 17.1 | Release gate checklist | Verify every PRD 07 gate marked 0.1.0 (including the 0.1.0 parts of G1, G15, G18, GB2, GB3) and the index release gate, each green with its artifact link; confirm nothing in 0.1.0 is paywalled (self-attack, evidence and verification are free); the README and limitations register state the 0.1.0 limits, each naming 0.1.1 | checklist | every item green; nothing moved without a PRD 10 decision | #579 | — | EN-77 |
| 17.2 | Security audit (0.1.0 part) | Self-attack results (misses included), threat-model review against every STRIDE row 0.1.0 ships, answer authentication review, disclosure files | audit | no open critical; misses published | #580 | — | AT-8 |
| 17.4 | Release artifacts (0.1.0 part) | Package, signatures, SLSA provenance, SBOM, compatibility table (Claude Code, LangGraph), benchmarks, self-attack results, limitations register, schema ids, security audit, verification keys | artifacts | all present (G34); signed release, SBOM and provenance verified (G22, PRD 10 D-72) | #582 | — | AT-73 |
| 17.5 | Supply-chain hygiene | Hash-pinned dependencies, SHA-pinned actions, DCO on every commit, `security.txt`, CVE path, Scorecard recorded | CI + files | Scorecard grade recorded | #583 | — | X-13 |
| 17.6 | First-run evidence | Clean-machine transcript: `pip install agentgovern-core[langgraph]` → declare tools → `agentgovern policy init --from-tools` → shadow → enforce → a guarded LangGraph call → a terminal approval → evidence bundle verified offline; and Claude Code guarded and approved through `agentgovern init` | transcript | reproduces on a clean macOS and Linux machine | #584 | J2 | X-2 |
| 17.7 | Publish + tag | PyPI `agentgovern-core==0.1.0` with the `[langgraph]` extra, GitHub release with artifacts, **tag `v0.1.0`** | release | install works from PyPI; tag pushed | #585 | — | X-1 |
| 17.T | Tests | Release smoke on the published artifact; first-run reproducibility | tests | published artifact installs and passes smoke | #586 | — | — |
| 17.C | Coverage gate | Final coverage ≥ 95% on the release commit | report | ≥ 95% | #587 | — | — |
| 17.L | Lint & type gate | `ruff` zero; `mypy --strict` clean on the release commit | CI | zero violations | #588 | — | — |
| 17.CR | Code review | Final review; findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #589 | — | — |
| 17.D | Docs | Release notes, compatibility table, coverage matrix, limitations register, roadmap link | docs | docs updated + linked here | #590 | — | — |
| 17.CI | Commit & push | Release commit and tag on `feat-v0.1.0` | git | pushed | — | — | — |
| 17.W | Update WBS | Final checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] Every PRD 07 gate marked 0.1.0 green; security audit clean
- [ ] Every release artifact shipped; first-run evidence reproduces on a clean machine; the 0.1.0 limits are published
- [ ] **`v0.1.0` tagged; PyPI published**

---

Part 9 green ⇒ **agentgovern 0.1.0 shipped**. Work after 0.1.0 follows [PRD 09](../../prd/09-roadmap.md).
