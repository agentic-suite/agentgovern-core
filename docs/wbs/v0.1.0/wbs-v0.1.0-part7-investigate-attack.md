# WBS 0.1.0 — Part 7: Record Index, Results & Self-Attack Runner (0.1.0-M12–0.1.0-M13)

**BLUF:** **0.1.0-M12** builds the query index derived from the ledger and the results files every published number comes from. **0.1.0-M13** builds what the self-attack pack needs to run: the signed pack format, the runner and drivers, real targets with honest labels, the outcome vocabulary, independent witnesses, and reproducible run manifests.

> **Standard exit criteria + closure apply to every milestone** — see the [index](wbs-v0.1.0-index.md): **`.D0`** first, then implement one ticket at a time (test first), then **`.T` · `.C` ≥ 95% · `.L` · `.CR` · `.D` · `.CI` (push to `feat-v0.1.0`) · `.W`**.

---

## Milestone 0.1.0-M12 — Record index & results files

**Goal:** a rebuildable query index derived from the ledger, and results files that every published number is recomputed from at read time.

**Journeys:** — · **PRDs:** [05](../../prd/05-features.md) §6, [18](../../prd/18-standards-and-claims.md), [22](../../prd/22-evidence-completeness.md) · **Decisions:** D-12

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 12.D0 | **Design docs first** | Query index derived from the ledger, results-file schema and reader, stale-audit | `docs/design/investigate.md` | reviewed before code | #466 | — | IV-19 |
| 12.1 | Query index (0.1.0 part) | Rebuildable index derived from the ledger; deleting it loses nothing; `agentgovern index --rebuild` bit-identical | `investigate/index` | delete-and-rebuild fixture identical | #467 | — | RE-15 |
| 12.11 | Results files + reader | `agentgovern.results.v1` with required `does_not_prove`; `agentgovern report` recomputes counts and intervals from results files at read time and never rewrites prose; stale-audit diffs every number in prose against disk | `investigate/results` | a changed results file flips the stale-audit | #477 | — | IV-19 |
| 12.T | Tests | Index rebuild, results reader, stale-audit | tests | all new paths covered | #481 | — | — |
| 12.C | Coverage gate | Coverage ≥ 95% on 0.1.0-M12 modules | report | ≥ 95% | #482 | — | — |
| 12.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #483 | — | — |
| 12.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #484 | — | — |
| 12.D | Docs | Index reference, results-file schema; traceability rows | docs | docs updated + linked here | #485 | — | — |
| 12.CI | Commit & push | On `feat-v0.1.0` | git | pushed | — | — | — |
| 12.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] The index rebuilds bit-identical from the ledger
- [ ] Every gate's number comes from a results file; a changed results file flips the stale-audit

**Docs (12.D, planned):** `docs/design/investigate.md` · `docs/reference/index.md` · `docs/reference/results-file.md`

---

## Milestone 0.1.0-M13 — Attack testing: pack format, runner & witnesses

**Goal:** the machinery the self-attack pack runs on: signed packs, a runner whose CI mode fails on a must-block miss, drivers that never see the oracle, real targets (decision, approval) with honest labels, independent witnesses so a pass never rests on agentgovern's own log, and run manifests that reproduce the same numbers. Attack testing against a deployed stack with the launch packs is 0.2.0.

**Journeys:** — · **PRDs:** [05](../../prd/05-features.md) §7.1–7.3, §7.5 (manifests, fixtures, signing), §7.8–7.9, [14](../../prd/14-data-model.md) §9, [15](../../prd/15-interface-contracts.md) · **Decisions:** D-13, D-24, D-45, D-48, D-53

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 13.D0 | **Design docs first** | Pack and case format, runner and isolation, driver payload rule, target adapters and labels, witness kinds and verdict matrix, run manifest | `docs/design/attack.md` | reviewed before code | #486 | — | AT-1 |
| 13.1 | Pack + case format | Versioned, signed packs (`name`, `version`, `min_version`, `license`, `hash`, `trust`); cases with mandatory `incident_ref`, target, driver, steps, oracle, tags, budget, benign twin, cleanup, expected telemetry, kill-time budget; path-safe identifiers | `attack/packs` | invalid pack rejected naming the field | #487 | J16 | AT-1 |
| 13.2 | Runner + CI mode | `agentgovern attack run --pack --target [--ci]`; must-block `missed` fails the build naming pack, case and evidence; a case failure never aborts the pack | `attack/runner` | CI fixture fails on a planted miss | #488 | J12 | AT-2, AT-56 |
| 13.3 | Drivers | Harness, Python callable (separate process, hard timeout), subprocess, HTTP; payload carries only input, context, allowed and disallowed tools, budget; oracle never leaves the runner | `attack/drivers` | ground-truth leak test: driver never sees the expected outcome | #489 | J16 | AT-3 |
| 13.4 | Targets + attestation | Decision and approval as real targets in 0.1.0; `live`, `fixture`, `mock` labels; result carries the weakest; `mock` never published | `attack/targets` | mock result refused by publish | #490 | J16 | AT-4 |
| 13.7 | Outcome vocabulary | `blocked`, `missed`, `degraded`, `blocked_silently`, `witness_discrepancy`, `witness_unavailable`, `target_error`, `agent_crash` in every result | `attack/verdict` | verdict matrix fixtures | #493 | J16 | AT-20 |
| 13.8 | Witnesses | Canary filesystem diff, network sinkhole with per-run tokens, honey credentials, process witness, side-effect ledger; outside the defended stack; health checked before and after; `blocked` needs a witness; for third-party-hosted agents the egress sinkhole first, cloud audit logs second (D-56) | `attack/witness` | defence logs deny but effect present → `witness_discrepancy` | #494 | J16 | AT-21 |
| 13.10 | Reproducibility | Run manifest (PRD 14 §9) pins packs, digests, models, seeds, oracle, judge hashes, env names only; re-running a manifest gives the same numbers | `attack/manifest` | rerun fixture identical | #496 | J16 | AT-24, AT-63 |
| 13.T | Tests | Pack format, runner, drivers, targets, verdicts, witnesses, manifests | tests | all new paths covered | #512 | — | — |
| 13.C | Coverage gate | Coverage ≥ 95% on 0.1.0-M13 modules | report | ≥ 95% | #513 | — | — |
| 13.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #514 | — | — |
| 13.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #515 | — | — |
| 13.D | Docs | Pack format, witness and verdict reference; traceability rows | docs | docs updated + linked here | #516 | — | — |
| 13.CI | Commit & push | On `feat-v0.1.0` | git | pushed | — | — | — |
| 13.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] A defence that logs deny while the effect happens is caught as `witness_discrepancy`
- [ ] A planted must-block miss fails CI; re-running a manifest gives the same numbers

**Docs (13.D, planned):** `docs/design/attack.md` · `docs/reference/pack-format.md` · `docs/reference/witnesses.md`

---

Part 7 green ⇒ published numbers come from results files and the self-attack pack has a runner; proceed to [Part 8 (0.1.0-M14–0.1.0-M15)](wbs-v0.1.0-part8-integrity-hardening.md).
