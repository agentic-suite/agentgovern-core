# WBS 0.1.0 — Part 4: Approve (0.1.0-M6–0.1.0-M7)

**BLUF:** **0.1.0-M6** builds the approval stage: the request contract and its intake paths, the durable store and one state machine, binding to the exact action, timeout = deny, the four-block card with untrusted-content rendering, the claim + principal answer pipeline, the terminal channel and `pending` list, escalation and flood control, and Claude Code approvals fixture-verified (not run live in 0.1.0, design Q24). **0.1.0-M7** proves it: the single-principal shape and the scenario catalogue.

> **Standard exit criteria + closure apply to every milestone** — see the [index](wbs-v0.1.0-index.md): **`.D0`** first, then implement one ticket at a time (test first), then **`.T` · `.C` ≥ 95% · `.L` · `.CR` · `.D` · `.CI` (push to `feat-v0.1.0`) · `.W`**.

---

## Milestone 0.1.0-M6 — Approve: lifecycle, card, answers & channels — **Done (2026-12-10)**

**Goal:** an `ask` becomes a request bound to the exact action; a human answers through an authenticated channel or the deadline denies it; floods become one event; nothing on any path turns into an allow without a valid answer.

**Journeys:** J3, J4, J5 · **PRDs:** [05](../../prd/05-features.md) §1.6, §3.1–3.4, [14](../../prd/14-data-model.md) §4, [15](../../prd/15-interface-contracts.md), [23](../../prd/23-approver-identity-and-authority.md) · **Decisions:** D-8, D-21, D-51, D-52

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 6.D0 | **Design docs first** | Request contract `approval-request/1.0` and `resolution/1.0`, store contract and SQLite driver, state graph, binding, scheduler, card renderer and untrusted-content rules, claim format and answer pipeline, channel contract and assurance table (terminal in 0.1.0), escalation ladder, flood buckets, job bus | `docs/design/approve.md` | reviewed before code | #315 | — | AP-1 |
| 6.1 | Request contract | `approval-request/1.0` fields (PRD 05 IN-61); `action_identity` and `expires_at` mandatory; redaction at intake; size caps (256 KiB) with diagnostics naming the field | `approve/contract` | malformed and oversize requests rejected, nothing partial stored | #316 | J3 | IN-61, IN-64 |
| 6.2 | Intake paths (0.1.0 part) | Internal `ask` decisions from the decision stage | `approve/intake` | an `ask` raises a request with the same id semantics as every later intake path | #317 | J3 | IN-60 |
| 6.3 | Trusted fields | Reason code, policy ref, criticality, class, environment, data class trusted only from the decision stage or a signed producer; else rendered "unverified"; producers cannot self-assert trust | `approve/contract` | forged trusted fields render unverified | #318 | J3 | IN-62 |
| 6.4 | Idempotent intake + routing check | Same identity + session in the window returns the same id with no notification; a class with no enabled channel is a config error at intake | `approve/intake` | retry fixture: one request, one notification | #319 | J15 | IN-63, IN-65 |
| 6.5 | Store contract + SQLite driver | `create_or_get_by_identity`, `cas_status`, `issue_claim`, `consume_claim`, `list_pending`, `append_event`, `export_session`; capability flags; durable commit before ack | `approve/store` | store conformance suite passes; failing driver refused at load | #320 | — | AP-1, AP-8 |
| 6.6 | State machine | One versioned graph; illegal transitions rejected and recorded; terminal is terminal; crash between decided and recorded resolves to deny | `approve/lifecycle` | fuzz drives every illegal edge (G30 part) | #321 | — | AP-1, AP-8 |
| 6.7 | Binding | Approval bound to tool, action and canonical arguments; single-use; mismatch at resolve denies | `approve/lifecycle` | replay with different arguments denied (G6) | #322 | J3 | AP-2 |
| 6.8 | Deadlines + scheduler | Per-class deadlines with floor and ceiling (5 / 15 / 30 min defaults), warning at T-60 s, timers from persisted absolute instants, exactly-once recovery with `scheduler-recovered`, timeout = deny | `approve/scheduler` | clock-jump and restart fixtures; 0 expiries resolve to allow (G7) | #323 | J4 | AP-3, AP-4, AP-5 |
| 6.9 | Resolution contract | `status`, `reason_code`, `explanation`, `retryable`, `rescope_hint`, `answered_by`, `action_identity`; cancellation on producer withdraw or CI cancel | `approve/` | expiry returns `human_approval_timeout`, `retryable=false` and a hint | #324 | J4 | AP-6, AP-7 |
| 6.10 | Card renderer | Four blocks (action, policy, blast radius, session); `unknown` for missing fields; one renderer for every channel; ASCII-safe, `NO_COLOR`, keyboard-operable, screen-reader friendly | `approve/card` | same-output fixture across channels | #325 | J3 | AP-10, AP-11, AP-14 |
| 6.11 | Untrusted-content rendering | Escaped plain text, caps with "+N chars omitted", source labels, no links or buttons inside untrusted fields; fingerprint and `requested_by` shown | `approve/card` | poisoned-request corpus causes 0 approvals (G6) | #326 | J3 | AP-12, AP-13 |
| 6.12 | Claims | 128-bit CSPRNG secret stored hashed; single-use, deadline-bound, channel-scoped, revoked on escalation; constant-time compare, uniform errors; POST-only answers | `approve/claims` | spoof, replay and forge matrix green | #327 | J3 | AP-22 |
| 6.13 | Answer pipeline | Channel authenticity → claim → binding → state and deadline → principal on roster and not requester → commit; every failure logged with cause, state untouched | `approve/answer` | each failure cause has a fixture; only step 6 writes | #328 | J3 | AP-20, AP-21 |
| 6.14 | First answer wins + roster | Compare-and-set; loser told who and when; `late-answer` observations; roster per class; self-review denied for irreversible classes; any-one default, 2 for `critical` (D-51) | `approve/answer` | concurrent-answer fixture: one winner | #329 | J3 | AP-23, AP-24 |
| 6.15 | Confused-deputy defences + anti-bypass | Typed confirmation for irreversible terminal approvals; deny reason required; no `--force`/`--yes`/`--assume-approved`; non-interactive mode never approves; no free-text approve | `approve/` | search of the CLI finds no approval bypass flag | #330 | — | AP-25, AP-26 |
| 6.16 | Channel assurance | Terminal = OS user + TTY; assurance stated on cards and docs; the assurance table is the contract later channels join | `approve/channels` | no channel answers outside the claim + principal pipeline | #331 | — | AP-27 |
| 6.17 | Terminal channel + `pending` | `a`/`d`/`?`/`q` keys; non-TTY = structured JSON + exit 5; `agentgovern pending` list with age, class, time left, never "approve all" | channel | keyboard-only flow test | #332 | J3 | AP-40 |
| 6.21 | Escalation ladder | Tiers with delays and channels; escalation changes who, never outcome or deadline; revokes earlier claims; last tier sees exact time left | `approve/escalation` | 3 a.m. fixture reaches on-call or denies (J4) | #336 | J4 | AP-42 |
| 6.22 | Flood control | Per-agent, per-session, per-environment buckets (burst 20, 10/min, 30 s window), duplicate coalescing, one flood event, one digest; pre-flood requests stay answerable | `approve/flood` | 200 asks in 30 s → 20 answerable, 180 denied, 1 event, 1 digest (J5) | #337 | J5 | AP-43 |
| 6.23 | Delivery + job bus | Every delivery attempt an event; bounded retry and failover; in-process and filesystem-spool bus drivers; redelivered job against a resolved request is a no-op | `approve/bus` | bus conformance suite passes | #338 | — | AP-44, AP-95 |
| 6.24 | Approval verification leg | LangGraph approvals live in CI on its tested range; Claude Code approvals fixture-verified against the golden corpus, not run live (G18, 0.1.0 part; design Q24) | CI | LangGraph approve row `live-verified` with a run id; Claude Code approve row `fixture-verified` | #339 | J3 | IN-81 |
| 6.T | Tests | Contract, intake paths, trust, idempotency, store, state fuzz, binding, scheduler, resolution, card, untrusted corpus, claims, answer pipeline, races, anti-bypass, terminal channel, escalation, flood, bus | tests | all new paths covered | #340 | — | — |
| 6.C | Coverage gate | Coverage ≥ 95% on 0.1.0-M6 modules | report | ≥ 95% | #341 | — | — |
| 6.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #342 | — | — |
| 6.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #343 | — | — |
| 6.D | Docs | Approval contract, state machine, card, answer pipeline, channel assurance table, escalation and flood references; traceability rows | docs | docs updated + linked here | #344 | — | — |
| 6.CI | Commit & push | On `feat-v0.1.0` | git | pushed | — | — | — |
| 6.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [x] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [x] No approval releases a different action; poisoned requests cause zero approvals (G6)
- [x] No path from expiry to allow (G7); floods become one event and one digest
- [x] The terminal answers only through the claim + principal pipeline; LangGraph approvals live-verified, Claude Code approvals fixture-verified (design Q24)

