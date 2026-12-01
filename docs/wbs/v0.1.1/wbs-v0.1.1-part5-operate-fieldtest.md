# WBS 0.1.1 — Part 5: Operate & Field tests (0.1.1-M8–0.1.1-M9)

**BLUF:** **0.1.1-M8** — Operate: headless container, runbooks & upgrade. **0.1.1-M9** — Field tests.

> **Standard exit criteria + closure apply to every milestone** — see the [index](wbs-v0.1.1-index.md): **design docs first (`.D0`)**, then implement one ticket at a time (test first), then close with **`.T` tests · `.C` coverage ≥ 95% · `.L` lint + `mypy --strict` · `.CR` review · `.D` docs · `.CI` commit + push to `feat-v0.1.0` · `.W` WBS checkpoint**.

---

## Milestone 0.1.1-M8 — Operate: headless container, runbooks & upgrade

**Goal:** A governed agent runs in production as one container and can be operated: headless single-container mode with health and readiness, runbooks, manual fallbacks per layer, and the upgrade procedure from 0.1.0.

**Journeys:** J34 · **PRDs:** [05](../../prd/05-features.md) §8, §9 · [12](../../prd/12-non-functional-requirements.md) · [16](../../prd/16-versioning-and-compatibility.md) · [23](../../prd/23-approver-identity-and-authority.md)

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 8.D0 | **Design docs first** | Headless mode (entrypoint, config from env and files, volume layout, health and readiness, one-replica lock). Follows PRD 10 D-76 (signed roster file; approvers identified by their channel) | `docs/design/headless.md` · `docs/runbooks/` | reviewed before implementation starts | #631 | — | — |
| 8.1 | Headless single-container mode | `agentgovern run --headless -- <cmd>` as the entrypoint supervising the process tree; config from env and mounted files; no prompts; ledger and approval state on a mounted volume; `/healthz` and `/readyz` (ready only after policy loads and the redaction self-test passes); session context `headless`; reference Dockerfile; a second container on the same store refuses to start | `run --headless` + Dockerfile | the refunds example runs headless with webhook approval, lease, revoke, stop and offline verification (GB4); a restart keeps pending approvals; expiry during downtime denies on start | #632 | J34 | BX-12 |
| 8.2 | Runbooks | `agentgovern runbook --print [--section]`: symptom → action → verification → follow-up for every listed incident; no step ever puts a literal secret in config, env or chat | runbooks | every runbook step exercised (G32) | #550 | — | X-10 |
| 8.3 | Manual fallbacks | Per layer: suspend then kill the process group with platform tools, revoke through the backend or vendor console, terminate the MCP proxy session, last-resort kill and rotate | fallback docs + rehearsal legs | each fallback exercised as a rehearsal leg (G32) | #551 | J6 | X-11 |
| 8.4 | Upgrade procedure | Stop services → back up → install → `doctor` → `verify` → start; a 0.1.0 store is read and verified after upgrade; recipe drift is recorded | procedure + test | a frozen 0.1.0 store upgrades and verifies | #633 | — | X-12 |
| 8.T | Tests | Tests for every new path, each naming its requirement id | tests | all new paths covered | #634 | — | — |
| 8.C | Coverage gate | Coverage ≥ 95% on this milestone's modules | report | ≥ 95% | #635 | — | — |
| 8.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #636 | — | — |
| 8.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #637 | — | — |
| 8.D | Docs | Design and reference docs updated; traceability rows in [PRD 11](../../prd/11-traceability.md) | docs | docs updated + linked here | #638 | — | — |
| 8.CI | Commit & push | On `feat-v0.1.0`; `git show --stat` checked before push | git | pushed | — | — | — |
| 8.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] The refunds example runs headless end to end (GB4)
- [ ] Runbooks and fallbacks exercised (G32); a 0.1.0 store upgrades and verifies

---

## Milestone 0.1.1-M9 — Field tests

**Goal:** The builder MVP on real stacks: the three reference examples, the 0.1.1 field-test matrix, Claude Code live for credential and stop, every 0.1.1 journey end to end, J34 timed runs and the builder gates, the attack and rehearsal runs, and the design-partner week.

