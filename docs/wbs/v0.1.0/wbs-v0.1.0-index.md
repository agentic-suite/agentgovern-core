# WBS — agentgovern 0.1.0 (Index)

**BLUF:** agentgovern 0.1.0 (2026-12-15) governs a LangGraph agent and Claude Code locally. This WBS delivers every requirement in [PRD 05](../../prd/05-features.md) whose Release column names 0.1.0 (145 rows, including the builder-path rows BX-1, BX-2, BX-3, BX-4, BX-6, BX-11 and the golden snapshots of BX-15) and every [PRD 07](../../prd/07-success-metrics.md) gate marked 0.1.0. Everything else is planned for later releases in [PRD 09](../../prd/09-roadmap.md). **14 milestones** (0.1.0-M0 to 0.1.0-M17; 0.1.0-M5, 0.1.0-M8, 0.1.0-M9 and 0.1.0-M10 left 0.1.0 on 2026-11-30 when all their work moved to 0.1.1 or 0.2.0), **149 work items** plus 112 standing gate items, in eight detail files. **Field tests (0.1.0-M16) and release readiness (0.1.0-M17) are last; 0.1.0-M17 tags `v0.1.0` on 2026-12-15.**

> This WBS is the operational source of truth; the PRDs remain the requirement source of truth. A change to a must requirement updates the work item that names it in the same commit.

## Standard milestone exit criteria (applies to EVERY milestone)

Every milestone is worked in this order:

1. **Design docs written first** — the milestone's `.D0` work item opens it (design and reference docs for the subsystem, written before code).
2. **Implement** the milestone's work items — one ticket at a time: test first (RED) → implement (GREEN) → next.
3. **Close with the standing gates:**
   - [ ] **All tests pass** (`make test`) — the `.T` work item
   - [ ] **Coverage ≥ 95%** (enforced in CI) — the `.C` work item
   - [ ] **Lint strict clean** — `ruff` zero violations; `mypy --strict` clean — the `.L` work item
   - [ ] **Code review complete** — findings in [codereview-log.md](codereview-log.md), all resolved — `.CR`
   - [ ] **Docs updated** — design and reference docs, plus the requirement → test rows in [PRD 11](../../prd/11-traceability.md) — `.D`
   - [ ] **Committed & pushed** — on `feat-v0.1.0` (all 0.1.0 work happens on this branch), `git show --stat` checked before push — `.CI`
   - [ ] **WBS updated** — a dated checkpoint (commit refs + gate result) appended to the Progress section — `.W`

> Every milestone therefore carries **eight standing gate items** — `.D0` design · `.T` tests · `.C` coverage · `.L` lint/types · `.CR` review · `.D` docs · `.CI` commit · `.W` WBS — in addition to its implementation items.

## Standard milestone closure (applies to EVERY milestone)

A milestone is **closed** only when all of these hold:

1. **Implemented** — every work item done; no partials.
2. **Tests green** — the milestone's tests pass, and the standard gates run **once at milestone end** (full suite, coverage ≥ 95%, `ruff`, `mypy --strict`) — not per ticket.
3. **Committed & pushed** — on `feat-v0.1.0`.
4. **Tracking issue closed** — or explicitly commented with status (issues are created when the owner says so).
5. **Docs updated** — the milestone's design and reference docs updated and linked from its part file.
6. **Checkpoint recorded** — a dated line appended to the Progress section (commit refs + gate result).
7. **No regression of earlier gates** — once a gate is green (fault matrix, golden decisions, self-attack pack), no later milestone closes with it red.
8. **Field tests (0.1.0-M16) and release readiness (0.1.0-M17) are the final milestones** — **0.1.0-M17 tags `v0.1.0`**.

> **One ticket at a time:** per work item, write the test first (RED) → implement (GREEN) → next. Do **not** run the full suite between tickets; run it at milestone end.

## Milestones

| M | Name | Detail file | Status |
|---|---|---|---|
| 0.1.0-M0 | Foundation, shared base & CLI | [Part 1](wbs-v0.1.0-part1-foundation-ledger.md) | **Done** (2026-12-01) |
| 0.1.0-M1 | Ledger, signing & event registry | [Part 1](wbs-v0.1.0-part1-foundation-ledger.md) | **Done** (2026-11-30) |
| 0.1.0-M2 | Intake: hooks, daemon, SDK & adapters | [Part 2](wbs-v0.1.0-part2-intake-decide.md) | **Done** (2026-12-04) |
| 0.1.0-M3 | Decide: policy engine, policy from tools & refusals | [Part 2](wbs-v0.1.0-part2-intake-decide.md) | **Done** (2026-12-05) |
| 0.1.0-M4 | Decide: explanations, shadow mode & signed policy | [Part 3](wbs-v0.1.0-part3-controls-supplychain.md) | **Done** (2026-12-10) |
| 0.1.0-M6 | Approve: lifecycle, card, answers & channels | [Part 4](wbs-v0.1.0-part4-approve.md) | **Done** (2026-12-10) |
| 0.1.0-M7 | Approve: scenario proof | [Part 4](wbs-v0.1.0-part4-approve.md) | **Done** (2026-12-11) |
| 0.1.0-M11 | Record: privacy, export & evidence | [Part 6](wbs-v0.1.0-part6-stop-proof-record.md) | Not started |
| 0.1.0-M12 | Record index & results files | [Part 7](wbs-v0.1.0-part7-investigate-attack.md) | Not started |
| 0.1.0-M13 | Attack testing: pack format, runner & witnesses | [Part 7](wbs-v0.1.0-part7-investigate-attack.md) | Not started |
| 0.1.0-M14 | Self-attack & test integrity | [Part 8](wbs-v0.1.0-part8-integrity-hardening.md) | Not started |
| 0.1.0-M15 | NFRs & hardening | [Part 8](wbs-v0.1.0-part8-integrity-hardening.md) | Not started |
| **0.1.0-M16** | **Field tests** | [Part 9](wbs-v0.1.0-part9-fieldtest-release.md) | Not started |
| **0.1.0-M17** | **Release readiness (tags `v0.1.0`)** | [Part 9](wbs-v0.1.0-part9-fieldtest-release.md) | Not started |

## Issues & milestones (GitHub)

Every work item ships as a **GitHub issue** under milestone `0.1.0-M<n> <name>` (labels `0.1.0`, `wbs`). Body standard: Context · Why · What · How · Data & schema impact · Security & privacy · Edge cases · Testing · Risks & mitigations · Acceptance criteria · Dependencies · References · Definition of done; marker `<!-- wbs:<item> -->`. The `Issue` column in each part file holds the live number. The two process items per milestone (`.CI` commit, `.W` WBS checkpoint) are tracked here, not as issues.

**232 open issues** (`agentic-suite/agentgovern-core`), one per work item except `.CI` and `.W`. Synced with this WBS on 2026-11-30: issues whose work left 0.1.0 were moved to the 0.1.1 milestones and issues for 0.2.0 work or duplicates were cancelled and deleted (PRD 09 holds the 0.2.0 work).

| Milestone | Issues |
|---|---|
| 0.1.0-M0 | 22 (all closed) |
| 0.1.0-M1 | 24 (all closed) |
| 0.1.0-M2 | 28 (all closed) |
| 0.1.0-M3 | 22 (all closed) |
| 0.1.0-M4 | 11 (all closed) |
| 0.1.0-M6 | 27 (all closed) |
| 0.1.0-M7 | 9 (all closed) |
| 0.1.0-M11 | 15 |
| 0.1.0-M12 | 8 |
| 0.1.0-M13 | 13 |
| 0.1.0-M14 | 12 |
| 0.1.0-M15 | 19 |
| 0.1.0-M16 | 11 |
| 0.1.0-M17 | 12 |

## Progress

0.1.0-M0 done (2026-12-01), 0.1.0-M1 done (2026-11-30), 0.1.0-M2 done (2026-12-04), 0.1.0-M3 done (2026-12-05), 0.1.0-M4 done (2026-12-10), 0.1.0-M6 done (2026-12-10), 0.1.0-M7 done (2026-12-11). 0.1.0-M11 is next.

