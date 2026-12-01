# WBS 0.1.1 — Part 4: Investigate & Attack testing (0.1.1-M6–0.1.1-M7)

**BLUF:** **0.1.1-M6** — Investigate & report. **0.1.1-M7** — Attack testing & builder tests.

> **Standard exit criteria + closure apply to every milestone** — see the [index](wbs-v0.1.1-index.md): **design docs first (`.D0`)**, then implement one ticket at a time (test first), then close with **`.T` tests · `.C` coverage ≥ 95% · `.L` lint + `mypy --strict` · `.CR` review · `.D` docs · `.CI` commit + push to `feat-v0.1.0` · `.W` WBS checkpoint**.

---

## Milestone 0.1.1-M6 — Investigate & report

**Goal:** Answer "what did that agent do, and why was it allowed?" from the ledger in minutes: `sessions`, `replay`, `tail`, `search`, `explain <decision | session>`, `cost`, `status`, and the claims ledger with its lint.

**Journeys:** J1, J10 · **PRDs:** [05](../../prd/05-features.md) §6 · [18](../../prd/18-standards-and-claims.md)

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 6.D0 | **Design docs first** | Query index, timeline model, `--json` stability, claims ledger format | `docs/design/investigation.md` · `docs/reference/claims.md` | reviewed before implementation starts | #616 | — | — |
| 6.1 | `sessions`, `replay`, `tail` | Sessions with filters and visible `source`; an ordered replay of decisions, approvals, credential use, stops, budgets and tool results that matches the transcript in an automated test; `tail -f` | CLI | sessions equal the framework's `thread_id` values; replay of a refunds session matches what happened | #468 | J1, J10 | IV-1 |
| 6.2 | `search` + query index | Search by tool, outcome, session, time, producer, approval source and identity; stable `--json`; a rebuildable index derived from the ledger | CLI + index | `search --json` stable across runs; no match exits 0 empty | #469 | J10 | IV-2 |
| 6.3 | `explain <decision \| session>` | Deterministic breakdown always; an optional model narrative off by default, labelled AI-generated, citing record ids, refused on a broken chain | CLI | the deciding rule for any deny found in under 10 seconds | #470 | J10 | IV-3 |
| 6.4 | `cost` | Rollups by session, project, model, tool and day from stored usage and the versioned pricing table; unknown models report tokens only | CLI | figures recompute from the record with the table version shown | #474 | J14 | IV-7 |
| 6.5 | `status` + stop readout | `agentgovern status [--stop <id>]` built only from observed data; a field with no source is `unavailable` | CLI | no empty list stands in for missing data | #475 | J7 | IV-8 |
| 6.6 | Claims ledger + lint | Every public capability sentence maps to a claim id with a green artifact; forbidden phrases fail CI | lint | 0 unmatched claims in README and docs (G21) | #478 | — | IV-20 |
| 6.T | Tests | Tests for every new path, each naming its requirement id | tests | all new paths covered | #617 | — | — |
| 6.C | Coverage gate | Coverage ≥ 95% on this milestone's modules | report | ≥ 95% | #618 | — | — |
| 6.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #619 | — | — |
| 6.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #620 | — | — |
| 6.D | Docs | Design and reference docs updated; traceability rows in [PRD 11](../../prd/11-traceability.md) | docs | docs updated + linked here | #621 | — | — |
| 6.CI | Commit & push | On `feat-v0.1.0`; `git show --stat` checked before push | git | pushed | — | — | — |
| 6.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] Replay matches the transcript in an automated test; `search --json` stable
- [ ] Claims lint live in CI (G21)

---

## Milestone 0.1.1-M7 — Attack testing & builder tests

**Goal:** Builders and reviewers can prove the governance holds: the full self-attack pack, waivers, the reduced rehearsal on the three examples, the builder test kit, and `agentgovern test` as one CI step.

**Journeys:** J12, J34 · **PRDs:** [05](../../prd/05-features.md) §7, §9 · [17](../../prd/17-test-strategy.md) · [25](../../prd/25-threat-model.md)

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 7.D0 | **Design docs first** | Self-attack cases for budgets and stops, waiver format, reduced rehearsal, test-kit fixtures and `agentgovern test` report format | `docs/design/builder-tests.md` · `docs/design/self-attack.md` | reviewed before implementation starts | #622 | — | — |
| 7.1 | Self-attack: budget, stop and receipt cases | Add budget splitting, stop suppression and receipt forgery to the self-attack pack, each with an independent check of its effect; results published with misses | pack cases | 0 misses on every case (G15) | #623 | — | AT-8, AT-4 |
| 7.2 | Waivers | Signed, scoped, expiring waivers naming approvers and a compensating control; the result stays `missed` with `waived: <id>`; red again at expiry | waivers | an expired waiver fails the run | #501 | J12 | AT-31 |
| 7.3 | Rehearsal, reduced form | `agentgovern rehearse` against the three reference examples: raise → resolve → fan out → confirm → snapshot → receipt, alert to full stop timed; runs in CI on every release. The full method on pinned hardware is not in 0.1.1 | rehearsal runner | ≤ 1 s p95 and 0 survivors on each example (G10, G11 reduced) | #534 | J6 | AT-23 |
| 7.4 | Builder test kit | Pytest plugin: `governed(policy=..., approver=...)` with `auto-deny`, `auto-approve` or a script; assertion helpers; fake credential backend and leases; frozen clock; in-memory ledger; golden decision snapshots; no network, no model | pytest plugin | refunds tests prove allow under threshold, ask over it, deny at deadline, deny for an unknown customer; offline and identical on repeat runs (GB7) | #624 | J12, J34 | BX-15 |
| 7.5 | `agentgovern test` | One command: the builder's governance tests, golden decisions and the launch policy packs against the declared tools; drift (undeclared tools, uncovered declarations); visible expiring waivers; published exit codes and a JSON report | CLI | making refunds over the threshold stop asking fails the run naming rule and case (GB7); an undeclared tool is reported as drift | #625 | J12, J34 | BX-16 |
| 7.T | Tests | Tests for every new path, each naming its requirement id | tests | all new paths covered | #626 | — | — |
| 7.C | Coverage gate | Coverage ≥ 95% on this milestone's modules | report | ≥ 95% | #627 | — | — |
| 7.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #628 | — | — |
| 7.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #629 | — | — |
| 7.D | Docs | Design and reference docs updated; traceability rows in [PRD 11](../../prd/11-traceability.md) | docs | docs updated + linked here | #630 | — | — |
| 7.CI | Commit & push | On `feat-v0.1.0`; `git show --stat` checked before push | git | pushed | — | — | — |
| 7.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] Self-attack pack: 0 misses on every case (G15)
- [ ] Test kit offline and deterministic; a flipped golden deny fails `agentgovern test` (GB7)
