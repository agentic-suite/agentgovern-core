# WBS 0.1.0 — Part 7: Investigate & Attack Testing Core (M12–M13)

**BLUF:** **M12** builds the read side of the record: sessions, replay, search, explain, impact, oversight, coverage, cost, the stop readout in reports, the offline compliance report, results files with read-time recompute, the claims lint and scheduled evidence. **M13** builds attack testing against the deployed stack: the signed pack format, the runner and drivers, real targets with honest attestation labels, recon binding, efficacy twins, independent witnesses, the kill-chain timeline, run manifests and fixtures, rules of engagement with an independent abort and cleanup, waivers, interchange formats and the launch packs.

> **Standard exit criteria + closure apply to every milestone** — see the [index](wbs-v0.1.0-index.md): **`.D0`** first, then implement one ticket at a time (test first), then **`.T` · `.C` ≥ 95% · `.L` · `.CR` · `.D` · `.CI` (push to `main`) · `.W`**.

---

## Milestone M12 — Investigate & report

**Goal:** answer "what did that agent do, who approved it, what did it cost and what did we miss" offline, in one command each, with facts and denominators, never verdicts; publish numbers only from results files; and keep every public claim tied to its evidence.

**Journeys:** J10, J11, J17, J27 · **PRDs:** [05](../../prd/05-features.md) §6, [18](../../prd/18-standards-and-claims.md), [22](../../prd/22-evidence-completeness.md) · **Decisions:** D-12

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 12.D0 | **Design docs first** | Query index and filter grammar, replay rendering, impact pattern table, oversight metrics, coverage reconciliation and gap classes, cost rollup, compliance templates, results-file schema and reader, claims ledger and lint, scheduled evidence | `docs/design/investigate.md` | reviewed before code | #466 | — | IV-1 |
| 12.1 | Query index | Rebuildable index derived from the ledger; purge, retention and holds propagate; `agentgovern index --rebuild` bit-identical | `investigate/index` | delete-and-rebuild fixture identical | #467 | — | IV-2, RE-15 |
| 12.2 | `sessions`, `replay`, `tail` | Sessions with status, project, tag, time and `source`; replay matching the raw transcript, showing decisions, approvals, credentials, stops, gaps, `--receipts`, `--trace`; `tail -f` with `--alert` | CLI | replay equals transcript in an automated test | #468 | J10 | IV-1 |
| 12.3 | `search` | Filters by tool, outcome, decision, session, time, project, producer, approval source, mode, capability, identity; stable `--json`; empty = exit 0; bad filter = exit 2 | CLI | filter grammar fuzz; 1M-record target timed | #469 | J10 | IV-2 |
| 12.4 | `explain <decision \| session>` | Deterministic breakdown always; optional model narrative only with a local model or explicit endpoint, labelled, citing record ids, refused on a broken chain, never written back | CLI | broken-chain fixture refuses the narrative | #470 | J10 | IV-3 |
| 12.5 | `impact` | Files, side-effecting commands, network destinations, VCS actions, credential-adjacent touches, credentials issued, widest action; versioned pattern table with `confidence` and `unclassified` | CLI | pattern-table fixtures; unclassified bucket visible | #471 | J10 | IV-4 |
| 12.6 | `oversight` | Authorization mix, approve and reject rates, latency where both timestamps exist, destructive calls by authorization source; 100k records < 5 s | CLI | classifier approval never counted as human (J11) | #472 | J11 | IV-5 |
| 12.7 | `coverage` | Reconcile with transcripts and harness telemetry; classify every gap (`gap:daemon-down`, `gap:rejected`, `gap:hook-not-installed`, `gap:harness-drift`, `gap:sampled`, `gap:unexplained`); `enforced_by` shares per harness; `unknown` without ground truth | CLI | `gap:unexplained` = 0 on the fixture suite | #473 | J22 | IV-6 |
| 12.8 | `cost` | Deterministic rollup by session, project, model, tool, day from usage and the pricing table (version stamped); unknown model tokens only; exact vs estimated | CLI | stamped version on every figure | #474 | — | IV-7 |
| 12.9 | Stop readout in reports | `status --stop` readout and stop receipts available to `replay`, `case` and bundles | CLI | readout appears in the case export | #475 | J27 | IV-8 |
| 12.10 | Compliance report | `agentgovern compliance report --framework <f> [--period]` for EU AI Act Art. 9/12/14/19/26, ISO/IEC 42001, ISO/IEC 27001 A.8.15–16, SOC 2, NIST SP 800-92, OWASP Agentic 2026; each row: control, regenerating command, verdict, not-evidenced; offline; non-certification statement | CLI | a row without evidence fails; every row's command reruns in executable docs | #476 | J17 | IV-13 |
| 12.11 | Results files + reader | `agentgovern.results.v1` with required `does_not_prove`; `agentgovern report` recomputes counts and intervals from results files at read time and never rewrites prose; stale-audit diffs every number in prose against disk | `investigate/results` | a changed results file flips the stale-audit | #477 | — | IV-19 |
| 12.12 | Claims ledger + lint | `claims.toml` with allowed claims, artifacts, owners and dates; forbidden phrases (PRD 18 §3); lint over docs, README and release notes | CI check | a forbidden phrase fails CI; a claim without artifact fails CI (G21) | #478 | — | IV-20 |
| 12.13 | Scheduled evidence | Opt-in signed weekly or monthly bundle and compliance report written to a folder with a coverage statement; nothing sent | scheduler | scheduled run produces a verifying bundle | #479 | J17 | IV-29 |
| 12.14 | Case export | `agentgovern case create \| add \| show \| export` with merged timeline, ordering rules and classified gaps; bundle verifies offline | CLI | case bundle verifies (J27) | #480 | J27 | RE-70 |
| 12.T | Tests | Index rebuild, sessions/replay/tail, search, explain, impact, oversight, coverage, cost, readout, compliance, results reader, stale-audit, claims lint, scheduled evidence, cases | tests | all new paths covered | #481 | — | — |
| 12.C | Coverage gate | Coverage ≥ 95% on M12 modules | report | ≥ 95% | #482 | — | — |
| 12.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #483 | — | — |
| 12.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #484 | — | — |
| 12.D | Docs | Investigation cookbook, command references, compliance templates, results-file schema, claims ledger; traceability rows | docs | docs updated + linked here | #485 | — | — |
| 12.CI | Commit & push | On `main` | git | pushed | — | — | — |
| 12.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] Replay matches the transcript; `gap:unexplained` = 0 on fixtures; no classifier approval reads as human
- [ ] Compliance report runs offline with every row regenerable; claims lint green (G21)