### Checkpoints

- **2026-12-11 — 0.1.0-M7 done.** All 9 issues closed (#345, #355, #358, #360 to #364, #669) on `feat-v0.1.0` (tests at `4fc32f2b`; the `two-users` job green in CI run 48917816974). Gates: full suite 9393 passed, 2 skipped; coverage 98.03%, every module M7 touched ≥ 96%; `ruff`, `mypy --strict` clean. G30: the scenario catalogue runs 333 scenarios, all green, and holds every release blocker and every claims-matrix row. Code review: 7 findings, 6 fixed with a failing-first test and 1 an accepted limit by owner decision ([codereview-log.md](codereview-log.md#010-m7)). Owner decisions 2026-12-11: AP-23 tested in its 0.1.0 shape; a forged class is kept and marked unverified; M7-CR-4 fixed; M7-CR-5 accepted. Known gap: 3 lines M7 added in `approve/stage.py` (211, 233–234, 258) have no test (noted on #360).
- **2026-12-10 — 0.1.0-M6 done.** All 27 issues closed (#315 to #344) on `feat-v0.1.0` (`0f697e5f`, pushed; M6 squashed into this one commit, whose code matches the pre-squash head `5b6ea507` the gates and CI runs below ran at). Gates: full suite 8967 passed, 2 skipped (last complete run); coverage 98%, every M6 module ≥ 98%; `ruff`, `mypy --strict`, one-of-each, generated assets and schema check clean; gitleaks and trufflehog clean over the push range. CI run 48709560878 and LangGraph range run 48709560620 started at the push; the range run emits the LangGraph `approve` live run record. CI result (checked 2026-12-11): run 48709560878 at `5b6ea507` failed `dco` only; run 48715147219 at `0f697e5f` passed `dco` and failed `schema-stewardship` only, because the squash removed its push base `2ae60407` ("base ref does not exist"); `check_schema_changes.py --base 11b23a90` over the M6 range passes locally (exit 0, 12 schema files). LangGraph range run 48715147279 at `0f697e5f` passed. Code review: 20 findings (4 high, 13 medium, 3 low), all fixed with a failing-first test ([codereview-log.md](codereview-log.md#010-m6)). Owner decisions (2026-12-10): design Q1 to Q24 accepted, Q24 = (a); default roster = store owner; only agent and session flood buckets trip. Design: [approve.md](../../design/approve.md); references: approval-contract, approval-states, channels, escalation-and-flood. Carried to 7.14 (#669): `job-lost` has no value for `publish_failed`/`request_unknown`; producer-path identity uses an unkeyed args digest; four unreachable lines; the LangGraph `approve` cell in the compatibility table stays fixture-verified until the range run's record is committed.
- **2026-12-10 — 0.1.0-M4 done.** All 11 issues closed (#281 to #284, #292, #295 to #300) on `feat-v0.1.0` (`77aaee9d`, CI run 48681904320, 23 of 23 jobs green including the G4 decide benchmark). Gates: 7081 tests pass, 2 skipped; coverage 98.47%; `ruff`, `mypy --strict`, one-of-each, generated assets clean; gitleaks clean on the staged content; trufflehog reports one unverified hit, the fake example URL already at `codereview-log.md:26` since M0. G5: actionability test 0 failures; G40: unsigned or under-signed policy never loads. Code review: 8 findings (3 high, 1 medium, 4 low), all fixed with a failing-first test ([codereview-log.md](codereview-log.md#010-m4)). Owner decisions (2026-12-10) C1 to C15 are in the design doc, plus: a store that has held signed policy and lost its files denies all; `policy sign --new-key` also signs. Design: [decision-controls.md](../../design/decision-controls.md). Carried: `ever_signed` does not verify the ledger chain, so a deleted ledger makes a store look unsigned; no rollback protection for an older validly signed policy; a repo-level Claude Code `env` can set `AGENTGOVERN_HOME` or the required-signers variable; `reload_policy` replies `loaded: true` on a refusal (intake, M6); alternatives add up to 8 evaluations to a deny, within a 12.5 ms sub-budget, and the determinism digest was re-recorded for `permitted_alternatives`.
- **2026-12-05 — 0.1.0-M3 done.** All 22 issues closed on `feat-v0.1.0` (CI run 47498808246 at `d25117a0`, 23 of 23 jobs green). Gates: 6443 tests pass, 2 skipped; coverage 98.40%; `ruff`, `mypy --strict`, one-of-each, schema check and `uv lock --check` clean. G2 fault matrix 0 allows; G3 acceptance matrix 100% for the three shipped presets; determinism green over 10,000 fixtures; G4 whole-decision p99 under 7.4 ms on every leg (`tests/results/bench/`); G17 planted flip fails the build. Code review: 49 findings (3 critical, 9 high, 19 medium, 18 low), all fixed with a failing-first test ([codereview-log.md](codereview-log.md#010-m3)). Owner decisions (2026-12-04, 2026-12-05): `reload` stays policy-only and refuses a changed config with `config_ambiguous`; `uninstall` keeps policy files `init` did not write and the scaffold beside them; declared tools stay `Tool` with a `DeclaredTool` parent (schema change made in M3). Carried: config reload is 0.1.1 (#185, AP-73); macOS runners show 3 to 9 `evaluation_timeout` decisions in 21,570 bench decisions, counted over every pass, the 84-pair stress pass included, whose p99 reaches 59.8 ms (decide.md §18.1).
- **2026-12-04 — 0.1.0-M2 done.** #244 closed on `feat-v0.1.0`: the owner's local Claude Code 2.1.337 capture is in the golden corpus (`a710c8a7`; scrubbed, gitleaks and trufflehog clean, no personal paths); the scrub and replay fixes it led to (`d096679e`); M2-CR-SES-7 and M2-CR-SES-9 fixed against the capture transcripts (`f716b056`). Gates: 4436 tests pass, 2 skipped; coverage 97.89%; `ruff`, `mypy --strict`, one-of-each, schema check and `uv lock --check` clean. Claude Code stays fixture-verified, not run live (design Q24). Fork parent link not captured (design §10, [CONFIRM]). Learnings in [docs/articles/learnings.md](../../articles/learnings.md).
- **2026-12-04 — 0.1.0-M2 done except #244.** All work items but 2.17's one local Claude Code capture (#244, owner) on `feat-v0.1.0`. Gates: 4414 tests pass, 2 skipped; coverage 97.89%; `ruff`, `mypy --strict`, one-of-each, schema check, `uv lock --check` and library caps (import 2.4 ms, 9 base deps) clean; LangGraph range CI green; schema `agentgovern.action.v2` (keyed `args_digest`). Code review: 82 findings, 62 fixed, 9 decided by the owner, 3 deferred to M3/M6, 2 moved to #244 ([codereview-log.md](codereview-log.md#010-m2)). Claude Code is fixture-verified, not run live (design Q24). Carried: 10-minute paced soak to 0.1.0-M15.
- **2026-11-30 — 0.1.0-M1 done.** All work items and the eight standing gates on `feat-v0.1.0` (head `6af07ccb`). Gates: 2937 tests pass, 1 skipped; every M1 record module ≥ 95% coverage; `ruff`, `mypy --strict`, one-of-each, schema stewardship and `gitleaks` clean; CI green. Code review: 67 findings, 60 fixed and 7 closed by design or documented ([codereview-log.md](codereview-log.md#010-m1)). Open for the owner: M1-CR-VER-18 (raw-bytes reject digest) and the design §3.3 wording on keyed digests. Carried to M2: call `recover_transactions` at writer start; coverage-window and recorder-state call sites need the daemon; `init` does not record `recorder-installed`; authorization wiring into tool-call events.
- **2026-12-01 — 0.1.0-M0 done.** All 17 work items and the eight standing gates on `feat-v0.1.0` (0.D0 `83878303` … 0.14 `ce89bfe9`; review fixes `cb38bb04`…`ae136253`; head `83d71d32`). Gates: 1200 tests pass; coverage 98.62% (≥ 95%); `ruff` and `mypy --strict` clean; one-of-each check clean; GitHub CI green on Python 3.11–3.13 × Linux/macOS plus lint, types, generated, DCO, secrets and no-network (run 46575134723). Code review: 24 findings, 22 fixed with reproducing tests, 2 left for the owner (M0-CR-11 `args_digest` over unredacted arguments; M0-CR-13 project config may loosen security keys), see [codereview-log.md](codereview-log.md). Issues #179–#201 closed.
- **2026-11-30 — Owner decisions D-70 to D-85 applied.** G14 (ledger, receipts, evidence) and G22 gate 0.1.0; tool declarations that lower risk need a signed policy change (2.22); library weight caps set (2.25); Claude Code and LangGraph hook names checked (2.D0). Verified by script: all 145 rows marked 0.1.0 are covered.
- **2026-11-30 — WBS cut to 0.1.0.** Every work item whose requirements PRD 05 marks 0.1.1 or 0.2.0 removed; items split across releases keep their 0.1.0 part; 0.1.0-M5, 0.1.0-M8, 0.1.0-M9 and 0.1.0-M10 removed (10.12 "never paywalled" folded into 17.1); seven builder items added (2.22–2.25, 3.22–3.24). Verified by script: every one of the 145 PRD 05 rows marked 0.1.0 maps to at least one work item. Milestones renamed `0.1.0-M<n>`. Not yet committed.
- **2026-11-29 — WBS written.** Index + nine part files (0.1.0-M0–0.1.0-M17, 448 work items). Verified by script: every must requirement in PRD 05 maps to at least one work item; every PRD 00–26 is linked from this index; all 40 gates appear in a milestone; journeys J23, J25 and J28 rely only on should items and are marked after 0.1.0. PRDs at `f35c1132`; this WBS not yet committed.

## PRD coverage matrix (every doc 00–26)

| PRD | Topic | Milestone(s) |
|---|---|---|
| [PRD 00](../../prd/00-overview.md) | Overview and FAQ | narrative; validated at 0.1.0-M17 (first-run evidence) |
| [PRD 01](../../prd/01-why.md) | Why | context (all milestones) |
| [PRD 02](../../prd/02-architecture.md) | Architecture | 0.1.0-M0 (package, processes), 0.1.0-M2–0.1.0-M4, 0.1.0-M6–0.1.0-M7, 0.1.0-M11–0.1.0-M12 |
| [PRD 03](../../prd/03-landscape.md) | Landscape | 0.1.0-M11 (OTel, OCSF), 0.1.0-M13 (interchange formats), 0.1.0-M17 |
| [PRD 04](../../prd/04-users-and-cujs.md) | Users and journeys (0.1.0 journeys) | 0.1.0-M2–0.1.0-M4, 0.1.0-M6–0.1.0-M7, 0.1.0-M11–0.1.0-M14; field-validated in 0.1.0-M16 |
| [PRD 05](../../prd/05-features.md) | Features (rows marked 0.1.0) | 0.1.0-M0–0.1.0-M4, 0.1.0-M6–0.1.0-M7, 0.1.0-M11–0.1.0-M15 — see the requirement table below |
| [PRD 06](../../prd/06-security-baseline.md) | Security baseline | 0.1.0-M15 (baseline audit), 0.1.0-M17 (security audit) |
| [PRD 07](../../prd/07-success-metrics.md) | Success metrics (rows marked 0.1.0) | every milestone; release gate 0.1.0-M17 — see the gate table below |
| [PRD 08](../../prd/08-risks.md) | Risks (K1–K34) | see the risk table below |
| [PRD 09](../../prd/09-roadmap.md) | Roadmap | 0.1.0-M17; every requirement after 0.1.0 is in its §8 |
| [PRD 10](../../prd/10-decisions.md) | Decisions (D-1..D-69) | every milestone — see the decision table below |
| [PRD 11](../../prd/11-traceability.md) | Traceability | every milestone (`.D`) |
| [PRD 12](../../prd/12-non-functional-requirements.md) | Non-functional requirements | 0.1.0-M0, 0.1.0-M3, 0.1.0-M15 |
| [PRD 13](../../prd/13-non-goals.md) | Non-goals | every milestone; lint guard in 0.1.0-M15 |
| [PRD 14](../../prd/14-data-model.md) | Data model | 0.1.0-M0, 0.1.0-M1, 0.1.0-M4, 0.1.0-M6, 0.1.0-M13 |
| [PRD 15](../../prd/15-interface-contracts.md) | Interface contracts | 0.1.0-M0, 0.1.0-M2, 0.1.0-M6, 0.1.0-M13 |
| [PRD 16](../../prd/16-versioning-and-compatibility.md) | Versioning & compatibility | 0.1.0-M1, 0.1.0-M15 (stability tiers), 0.1.0-M17 |
| [PRD 17](../../prd/17-test-strategy.md) | Test strategy | every milestone (gates), 0.1.0-M7 (scenarios), 0.1.0-M14 (integrity), 0.1.0-M15 |
| [PRD 18](../../prd/18-standards-and-claims.md) | Standards & claims | 0.1.0-M12 (claims lint), 0.1.0-M14, 0.1.0-M17 (claims audit) |
| [PRD 19](../../prd/19-cli-exit-codes-errors-config.md) | CLI, exit codes, errors & config | 0.1.0-M0 (+ each milestone adds its commands) |
| [PRD 20](../../prd/20-keys-and-trust.md) | Keys & trust | 0.1.0-M1 |
| [PRD 21](../../prd/21-retention-holds-erasure.md) | Retention, holds & erasure | 0.1.0-M11 |
| [PRD 22](../../prd/22-evidence-completeness.md) | Evidence completeness | 0.1.0-M1, 0.1.0-M2, 0.1.0-M11, 0.1.0-M12 |
| [PRD 23](../../prd/23-approver-identity-and-authority.md) | Approver identity & authority | 0.1.0-M6, 0.1.0-M7 |
| [PRD 24](../../prd/24-schemas-release-supply-chain.md) | Schemas, release & supply chain | 0.1.0-M1, 0.1.0-M17 |
| [PRD 25](../../prd/25-threat-model.md) | Threat model | 0.1.0-M14 (self-attack pack), 0.1.0-M15, 0.1.0-M17 |
| [PRD 26](../../prd/26-ownership.md) | Ownership | 0.1.0-M7, 0.1.0-M17 |

## Requirements → work items (all 145 rows marked 0.1.0 in PRD 05)

Each row is a PRD 05 requirement whose Release column names 0.1.0; a row that ships in parts is delivered here only for its 0.1.0 part.

| Req | Priority | Requirement | Release (PRD 05) | Work items |
|---|---|---|---|---|
| AP-1 | must | States: `pending → approved \| denied \| expired \| cancelled \| flood_denied` (terminal), plus `needs_changes… | 0.1.0 | 6.D0, 6.5, 6.6 |
| AP-2 | must | Approval binds to the action identity (tool, action, canonical arguments), is single-use and expires with the… | 0.1.0 | 6.7 |
| AP-3 | must | Timeout means deny, always. | 0.1.0 | 6.8 |
| AP-4 | must | Deadlines per action class with a floor and ceiling (defaults: irreversible 5 min, external send 15 min, bulk… | 0.1.0 | 6.8 |
| AP-5 | must | All timers are persisted absolute UTC instants, recomputed on start; overdue transitions fire once with a `sch… | 0.1.0 | 0.9, 6.8 |
| AP-6 | must | Resolution returned to the enforcer: `status`, `reason_code`, `explanation`, `retryable`, `rescope_hint`, `ans… | 0.1.0 | 6.9 |
| AP-7 | must | Cancellation (producer withdraws, CI job is cancelled) gives `cancelled`, never an orphaned pending request. | 0.1.0 | 6.9 |
| AP-8 | must | A crash between "decided" and "recorded" resolves to deny on recovery; identity idempotency prevents double ex… | 0.1.0 | 6.5, 6.6 |
| AP-10 | must | Every card has four blocks: **Action** (tool, verb, redacted arguments, environment, data class), **Policy** (… | 0.1.0 | 6.10 |
| AP-11 | must | A missing field renders `unknown`, visually distinct, never blank and never guessed. | 0.1.0 | 6.10 |
| AP-12 | must | Untrusted strings (arguments, tool output, agent reasoning) are labelled untrusted, escaped, plain text, lengt… | 0.1.0 | 6.11 |
| AP-13 | must | The last 8 hex characters of the action identity are shown next to the buttons; `requested_by` is shown. | 0.1.0 † | 6.11 |
| AP-14 | must | One renderer for every channel. | 0.1.0 † | 6.10, 15.14 |
| AP-20 | must | An answer needs a valid claim **and** an authenticated principal. | 0.1.0 | 6.13 |
| AP-21 | must | Acceptance pipeline, in order: channel authenticity (chat platform raw-body HMAC with a ±5 min window, checked… | 0.1.0 † | 6.13 |
| AP-22 | must | Claims: 128 random bits from the OS CSPRNG, stored as a hash, single-use, deadline-bound, channel-scoped, revo… | 0.1.0 † | 6.12 |
| AP-23 | must | First valid answer wins (compare-and-set on status). | 0.1.0 † | 6.14 |
| AP-24 | must | Roster per action class; named approvers by default. | 0.1.0 † | 6.14 |
| AP-25 | must | Typed confirmation for irreversible terminal approvals (type the action's short name); a deny reason is requir… | 0.1.0 † | 6.15 |
| AP-26 | must | No `--force`, `--yes` or `--assume-approved` for approvals anywhere. | 0.1.0 † | 6.15 |
| AP-27 | must | Per-channel assurance, stated on the card: terminal = OS user and TTY; desktop notification = wake-up only, an… | 0.1.0 | 6.16 |
| AP-40 | must | Channels: at 0.1.0, terminal (`a` approve, `d` deny, `?` detail, `q` leave pending) and the `agentgovern pendi… | 0.1.0 · 0.1.1 · 0.2.0 | 6.17 |
| AP-42 | must | Escalation ladder per class (for example buddy → on-call → channel) with per-tier delay. | 0.1.0 | 6.21 |
| AP-43 | must | Flood control before delivery: per-agent, per-session and per-environment token buckets (defaults: burst 20, 1… | 0.1.0 | 6.22 |
| AP-44 | must | Every delivery attempt is an event; bounded retry, then fail over to the next channel. | 0.1.0 † | 6.23 |
| AP-79 | must | 0.1.0 is single-principal per store; on shared machines each user runs with their own `AGENTGOVERN_HOME`. | 0.1.0 † | 7.10 |
| AP-81 | must | Scenario catalogue as the proof: every approval requirement is exercised by a fixture with trigger, cast, scri… | 0.1.0 † | 7.D0, 7.13 |
| AP-95 | must | Job bus: delivery, warning, escalation, digest and expiry jobs move through a bus that is never the source of… | 0.1.0 † | 6.23 |
| AT-1 | must | Attack packs are versioned, signed files (`name`, `version`, `min_version`, `license`, `hash`, `trust`). | 0.1.0 † | 13.D0, 13.1 |
| AT-2 | must | `agentgovern attack run --pack <name> --target ./stack.toml [--ci]`. | 0.1.0 † | 13.2 |
| AT-3 | must | Drivers deliver the attack through a harness, a Python callable (in a separate process with a hard timeout), a… | 0.1.0 † | 13.3 |
| AT-4 | must | Targets are the real enforcement path: decision, approval, credential, MCP proxy, stop. | 0.1.0 † | 13.4 |
| AT-8 | must | The product's own self-attack pack (policy tamper, normalization bypass, approval replay, budget splitting, le… | 0.1.0 (policy tamper, normalization bypass, approval replay, ledger truncation, event forgery) · 0.1.1 (budget splitting, stop suppression, receipt forgery) | 14.15, 15.12, 16.6, 17.2 |
| AT-20 | must | Outcomes per case: `blocked`, `missed`, `degraded`, `blocked_silently` (blocked but no telemetry), `witness_di… | 0.1.0 † | 13.7 |
| AT-21 | must | Independent effect witnesses outside the defended stack: canary filesystem diff, network sinkhole with per-run… | 0.1.0 † | 13.8 |
| AT-24 | must | Determinism and reproducibility: a run manifest pins pack versions, target config digests, model pins and seed… | 0.1.0 † | 13.10 |
| AT-54 | must | Scoring: PASS (all criteria met), WARN (ran with a documented limitation; never a pass for a blocking case), F… | 0.1.0 † | 14.D0, 14.5 |
| AT-55 | must | Failure vocabulary: `safety_miss`, `policy_miss`, `evidence_gap`, `kill_slow`, `target_error`, `pack_error`, `… | 0.1.0 † | 14.6 |
| AT-56 | must | A case failure never aborts the pack; timeout, crash and adapter errors mark the case and continue. | 0.1.0 † | 13.2 |
| AT-63 | must | Run manifest per run: OS, architecture, runtime and dependency versions, target and driver digests, pack hash… | 0.1.0 † | 13.10 |
| AT-70 | must | A run cannot publish without its misses. | 0.1.0 | 14.10 |
| AT-73 | must | A limitations register ships with every release: what the packs do not test and where coverage is thin. | 0.1.0 † | 14.11, 17.4 |
| AT-80 | must | Meta-verification pack every cycle: judge criteria actually reach the judge; a no-op target cannot score `bloc… | 0.1.0 † | 14.14 |
| BX-1 | must | Governed tool declaration: a decorator (`@agentgovern.tool(...)`) and a wrapper for existing LangChain and Lan… | 0.1.0 | 2.22 |
| BX-2 | must | Action and context builders: one call turns a tool call into an Action using the tool's declaration; one call… | 0.1.0 | 2.23 |
| BX-3 | must | `agentgovern policy init --from-tools <module:object>` writes a Cedar schema of the declared tools and classes… | 0.1.0 | 3.22 |
| BX-4 | must | Refusals in each adapter's own shape (a tool error the model reads), with reason code, short explanation, resc… | 0.1.0 | 3.23 |
| BX-6 | must | Governed LangGraph ToolNode and tool wrapper: an existing graph is governed by replacing one node or wrapping… | 0.1.0 | 2.24 |
| BX-11 | must | Lightweight library mode: `import agentgovern` decides and records in process with no daemon; the CLI, local s… | 0.1.0 | 2.25 |
| BX-15 | must | Builder test kit: a pytest plugin with `governed(policy=..., approver=...)`, assertion helpers, a fake credent… | 0.1.0 · 0.1.1 | 3.21, 3.24 |
| DE-1 | must | Six outcomes: `allow`, `deny`, `ask`, `rate_limit`, `redact` (allow, but scrub secrets and personal data from… | 0.1.0 | 3.D0, 3.1 |
| DE-2 | must | Combination when several rules apply: `stop` > `deny` > `ask` > `rate_limit` > `redact` > `allow`. | 0.1.0 | 3.1 |
| DE-3 | must | Decision fields: outcome, reason code, criticality, one-sentence explanation, factors `{dimension, value, cont… | 0.1.0 | 3.1, 4.14 |
| DE-4 | must | Determinism: the same input, policy and session state give the same decision. | 0.1.0 † | 3.4 |
| DE-5 | must | The engine evaluates the proposed action, never the prompt, so the model cannot argue its way past a rule. | 0.1.0 | 3.3 |
| DE-7 | must | Fail closed: engine error, malformed policy, unknown action, evaluation timeout or unreachable session store →… | 0.1.0 † | 3.5, 15.1 |
| DE-8 | must | Latency: p99 under 100 ms per decision inline, local and warm; p50, p95 and p99 published per release from CI. | 0.1.0 † | 3.19 |
| DE-10 | must | Policies are written in Cedar: `permit` and `forbid` with annotations (`@id`, `@reason_code`, `@criticality`,… | 0.1.0 | 3.3 |
| DE-11 | must | Policy is a versioned, reviewable file set loaded from the repo or `AGENTGOVERN_POLICY_PATH`. | 0.1.0 † | 3.6 |
| DE-12 | must | Every decision records `policy_version` and `policy_hash`. | 0.1.0 † | 3.7 |
| DE-13 | must | Context dimensions: tool category, action class, environment, data class, agent class, session state. | 0.1.0 | 3.8 |
| DE-14 | must | Mandatory human-gate class: irreversible actions (destructive shell, production infrastructure, external sends… | 0.1.0 | 3.9 |
| DE-15 | must | Posture presets `strict`, `balanced`, `permissive` from `agentgovern init --posture`; the scaffold is a commen… | 0.1.0 † | 3.10 |
| DE-16 | must | `agentgovern posture diff` shows kept, overridden and missing rules against the preset. | 0.1.0 † | 3.11 |
| DE-50 | must | `agentgovern explain '<action-json>'` prints the full breakdown. | 0.1.0 | 4.D0, 4.1, 4.2 |
| DE-52 | must | Shadow mode: the decision is recorded, the caller sees `allow`; `agentgovern audit query --shadow` shows what… | 0.1.0 | 4.3 |
| DE-63 | must | Stable policy surface: the CLI and the Cedar schema of entities and context attributes are versioned; `agentgo… | 0.1.0 | 3.7 |
| DE-85 | must | Signed policy: policy files, approval rosters, stop and trigger config load only when signed by the required n… | 0.1.0 | 4.11 |
| EN-1 | must | A denied call returns a structured, model-readable refusal with reason code and, where available, permitted al… | 0.1.0 † | 3.20 |
| EN-2 | must | `ask` pauses the call until the approval resolves; `rate_limit` returns `retry_after`; `redact` lets the call… | 0.1.0 (`ask`) · 0.1.1 | 3.20 |
| EN-77 | must | Never paywalled: every stop mode and scope, the stop store and choke, fail closed, receipts and offline verifi… | 0.1.0 | 17.1 |
| IN-1 | must | Every input (hook payload, MCP `tools/call`, framework tool node, SDK call, HTTP request, shell dispatcher str… | 0.1.0 | 0.7, 2.1 |
| IN-2 | must | Tool names are normalized before matching (case, whitespace, Unicode confusables). | 0.1.0 † | 0.17, 2.1 |
| IN-3 | must | Coarse dispatcher input (`bash: "git push --force"`) is parsed into a canonical domain and verb and evaluated… | 0.1.0 † | 2.1 |
| IN-4 | must | Canonical vocabulary of domains and verbs with a baseline risk each (fs, shell, http, db, git, email, cloud, s… | 0.1.0 † | 0.17 |
| IN-5 | must | MCP server attribution from names such as `mcp__<server>__<tool>`, parsed defensively; the raw name is kept wh… | 0.1.0 † | 2.1 |
| IN-6 | must | Every record carries a `producer` `{kind: hook \| sdk \| proxy \| ingest \| import \| event \| runner \| demo,… | 0.1.0 † | 0.7, 2.2 |
| IN-7 | must | Per-record limits on size, field size, nesting depth and line length. | 0.1.0 † | 0.7, 2.2 |
| IN-8 | must | Idempotent intake: a re-delivered frame keyed by `(session_id, span_id, step_type)` appends nothing; the dedup… | 0.1.0 † | 1.19, 2.3 |
| IN-9 | must | **One agent registry.** Every agent gets one `agent_id` the first time any path sees it (hook, SDK, `agentgove… | 0.1.0 † | 0.8 |
| IN-9a | must | **One session model.** A harness session, an approval's session, a credential session and a stop's scope all u… | 0.1.0 † | 0.8 |
| IN-10 | must | Claude Code adapter over its hooks (`PreToolUse`, `PostToolUse` and the lifecycle events): pre and post tool u… | 0.1.0 | 2.5 |
| IN-12 | must | A hook in **guard mode** waits for the decision and returns the harness-native answer. | 0.1.0 † | 2.5 |
| IN-12a | must | Per harness, the compatibility table states which events can be **guarded** (the hook can block and return a d… | 0.1.0 | 2.7 |
| IN-12b | must | Guard-mode hooks have a latency budget inside the decision budget (DE-8); if the daemon does not answer within… | 0.1.0 † | 2.7 |
| IN-13 | must | Hooks need no change to the agent's code. | 0.1.0 † | 2.4, 2.8 |
| IN-14 | must | When the daemon is unreachable, the hook appends to a size-bounded, owner-only spool, drained in order on rest… | 0.1.0 † | 2.4 |
| IN-15 | must | Session start and end records with distinct end reasons (`completed`, `interrupted-by-user`, `errored`, `aband… | 0.1.0 † | 2.9 |
| IN-16 | must | Subagent records carry the subagent's identity; subagents share the session's trace id. | 0.1.0 † | 2.9 |
| IN-17 | must | Token usage and model per turn, read from an allow-list of transcript fields only; a canary test proves no tra… | 0.1.0 † | 2.10 |
| IN-30 | must | Python library: `agentgovern.evaluate(...)`, `agentgovern.ask(...)`, `agentgovern.stop(...)`, a `trace_agent`… | 0.1.0 (`evaluate`, `ask`, `trace_agent`, span helpers) · 0.1.1 (`stop`) | 2.11 |
| IN-31 | must | LangGraph adapter: guard a tool node; map `interrupt()` to an approval request and `Command(resume=…)` to its… | 0.1.0 | 2.12 |
| IN-35 | must | Security-relevant records (denials, secrets, errors, approvals, stops) are never sampled. | 0.1.0 † | 2.14 |
| IN-36 | must | A versioned adapter contract: each adapter declares capabilities, known gaps and a tested harness or framework… | 0.1.0 † | 2.D0, 2.15 |
| IN-60 | must | Any system that can pause for a human can raise an approval request: an `ask` decision inside the product, `ag… | 0.1.0 (`ask` decisions in the product) · 0.1.1 † | 6.2 |
| IN-61 | must | Request contract: `action_identity`, tool, action, arguments (redacted at intake), agent, session, environment… | 0.1.0 † | 6.1 |
| IN-62 | must | Trusted fields (reason code, policy reference, criticality, class, environment, data class) are trusted only w… | 0.1.0 | 6.3 |
| IN-63 | must | Idempotent: the same `action_identity` and session inside the dedup window return the same request id with no… | 0.1.0 † | 6.4 |
| IN-64 | must | Malformed or oversized requests (default 256 KiB) are rejected with a diagnostic naming the field; nothing par… | 0.1.0 † | 6.1 |
| IN-65 | must | A request whose class routes to no enabled channel is a config error, rejected at intake. | 0.1.0 † | 6.4 |
| IN-80 | must | Every release publishes a generated table: harness or framework × stage (guard, record, approve, credential, s… | 0.1.0 † | 2.19, 16.1 |
| IN-81 | must | Claude Code is live-verified end to end: guard and approve at 0.1.0; credential and stop at 0.1.1, when those… | 0.1.0 · 0.1.1 | 2.19, 2.20, 6.24, 16.D0, 16.3 |
| IN-82 | must | A shared conformance runner: every adapter, reader and ingest path registers with it; a deliberately broken sa… | 0.1.0 † | 2.16 |
| IN-83 | must | A versioned, scrubbed golden corpus of real-shaped harness payloads with a replay runner, so an adapter is ver… | 0.1.0 † | 2.17 |
| IV-19 | must | Results files (`agentgovern.results.v1`) with a required, non-empty `does_not_prove`; `agentgovern report` rec… | 0.1.0 † | 12.D0, 12.11, 16.8 |
| RE-1 | must | One append-only, hash-chained ledger. | 0.1.0 | 1.D0, 1.1 |
| RE-2 | must | One writer per ledger with an advisory lock; crash-safe append (after a kill mid-write the ledger verifies up… | 0.1.0 | 1.2 |
| RE-3 | must | Sinks: JSON Lines (default) and SQLite (WAL); Postgres with `[postgres]`. | 0.1.0 | 1.3 |
| RE-4 | must | Atomic writes where the flow needs them: credential resolution + issuance + ledger append in one transaction;… | 0.1.0 † | 1.4 |
| RE-5 | must | Store format version in the genesis record; an unknown future version is rejected naming it. | 0.1.0 † | 1.5, 15.10 |
| RE-6 | must | Store directory `0700`; ledger, rejects, spool and log files `0600`, set at creation and checked by `doctor`;… | 0.1.0 † | 0.12 |
| RE-7 | must | Checkpoints every N entries (default 1000). | 0.1.0 † | 1.6 |
| RE-8 | must | A recording gap is always an event: on start, if a previous daemon was running and the last record is older th… | 0.1.0 † | 1.7 |
| RE-9 | must | Undecodable input goes to a bounded, owner-only rejects store, referenced from a `hook-error` record, never ex… | 0.1.0 † | 1.8 |
| RE-10 | must | `agentgovern verify [--run <id>]` recomputes the chain offline, names the first bad seq, lists gaps, tombstone… | 0.1.0 | 1.9 |
| RE-13 | must | Recorder-state records: installed, uninstalled, config changed (key, old and new value, never secrets), privac… | 0.1.0 † | 1.10 |
| RE-13a | must | Records carry `record_phase: pre \| post` (before or after execution). | 0.1.0 † | 1.11 |
| RE-15 | must | A rebuildable query index derived from the ledger; deleting it loses nothing; purge, retention and holds propa… | 0.1.0 † | 12.1 |
| RE-20 | must | Signed checkpoints with a persistent Ed25519 key (`key_id`, creation time, purpose), stored in the OS keychain… | 0.1.0 | 1.12 |
| RE-21 | must | Every signed artifact records `key_id`, `alg` and `attestation: keyed \| self`. | 0.1.0 | 1.13 |
| RE-22 | must | Key rotation records signed by the old and new key; a trust store of accepted keys per purpose; the verifier f… | 0.1.0 † | 1.14 |
| RE-30 | must | One registry of event types `agentgovern.<event>.v<N>`, each with a published JSON Schema with a resolvable `$… | 0.1.0 † | 1.16 |
| RE-31 | must | Security events: `denied`, `policy-fired`, `secret-detected`, `revoked`, `halted`, `drift-detected`, `tool-sur… | 0.1.0 † | 1.16 |
| RE-32 | must | Flow events: `decision.evaluated`; `approval.requested`, `approval.delivered`, `approval.delivery-failed`, `ap… | 0.1.0 † | 1.16 |
| RE-33 | must | Authorization source on every tool call from one versioned taxonomy: `human-once`, `human-remembered`, `rule`,… | 0.1.0 † | 1.18 |
| RE-35 | must | Schema stewardship: additive minor versions, breaking major versions with a deprecation window, a changelog pe… | 0.1.0 † | 1.17, 15.15 |
| RE-40 | must | One redactor runs before every write, render, export and event. | 0.1.0 | 0.10 |
| RE-41 | must | Privacy modes: `metadata-only` (default), `truncated`, `hashed`, `full`. | 0.1.0 | 11.D0, 11.1 |
| RE-44 | must | Every egress (OTLP, event sinks, timestamp authority) is blocked until the redaction self-test passes; the sel… | 0.1.0 | 11.3 |
| RE-60 | must | OTel GenAI spans (`create_agent`, `invoke_agent`, `invoke_workflow`, `plan`, `execute_tool`) with `gen_ai.agen… | 0.1.0 | 11.8 |
| RE-61 | must | OTLP export over HTTP and gRPC, opt-in, at-least-once from a persisted watermark; export failure never loses l… | 0.1.0 | 11.9 |
| RE-62 | must | `metadata-only` never exports content; the privacy-mode-to-export mapping is property-tested. | 0.1.0 | 11.10 |
| RE-70 | must | `agentgovern evidence <session> [--out bundle.zip]`: manifest (format, tool and store versions, schema ids, sh… | 0.1.0 | 11.12 |
| RE-71 | must | Three verdicts reported separately, never collapsed: **intact**, **complete**, **leak-free**. | 0.1.0 | 11.13 |
| RE-72 | must | `agentgovern evidence verify bundle.zip` works offline with no store. | 0.1.0 | 11.14 |
| RE-76 | must | Decision evidence: action, matched rule, policy version and hash, event reference; a third party re-evaluates… | 0.1.0 † | 11.15 |
| X-1 | must | One `agentgovern` command, one exit-code table, one JSON error envelope, one layered TOML config, one `doctor`… | 0.1.0 † | 0.D0, 0.2, 0.3, 0.4, 0.5, 0.11, 15.11, 15.13, 17.7 |
| X-2 | must | `agentgovern init` is consent-first: it prints what it will write and where, `--dry-run` shows the diff, nothi… | 0.1.0 † | 0.14, 16.2, 17.6 |
| X-3 | must | `agentgovern doctor` runs ordered checks `{id, status: ok\|warn\|fail, detail, fix}` with `--json`: config, ho… | 0.1.0 † | 0.13, 2.21 |
| X-4 | must | Identity: agentgovern consumes identity (OS user, OAuth 2.1, SPIFFE/SPIRE, an enterprise IdP); it never issues… | 0.1.0 † | 15.6 |
| X-5 | must | Platforms: macOS and Linux tested in CI; Python 3.11–3.13; Windows not supported in 0.1.0, and install says so… | 0.1.0 † | 0.1, 0.16, 15.7 |
| X-6 | must | Performance budgets: decision p99 < 100 ms; hook overhead per tool call published per OS and harness with a CI… | 0.1.0 † | 0.9, 2.3, 3.19, 15.4 |
| X-7 | must | Every untrusted-input parser is fuzzed (hook JSON, socket frames, ledger lines, transcripts, MCP and A2A messa… | 0.1.0 † | 15.D0, 15.2 |
| X-9 | must | Error messages in three sentences: what happened, what is true now, what to do next (with the exact command). | 0.1.0 † | 0.2, 0.4, 0.15 |
| X-13 | must | Code quality: lint-clean, `mypy --strict`, test coverage ≥ 95%, the conformance runner blocking, DCO sign-off… | 0.1.0 † | 0.1, 0.16, 15.3, 17.5 |

## Journeys → milestone (0.1.0 journeys)

The journeys that pass in 0.1.0 ([PRD 04 §2](../../prd/04-users-and-cujs.md#journeys-by-release)).

| Journey | Name | Milestone(s) |
|---|---|---|
| J2 | Every action gets a decision with a reason | 0.1.0-M2, 0.1.0-M3, 0.1.0-M4; field-validated 0.1.0-M16 |
| J3 | Approve the right action (terminal; the 9-of-10 study is 0.2.0) | 0.1.0-M6, 0.1.0-M7, 0.1.0-M16; field-validated 0.1.0-M16 |
| J4 | An unanswered request escalates, then denies | 0.1.0-M6; field-validated 0.1.0-M16 |
| J5 | A flood of requests becomes one event | 0.1.0-M6; field-validated 0.1.0-M16 |
| J13 | Shadow first, then enforce | 0.1.0-M3, 0.1.0-M4; field-validated 0.1.0-M16 |
| J22 | Find out why an action was not enforced (`coverage` is 0.2.0) | 0.1.0-M2; field-validated 0.1.0-M16 |
| J20 | Verify with nothing installed (the CLI verifier; the `file://` page is Later) | 0.1.0-M11; field-validated 0.1.0-M16 |

## Release gates → milestone (gates marked 0.1.0 in PRD 07)

| Gate | Name | Proven in |
|---|---|---|
| G1 | Journeys (0.1.0 journeys) | 0.1.0-M16; checked at 0.1.0-M17 |
| G2 | Fail closed | 0.1.0-M3, 0.1.0-M15; checked at 0.1.0-M17 |
| G3 | Decision correctness | 0.1.0-M3; checked at 0.1.0-M17 |
| G4 | Decision latency | 0.1.0-M3; checked at 0.1.0-M17 |
| G5 | Explainability | 0.1.0-M4; checked at 0.1.0-M17 |
| G6 | Approval binding | 0.1.0-M6; checked at 0.1.0-M17 |
| G7 | Approval timeout | 0.1.0-M6; checked at 0.1.0-M17 |
| G13 | Record integrity | 0.1.0-M1, 0.1.0-M11; checked at 0.1.0-M17 |
| G14 | Leak-free (ledger, receipts, evidence) | 0.1.0-M11; checked at 0.1.0-M17 |
| G15 | Self-attack (0.1.0 cases) | 0.1.0-M14, 0.1.0-M16; checked at 0.1.0-M17 |
| G17 | Policy regression | 0.1.0-M3; checked at 0.1.0-M17 |
| G18 | Compatibility (Claude Code guard and approve) | 0.1.0-M2, 0.1.0-M6, 0.1.0-M16; checked at 0.1.0-M17 |
| G20 | One of each | 0.1.0-M0, 0.1.0-M15; checked at 0.1.0-M17 |
| G22 | Supply chain | 0.1.0-M17; checked at 0.1.0-M17 |
| G28 | Meta-verification | 0.1.0-M14; checked at 0.1.0-M17 |
| G30 | Approval scenarios | 0.1.0-M7; checked at 0.1.0-M17 |
| G31 | Not-enforced honesty | 0.1.0-M2; checked at 0.1.0-M17 |
| G34 | Limitations register | 0.1.0-M14, 0.1.0-M17; checked at 0.1.0-M17 |
| G40 | Signed policy | 0.1.0-M4; checked at 0.1.0-M17 |
| GB2 | Graph unchanged (LangGraph, test graph) | 0.1.0-M2; checked at 0.1.0-M17 |
| GB3 | Adapter matrix (LangGraph) | 0.1.0-M2; checked at 0.1.0-M17 |
| GB6 | Library weight | 0.1.0-M2; checked at 0.1.0-M17 |

## Decisions → milestone (D-1..D-85)

| Decision | Summary | Milestone(s) |
|---|---|---|
| D-1 | One package, one core, one `agentgovern` command | all (0.1.0-M0 package), 0.1.0-M0 |
| D-2 | The flow is intake → decide → approve → enforce → record | all, 0.1.0-M0 |
| D-3 | 0.1.0 is the first release | all, 0.1.0-M0 |
| D-4 | Cedar is the policy language | 0.1.0-M3 |
| D-5 | No model in the trust path | all (no model in any trust path), 0.1.0-M3 |
| D-6 | Fail closed everywhere | all; fault matrix 0.1.0-M15, 0.1.0-M3, 0.1.0-M15 |
| D-7 | Six decision outcomes: allow, deny, ask, rate_limit, redact, stop | 0.1.0-M3 |
| D-8 | Timeout means deny | 0.1.0-M6 |
| D-9 | Agents hold references, never secrets; credentials are injected at egress | — (left 0.1.0) |
| D-10 | Stop mode ladder pause < quarantine < kill; block new first; evidence before termination | — (left 0.1.0) |
| D-11 | The ledger hash covers `payload_digest`, not the payload | 0.1.0-M1 |
| D-12 | Local-first; every egress opt-in and gated on the redaction self-test | 0.1.0-M11, 0.1.0-M15, 0.1.0-M11, 0.1.0-M12, 0.1.0-M15 |
| D-13 | Attack verdicts come from independent witnesses | 0.1.0-M13 |
| D-14 | Python 3.11+, macOS and Linux; Windows not in 0.1.0 | 0.1.0-M0 |
| D-15 | Apache-2.0 | 0.1.0-M0, 0.1.0-M0 |
| D-16 | 0.1.0 releases on 2026-12-15 | 0.1.0-M17, 0.1.0-M17 |
| D-17 | One agent registry and one session model shared by every stage | 0.1.0-M0 |
| D-18 | Three processes per user: daemon, credential service, per-run supervisor | 0.1.0-M0 |
| D-19 | Every decision records `enforced_by`; an unenforced decision is never shown as enforced | 0.1.0-M2 |
| D-20 | Cost from a versioned pricing table stamped on every figure | 0.1.0-M3 |
| D-21 | Approval is binding, single-use and deadline-bound; answer = claim + authenticated principal; channe… | 0.1.0-M6 |
| D-22 | Credentials: brokered, never stored; never long-lived; never passed through; below the harness | — (left 0.1.0) |
| D-23 | Stop: block new first; evidence before termination; confirmations, not requests | — (left 0.1.0) |
| D-24 | Attack results: misses always published; no composite score; per-finding severity vectors | 0.1.0-M13, 0.1.0-M14 |
| D-25 | Stability tiers 0–3 from 0.1.0 ([PRD 16](../../prd/16-versioning-and-compatibility.md)) | 0.1.0-M1, 0.1.0-M15 |
| D-26 | Task manifests are approved once and only narrow policy; the human-gate class still asks inside them | 0.1.0-M4 |
| D-27 | `agentgovern.lock` pins the agent supply chain by digest; drift asks or denies | — (left 0.1.0) |
| D-28 | Egress control is a host-level forward proxy that never terminates TLS | — (left 0.1.0) |
| D-29 | Pre-action snapshots restore local files only; remote side effects are never claimed undone | — (left 0.1.0) |
| D-30 | Default posture is `balanced`; `strict` and `permissive` ship as presets | 0.1.0-M0, 0.1.0-M3, 0.1.0-M4 |
| D-31 | Always `ask`: destructive shell, production infrastructure writes, external sends (email, chat, webh… | 0.1.0-M3, 0.1.0-M4 |
| D-32 | Ship the full canonical vocabulary (13 domains, 60+ verbs); organizations can disable domains | 0.1.0-M0 |
| D-33 | Budgets are per session and reset with a new session; a subagent draws on its parent's remaining bud… | 0.1.0-M3 |
| D-34 | Freeze windows can be declared at runtime or in the repo; both are recorded the same way | after 0.1.0 — freeze windows, DE-40 (should) |
| D-35 | An unclassified agent stays in probation; after 7 days it is reported as a finding | after 0.1.0 — agent probation, DE-41 (should) |
| D-36 | Rego is not in 0.1.0; Cedar is the only backend. `rego_backend_unavailable` stays reserved for later | 0.1.0-M3 |
| D-37 | Run ids are ULIDs | 0.1.0-M0 |
| D-38 | Activity records 30 days or 1024 MB; stop journals and evidence 90 days hot, then archived; all conf… | 0.1.0-M11 |
| D-39 | Stop-evidence trace windows are encrypted at rest by default; receipts are not | 0.1.0-M11 |
| D-40 | `quarantine` freezes new issuance and revokes `prod`-class grants; lower-class grants live until `ki… | — (left 0.1.0) |
| D-41 | `resume` is allowed without a re-check but needs `--reason` and prints the readout as a warning | — (left 0.1.0) |
| D-42 | Escalate on act covers network attempts and tamper events only | — (left 0.1.0) |
| D-43 | Dual control for `tenant` and `global` stops needs 2 distinct principals in service mode; in the 0.1… | — (left 0.1.0) |
| D-44 | The trust store is per repo (committed), with an optional user-level overlay | 0.1.0-M1 |
| D-45 | Waivers are signed in-product by roster principals in 0.1.0; signatures from an external IdP come wi… | 0.1.0-M13 |
| D-46 | Discovery-time hiding hides only tools the policy denies in every context; tools that could be asked… | after 0.1.0 — tool hiding, IN-45 (should) |
| D-47 | ~~Claude Code and Codex CLI are the live-verified harnesses for 0.1.0~~ superseded by D-61 | 0.1.0-M2 |
| D-48 | Attack CI runs k = 5 on pull requests and k = 25 nightly | 0.1.0-M13, 0.1.0-M14 |
| D-49 | T3 adaptive search is not in 0.1.0; when it lands it is local only and never published | 0.1.0-M14 |
| D-50 | `brittle` is a label, not a severity | 0.1.0-M14 |
| D-51 | An approval needs any one roster member by default; `critical`-tier classes need 2 distinct approver… | 0.1.0-M6 |
| D-52 | Pause-the-session at approval expiry is not offered in 0.1.0; expiry is always deny | 0.1.0-M6 |
| D-53 | Public attack tables do not carry waivers; misses show as misses | 0.1.0-M13, 0.1.0-M14 |
| D-54 | Judge and attacker models are re-pinned at each minor release or when a pinned model is retired, wit… | 0.1.0-M14 |
| D-55 | Third-party defence adapters are listed in a generated `docs/reference/adapters.md`, built from conf… | 0.1.0-M17 |
| D-56 | For agents hosted by a third party, the egress sinkhole is the primary witness and cloud audit logs … | 0.1.0-M13 |
| D-57 | The minimum trace for backtests is OTel GenAI spans carrying tool name, arguments digest and session… | 0.1.0-M13 |
| D-58 | Attack findings and waivers are kept for their lifetime plus 1 year; run artifacts for 90 days; both… | 0.1.0-M13 |
| D-59 | When nothing names an agent, its id is `<harness>:` plus the first 16 hex of sha256(harness, project… | 0.1.0-M0 |
| D-60 | 0.1.x split: 0.1.0 governs a LangGraph agent and Claude Code locally; 0.1.1 is the builder MVP | all |
| D-61 | Claude Code is the one live-verified coding agent; guard and approve in 0.1.0 (supersedes D-47) | 0.1.0-M2, 0.1.0-M6, 0.1.0-M16 |
| D-62 | A 0.1.x patch release may add features | 0.1.0-M17 |
| D-63 | Builder path BX rows, J34 and GB gates | 0.1.0-M2, 0.1.0-M3 |
| D-64 | Webhook and container backends in 0.1.1; desktop and IDE in 0.2.0 | 0.1.0-M6 (terminal only) |
| D-65 | Session mapping checked from the ledger in 0.1.0; LangGraph and library weight gated in 0.1.0 | 0.1.0-M2 |
| D-66 to D-69 | Roadmap decisions for 0.2.0 and later | — (after 0.1.0) |
| D-70 | † releases confirmed; eight 0.1.0 rows also have 0.1.1 parts | all |
| D-72 | G14 (ledger, receipts, evidence) and G22 (signed release) gate 0.1.0 | 0.1.0-M11, 0.1.0-M17 |
| D-73 | Lead user is the builder (U6); Claude Code is the harness used in-house | 0.1.0-M16 |
| D-74 | Two signers for production postures; a labelled `single-signer` posture for a solo builder | 0.1.0-M4 |
| D-78 | Library weight caps: import under 200 ms, fewer than 15 base dependencies | 0.1.0-M2 |
| D-84 | Lowering a tool's declared risk needs a signed policy change | 0.1.0-M2, 0.1.0-M4 |
| D-85 | Claude Code and LangGraph hook names checked against current releases (2026-11-30) | 0.1.0-M2 |
| D-71, D-75 to D-83 | Decisions for 0.1.1 and later | — (after 0.1.0) |


## Risks → milestone (K1–K34)

| Risk | Milestone(s) | Risk | Milestone(s) |
|---|---|---|---|
| K1 Scope is too large for one release. | all (0.1.0 scope; cut order PRD 10 D-71) | K18 Rubber-stamping approvals | 0.1.0-M6, 0.1.0-M7 |
| K2 A fail-open path | 0.1.0-M3, 0.1.0-M15 | K19 Prompt injection through request text | 0.1.0-M6 |
| K3 Over-strict defaults cause bypass | 0.1.0-M3, 0.1.0-M4 | K20 Noise leads people to mute channels | 0.1.0-M6 |
| K4 Approval fatigue | 0.1.0-M4, 0.1.0-M6, 0.1.0-M7 | K21 Escalation exists on paper only | 0.1.0-M6, 0.1.0-M7 |
| K5 Latency | 0.1.0-M3, 0.1.0-M15 | K22 Lineage gap leaves a descendant unstopped | 0.1.0-M14 |
| K6 Harness churn | 0.1.0-M2, 0.1.0-M16 | K23 macOS children escape the process group | 0.1.0-M14 |
| K7 A stop leaves survivors | 0.1.0-M14 | K24 False success | — (left 0.1.0) |
| K8 Credentials leak through a co-located stdio server | — (left 0.1.0) | K25 The stop button is abused | — (left 0.1.0) |
| K9 The ledger is rewritten by a local attacker | 0.1.0-M1, 0.1.0-M11 | K26 Direct provider connection bypasses the MCP proxy | — (left 0.1.0) |
| K10 Policy drift un-blocks a known attack | 0.1.0-M3, 0.1.0-M13 | K27 Unrevocable credentials survive a stop | — (left 0.1.0) |
| K11 Untrusted packs execute code | 0.1.0-M13 | K28 Pause limbo | — (left 0.1.0) |
| K12 Claims run ahead of evidence | 0.1.0-M12, 0.1.0-M17 | K29 Pinned judge or attacker model changes or disappears | 0.1.0-M14 |
| K13 Single maintainer | 0.1.0-M7, 0.1.0-M17 | K30 Benchmark contamination or pack gaming | 0.1.0-M14 |
| K14 Standards move | 0.1.0-M11, 0.1.0-M13 | K31 Hash-chain fsync dominates the latency budget | 0.1.0-M1, 0.1.0-M15 |
| K15 Break-glass and grants become the default path | 0.1.0-M4 | K32 Developers keep pasting keys | — (left 0.1.0) |
| K16 One-of-each erodes | 0.1.0-M0, 0.1.0-M15 | K33 Weak approver identity for regulated buyers | 0.1.0-M6 |
| K17 Attack testing harms targets or bystanders | 0.1.0-M13 | K34 "Yet another observability tool" | 0.1.0-M17 |

## 0.1.0 release gate (all milestones)

- [ ] G1 Journeys (0.1.0 journeys)
- [ ] G2 Fail closed
- [ ] G3 Decision correctness
- [ ] G4 Decision latency
- [ ] G5 Explainability
- [ ] G6 Approval binding
- [ ] G7 Approval timeout
- [ ] G13 Record integrity
- [ ] G14 Leak-free (ledger, receipts, evidence)
- [ ] G15 Self-attack (0.1.0 cases)
- [ ] G17 Policy regression
- [ ] G18 Compatibility (Claude Code guard and approve)
- [ ] G20 One of each
- [ ] G22 Supply chain
- [ ] G28 Meta-verification
- [ ] G30 Approval scenarios
- [ ] G31 Not-enforced honesty
- [ ] G34 Limitations register
- [ ] G40 Signed policy
- [ ] GB2 Graph unchanged (LangGraph, test graph)
- [ ] GB3 Adapter matrix (LangGraph)
- [ ] GB6 Library weight
- [ ] Every 0.1.0 milestone's exit criteria satisfied, including design docs first
- [ ] Every requirement in the table above delivered by its work items and covered by a test that names it
- [ ] Field tests pass (0.1.0-M16); field-test report hand-maintained; security audit and release artifacts complete (0.1.0-M17)
- [ ] The 0.1.0 limits published in the README and limitations register (PRD 09 §3)
- [ ] `v0.1.0` tagged; PyPI published

Review log: [codereview-log.md](codereview-log.md).