**Status:** every work item is done and its issue is closed (#315 to #344). M6 is one commit on `feat-v0.1.0`, `0f697e5f`, squashed from the work commits; its code matches the pre-squash head `5b6ea507` (not on any branch), where the gates ran. Gates at `5b6ea507`: the full suite passed 8967 with 2 skipped on the last complete run (e77b9f9d). That run's 6 merge-alignment failures were fixed in `5b6ea507` and pass when run on their own. Coverage 98%, every M6 module at 98% or more; `ruff`, `mypy --strict`, one-of-each, generated assets and the schema check clean; gitleaks and trufflehog clean over the push range. Pushed to `feat-v0.1.0`; CI run 48709560878 and LangGraph range run 48709560620 (which emits the `guard,record,approve` live run records) started at the push. Code review: 20 findings (LEAD-1 to LEAD-12, REV-1 to REV-7, plus the umask race), all fixed with a failing-first test; 3 low items and the LangGraph live run record carried to 7.14 (#669) ([codereview-log.md](codereview-log.md#010-m6)). Owner decisions (2026-12-10): every design recommendation Q1 to Q24 accepted (Q24 = (a)); with no roster configured, a class's roster is the store owner; only agent and session flood buckets trip, env and uid cap volume.

**Docs (6.D, delivered):** [docs/design/approve.md](../../design/approve.md) · [docs/reference/approval-contract.md](../../reference/approval-contract.md) · [docs/reference/approval-states.md](../../reference/approval-states.md) · [docs/reference/channels.md](../../reference/channels.md) · [docs/reference/escalation-and-flood.md](../../reference/escalation-and-flood.md) · requirement to test: [PRD 11, 0.1.0-M6](../../prd/11-traceability.md#requirement-to-test-010-m6)

---

## Milestone 0.1.0-M7 — Approve: scenario proof — **Done (2026-12-11)**

**Goal:** the approval stage is proven: every 0.1.0 approval requirement has a fixture with an exact verdict, and the release blockers are green. One principal per store.

**Journeys:** J3, J4, J5 · **PRDs:** [05](../../prd/05-features.md) §3.6, [07](../../prd/07-success-metrics.md), [17](../../prd/17-test-strategy.md), [23](../../prd/23-approver-identity-and-authority.md), [26](../../prd/26-ownership.md)

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 7.D0 | **Design docs first** | Single-principal shape, scenario catalogue structure and verdict format | `docs/design/approve-ops.md` (reviewed 2026-12-11, owner accepts Q1 to Q11) | reviewed before code | #345 | — | AP-81 |
| 7.10 | Single-principal shape | Per-user `AGENTGOVERN_HOME` on shared machines; documented limit | docs + test | two users on one host do not share a store | #355 | — | AP-79 |
| 7.13 | Scenario catalogue | Fixture per approval requirement with trigger, cast, steps, expected events and exact verdict; release blockers: spoof/replay/forge matrix, poisoned corpus, flood pack, illegal transitions, self-asserted trust, console forgery | `tests/scenarios/approve/` | all blockers green (G30) | #358 | J3 | AP-81 |
| 7.14 | M6 carried review findings | (1) every lost bus job is an event: `approval.job-lost.v2` adds `publish_failed` and `request_unknown` (v1 is shipped); (2) producer-created requests bind a keyed `args_digest` the daemon computes on `create` and recomputes on `consume` (Q4(c)); (3) remove or reach the unreachable lines `approve/channels/base.py:328`, `approve/intake.py:389`, `:459`, `approve/commands.py:130`; (4) commit LangGraph range run 48715147279's `guard,record,approve` run records (at `0f697e5f`; approve-ops.md Q11) and regenerate the compatibility table ([codereview-log.md](codereview-log.md#010-m6)) | `approve/`, `record/events`, `tests/results/live/`, compatibility table | a failed publish and an unknown-request job each write one `job-lost` event; a producer identity cannot be recomputed without the store key; no unreachable line in M6 modules; LangGraph `approve` cell live-verified with run 48715147279 | #669 | J3, J4 | AP-95, AP-2, G18 |
| 7.T | Tests | Single-principal, scenarios, M6 carried findings | tests | all new paths covered | #360 | — | — |
| 7.C | Coverage gate | Coverage ≥ 95% on 0.1.0-M7 modules | report | ≥ 95% | #361 | — | — |
| 7.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #362 | — | — |
| 7.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #363 | — | — |
| 7.D | Docs | Scenario catalogue reference; traceability rows | docs | docs updated + linked here | #364 | — | — |
| 7.CI | Commit & push | On `feat-v0.1.0` | git | pushed | — | — | — |
| 7.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [x] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [x] Every approval scenario blocker is green (G30)

**Status:** every work item is done and its issue is closed (#345, #355, #358, #360 to #364, #669). Gates at `4fc32f2b`: 9393 passed, 2 skipped; coverage 98.03%, every module M7 touched ≥ 96%; `two-users` green in CI run 48917816974.

**Docs (7.D):** [approve-ops.md](../../design/approve-ops.md) · [approval-scenarios.md](../../testing/approval-scenarios.md) · [PRD 11, 0.1.0-M7 rows](../../prd/11-traceability.md#requirement-to-test-010-m7)

---

Part 4 green ⇒ irreversible actions wait for the right human, provably; proceed to [Part 6 (0.1.0-M11)](wbs-v0.1.0-part6-stop-proof-record.md).
