# WBS 0.1.0 — Part 9: Field Tests & Release (M16–M17)

**BLUF:** **M16** runs the **field tests**: the platform × harness × stage matrix on real stacks (not fixtures), every must journey end to end, the four stop demos, the approver study, a design-partner evaluation by someone who did not build it, and the **hand-maintained field-test report** (never written by automation). **M17** is **release readiness**: the full release gate, the security audit, the docs and claims audit, the release artifacts, first-run evidence on a clean machine, PyPI and the **`v0.1.0` tag**.

> **Standard exit criteria + closure apply to every milestone** — see the [index](wbs-v0.1.0-index.md): **`.D0`** first, then implement, then **`.T` · `.C` ≥ 95% · `.L` · `.CR` · `.D` · `.CI` (push to `main`) · `.W`**.

---

## Milestone M16 — Field tests

**Goal:** exercise agentgovern on **real stacks** across macOS and Linux × Claude Code and Codex CLI × guard, approve, credential, stop and record × with and without hooks, run every must journey (J1–J33 where must) end to end, validate the demos and the approver study, have a non-author run the evaluation, and record per-case verdicts (PASS / WARN / FAIL / NOT RUN) in a **hand-maintained report**.

**Journeys:** all must journeys (field validation) · **PRDs:** [04](../../prd/04-users-and-cujs.md), [07](../../prd/07-success-metrics.md), [17](../../prd/17-test-strategy.md), [18](../../prd/18-standards-and-claims.md)

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 16.D0 | **Field-test plan + matrix** | Platform × harness × stage × hook-surface matrix; per-case steps; verdict classes; evidence-capture rules; which journeys each case covers | `docs/field-test/0.1.0/FIELD_TEST_PLAN.md` | matrix reviewed before running | #563 | all | IN-81 |
| 16.1 | Matrix definition | Name every case: supported, expected-degraded (`partial-layer`, `enforced_by: none`) and not-supported, per platform and harness | matrix | matrix complete and honest | #564 | all | IN-80 |
| 16.2 | Journey runs | Execute every must journey on a clean machine per platform, networking disabled except export journeys; capture decisions, approvals, receipts, bundles | run artifacts | each journey has an artifact | #565 | all | X-2 |
| 16.3 | Live harness runs | Claude Code and Codex CLI live for guard, approve, credential and stop; results feed the compatibility table as `live-verified` | run records | live rows backed by run ids (G18) | #566 | J1 | IN-81 |
| 16.4 | Demo validation | The four stop demos and the reference demo agent end to end by a non-author, each within its timing budget and with the predicted receipt status | demo logs | all pass (G33) | #567 | J6 | EN-75, DE-65 |
| 16.5 | Approver study run | The pre-registered study with real participants on the frozen card set | results file | ≥ 9/10 correct, median < 15 s, p90 < 25 s (G24) | #568 | J3 | AP-80 |
| 16.6 | Attack runs on real stacks | Launch packs, self-attack pack and rehearsal on the field machines with witnesses | results files | 0 self-attack misses; rehearsal p95 ≤ 1 s, 0 survivors | #569 | J16 | AT-7, AT-8, AT-23 |
| 16.7 | Design-partner evaluation | A non-author installs, guards, approves, stops and verifies on their own stack in one week, answering a fixed question list | eval report | ≥ 1 evaluation completed | #570 | J1 | X-2 |
| 16.8 | Field-test report (hand-maintained) | Written from the runs: per-case verdicts, notes, found-issues table; marked `HAND-MAINTAINED`; automation may never write, regenerate or delete it | `docs/field-test/0.1.0/FIELD_TEST_REPORT.md` | committed and hand-maintained | #571 | all | IV-19 |
| 16.9 | Miss triage | Classify every finding: blocker, defect, feature, out of scope; blockers fixed before M17 | triage log | every finding classified; no open blocker | #572 | all | AT-60 |
| 16.T | Tests | Field cases re-expressed as regression tests where automatable | tests | automatable cases in the suite | #573 | — | — |
| 16.C | Coverage gate | Coverage ≥ 95% (unchanged) | report | ≥ 95% | #574 | — | — |
| 16.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #575 | — | — |
| 16.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #576 | — | — |
| 16.D | Docs | Field-test plan and report, demo evidence, study results linked | docs | docs updated + linked here | #577 | — | — |
| 16.CI | Commit & push | On `main` | git | pushed | — | — | — |
| 16.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] Every supported matrix case passes; degraded and not-supported rows are honest
- [ ] Demos, approver study, attack runs and rehearsal meet their gates on real machines
- [ ] The field-test report is committed and **hand-maintained**; no open blocker