**Journeys:** all 0.1.1 journeys (field validation) · **PRDs:** [04](../../prd/04-users-and-cujs.md) · [07](../../prd/07-success-metrics.md) · [17](../../prd/17-test-strategy.md) · [18](../../prd/18-standards-and-claims.md)

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 9.D0 | **Design docs first** | Field-test plan and matrix: platform × framework and harness × stage × laptop and container; per-case steps, verdict classes, evidence capture. Follows PRD 10 D-80 (design partner recruited now; without one GB8 ships open as a miss) | `docs/field-test/0.1.1/FIELD_TEST_PLAN.md` | reviewed before implementation starts | #639 | — | — |
| 9.1 | Reference examples | `examples/`: refunds agent (LangGraph), pull-request agent (LangChain `create_agent`), minimal PydanticAI agent; each with declared tools, policy, tests, an approval, a lease, a stop, an evidence bundle, a Dockerfile, a README and the expected `agentgovern test` output; run in CI on min and latest framework versions | `examples/` | only tool wrapping or one middleware entry changes the agent (GB2); each example's stop ≤ 1 s with 0 survivors | #640 | J34 | BX-17 |
| 9.2 | Compatibility table (0.1.1) | Generated table for LangGraph, LangChain, PydanticAI, OpenAI Agents SDK and Claude Code × guard, record, approve, credential, stop, every cell labelled | table | an unlabelled cell fails the build | #641 | all | IN-80 |
| 9.3 | Claude Code credential and stop, live | Live runs of Claude Code for credential and stop; results feed the table as `live-verified` | run records | live rows backed by run ids (G18) | #386 | J6, J8 | IN-81 |
| 9.4 | Journey runs | Every 0.1.1 journey in PRD 04 §2 end to end on a clean macOS and Linux machine, networking disabled except export journeys | run artifacts | each journey has an artifact (G1); offline run passes (G23); first recorded decision ≤ 15 min (G19) | #642 | all | — |
| 9.5 | J34 timed runs + builder gates | J34 by a builder new to agentgovern on a clean machine, five timed runs; GB1–GB7 measured from results files | results files | median ≤ 30 min (GB1); GB2–GB7 green | #643 | J34 | BX-19 |
| 9.6 | Attack and rehearsal runs | Full self-attack pack and the reduced rehearsal on the field machines with witnesses | results files | 0 self-attack misses; stop ≤ 1 s p95 and 0 survivors on the three examples | #536 | J6 | AT-8, AT-23 |
| 9.7 | Design-partner week | One outside builder runs the refunds agent, or their own, for a week and files a friction report against a fixed question list | friction report | report filed (GB8) | #570 | J34 | BX-19 |
| 9.8 | Field-test report (hand-maintained) | Written from the runs: per-case verdicts, notes, found-issues table; marked `HAND-MAINTAINED`; automation never writes, regenerates or deletes it | `docs/field-test/0.1.1/FIELD_TEST_REPORT.md` | committed and hand-maintained | #644 | all | — |
| 9.9 | Miss triage | Classify every finding: blocker, defect, feature, out of scope; blockers fixed before 0.1.1-M10 | triage log | no open blocker | #572 | all | — |
| 9.T | Tests | Tests for every new path, each naming its requirement id | tests | all new paths covered | #645 | — | — |
| 9.C | Coverage gate | Coverage ≥ 95% on this milestone's modules | report | ≥ 95% | #646 | — | — |
| 9.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #647 | — | — |
| 9.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #648 | — | — |
| 9.D | Docs | Design and reference docs updated; traceability rows in [PRD 11](../../prd/11-traceability.md) | docs | docs updated + linked here | #649 | — | — |
| 9.CI | Commit & push | On `feat-v0.1.0`; `git show --stat` checked before push | git | pushed | — | — | — |
| 9.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] Every supported matrix case passes; degraded and not-supported rows are honest
- [ ] GB1–GB8 green from results files; field-test report committed and hand-maintained; no open blocker