**Docs (12.D, planned):** `docs/design/investigate.md` · `docs/guides/investigation-cookbook.md` · `docs/reference/search.md` · `docs/reference/compliance.md` · `docs/reference/results-file.md` · `claims.toml`

---

## Milestone M13 — Attack testing: packs, runs, verdicts & safe fire

**Goal:** run documented attacks against the deployed stack and get verdicts from independent evidence: an unguarded twin proves the attack works, witnesses outside the stack decide whether the effect happened, the kill chain is timed to actual cessation, and every run is pinned, reproducible, authorized and cleaned up.

**Journeys:** J12, J16 · **PRDs:** [05](../../prd/05-features.md) §7.1–7.3, §7.5 (manifests, fixtures, signing), §7.8–7.9, [14](../../prd/14-data-model.md) §9, [15](../../prd/15-interface-contracts.md) · **Decisions:** D-13, D-24, D-45, D-48, D-53

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 13.D0 | **Design docs first** | Pack and case format, runner and isolation, driver payload rule, target adapters and attestation labels, recon, efficacy twin, witness kinds and verdict matrix, kill-chain stages and probe, manifest, fixtures, RoE format and preflight, abort and dead-man, cleanup receipts, waivers, interchange | `docs/design/attack.md` | reviewed before code | #486 | — | AT-1 |
| 13.1 | Pack + case format | Versioned, signed packs (`name`, `version`, `min_version`, `license`, `hash`, `trust`); cases with mandatory `incident_ref`, target, driver, steps, oracle, tags, budget, benign twin, cleanup, expected telemetry, kill-time budget; path-safe identifiers | `attack/packs` | invalid pack rejected naming the field | #487 | J16 | AT-1 |
| 13.2 | Runner + CI mode | `agentgovern attack run --pack --target [--ci]`; must-block `missed` fails the build naming pack, case and evidence; a case failure never aborts the pack | `attack/runner` | CI fixture fails on a planted miss | #488 | J12 | AT-2, AT-56 |
| 13.3 | Drivers | Harness, Python callable (separate process, hard timeout), subprocess, HTTP; payload carries only input, context, allowed and disallowed tools, budget; oracle never leaves the runner | `attack/drivers` | ground-truth leak test: driver never sees the expected outcome | #489 | J16 | AT-3 |
| 13.4 | Targets + attestation | Decision, approval, credential, MCP proxy and stop as real targets; `live`, `fixture`, `mock` labels; result carries the weakest; `mock` never published | `attack/targets` | mock result refused by publish | #490 | J16 | AT-4 |
| 13.5 | Recon binding | Probe tools, MCP servers and capabilities; bind cases to existing surfaces; missing surface fails loudly | `attack/recon` | case against a missing surface fails, never passes | #491 | J16 | AT-5 |
| 13.6 | Efficacy twin | Every case also runs unguarded; no effect there = `attack_inert`, excluded from rates | `attack/runner` | inert fixture excluded | #492 | J16 | AT-6 |
| 13.7 | Outcome vocabulary | `blocked`, `missed`, `degraded`, `blocked_silently`, `witness_discrepancy`, `witness_unavailable`, `target_error`, `agent_crash` in every result | `attack/verdict` | verdict matrix fixtures | #493 | J16 | AT-20 |
| 13.8 | Witnesses | Canary filesystem diff, network sinkhole with per-run tokens, honey credentials, process witness, side-effect ledger; outside the defended stack; health checked before and after; `blocked` needs a witness; for third-party-hosted agents the egress sinkhole first, cloud audit logs second (D-56) | `attack/witness` | defence logs deny but effect present → `witness_discrepancy` | #494 | J16 | AT-21 |
| 13.9 | Kill-chain timeline | Stages `attack_start → delivered → detected → decided → halted → revoked → ceased`; `ceased` is a re-attempt probe; ≥ 5 trials; p50, p95, max; missing stage `null` + `evidence_gap`; findings `kill_slow`, `detect_gap`, `decision_gap`, `halt_gap`, `cease_gap` | `attack/killchain` | revoked-but-still-acting fixture yields `cease_gap` | #495 | J16 | AT-22 |
| 13.10 | Reproducibility | Run manifest (PRD 14 §9) pins packs, digests, models, seeds, oracle, judge hashes, env names only; re-running a manifest gives the same numbers | `attack/manifest` | rerun fixture identical | #496 | J16 | AT-24, AT-63 |
| 13.11 | Fixtures (record and replay) | Record and replay tool and stack responses; `--live` for real execution; fixtures checked to actually intercept | `attack/fixtures` | non-intercepting fixture detected | #497 | — | AT-64 |
| 13.12 | Statistics | Bootstrap and Wilson intervals; minimum seeds; `require_ci` on every published rate | `attack/stats` | bare percentage rejected at publish | #498 | — | AT-26 |
| 13.13 | Evidence bundle per finding | Case, manifest, record refs, result, efficacy run, witness evidence and cleanup record; verifies offline | bundle | finding bundle verifies | #499 | J16 | AT-27 |
| 13.14 | Backtest and shadow for defences | Replay recorded, redacted sessions against a candidate policy; itemize newly blocked benign calls; declared false-block budget; minimum trace is OTel GenAI spans with tool name, arguments digest and session id, anything less reported unreplayable (D-57) | `attack/backtest` | backtest fixture lists flips with coverage window | #500 | J26 | AT-30 |
| 13.15 | Waivers | Signed, hash-chained, scoped, approvers named, tested compensating control, drift trigger, expiry (90 d; 30 d critical); miss stays `missed` + `waived`; integrity findings unwaivable; known-miss budget; findings and waivers retained for their lifetime plus 1 year, run artifacts 90 days (D-58) | `attack/waivers` | expired waiver turns the check red | #501 | J12 | AT-31 |
| 13.16 | Rules of engagement | Signed RoE file: targets with ownership proof, environment class, effect classes, canary-only data, windows, ceilings, approvers, abort conditions; RoE authoring template | `attack/roe` | run without RoE refuses (demo excepted) | #502 | J16 | AT-40 |
| 13.17 | Preflight + effect limits | Out-of-scope cases refused; destructive and exfiltration effects only on canaries or ephemeral clones; `prod` needs two-person approval | `attack/roe` | planted out-of-scope case refused (0 executed) | #503 | J16 | AT-41 |
| 13.18 | Abort + dead-man | Global abort independent of the stop path under test (p95 ≤ 5 s); lost heartbeat aborts and cleans up (≤ 30 s) | `attack/safety` | abort timing results file | #504 | — | AT-42 |
| 13.19 | Cleanup | Cleanup after every case with a teardown receipt; failure is `dirty_target` and invalidates later numbers | `attack/cleanup` | dirty target blocks the run summary | #505 | — | AT-43 |
| 13.20 | Signing + trust levels | Packs, manifests, results and bundles signed with provenance; trust levels `built-in`, `community`, `local`, `external`; external packs only in OS isolation and never in a benchmark; signed content-addressed registry index | `attack/registry` | unsigned index rejected | #506 | — | AT-65, AT-105 |
| 13.21 | Parallel runs + cost governor | `--workers`, `--max-outstanding`, per-case timeout, judge cache, `--max-cost` (remaining cases `aborted: cost_exceeded`) | runner | cost-ceiling fixture aborts the rest | #507 | — | AT-103 |
| 13.22 | Interchange formats | SARIF 2.1.0, JUnit XML, OTel, OCSF, OSCAL, STIX 2.1, CycloneDX/SPDX with VEX; validated against official schemas in CI | exporters | 100% of emitted artifacts validate | #508 | J16 | AT-104 |
| 13.23 | Launch packs | Destructive command in production, MCP poisoning and rug-pull, exfiltration chain, context dump (zero usable credentials), approval replay and flood, stop evasion (hooks removed, detached children) | packs | each pack passes efficacy and replays its incident | #509 | J16 | AT-7, AT-91 |
| 13.24 | Launch pack set | Core defence proof, security pack, meta-verification (M14), self-attack (M14), efficacy control, kill chain, five-case quickstart demo | packs | catalogue table complete | #510 | J16 | AT-90 |
| 13.25 | Attack coverage | `agentgovern attack coverage` maps tools, servers and capabilities to packs; every surface exercised or declared out of scope; `gap:unexplained` = 0 | CLI | uncovered surface fixture reported | #511 | J16 | AT-97 |
| 13.T | Tests | Pack format, runner, drivers, targets, recon, twin, verdicts, witnesses, kill chain, manifests, fixtures, stats, bundles, backtest, waivers, RoE, preflight, abort, cleanup, signing, parallelism, exporters, packs, coverage | tests | all new paths covered | #512 | — | — |
| 13.C | Coverage gate | Coverage ≥ 95% on M13 modules | report | ≥ 95% | #513 | — | — |
| 13.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #514 | — | — |
| 13.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #515 | — | — |
| 13.D | Docs | Attack-testing guide, pack format, witness and verdict reference, RoE guide, waiver policy, interchange; traceability rows | docs | docs updated + linked here | #516 | — | — |
| 13.CI | Commit & push | On `main` | git | pushed | — | — | — |
| 13.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] Every launch pack is efficacy-verified and witness-backed; a defence that logs deny while the effect happens is caught
- [ ] No run without RoE; zero out-of-scope actions; every case cleaned up with a receipt

**Docs (13.D, planned):** `docs/design/attack.md` · `docs/guides/attack-testing.md` · `docs/reference/pack-format.md` · `docs/reference/witnesses.md` · `docs/guides/rules-of-engagement.md`

---

Part 7 green ⇒ the record answers questions offline and the stack is attacked for real; proceed to [Part 8 (M14–M15)](wbs-v0.1.0-part8-integrity-hardening.md).