---

## Milestone M17 — Release readiness (tags `v0.1.0`)

**Goal:** the release gate. Verify every gate in [PRD 07](../../prd/07-success-metrics.md) (G1–G40) and the index release gate, run the security audit, audit docs and claims against the claims ledger, produce and sign every release artifact in [PRD 24](../../prd/24-schemas-release-supply-chain.md), capture first-run evidence, publish to PyPI and **tag `v0.1.0`** on 2026-12-15.

**Journeys:** — (release) · **PRDs:** [07](../../prd/07-success-metrics.md), [09](../../prd/09-roadmap.md), [16](../../prd/16-versioning-and-compatibility.md), [18](../../prd/18-standards-and-claims.md), [24](../../prd/24-schemas-release-supply-chain.md) · **Decisions:** D-16

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 17.D0 | **Release plan** | Version pin, gate checklist, artifact list, signing and provenance steps, PyPI publish, rollback | `docs/release/0.1.0/RELEASE_PLAN.md` | reviewed before release | #578 | — | — |
| 17.1 | Release gate checklist | Verify G1–G40 and the index release gate; each green with its artifact link | checklist | every item green; nothing waived without a recorded reason | #579 | — | — |
| 17.2 | Security audit | Self-attack results (misses included), threat-model review against every STRIDE row, trigger and answer authentication review, supply-chain attestations, disclosure files | audit | no open critical; misses published | #580 | — | AT-8 |
| 17.3 | Docs and claims audit | Every README and doc claim maps to a claim id with a green artifact; forbidden phrases checked; stale-doc sweep; numbers traced to results files | audit | 0 unmatched claims; 0 forbidden (G21) | #581 | — | IV-20 |
| 17.4 | Release artifacts | Package, signatures, SLSA provenance, SBOM, agent BOM, compatibility table, benchmarks, attack results and attestation, coverage matrix, limitations register, rehearsal and revoke numbers with hardware, approver study result, adapter matrix (third-party adapters listed in a generated `docs/reference/adapters.md`, D-55), schema ids, deprecations, security audit, verification keys | artifacts | all present and signed (G22, G34) | #582 | — | AT-73, AT-65 |
| 17.5 | Supply-chain hygiene | Hash-pinned dependencies, SHA-pinned actions, DCO on every commit, `security.txt`, CVE path, Scorecard recorded | CI + files | Scorecard grade recorded | #583 | — | X-13 |
| 17.6 | First-run evidence | Clean-machine transcript: `pip install agentgovern-core` → `agentgovern init` → first guarded call → an approval → a brokered call → a stop with receipt → `prove` → evidence bundle verified offline, within the 15-minute promise | transcript | reproduces on a clean macOS and Linux machine (G19) | #584 | J1 | X-2 |
| 17.7 | Publish + tag | PyPI `agentgovern-core==0.1.0`, `npx agentgovern` launcher, GitHub release with artifacts, **tag `v0.1.0`** | release | install works from PyPI; tag pushed | #585 | — | X-1 |
| 17.T | Tests | Release smoke on the published artifact; first-run reproducibility | tests | published artifact installs and passes smoke | #586 | — | — |
| 17.C | Coverage gate | Final coverage ≥ 95% on the release commit | report | ≥ 95% | #587 | — | — |
| 17.L | Lint & type gate | `ruff` zero; `mypy --strict` clean on the release commit | CI | zero violations | #588 | — | — |
| 17.CR | Code review | Final review; findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #589 | — | — |
| 17.D | Docs | Release notes, compatibility table, coverage matrix, limitations register, roadmap link | docs | docs updated + linked here | #590 | — | — |
| 17.CI | Commit & push | Release commit and tag on `main` | git | pushed | — | — | — |
| 17.W | Update WBS | Final checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] Gates G1–G40 green; security audit clean; claims audit clean
- [ ] Every release artifact shipped and signed; first-run evidence reproduces in 15 minutes
- [ ] **`v0.1.0` tagged; PyPI published**

---

Part 9 green ⇒ **agentgovern 0.1.0 shipped**. Work after 0.1.0 follows [PRD 09](../../prd/09-roadmap.md).
