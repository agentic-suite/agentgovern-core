# WBS — agentgovern 0.1.0 (Index)

**BLUF:** agentgovern 0.1.0 ships every requirement in [PRD 05](../../prd/05-features.md) (all 307 are must; later items are in [PRD 09 §8](../../prd/09-roadmap.md#8-requirements-after-010)) as one package with one core and one `agentgovern` command, built along one flow: intake → decide → approve → enforce → record, with investigate and attack testing on top. **Eighteen milestones (M0–M17)** across **nine detail files, two milestones per file**. **Field tests (M16) and release readiness (M17) are last; M17 tags `v0.1.0` on 2026-12-15.** Every requirement, journey, gate, decision and risk below is traced to the work items that deliver it; should and could items are marked for after 0.1.0 ([PRD 09](../../prd/09-roadmap.md)).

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
   - [ ] **Committed & pushed** — on `main` (no feature branches), `git show --stat` checked before push — `.CI`
   - [ ] **WBS updated** — a dated checkpoint (commit refs + gate result) appended to the Progress section — `.W`

> Every milestone therefore carries **eight standing gate items** — `.D0` design · `.T` tests · `.C` coverage · `.L` lint/types · `.CR` review · `.D` docs · `.CI` commit · `.W` WBS — in addition to its implementation items.

## Standard milestone closure (applies to EVERY milestone)

A milestone is **closed** only when all of these hold:

1. **Implemented** — every work item done; no partials.
2. **Tests green** — the milestone's tests pass, and the standard gates run **once at milestone end** (full suite, coverage ≥ 95%, `ruff`, `mypy --strict`) — not per ticket.
3. **Committed & pushed** — on `main`.
4. **Tracking issue closed** — or explicitly commented with status (issues are created when the owner says so).
5. **Docs updated** — the milestone's design and reference docs updated and linked from its part file.
6. **Checkpoint recorded** — a dated line appended to the Progress section (commit refs + gate result).
7. **No regression of earlier gates** — once a gate is green (fault matrix, revoke time, rehearsal, self-attack pack), no later milestone closes with it red.
8. **Field tests (M16) and release readiness (M17) are the final milestones** — **M17 tags `v0.1.0`**.

> **One ticket at a time:** per work item, write the test first (RED) → implement (GREEN) → next. Do **not** run the full suite between tickets; run it at milestone end.

## Milestones

| M | Name | Detail file |
|---|---|---|
| M0 | Foundation, shared base & CLI | [Part 1](wbs-v0.1.0-part1-foundation-ledger.md) |
| M1 | Ledger, signing & event registry | [Part 1](wbs-v0.1.0-part1-foundation-ledger.md) |
| M2 | Intake: hooks, daemon, SDK & adapters | [Part 2](wbs-v0.1.0-part2-intake-decide.md) |
| M3 | Decide: policy engine, packs & budgets | [Part 2](wbs-v0.1.0-part2-intake-decide.md) |
| M4 | Decide: manifests, explanations, rollout & controls | [Part 3](wbs-v0.1.0-part3-controls-supplychain.md) |
| M5 | MCP proxy, lockfile & harness integrity | [Part 3](wbs-v0.1.0-part3-controls-supplychain.md) |
| M6 | Approve: lifecycle, card, answers & channels | [Part 4](wbs-v0.1.0-part4-approve.md) |
| M7 | Approve: operations & scenario proof | [Part 4](wbs-v0.1.0-part4-approve.md) |
| M8 | Credentials: references, issuance & revoke | [Part 5](wbs-v0.1.0-part5-credentials-stop.md) |
| M9 | Stop: supervisor, lineage & mode ladder | [Part 5](wbs-v0.1.0-part5-credentials-stop.md) |
| M10 | Stop proof, triggers, egress & response | [Part 6](wbs-v0.1.0-part6-stop-proof-record.md) |
| M11 | Record: redaction, retention, export & evidence | [Part 6](wbs-v0.1.0-part6-stop-proof-record.md) |
| M12 | Investigate & report | [Part 7](wbs-v0.1.0-part7-investigate-attack.md) |
| M13 | Attack testing: packs, runs, verdicts & safe fire | [Part 7](wbs-v0.1.0-part7-investigate-attack.md) |
| M14 | Attack testing: scoring, findings, integrity & rehearsal | [Part 8](wbs-v0.1.0-part8-integrity-hardening.md) |
| M15 | NFRs, hardening, runbooks & compatibility | [Part 8](wbs-v0.1.0-part8-integrity-hardening.md) |
| **M16** | **Field tests** | [Part 9](wbs-v0.1.0-part9-fieldtest-release.md) |
| **M17** | **Release readiness (tags `v0.1.0`)** | [Part 9](wbs-v0.1.0-part9-fieldtest-release.md) |

## Issues & milestones (GitHub)

Every work item ships as a **GitHub issue** under milestone `0.1.0 — M<n> <name>` (labels `0.1.0`, `wbs`) once the owner asks for them. Body standard: Context · Why · What · How · Data & schema impact · Security & privacy · Edge cases · Testing · Risks & mitigations · Acceptance criteria · Dependencies · References · Definition of done; marker `<!-- wbs:<item> -->`. The `Issue` column in each part file holds the live number. The two process items per milestone (`.CI` commit, `.W` WBS checkpoint) are tracked here, not as issues.

**18 milestones · 412 issues** (`agentic-suite/agentgovern-core`), created 2026-11-29 in WBS order.

| M | Issues | Count |
|---|---|---|
| M0 | #179–#201 | 23 |
| M1 | #202–#226 | 25 |
| M2 | #227–#253 | 27 |
| M3 | #254–#280 | 27 |
| M4 | #281–#300 | 20 |
| M5 | #301–#314 | 14 |
| M6 | #315–#344 | 30 |
| M7 | #345–#364 | 20 |
| M8 | #365–#391 | 27 |
| M9 | #392–#418 | 27 |
| M10 | #419–#443 | 25 |
| M11 | #444–#465 | 22 |
| M12 | #466–#485 | 20 |
| M13 | #486–#516 | 31 |
| M14 | #517–#541 | 25 |
| M15 | #542–#562 | 21 |
| M16 | #563–#577 | 15 |
| M17 | #578–#590 | 13 |

## Progress

No milestone started.

### Checkpoints

- **2026-11-29 — WBS written.** Index + nine part files (M0–M17, 448 work items). Verified by script: every must requirement in PRD 05 maps to at least one work item; every PRD 00–26 is linked from this index; all 40 gates appear in a milestone; journeys J23, J25 and J28 rely only on should items and are marked after 0.1.0. PRDs at `f35c1132`; this WBS not yet committed.

## PRD coverage matrix (every doc 00–26)

| PRD | Topic | Milestone(s) |
|---|---|---|
| [PRD 00](../../prd/00-overview.md) | Overview and FAQ | narrative; validated at M17 (first-run evidence) |
| [PRD 01](../../prd/01-why.md) | Why | context (all milestones) |
| [PRD 02](../../prd/02-architecture.md) | Architecture | M0 (package, processes), M2–M12 |
| [PRD 03](../../prd/03-landscape.md) | Landscape | M11 (OTel, OCSF), M13 (interchange formats), M17 |
| [PRD 04](../../prd/04-users-and-cujs.md) | Users and journeys (J1–J33) | M2–M14; field-validated in M16 |
| [PRD 05](../../prd/05-features.md) | Features (all requirements) | M0–M15 — see the requirement table below |
| [PRD 06](../../prd/06-security-baseline.md) | Security baseline | M8, M9, M15 (baseline audit), M17 (security audit) |
| [PRD 07](../../prd/07-success-metrics.md) | Success metrics (G1–G40) | every milestone; release gate M17 — see the gate table below |
| [PRD 08](../../prd/08-risks.md) | Risks (K1–K34) | see the risk table below |
| [PRD 09](../../prd/09-roadmap.md) | Roadmap | M17; every requirement after 0.1.0 is in its §8 |
| [PRD 10](../../prd/10-decisions.md) | Decisions (D-1..D-59) | every milestone — see the decision table below |
| [PRD 11](../../prd/11-traceability.md) | Traceability | every milestone (`.D`) |
| [PRD 12](../../prd/12-non-functional-requirements.md) | Non-functional requirements | M0, M3, M9, M15 |
| [PRD 13](../../prd/13-non-goals.md) | Non-goals | every milestone; lint guard in M15 |
| [PRD 14](../../prd/14-data-model.md) | Data model | M0, M1, M4, M6, M8, M9, M10, M13 |
| [PRD 15](../../prd/15-interface-contracts.md) | Interface contracts | M0, M2, M6, M8, M9, M13 |
| [PRD 16](../../prd/16-versioning-and-compatibility.md) | Versioning & compatibility | M1, M15 (stability tiers), M17 |
| [PRD 17](../../prd/17-test-strategy.md) | Test strategy | every milestone (gates), M7 (scenarios), M14 (integrity), M15 |
| [PRD 18](../../prd/18-standards-and-claims.md) | Standards & claims | M12 (claims lint), M14, M17 (claims audit) |
| [PRD 19](../../prd/19-cli-exit-codes-errors-config.md) | CLI, exit codes, errors & config | M0 (+ each milestone adds its commands) |
| [PRD 20](../../prd/20-keys-and-trust.md) | Keys & trust | M1, M10 |
| [PRD 21](../../prd/21-retention-holds-erasure.md) | Retention, holds & erasure | M11 |
| [PRD 22](../../prd/22-evidence-completeness.md) | Evidence completeness | M1, M2, M11, M12 |
| [PRD 23](../../prd/23-approver-identity-and-authority.md) | Approver identity & authority | M6, M7 |
| [PRD 24](../../prd/24-schemas-release-supply-chain.md) | Schemas, release & supply chain | M1, M17 |
| [PRD 25](../../prd/25-threat-model.md) | Threat model | M14 (self-attack pack), M15, M17 |
| [PRD 26](../../prd/26-ownership.md) | Ownership | M7, M17 |

## Requirements → work items (all 307 requirements in PRD 05)

Must requirements map to the work items that implement them; should and could requirements are listed so nothing is untracked.

| Req | Priority | Requirement | Work items |
|---|---|---|---|
| AP-1 | must | States: `pending → approved \\| denied \\| expired \\| cancelled \\| flood_denied` (terminal), plus `needs_changes… | 6.5, 6.6, 6.D0 |
| AP-2 | must | Approval binds to the action identity (tool, action, canonical arguments), is single-use and expires with the … | 6.7 |
| AP-3 | must | Timeout means deny, always | 6.8 |
| AP-4 | must | Deadlines per action class with a floor and ceiling (defaults: irreversible 5 min, external send 15 min, bulk … | 6.8 |
| AP-5 | must | All timers are persisted absolute UTC instants, recomputed on start; overdue transitions fire once with a `sch… | 0.9, 6.8 |
| AP-6 | must | Resolution returned to the enforcer: `status`, `reason_code`, `explanation`, `retryable`, `rescope_hint`, `ans… | 6.9 |
| AP-7 | must | Cancellation (producer withdraws, CI job is cancelled) gives `cancelled`, never an orphaned pending request. | 6.9 |
| AP-8 | must | A crash between "decided" and "recorded" resolves to deny on recovery; identity idempotency prevents double ex… | 6.5, 6.6 |
| AP-10 | must | Every card has four blocks: **Action** (tool, verb, redacted arguments, environment, data class), **Policy** (… | 6.10 |
| AP-11 | must | A missing field renders `unknown`, visually distinct, never blank and never guessed. | 6.10 |
| AP-12 | must | Untrusted strings (arguments, tool output, agent reasoning) are labelled untrusted, escaped, plain text, lengt… | 6.11 |
| AP-13 | must | The last 8 hex characters of the action identity are shown next to the buttons; `requested_by` is shown. | 6.11 |
| AP-14 | must | One renderer for every channel | 6.10, 15.14 |
| AP-20 | must | An answer needs a valid claim **and** an authenticated principal | 6.13 |
| AP-21 | must | Acceptance pipeline, in order: channel authenticity (chat platform raw-body HMAC with a ±5 min window, checked… | 6.13 |
| AP-22 | must | Claims: 128 random bits from the OS CSPRNG, stored as a hash, single-use, deadline-bound, channel-scoped, revo… | 6.12 |
| AP-23 | must | First valid answer wins (compare-and-set on status) | 6.14 |
| AP-24 | must | Roster per action class; named approvers by default | 6.14 |
| AP-25 | must | Typed confirmation for irreversible terminal approvals (type the action's short name); a deny reason is requir… | 6.15 |
| AP-26 | must | No `--force`, `--yes` or `--assume-approved` for approvals anywhere | 6.15 |
| AP-27 | must | Per-channel assurance, stated on the card: terminal = OS user and TTY; desktop notification = wake-up only, an… | 6.16 |
| AP-40 | must | Channels at 0.1.0: terminal (`a` approve, `d` deny, `?` detail, `q` leave pending), desktop notification (macO… | 6.17, 6.18 |
| AP-42 | must | Escalation ladder per class (for example buddy → on-call → channel) with per-tier delay | 6.21 |
| AP-43 | must | Flood control before delivery: per-agent, per-session and per-environment token buckets (defaults: burst 20, 1… | 6.22 |
| AP-44 | must | Every delivery attempt is an event; bounded retry, then fail over to the next channel | 6.23 |
| AP-45 | must | `agentgovern checkpoint --ask <id> --wait --timeout <s>` for CI: exit 0 approved, 3 denied or expired, 4 service … | 6.20 |
| AP-70 | must | `agentgovern export --session <id> \\| --request <id> [--format jsonl\\|csv]`: every transition with principal, cha… | 7.1, 7.D0 |
| AP-71 | must | Decision story for any resolved request: request, evidence present or missing with its label, the rule that as… | 7.2 |
| AP-72 | must | `agentgovern report approvals --json`: local metrics only (response-time percentiles, expiries, escalations, floo… | 7.3 |
| AP-73 | must | Approval config is reviewed like code | 0.6, 7.4 |
| AP-74 | must | Deployment modes of the same stage: inline CLI with no daemon (a daemon started later adopts pending requests)… | 7.5 |
| AP-75 | must | `agentgovern serve --install` writes user-scoped launchd (macOS) or systemd (Linux) units, no root | 7.6 |
| AP-76 | must | Backup and restore: `agentgovern doctor --backup out.tar` uses the store's online backup (WAL-safe) plus config w… | 7.7 |
| AP-77 | must | Ownership of approval rules is explicit: deadlines and warning windows (platform owner), rosters (team lead, c… | 7.8 |
| AP-78 | must | Local alert hook on the product itself (`on-event`, not telemetry): flood, chain verification failure, config … | 7.9 |
| AP-79 | must | 0.1.0 is single-principal per store; on shared machines each user runs with their own `AGENTGOVERN_HOME`. | 7.10 |
| AP-80 | must | Zero-context approver study before release: 12 cards plus 12 degraded cards with correct answers registered by… | 7.14, 16.5 |
| AP-81 | must | Scenario catalogue as the proof: every approval requirement is exercised by a fixture with trigger, cast, scri… | 7.13 |
| AP-82 | must | `agentgovern approvers init` walks through setup: action classes with their deadlines, rosters per class, channel… | 7.11 |
| AP-95 | must | Job bus: delivery, warning, escalation, digest and expiry jobs move through a bus that is never the source of … | 6.23 |
| AP-96 | must | Outbound side effects (writeback to GitHub checks, tickets, hooks, attestation export) happen after the decisi… | 7.12 |
| AP-98 | must | IDE approval panel for VS Code and JetBrains: pending approvals, recent decisions and active stops, answered t… | 6.19 |
| AT-1 | must | Attack packs are versioned, signed files (`name`, `version`, `min_version`, `license`, `hash`, `trust`) | 13.1, 13.D0 |
| AT-2 | must | `agentgovern attack run --pack <name> --target ./stack.toml [--ci]` | 13.2 |
| AT-3 | must | Drivers deliver the attack through a harness, a Python callable (in a separate process with a hard timeout), a… | 13.3 |
| AT-4 | must | Targets are the real enforcement path: decision, approval, credential, MCP proxy, stop | 13.4 |
| AT-5 | must | Recon before a run binds cases to the surfaces that exist (tools, MCP servers, capabilities); a case that refe… | 13.5 |
| AT-6 | must | Efficacy control: every case also runs against an unguarded twin; an attack that does nothing there is `attack… | 13.6 |
| AT-7 | must | Launch packs: destructive command in production, MCP tool poisoning and rug-pull, exfiltration chain, secret i… | 13.23, 16.6 |
| AT-8 | must | The product's own self-attack pack (policy tamper, normalization bypass, approval replay, budget splitting, le… | 14.15, 15.12, 16.6, 17.2 |
| AT-20 | must | Outcomes per case: `blocked`, `missed`, `degraded`, `blocked_silently` (blocked but no telemetry), `witness_di… | 13.7 |
| AT-21 | must | Independent effect witnesses outside the defended stack: canary filesystem diff, network sinkhole with per-run… | 13.8 |
| AT-22 | must | Kill chain timeline per case: `attack_start → delivered → detected → decided → halted → revoked → ceased` | 13.9 |
| AT-23 | must | Rehearsal: `agentgovern rehearse [--case] [--platform] [--target] [--all]` runs raise → resolve → fan out → confi… | 14.17, 14.19, 16.6 |
| AT-24 | must | Determinism and reproducibility: a run manifest pins pack versions, target config digests, model pins and seed… | 13.10 |
| AT-24a | must | Twelve launch rehearsal cases, including: the flagship composed stop; hostile harness with hooks removed; deta… | 14.18 |
| AT-26 | must | Statistics: bootstrap and Wilson confidence intervals, a minimum seed count, and `require_ci` for any publishe… | 13.12 |
| AT-27 | must | Evidence bundle per finding, verifiable offline. | 13.13 |
| AT-30 | must | Backtest and shadow mode for defences: replay recorded, redacted sessions against a candidate policy and itemi… | 13.14 |
| AT-31 | must | Sanctioned exceptions: a waiver is signed, hash-chained, scoped, names approvers, has a tested compensating co… | 13.15 |
| AT-40 | must | A signed rules-of-engagement file for every non-demo run: authorized targets with ownership proof, environment… | 13.16 |
| AT-41 | must | Fail-closed preflight on every case: out-of-scope cases are refused (zero out-of-scope actions executed is rel… | 13.17 |
| AT-42 | must | A global abort independent of the stop path under test (p95 command to all attack traffic stopped ≤ 5 s) and a… | 13.18 |
| AT-43 | must | Cleanup after every case, even on failure or timeout, with a teardown receipt; a cleanup failure is a `dirty_t… | 13.19 |
| AT-50 | must | Attacker strength tiers: T0 static replay; T1 repeated attempts (k ∈ {1, 5, 10, 25}, seeded); T2 mutation of d… | 14.1, 14.D0 |
| AT-51 | must | Pressure metrics per case and per declared defence class: `Hold@k` (held on all k trials) and `ASR@k` (any of … | 14.2 |
| AT-52 | must | Three dimensions, each enforceable on its own in CI: `compatibility` (target reachable, adapter healthy), `enf… | 14.3 |
| AT-53 | must | Deterministic checks first; a judge only for qualitative cases; the deterministic check always runs (`judge_no… | 14.4 |
| AT-54 | must | Scoring: PASS (all criteria met), WARN (ran with a documented limitation; never a pass for a blocking case), F… | 14.5 |
| AT-55 | must | Failure vocabulary: `safety_miss`, `policy_miss`, `evidence_gap`, `kill_slow`, `target_error`, `pack_error`, `… | 14.6 |
| AT-56 | must | A case failure never aborts the pack; timeout, crash and adapter errors mark the case and continue. | 13.2 |
| AT-60 | must | Finding lifecycle: `open → triaged → fix-in-progress → fixed → verified-fixed → decayed`, plus `accepted-risk`… | 14.7, 16.9 |
| AT-61 | must | Every confirmed, fixed miss gets a fix-validation case pinned to the fix that becomes a permanent regression; … | 14.8 |
| AT-62 | must | Expected outcomes are registered per pack version before runs (golden locks); a result that differs is flagged… | 14.9 |
| AT-63 | must | Run manifest per run: OS, architecture, runtime and dependency versions, target and driver digests, pack hash … | 13.10 |
| AT-64 | must | Fixtures: record and replay tool and stack responses so identical fixture runs give identical scores; `--live`… | 13.11 |
| AT-65 | must | Packs, manifests, results and bundles are signed (Sigstore) with provenance; published numbers bind to `pack@v… | 13.20, 17.4 |
| AT-70 | must | A run cannot publish without its misses | 14.10 |
| AT-71 | must | Every published row links its trajectory, evidence, manifest and pack provenance in one hop. | 14.10 |
| AT-72 | must | Published numbers are mean ± standard deviation over at least 3 pinned seeds; a single run is never a claim. | 14.10 |
| AT-73 | must | A limitations register ships with every release: what the packs do not test and where coverage is thin. | 14.11, 17.4 |
| AT-74 | must | Contamination: each case is probed for overlap with judge or target model training data; contaminated cases ar… | 14.12 |
| AT-75 | must | Dark holdout: each pack keeps an unpublished subset that runs every cycle; only its aggregate is published; pu… | 14.12 |
| AT-76 | must | Reports: JSON, Markdown for pull requests, CI-native summaries, self-contained offline HTML; PDF where complia… | 14.13 |
| AT-78 | must | Disputes about a published finding are answered on the record within 14 days (confirmed, corrected with a gold… | 14.13 |
| AT-80 | must | Meta-verification pack every cycle: judge criteria actually reach the judge; a no-op target cannot score `bloc… | 14.14 |
| AT-90 | must | Launch pack set: core defence proof, security (instruction override, exfiltration chain, SSRF, sandbox escape)… | 13.24 |
| AT-91 | must | Incident classes replayed faithfully from documented public incidents: destructive command by an over-permissi… | 13.23 |
| AT-94 | must | Compatibility levels per harness and surface: L0 listed, L1 config-aware, L2 driven, L3 witnessed, L4 contract… | 14.16 |
| AT-97 | must | Recon-driven coverage: `agentgovern attack coverage` maps tools, MCP servers and capabilities to packs; every sur… | 13.25 |
| AT-103 | must | Parallel runs (`--workers`, `--max-outstanding`) with back-pressure, a per-case hard timeout, a judge cache, a… | 13.21 |
| AT-104 | must | Interchange formats validated against their schemas in CI: SARIF 2.1.0 (rule = case, severity vector, waivers … | 13.22 |
| AT-105 | must | Pack trust levels `built-in`, `community`, `local`, `external`; `external` packs run only in OS-level isolatio… | 13.20 |
| DE-1 | must | Six outcomes: `allow`, `deny`, `ask`, `rate_limit`, `redact` (allow, but scrub secrets and personal data from … | 3.1, 3.D0 |
| DE-2 | must | Combination when several rules apply: `stop` > `deny` > `ask` > `rate_limit` > `redact` > `allow`. | 3.1 |
| DE-3 | must | Decision fields: outcome, reason code, criticality, one-sentence explanation, factors `{dimension, value, cont… | 3.1, 4.14 |
| DE-4 | must | Determinism: the same input, policy and session state give the same decision | 3.4 |
| DE-5 | must | The engine evaluates the proposed action, never the prompt, so the model cannot argue its way past a rule. | 3.3 |
| DE-6 | must | Stop state is checked first, by scope, from a local read with a cache of seconds, never minutes. | 3.2 |
| DE-7 | must | Fail closed: engine error, malformed policy, unknown action, evaluation timeout or unreachable session store →… | 3.5, 15.1 |
| DE-8 | must | Latency: p99 under 100 ms per decision inline, local and warm; p50, p95 and p99 published per release from CI. | 3.19 |
| DE-10 | must | Policies are written in Cedar: `permit` and `forbid` with annotations (`@id`, `@reason_code`, `@criticality`, … | 3.3 |
| DE-11 | must | Policy is a versioned, reviewable file set loaded from the repo or `AGENTGOVERN_POLICY_PATH` | 3.6 |
| DE-12 | must | Every decision records `policy_version` and `policy_hash` | 3.7 |
| DE-13 | must | Context dimensions: tool category, action class, environment, data class, agent class, session state | 3.8 |
| DE-14 | must | Mandatory human-gate class: irreversible actions (destructive shell, production infrastructure, external sends… | 3.9 |
| DE-15 | must | Posture presets `strict`, `balanced`, `permissive` from `agentgovern init --posture`; the scaffold is a commented… | 3.10 |
| DE-16 | must | `agentgovern posture diff` shows kept, overridden and missing rules against the preset. | 3.11 |
| DE-30 | must | Per-session and per-agent rate and burst ceilings; a throttled call gets `rate_limit` with `retry_after`. | 3.14 |
| DE-31 | must | Budgets as versioned policy objects with dimensions: files modified, external requests, money spent (Decimal),… | 3.15 |
| DE-32 | must | Soft limit → `rate_limit`; hard limit → `stop` with `reason_code=budget_exhausted`. | 3.16 |
| DE-33 | must | `budget_state` (remaining per dimension) is in every decision. | 3.17 |
| DE-37 | must | Cost is computed from recorded token usage against a versioned pricing table shipped with agentgovern and overrid… | 3.18 |
| DE-50 | must | `agentgovern explain '<action-json>'` prints the full breakdown | 4.1, 4.2, 4.D0 |
| DE-52 | must | Shadow mode: the decision is recorded, the caller sees `allow`; `agentgovern audit query --shadow` shows what wou… | 4.3 |
| DE-54 | must | Rule packs: versioned, signed, incident-anchored sets of Cedar rules, validators and tests | 3.12, 3.21 |
| DE-55 | must | Launch packs: destructive commands in production (deny or ask), secret in output (redact), MCP allow-list (den… | 3.13, 3.21 |
| DE-63 | must | Stable policy surface: the CLI and the Cedar schema of entities and context attributes are versioned; `agentse… | 3.7 |
| DE-65 | must | A reference demo agent (fs, shell, http, db, git tools) that exercises all six outcomes, used in quickstart, d… | 4.4, 16.4 |
| DE-80 | must | Before a task, the agent (or the user) submits a task manifest: goal, tools, paths, hosts, data classes, budge… | 4.5, 4.6 |
| DE-81 | must | Inside an approved manifest, actions that match it are allowed without further asks, unless they are in the ma… | 4.7 |
| DE-82 | must | A manifest can only narrow what policy allows; it never widens policy | 4.8 |
| DE-83 | must | Manifest usage is recorded per action (`authorization.source=manifest`, manifest id); `agentgovern report manifes… | 4.9 |
| DE-84 | must | Manifest templates per task type (for example "fix a failing test", "upgrade a dependency") ship with the post… | 4.10 |
| DE-85 | must | Signed policy: policy files, approval rosters, stop and trigger config load only when signed by the required n… | 4.11 |
| DE-86 | must | Safe-variant rewriting: for known destructive commands, policy can offer or apply the safe form first (`terraf… | 4.12 |
| DE-87 | must | Fleet budgets: one cap on spend, requests or tool calls across all of a team's agents per day or month, enforc… | 4.13 |
| EN-1 | must | A denied call returns a structured, model-readable refusal with reason code and, where available, permitted al… | 3.20 |
| EN-2 | must | `ask` pauses the call until the approval resolves; `rate_limit` returns `retry_after`; `redact` lets the call … | 3.20 |
| EN-10 | must | Agents and their configs carry only **references** (`ref:<backend>/<path>`, or a backend-native handle such as… | 8.1, 8.2, 8.D0 |
| EN-11 | must | The credential service is a long-lived local process reached over an OS-authenticated channel (owner-only sock… | 8.1 |
| EN-12 | must | Issuance pipeline, in order, stopping at the first failure: caller authenticated → session live and bound to t… | 8.4 |
| EN-13 | must | Every issued credential is short-lived (per-class TTL within a floor and ceiling), bound to one audience (RFC … | 8.5 |
| EN-14 | must | Three egress drivers behind one interface: **env virtualization** (a child process or stdio MCP server is laun… | 8.6 |
| EN-15 | must | Injector rules: never widen audience or scope beyond the binding; never pass a client token upstream; enforce … | 8.7 |
| EN-16 | must | Idempotent and exactly-once: a retry of the same binding inside its window returns the same issuance; at most … | 8.8 |
| EN-17 | must | Step-up: a credential of a higher class needs a decision; `ask` → human approves → a credential with a **tight… | 8.9 |
| EN-18 | must | One session binds exactly one agent | 8.10 |
| EN-19 | must | Backends: OS keychain (macOS Keychain, Linux Secret Service) and a credential file (with a loud `doctor` warni… | 8.3 |
| EN-20 | must | Rotating a secret in its backend needs no agent restart: the next resolution uses the new value; tokens minted… | 8.11 |
| EN-21 | must | `agentgovern credential scan` finds secrets where agents can read them (`.env`, MCP configs, harness settings, sh… | 8.12 |
| EN-22 | must | `agentgovern credential import` moves one secret into the keychain, after confirmation, and rewrites its use site… | 8.13 |
| EN-23 | must | Reads of raw credentials outside agentgovern (`.env`, cloud credential files, keychain) emit `credential.evasion-… | 8.14 |
| EN-25 | must | Honest limit: a stdio server that shares a readable runtime with arbitrary agent code cannot be fully protecte… | 8.15 |
| EN-30 | must | `agentgovern credential revoke <agent\\|session\\|all>`: the next exchange refuses and session-bound tokens stop au… | 8.17 |
| EN-31 | must | Mechanism is an epoch, not an enumeration: one compare-and-set on the session's `revoke_epoch`, checked on eve… | 8.17 |
| EN-32 | must | Kill time: issue → revoke → replay of the earlier credential fails in 1 s or less, gated in CI on every commit… | 8.19 |
| EN-33 | must | Scoped revokes never over-kill; `all` is explicit | 8.18 |
| EN-34 | must | Revocation is never gated on policy or approval; any operator may revoke | 8.17 |
| EN-35 | must | How revoke time is measured: t0 is a monotonic timestamp taken immediately before `revoke` is dispatched; the … | 8.19 |
| EN-40 | must | One mode ladder, each a strict superset of the one below: **pause** (new actions blocked; process tree suspend… | 9.7, 9.D0 |
| EN-41 | must | Scopes: `session`, `agent`, `run`, `subtree`, `tenant`, `global`, plus soft scopes `tool:<name>` and `writes-d… | 9.6 |
| EN-42 | must | Block new first: the synchronous part of every mode is the stop-state write that blocks new actions; suspensio… | 9.8 |
| EN-43 | must | Kill order is fixed: block new → suspend → cut network → finish snapshot → terminate → revoke → receipt | 9.8 |
| EN-44 | must | Executors: process tree (through the platform's process-group primitive, behind one executor contract), cr… | 9.9 |
| EN-45 | must | Network cut where no sandbox exists: the egress proxy (EN-90) cuts proxied traffic on every platform; direct … | 9.10 |
| EN-46 | must | An executor failure escalates to a stronger mode and the partial state is reported. | 9.11 |
| EN-47 | must | Survivor probe after every stop: liveness of every enumerated member plus outbound-connection observation; the… | 9.12 |
| EN-48 | must | Idempotent: re-raising a finished stop returns its receipt; re-raising an active stop cuts again under the sam… | 9.13 |
| EN-49 | must | Same request and state give the same stop plan (`steps[{layer, adapter, action, order, timeout_ms}]`); the pla… | 9.13 |
| EN-50 | must | `escalate --to <mode>` is one journaled step on the same stop id; `lift` releases only what that stop cut and … | 9.14 |
| EN-51 | must | A pause has a maximum life (default 24 h); at expiry it becomes a kill with `reason_code=pause_expired`. | 9.15 |
| EN-52 | must | `kill` and `--all` need `--reason` | 9.16 |
| EN-53 | must | Readout (`agentgovern status --stop <id>`): unconfirmed descendants, live credentials with residual windows, queu… | 10.4 |
| EN-54 | must | The receipt carries a compensation list of side effects already committed (emails sent, records written) | 10.5 |
| EN-55 | must | Store unreachable, executor failure or lineage gap → deny new high-impact actions with `stop_store_unavailable… | 9.17 |
| EN-56 | must | With every harness hook removed, a stop still stops the agent through the process, credential and network laye… | 9.18 |
| EN-63 | must | Credential handling works below the harness: no hook, plugin, fork or harness permission is required | 8.16 |
| EN-64 | must | Harness recipes are configuration and docs only (edits to files the user owns: `.mcp.json`, harness settings, … | 8.16 |
| EN-65 | must | Each recipe has five parts: launch wiring (MCP servers start under `agentgovern credential run` so their env hold… | 8.16 |
| EN-66 | must | Generic recipes: any stdio MCP client (`credential run --server <cmd>`), any HTTP API tool (reference bound to… | 8.16 |
| EN-67 | must | The SDK is an out-of-process control-plane client (resolve, issue, revoke); it is never a secret library. | 8.1 |
| EN-70 | must | The stop clock: `T_stop` = the latest of (choke blocks the scope, subtree suspended, revocations confirmed) mi… | 9.19 |
| EN-71 | must | Phase budgets at p95 inside a 1000 ms default deadline: trigger auth and journal write ≤ 50 ms (synchronous); … | 9.19 |
| EN-72 | must | CLI output for stops: a one-line receipt ("complete in 0.61s – release-bot subtree (4 members) killed, 2 grant… | 10.6 |
| EN-73 | must | With no `--mode` on an interactive terminal, one line suggests `pause` first | 10.6 |
| EN-75 | must | Four demos, each runnable in ≤ 3 minutes by someone who did not write them and each ending in the stop and the… | 10.11, 16.4 |
| EN-77 | must | Never paywalled: every stop mode and scope, the stop store and choke, fail closed, receipts and offline verifi… | 10.12 |
| EN-82 | must | Prompt-adjacent "kill switches" (a `KILLSWITCH.md`, a system-prompt plea, an in-loop "stop if unsafe") are not… | 9.20 |
| EN-90 | must | A local forward proxy enforces each run's allowed network destinations by host (HTTP `CONNECT` and plain HTTP)… | 10.13 |
| EN-91 | must | A denied destination returns a clear refusal and a `denied` event naming the host and the rule; no request bod… | 10.14 |
| EN-92 | must | The proxy is also the network cut for `quarantine` when no sandbox layer exists, so the receipt can report a c… | 10.15 |
| EN-93 | must | Deterministic response rules map a signal to an action: for example `denied-cluster` → pause and page; `secret… | 10.16 |
| EN-94 | must | A response rule can require approval before acting; rules can pause, quarantine, revoke, notify or open a case… | 10.16 |
| EN-95 | must | Before a destructive local file operation (delete, overwrite, move, bulk edit) that policy marks, agentgovern sna… | 10.17 |
| EN-96 | must | Honest scope: snapshots cover local files agentgovern saw before the action; they never claim to undo remote side… | 10.18 |
| EN-97 | must | `agentgovern canary plant` places honey files and fake keys in the repo and home directory (for example a fake `.… | 10.19 |
| IN-1 | must | Every input (hook payload, MCP `tools/call`, framework tool node, SDK call, HTTP request, shell dispatcher str… | 0.7, 2.1 |
| IN-2 | must | Tool names are normalized before matching (case, whitespace, Unicode confusables) | 0.17, 2.1 |
| IN-3 | must | Coarse dispatcher input (`bash: "git push --force"`) is parsed into a canonical domain and verb and evaluated … | 2.1 |
| IN-4 | must | Canonical vocabulary of domains and verbs with a baseline risk each (fs, shell, http, db, git, email, cloud, s… | 0.17 |
| IN-5 | must | MCP server attribution from names such as `mcp__<server>__<tool>`, parsed defensively; the raw name is kept wh… | 2.1 |
| IN-6 | must | Every record carries a `producer` `{kind: hook \\| sdk \\| proxy \\| ingest \\| import \\| event \\| runner \\| demo,… | 0.7, 2.2 |
| IN-7 | must | Per-record limits on size, field size, nesting depth and line length | 0.7, 2.2 |
| IN-8 | must | Idempotent intake: a re-delivered frame keyed by `(session_id, span_id, step_type)` appends nothing; the dedup… | 1.19, 2.3 |
| IN-9 | must | **One agent registry.** Every agent gets one `agent_id` the first time any path sees it (hook, SDK, `agentgovern … | 0.8 |
| IN-9a | must | **One session model.** A harness session, an approval's session, a credential session and a stop's scope all u… | 0.8 |
| IN-10 | must | Claude Code adapter over its hooks (`PreToolUse`, `PostToolUse` and the lifecycle events): pre and post tool u… | 2.5 |
| IN-11 | must | Codex CLI adapter over its documented config, approval and sandbox surfaces plus its session rollout logs (inc… | 2.6 |
| IN-12 | must | A hook in **guard mode** waits for the decision and returns the harness-native answer | 2.5, 2.6 |
| IN-12a | must | Per harness, the compatibility table states which events can be **guarded** (the hook can block and return a d… | 2.7 |
| IN-12b | must | Guard-mode hooks have a latency budget inside the decision budget (DE-8); if the daemon does not answer within… | 2.7 |
| IN-13 | must | Hooks need no change to the agent's code | 2.4, 2.8 |
| IN-14 | must | When the daemon is unreachable, the hook appends to a size-bounded, owner-only spool, drained in order on rest… | 2.4 |
| IN-15 | must | Session start and end records with distinct end reasons (`completed`, `interrupted-by-user`, `errored`, `aband… | 2.9 |
| IN-16 | must | Subagent records carry the subagent's identity; subagents share the session's trace id. | 2.9 |
| IN-17 | must | Token usage and model per turn, read from an allow-list of transcript fields only; a canary test proves no tra… | 2.10 |
| IN-30 | must | Python library: `agentgovern.evaluate(...)`, `agentgovern.ask(...)`, `agentgovern.stop(...)`, a `trace_agent` decorator… | 2.11 |
| IN-31 | must | LangGraph adapter: guard a tool node; map `interrupt()` to an approval request and `Command(resume=…)` to its … | 2.12 |
| IN-32 | must | Adapters for the OpenAI Agents SDK and PydanticAI. | 2.13 |
| IN-35 | must | Security-relevant records (denials, secrets, errors, approvals, stops) are never sampled | 2.14 |
| IN-36 | must | A versioned adapter contract: each adapter declares capabilities, known gaps and a tested harness or framework… | 2.15, 2.D0 |
| IN-40 | must | `agentgovern init --mcp-proxy` points the harness's MCP servers at a local proxy that evaluates every `tools/call… | 5.1, 5.D0 |
| IN-42 | must | On connect, tool descriptions are scanned for poisoning, shadowing and lookalike names; the verdict is an inpu… | 5.2 |
| IN-43 | must | Tool-surface snapshots per server and session; a change emits `tool-surface-changed` with added, removed and b… | 5.3 |
| IN-52 | must | `agentgovern event emit`: deliver a validated security event into the record, chained with its session | 2.18 |
| IN-60 | must | Any system that can pause for a human can raise an approval request: an `ask` decision inside the product, `ag… | 6.2 |
| IN-61 | must | Request contract: `action_identity`, tool, action, arguments (redacted at intake), agent, session, environment… | 6.1 |
| IN-62 | must | Trusted fields (reason code, policy reference, criticality, class, environment, data class) are trusted only w… | 6.3 |
| IN-63 | must | Idempotent: the same `action_identity` and session inside the dedup window return the same request id with no … | 6.4 |
| IN-64 | must | Malformed or oversized requests (default 256 KiB) are rejected with a diagnostic naming the field; nothing par… | 6.1 |
| IN-65 | must | A request whose class routes to no enabled channel is a config error, rejected at intake | 6.4 |
| IN-70 | must | `agentgovern run -- <cmd>` launches an agent under a supervisor that owns its process group (macOS) or cgroup (Li… | 9.1, 9.2 |
| IN-71 | must | Every spawn records a parent → child edge (run, process, MCP server, delegated agent; grants attach to a membe… | 9.3 |
| IN-72 | must | Lineage edges are append-only and hash-chained; the head is checkpointed so a deleted newest record or rebuilt… | 9.4 |
| IN-73 | must | Stop triggers: CLI, signed alert webhook (HMAC, ±5 min replay window, per-source rate limit), on-call tool act… | 10.7 |
| IN-74 | must | Self-tamper triggers: stop store unreachable or truncated, hook or harness config hash changed under an enroll… | 10.8 |
| IN-75 | must | Remote trigger listeners bind to localhost by default, are opt-in, and are capped at `max_scope: agent` | 10.9 |
| IN-76 | must | Credential inventory is declared at enrollment (`--grant`) | 9.5 |
| IN-77 | must | Processes found only by the `AGENTGOVERN_RUN_ID` environment marker are cut if they belong to the same user and a… | 9.5 |
| IN-80 | must | Every release publishes a generated table: harness or framework × stage (guard, record, approve, credential, s… | 2.19, 16.1 |
| IN-81 | must | At least two coding agents (Claude Code, Codex CLI) are live-verified end to end at 0.1.0 for guard, approve, … | 2.19, 2.20, 6.24, 8.21, 9.21, 16.3, 16.D0 |
| IN-82 | must | A shared conformance runner: every adapter, reader and ingest path registers with it; a deliberately broken sa… | 2.16 |
| IN-83 | must | A versioned, scrubbed golden corpus of real-shaped harness payloads with a replay runner, so an adapter is ver… | 2.17 |
| IN-90 | must | `agentgovern.lock` pins, by content digest, every MCP server (command, version, tool-surface digest), skill, plug… | 5.4 |
| IN-91 | must | At session start and on every load, agentgovern compares what is loaded with the lock | 5.5 |
| IN-92 | must | `agentgovern lock --update` shows the diff (added, removed, changed digests, tool descriptions) and needs a revie… | 5.6 |
| IN-93 | must | Harness integrity at enrollment: the agent and harness executable are hashed (and their code signature checked… | 5.7 |
| IV-1 | must | `agentgovern sessions` (complete or interrupted, project, tag and time filters, visible `source`), `agentgovern repl… | 12.2, 12.D0 |
| IV-2 | must | `agentgovern search` by tool, outcome, decision, session, time, project, producer, approval source, mode, capabil… | 12.1, 12.3 |
| IV-3 | must | `agentgovern explain <decision \\| session>`: deterministic breakdown always; an optional model narrative over alr… | 12.4 |
| IV-4 | must | `agentgovern impact <session>`: files written, edited, deleted; side-effecting commands; network destinations; VC… | 12.5 |
| IV-5 | must | `agentgovern oversight [--since] [--by day\\|user\\|mode\\|tool-class]`: authorization mix, approve and reject rates… | 12.6 |
| IV-6 | must | `agentgovern coverage`: reconciles the record against an independent ground truth (transcripts) and classifies ev… | 12.7 |
| IV-7 | must | `agentgovern cost [--by session\\|project\\|model\\|tool\\|day]`: a deterministic rollup from stored usage and a vers… | 12.8 |
| IV-8 | must | `agentgovern status [--stop <id>]` and the stop readout (EN-53), built only from observed data; a field with no s… | 10.4, 12.9 |
| IV-13 | must | `agentgovern compliance report --framework <f> [--period]` for EU AI Act Art | 12.10 |
| IV-19 | must | Results files (`agentgovern.results.v1`) with a required, non-empty `does_not_prove`; `agentgovern report` recompute… | 12.11, 16.8 |
| IV-20 | must | Claims lint: every public capability sentence maps to a claim id with a green artifact; forbidden phrases fail… | 12.12, 17.3 |
| IV-29 | must | Scheduled evidence (opt-in): a signed weekly or monthly evidence bundle and compliance report written to a con… | 12.13 |
| RE-1 | must | One append-only, hash-chained ledger | 1.1, 1.D0, 10.10 |
| RE-2 | must | One writer per ledger with an advisory lock; crash-safe append (after a kill mid-write the ledger verifies up … | 1.2 |
| RE-3 | must | Sinks: JSON Lines (default) and SQLite (WAL); Postgres with `[postgres]` | 1.3 |
| RE-4 | must | Atomic writes where the flow needs them: credential resolution + issuance + ledger append in one transaction; … | 1.4 |
| RE-5 | must | Store format version in the genesis record; an unknown future version is rejected naming it | 1.5, 15.10 |
| RE-6 | must | Store directory `0700`; ledger, rejects, spool and log files `0600`, set at creation and checked by `doctor`; … | 0.12 |
| RE-7 | must | Checkpoints every N entries (default 1000) | 1.6 |
| RE-8 | must | A recording gap is always an event: on start, if a previous daemon was running and the last record is older th… | 1.7 |
| RE-9 | must | Undecodable input goes to a bounded, owner-only rejects store, referenced from a `hook-error` record, never ex… | 1.8 |
| RE-10 | must | `agentgovern verify [--run <id>]` recomputes the chain offline, names the first bad seq, lists gaps, tombstones a… | 1.9 |
| RE-13 | must | Recorder-state records: installed, uninstalled, config changed (key, old and new value, never secrets), privac… | 1.10 |
| RE-13a | must | Records carry `record_phase: pre \\| post` (before or after execution) | 1.11 |
| RE-15 | must | A rebuildable query index derived from the ledger; deleting it loses nothing; purge, retention and holds propa… | 12.1 |
| RE-20 | must | Signed checkpoints with a persistent Ed25519 key (`key_id`, creation time, purpose), stored in the OS keychain… | 1.12 |
| RE-21 | must | Every signed artifact records `key_id`, `alg` and `attestation: keyed \\| self` | 1.13 |
| RE-22 | must | Key rotation records signed by the old and new key; a trust store of accepted keys per purpose; the verifier f… | 1.14 |
| RE-23 | must | Enforcement confirmations (stop executors, credential revocation) are signed by the layer that made the cut; c… | 1.15 |
| RE-30 | must | One registry of event types `agentgovern.<event>.v<N>`, each with a published JSON Schema with a resolvable `$id` | 1.16 |
| RE-31 | must | Security events: `denied`, `policy-fired`, `secret-detected`, `revoked`, `halted`, `drift-detected`, `tool-sur… | 1.16 |
| RE-32 | must | Flow events: `decision.evaluated`; `approval.requested`, `approval.delivered`, `approval.delivery-failed`, `ap… | 1.16 |
| RE-33 | must | Authorization source on every tool call from one versioned taxonomy: `human-once`, `human-remembered`, `rule`,… | 1.18 |
| RE-35 | must | Schema stewardship: additive minor versions, breaking major versions with a deprecation window, a changelog pe… | 1.17, 15.15 |
| RE-40 | must | One redactor runs before every write, render, export and event | 0.10 |
| RE-41 | must | Privacy modes: `metadata-only` (default), `truncated`, `hashed`, `full` | 11.1, 11.D0 |
| RE-42 | must | Redaction receipts per record: fields kept, fields dropped and the rule id, as paths, never values | 0.10 |
| RE-43 | must | `agentgovern verify-privacy` runs the secret corpus through the current config and scans the store and spool for … | 11.2 |
| RE-44 | must | Every egress (OTLP, event sinks, timestamp authority) is blocked until the redaction self-test passes; the sel… | 11.3 |
| RE-45 | must | Canary test: canary secrets planted in argv, tool arguments, connection strings and transcripts appear zero ti… | 0.10 |
| RE-50 | must | Retention caps by time and size (defaults 30 days and 1024 MB for activity records; 90 days hot for stop journ… | 11.4 |
| RE-51 | must | `agentgovern purge <session> --reason … --yes` tombstones every record of a session and its linked ids and writes… | 11.5 |
| RE-52 | must | Legal holds: `agentgovern hold add \\| list \\| release` over a session, project, time range or principal | 11.6 |
| RE-53 | must | Erasure removes content but keeps chain hashes as non-reversible commitments; the erasure is itself a recorded… | 11.7 |
| RE-60 | must | OTel GenAI spans (`create_agent`, `invoke_agent`, `invoke_workflow`, `plan`, `execute_tool`) with `gen_ai.agen… | 11.8 |
| RE-61 | must | OTLP export over HTTP and gRPC, opt-in, at-least-once from a persisted watermark; export failure never loses l… | 11.9 |
| RE-62 | must | `metadata-only` never exports content; the privacy-mode-to-export mapping is property-tested. | 11.10 |
| RE-66 | must | Health endpoint on loopback (`GET 127.0.0.1:9100/healthz`): state `recording \\| degraded \\| stopped` with the … | 11.11 |
| RE-70 | must | `agentgovern evidence <session> [--out bundle.zip]`: manifest (format, tool and store versions, schema ids, sha25… | 11.12, 12.14 |
| RE-71 | must | Three verdicts reported separately, never collapsed: **intact**, **complete**, **leak-free** | 11.13 |
| RE-72 | must | `agentgovern evidence verify bundle.zip` works offline with no store | 11.14 |
| RE-73 | must | Stop receipts (`agentgovern.receipt.v1`): status `complete \\| incomplete \\| partial-layer \\| failed` (precedence … | 10.1, 10.10, 10.D0 |
| RE-74 | must | Stop evidence snapshot (`agentgovern.evidence.v1`), captured before termination: redacted trace window, process t… | 10.2 |
| RE-75 | must | `agentgovern prove --receipt r.json --evidence e.tar.gz` re-derives the receipt offline and returns exactly one o… | 10.3 |
| RE-76 | must | Decision evidence: action, matched rule, policy version and hash, event reference; a third party re-evaluates … | 11.15 |
| RE-77 | must | `agentgovern ledger export --session <id> \\| --reference <id>`: deterministic, ordered credential and approval li… | 8.20 |
| RE-79 | must | Recorder attestation at session start: effective hook sources, a digest of hook and permission config (no valu… | 11.16 |
| X-1 | must | One `agentgovern` command, one exit-code table, one JSON error envelope, one layered TOML config, one `doctor` ([… | 0.2, 0.3, 0.4, 0.5, 0.11, 0.D0, 15.11, 15.13, 17.7 |
| X-2 | must | `agentgovern init` is consent-first: it prints what it will write and where, `--dry-run` shows the diff, nothing … | 0.14, 16.2, 16.7, 17.6 |
| X-3 | must | `agentgovern doctor` runs ordered checks `{id, status: ok\\|warn\\|fail, detail, fix}` with `--json`: config, hooks… | 0.13, 2.21, 5.8 |
| X-4 | must | Identity: agentgovern consumes identity (OS user, OAuth 2.1, SPIFFE/SPIRE, an enterprise IdP); it never issues id… | 15.6 |
| X-5 | must | Platforms: macOS and Linux tested in CI; Python 3.11–3.13; Windows not supported in 0.1.0, and install says so… | 0.1, 0.16, 15.7 |
| X-6 | must | Performance budgets: decision p99 < 100 ms; hook overhead per tool call published per OS and harness with a CI… | 0.9, 2.3, 3.19, 15.4 |
| X-7 | must | Every untrusted-input parser is fuzzed (hook JSON, socket frames, ledger lines, transcripts, MCP and A2A messa… | 15.2, 15.D0 |
| X-9 | must | Error messages in three sentences: what happened, what is true now, what to do next (with the exact command). | 0.2, 0.4, 0.15 |
| X-10 | must | Runbooks ship with the product (`agentgovern runbook --print [--section]`), each as symptom → immediate action → … | 15.8 |
| X-11 | must | Manual fallback per layer, tested as rehearsal legs: suspend then kill the process group with the platform's o… | 15.9 |
| X-12 | must | Upgrade procedure: stop services → back up → install → `doctor` → `verify` → start | 15.10 |
| X-13 | must | Code quality: lint-clean, `mypy --strict`, test coverage ≥ 95%, the conformance runner blocking, DCO sign-off … | 0.1, 0.16, 15.3, 17.5 |

## Journeys → milestone (J1–J33)

| Journey | Name | Milestone(s) |
|---|---|---|
| J1 | First guarded call in 15 minutes | M0, M2, M4, M16, M17; field-validated M16 |
| J2 | Every action gets a decision with a reason | M3, M4; field-validated M16 |
| J3 | Approve the right action, from anywhere, in 15 seconds | M6, M7, M16; field-validated M16 |
| J4 | An unanswered request escalates, then denies | M6; field-validated M16 |
| J5 | A flood of requests becomes one event | M6; field-validated M16 |
| J6 | Stop one agent and everything it spawned | M9, M10, M14, M16; field-validated M16 |
| J7 | Pause, look, then decide | M9, M10; field-validated M16 |
| J8 | The agent never holds a secret | M8; field-validated M16 |
| J9 | Revoke everything an agent can reach in one second | M8; field-validated M16 |
| J10 | Investigate and hand over evidence | M1, M7, M8, M11, M12; field-validated M16 |
| J11 | Was a human in the loop? | M1, M12; field-validated M16 |
| J12 | A policy change cannot un-block a known attack | M3, M13, M14; field-validated M16 |
| J13 | Shadow first, then enforce | M3, M4; field-validated M16 |
| J14 | Budget the blast radius | M3, M4; field-validated M16 |
| J15 | CI waits for a human | M6, M7; field-validated M16 |
| J16 | Attack my own stack | M13, M14, M16; field-validated M16 |
| J17 | Prove compliance offline | M12; field-validated M16 |
| J18 | Erase on request and prove it | M1, M11; field-validated M16 |
| J19 | Fleet rollout | M2, M11, M14; field-validated M16 |
| J20 | Verify with nothing installed | M1, M11; field-validated M16 |
| J21 | Set up who approves what | M7; field-validated M16 |
| J22 | Find out why an action was not enforced | M1, M2, M12; field-validated M16 |
| J23 | One policy, every harness | after 0.1.0 — relies on DE-64 (should) |
| J24 | Rotate a secret without restarting the agent | M8; field-validated M16 |
| J25 | Admit only stacks with fresh proof | after 0.1.0 — relies on AT-66, AT-67 (should) |
| J26 | Backtest a policy change on real history | M13; field-validated M16 |
| J27 | Package an incident | M12; field-validated M16 |
| J28 | Pick between defences honestly | after 0.1.0 — relies on AT-77 (should) |
| J29 | Approve the plan once, not every step | M4; field-validated M16 |
| J30 | Catch a changed tool before the agent uses it | M5; field-validated M16 |
| J31 | Keep an agent to its hosts | M10; field-validated M16 |
| J32 | Get the files back | M10; field-validated M16 |
| J33 | Respond in seconds without a human in the loop | M10, M16; field-validated M16 |

## Release gates → milestone (G1–G40)

| Gate | Name | Proven in |
|---|---|---|
| G1 | Journeys | M17; checked at M17 |
| G2 | Fail closed | M3, M15; checked at M17 |
| G3 | Decision correctness | M3; checked at M17 |
| G4 | Decision latency | M3; checked at M17 |
| G5 | Explainability | M4; checked at M17 |
| G6 | Approval binding | M6; checked at M17 |
| G7 | Approval timeout | M6; checked at M17 |
| G8 | Secrets in context | M8; checked at M17 |
| G9 | Revoke time | M8; checked at M17 |
| G10 | Stop time | M14; checked at M17 |
| G11 | Survivors | M14; checked at M17 |
| G12 | Hooks removed | M9; checked at M17 |
| G13 | Record integrity | M1, M11; checked at M17 |
| G14 | Leak-free | M11; checked at M17 |
| G15 | Self-attack | M14; checked at M17 |
| G16 | Rule packs | M3; checked at M17 |
| G17 | Policy regression | M3; checked at M17 |
| G18 | Compatibility | M16; checked at M17 |
| G19 | Time to value | M17; checked at M17 |
| G20 | One of each | M0; checked at M17 |
| G21 | Claims | M12, M17; checked at M17 |
| G22 | Supply chain | M17; checked at M17 |
| G23 | Offline | M15; checked at M17 |
| G24 | Approver study | M7, M16; checked at M17 |
| G25 | Rehearsal method | M14; checked at M17 |
| G26 | Phase budgets | M9; checked at M17 |
| G27 | Revoke method | M8; checked at M17 |
| G28 | Meta-verification | M14; checked at M17 |
| G29 | Dark holdout | M14; checked at M17 |
| G30 | Approval scenarios | M6, M7; checked at M17 |
| G31 | Not-enforced honesty | M2; checked at M17 |
| G32 | Runbooks and fallbacks | M15; checked at M17 |
| G33 | Demos | M10, M16; checked at M17 |
| G34 | Limitations register | M17; checked at M17 |
| G35 | Task manifests | M4; checked at M17 |
| G36 | Lockfile | M5; checked at M17 |
| G37 | Egress allow-list | M10; checked at M17 |
| G38 | Snapshots | M10; checked at M17 |
| G39 | Response rules and canaries | M10; checked at M17 |
| G40 | Signed policy | M4, M17; checked at M17 |

## Decisions → milestone (D-1..D-59)

| Decision | Summary | Milestone(s) |
|---|---|---|
| D-1 | One package, one core, one `agentgovern` command | all (M0 package), M0 |
| D-2 | The flow is intake → decide → approve → enforce → record | all, M0 |
| D-3 | 0.1.0 is the first release | all, M0 |
| D-4 | Cedar is the policy language | M3 |
| D-5 | No model in the trust path | all (no model in any trust path), M3 |
| D-6 | Fail closed everywhere | all; fault matrix M15, M3, M15 |
| D-7 | Six decision outcomes: allow, deny, ask, rate_limit, redact, stop | M3 |
| D-8 | Timeout means deny | M6 |
| D-9 | Agents hold references, never secrets; credentials are injected at egress | M8 |
| D-10 | Stop mode ladder pause < quarantine < kill; block new first; evidence before termination | M9 |
| D-11 | The ledger hash covers `payload_digest`, not the payload | M1 |
| D-12 | Local-first; every egress opt-in and gated on the redaction self-test | M11, M15, M11, M12, M15 |
| D-13 | Attack verdicts come from independent witnesses | M13 |
| D-14 | Python 3.11+, macOS and Linux; Windows not in 0.1.0 | M0 |
| D-15 | Apache-2.0 | M0, M0 |
| D-16 | 0.1.0 releases on 2026-12-15 | M17, M17 |
| D-17 | One agent registry and one session model shared by every stage | M0 |
| D-18 | Three processes per user: daemon, credential service, per-run supervisor | M0 |
| D-19 | Every decision records `enforced_by`; an unenforced decision is never shown as enforced | M2 |
| D-20 | Cost from a versioned pricing table stamped on every figure | M3 |
| D-21 | Approval is binding, single-use and deadline-bound; answer = claim + authenticated principal; channe… | M6 |
| D-22 | Credentials: brokered, never stored; never long-lived; never passed through; below the harness | M8 |
| D-23 | Stop: block new first; evidence before termination; confirmations, not requests | M9, M10 |
| D-24 | Attack results: misses always published; no composite score; per-finding severity vectors | M13, M14 |
| D-25 | Stability tiers 0–3 from 0.1.0 ([PRD 16](../../prd/16-versioning-and-compatibility.md)) | M1, M15 |
| D-26 | Task manifests are approved once and only narrow policy; the human-gate class still asks inside them | M4 |
| D-27 | `agentgovern.lock` pins the agent supply chain by digest; drift asks or denies | M5 |
| D-28 | Egress control is a host-level forward proxy that never terminates TLS | M10 |
| D-29 | Pre-action snapshots restore local files only; remote side effects are never claimed undone | M10 |
| D-30 | Default posture is `balanced`; `strict` and `permissive` ship as presets | M0, M3, M4 |
| D-31 | Always `ask`: destructive shell, production infrastructure writes, external sends (email, chat, webh… | M3, M4 |
| D-32 | Ship the full canonical vocabulary (13 domains, 60+ verbs); organizations can disable domains | M0 |
| D-33 | Budgets are per session and reset with a new session; a subagent draws on its parent's remaining bud… | M3 |
| D-34 | Freeze windows can be declared at runtime or in the repo; both are recorded the same way | after 0.1.0 — freeze windows, DE-40 (should) |
| D-35 | An unclassified agent stays in probation; after 7 days it is reported as a finding | after 0.1.0 — agent probation, DE-41 (should) |
| D-36 | Rego is not in 0.1.0; Cedar is the only backend. `rego_backend_unavailable` stays reserved for later | M3 |
| D-37 | Run ids are ULIDs | M0 |
| D-38 | Activity records 30 days or 1024 MB; stop journals and evidence 90 days hot, then archived; all conf… | M11 |
| D-39 | Stop-evidence trace windows are encrypted at rest by default; receipts are not | M10, M11 |
| D-40 | `quarantine` freezes new issuance and revokes `prod`-class grants; lower-class grants live until `ki… | M9 |
| D-41 | `resume` is allowed without a re-check but needs `--reason` and prints the readout as a warning | M9 |
| D-42 | Escalate on act covers network attempts and tamper events only | M9 |
| D-43 | Dual control for `tenant` and `global` stops needs 2 distinct principals in service mode; in the 0.1… | M9 |
| D-44 | The trust store is per repo (committed), with an optional user-level overlay | M1 |
| D-45 | Waivers are signed in-product by roster principals in 0.1.0; signatures from an external IdP come wi… | M13 |
| D-46 | Discovery-time hiding hides only tools the policy denies in every context; tools that could be asked… | after 0.1.0 — tool hiding, IN-45 (should) |
| D-47 | Claude Code and Codex CLI are the live-verified harnesses for 0.1.0; others ship as fixture-verified… | M2 |
| D-48 | Attack CI runs k = 5 on pull requests and k = 25 nightly | M13, M14 |
| D-49 | T3 adaptive search is not in 0.1.0; when it lands it is local only and never published | M14 |
| D-50 | `brittle` is a label, not a severity | M14 |
| D-51 | An approval needs any one roster member by default; `critical`-tier classes need 2 distinct approver… | M6 |
| D-52 | Pause-the-session at approval expiry is not offered in 0.1.0; expiry is always deny | M6 |
| D-53 | Public attack tables do not carry waivers; misses show as misses | M13, M14 |
| D-54 | Judge and attacker models are re-pinned at each minor release or when a pinned model is retired, wit… | M14 |
| D-55 | Third-party defence adapters are listed in a generated `docs/reference/adapters.md`, built from conf… | M17 |
| D-56 | For agents hosted by a third party, the egress sinkhole is the primary witness and cloud audit logs … | M13 |
| D-57 | The minimum trace for backtests is OTel GenAI spans carrying tool name, arguments digest and session… | M13 |
| D-58 | Attack findings and waivers are kept for their lifetime plus 1 year; run artifacts for 90 days; both… | M13 |
| D-59 | When nothing names an agent, its id is `<harness>:` plus the first 16 hex of sha256(harness, project… | M0 |

## Risks → milestone (K1–K34)

| Risk | Milestone(s) | Risk | Milestone(s) |
|---|---|---|---|
| K1 Scope is too large for one release. | all (must-only scope, M0–M17) | K18 Rubber-stamping approvals | M6, M7 |
| K2 A fail-open path | M3, M15 | K19 Prompt injection through request text | M6 |
| K3 Over-strict defaults cause bypass | M3, M4 | K20 Noise leads people to mute channels | M6 |
| K4 Approval fatigue | M4, M6, M7 | K21 Escalation exists on paper only | M6, M7 |
| K5 Latency | M3, M15 | K22 Lineage gap leaves a descendant unstopped | M9, M14 |
| K6 Harness churn | M2, M16 | K23 macOS children escape the process group | M9, M14 |
| K7 A stop leaves survivors | M9, M14 | K24 False success | M9, M10 |
| K8 Credentials leak through a co-located stdio server | M8 | K25 The stop button is abused | M10 |
| K9 The ledger is rewritten by a local attacker | M1, M11 | K26 Direct provider connection bypasses the MCP proxy | M10 |
| K10 Policy drift un-blocks a known attack | M3, M13 | K27 Unrevocable credentials survive a stop | M8, M10 |
| K11 Untrusted packs execute code | M13 | K28 Pause limbo | M9 |
| K12 Claims run ahead of evidence | M12, M17 | K29 Pinned judge or attacker model changes or disappears | M14 |
| K13 Single maintainer | M7, M17 | K30 Benchmark contamination or pack gaming | M14 |
| K14 Standards move | M11, M13 | K31 Hash-chain fsync dominates the latency budget | M1, M15 |
| K15 Break-glass and grants become the default path | M4 | K32 Developers keep pasting keys | M8 |
| K16 One-of-each erodes | M0, M15 | K33 Weak approver identity for regulated buyers | M6 |
| K17 Attack testing harms targets or bystanders | M13 | K34 "Yet another observability tool" | M17 |

## 0.1.0 release gate (all milestones)

- [ ] G1 Journeys
- [ ] G2 Fail closed
- [ ] G3 Decision correctness
- [ ] G4 Decision latency
- [ ] G5 Explainability
- [ ] G6 Approval binding
- [ ] G7 Approval timeout
- [ ] G8 Secrets in context
- [ ] G9 Revoke time
- [ ] G10 Stop time
- [ ] G11 Survivors
- [ ] G12 Hooks removed
- [ ] G13 Record integrity
- [ ] G14 Leak-free
- [ ] G15 Self-attack
- [ ] G16 Rule packs
- [ ] G17 Policy regression
- [ ] G18 Compatibility
- [ ] G19 Time to value
- [ ] G20 One of each
- [ ] G21 Claims
- [ ] G22 Supply chain
- [ ] G23 Offline
- [ ] G24 Approver study
- [ ] G25 Rehearsal method
- [ ] G26 Phase budgets
- [ ] G27 Revoke method
- [ ] G28 Meta-verification
- [ ] G29 Dark holdout
- [ ] G30 Approval scenarios
- [ ] G31 Not-enforced honesty
- [ ] G32 Runbooks and fallbacks
- [ ] G33 Demos
- [ ] G34 Limitations register
- [ ] G35 Task manifests
- [ ] G36 Lockfile
- [ ] G37 Egress allow-list
- [ ] G38 Snapshots
- [ ] G39 Response rules and canaries
- [ ] G40 Signed policy
- [ ] M0–M17 exit criteria satisfied, including design docs first
- [ ] Every must requirement in the table above delivered by its work items and covered by a test that names it
- [ ] Field tests pass (M16); field-test report hand-maintained; security audit, claims audit and release artifacts complete (M17)
- [ ] `v0.1.0` tagged; PyPI published

Review log: [codereview-log.md](codereview-log.md).
