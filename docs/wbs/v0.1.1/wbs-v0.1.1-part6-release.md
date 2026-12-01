# WBS 0.1.1 — Part 6: Release (0.1.1-M10)

**BLUF:** **0.1.1-M10** — Release readiness (tags `v0.1.1`).

> **Standard exit criteria + closure apply to every milestone** — see the [index](wbs-v0.1.1-index.md): **design docs first (`.D0`)**, then implement one ticket at a time (test first), then close with **`.T` tests · `.C` coverage ≥ 95% · `.L` lint + `mypy --strict` · `.CR` review · `.D` docs · `.CI` commit + push to `feat-v0.1.0` · `.W` WBS checkpoint**.

---

## Milestone 0.1.1-M10 — Release readiness (tags `v0.1.1`)

**Goal:** The 0.1.1 release gate: every PRD 07 row marked 0.1.1 and GB1–GB8 green with every 0.1.0 gate still green, the integration contract, the security and claims audits, signed artifacts, first-run evidence, and the `v0.1.1` tag.

**Journeys:** — (release) · **PRDs:** [07](../../prd/07-success-metrics.md) · [09](../../prd/09-roadmap.md) · [16](../../prd/16-versioning-and-compatibility.md) · [18](../../prd/18-standards-and-claims.md) · [24](../../prd/24-schemas-release-supply-chain.md)

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 10.D0 | **Design docs first** | Release plan: version pin, gate checklist, artifact list, signing and provenance, PyPI publish, rollback | `docs/release/0.1.1/RELEASE_PLAN.md` | reviewed before implementation starts | #650 | — | — |
| 10.1 | Integration contract page | One screen, linked first from the README: you bring / agentgovern provides / the boundary / failure behaviour / not yet covered with its release; every 'provides' item links to its feature | `docs/integration-contract.md` | fits one screen; every 'not yet' names a release; a design partner can say which parts they still own | #651 | J34 | BX-18 |
| 10.2 | Release gate checklist | Every PRD 07 row marked 0.1.1, GB1–GB8, and every 0.1.0 gate re-checked, each with its artifact | checklist | every item green; nothing moved without a PRD 10 decision | #652 | — | — |
| 10.3 | Security audit | Self-attack results with misses; threat-model rows for credentials, stop, webhook and triggers; answer and trigger authentication review; supply-chain attestations | audit | no open critical | #653 | — | AT-8 |
| 10.4 | Docs and claims audit | Every README and doc claim maps to a green artifact; the 0.1.0 stated limits removed only where 0.1.1 delivers them; numbers traced to results files | audit | 0 unmatched claims; 0 forbidden phrases (G21) | #581 | — | IV-20 |
| 10.5 | Release artifacts | Package, signatures, provenance, SBOM, compatibility table, benchmarks, attack results, limitations register, revoke and stop numbers with hardware | artifacts | signed release, SBOM and provenance (G22); limitations register published (G34) | #654 | — | — |
| 10.6 | First-run evidence | Clean-machine transcript of J34: install → declare → `policy init` → tests → shadow → enforce → container → webhook approval → lease → revoke → stop → evidence verified offline | transcript | reproduces in ≤ 30 min | #655 | J34 | — |
| 10.7 | Publish + tag | PyPI `agentgovern-core==0.1.1` with extras `[langgraph]`, `[langchain]`, `[pydantic-ai]`, `[openai-agents]`; GitHub release with artifacts; **tag `v0.1.1`** | release | install works from PyPI; tag pushed | #656 | — | — |
| 10.T | Tests | Tests for every new path, each naming its requirement id | tests | all new paths covered | #657 | — | — |
| 10.C | Coverage gate | Coverage ≥ 95% on this milestone's modules | report | ≥ 95% | #658 | — | — |
| 10.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #659 | — | — |
| 10.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #660 | — | — |
| 10.D | Docs | Design and reference docs updated; traceability rows in [PRD 11](../../prd/11-traceability.md) | docs | docs updated + linked here | #661 | — | — |
| 10.CI | Commit & push | On `feat-v0.1.0`; `git show --stat` checked before push | git | pushed | — | — | — |
| 10.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] Every PRD 07 row marked 0.1.1 and GB1–GB8 green; every 0.1.0 gate still green; audits clean
- [ ] **`v0.1.1` tagged; PyPI published**

---

Part 6 green ⇒ **agentgovern 0.1.1 shipped**. Work after 0.1.1 follows [PRD 09](../../prd/09-roadmap.md).
