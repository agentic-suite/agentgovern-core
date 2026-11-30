# WBS 0.1.0 — Part 4: Approve (M6–M7)

**BLUF:** **M6** builds the approval stage: the request contract and its intake paths, the durable store and one state machine, binding to the exact action, timeout = deny, the four-block card with untrusted-content rendering, the claim + principal answer pipeline, the terminal, desktop, CI, webhook, `pending` and IDE channels, escalation and flood control. **M7** makes it operable and proven: export and the decision story, local reports, reload, deployment modes and service install, backup and restore, ownership of approval rules, local alert hooks, `approvers init`, writeback, the scenario catalogue and the zero-context approver study.

> **Standard exit criteria + closure apply to every milestone** — see the [index](wbs-v0.1.0-index.md): **`.D0`** first, then implement one ticket at a time (test first), then **`.T` · `.C` ≥ 95% · `.L` · `.CR` · `.D` · `.CI` (push to `main`) · `.W`**.

---

## Milestone M6 — Approve: lifecycle, card, answers & channels

**Goal:** an `ask` becomes a request bound to the exact action; a human answers through an authenticated channel or the deadline denies it; floods become one event; nothing on any path turns into an allow without a valid answer.

**Journeys:** J3, J4, J5, J15 · **PRDs:** [05](../../prd/05-features.md) §1.6, §3.1–3.4, [14](../../prd/14-data-model.md) §4, [15](../../prd/15-interface-contracts.md), [23](../../prd/23-approver-identity-and-authority.md) · **Decisions:** D-8, D-21, D-51, D-52

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 6.D0 | **Design docs first** | Request contract `approval-request/1.0` and `resolution/1.0`, store contract and SQLite driver, state graph, binding, scheduler, card renderer and untrusted-content rules, claim format and answer pipeline, channel contract and assurance table, escalation ladder, flood buckets, job bus | `docs/design/approve.md` | reviewed before code | #315 | — | AP-1 |
| 6.1 | Request contract | `approval-request/1.0` fields (PRD 05 IN-61); `action_identity` and `expires_at` mandatory; redaction at intake; size caps (256 KiB) with diagnostics naming the field | `approve/contract` | malformed and oversize requests rejected, nothing partial stored | #316 | J3 | IN-61, IN-64 |
| 6.2 | Intake paths | Internal `ask` decisions; `agentgovern ask --exec "<cmd>"`, `--file`, `--spool-dir`; loopback `POST /v1/requests` with socket token; `GET /v1/requests/{id}[?wait=25s]` | `approve/intake` | each path raises a request with the same id semantics | #317 | J3 | IN-60 |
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
| 6.16 | Channel assurance | Terminal = OS user + TTY; desktop = wake-up only; webhook = display-only, HMAC-signed outbound; CI = waits, never decides; assurance stated on cards and docs | `approve/channels` | display-only channels cannot answer | #331 | — | AP-27 |
| 6.17 | Terminal channel + `pending` | `a`/`d`/`?`/`q` keys; non-TTY = structured JSON + exit 5; `agentgovern pending` list with age, class, time left, never "approve all" | channel | keyboard-only flow test | #332 | J3 | AP-40 |
| 6.18 | Desktop + webhook channels | macOS Notification Center and Linux notify-send with fingerprint, class, time left; signed generic webhook with recipes | channels | notification daemon missing → `doctor` reports | #333 | J3 | AP-40 |
| 6.19 | IDE approval panel | VS Code and JetBrains panel: pending approvals, recent decisions, active stops; answers through the same pipeline | extensions | IDE answer passes the same claim + principal tests | #334 | J3 | AP-98 |
| 6.20 | CI checkpoint | `agentgovern checkpoint --ask <id> --wait --timeout <s>`: exit 0 approved, 3 denied or expired, 4 unreachable, 5 pending; retry reuses the request; cancel cancels | CLI | exit-code fixtures; SIGTERM marks cancelled | #335 | J15 | AP-45 |
| 6.21 | Escalation ladder | Tiers with delays and channels; escalation changes who, never outcome or deadline; revokes earlier claims; last tier sees exact time left | `approve/escalation` | 3 a.m. fixture reaches on-call or denies (J4) | #336 | J4 | AP-42 |
| 6.22 | Flood control | Per-agent, per-session, per-environment buckets (burst 20, 10/min, 30 s window), duplicate coalescing, one flood event, one digest; pre-flood requests stay answerable | `approve/flood` | 200 asks in 30 s → 20 answerable, 180 denied, 1 event, 1 digest (J5) | #337 | J5 | AP-43 |
| 6.23 | Delivery + job bus | Every delivery attempt an event; bounded retry and failover; in-process and filesystem-spool bus drivers; redelivered job against a resolved request is a no-op | `approve/bus` | bus conformance suite passes | #338 | — | AP-44, AP-95 |
| 6.24 | Live approval leg | Claude Code and Codex CLI live approvals in nightly CI | CI | live rows recorded | #339 | J3 | IN-81 |
| 6.T | Tests | Contract, intake paths, trust, idempotency, store, state fuzz, binding, scheduler, resolution, card, untrusted corpus, claims, answer pipeline, races, anti-bypass, channels, IDE, checkpoint, escalation, flood, bus | tests | all new paths covered | #340 | — | — |
| 6.C | Coverage gate | Coverage ≥ 95% on M6 modules | report | ≥ 95% | #341 | — | — |
| 6.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #342 | — | — |
| 6.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #343 | — | — |
| 6.D | Docs | Approval contract, state machine, card, answer pipeline, channel assurance table, escalation and flood references; traceability rows | docs | docs updated + linked here | #344 | — | — |
| 6.CI | Commit & push | On `main` | git | pushed | — | — | — |
| 6.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] No approval releases a different action; poisoned requests cause zero approvals (G6)
- [ ] No path from expiry to allow (G7); floods become one event and one digest
- [ ] Every channel answers only through the claim + principal pipeline; display-only channels cannot answer

**Docs (6.D, planned):** `docs/design/approve.md` · `docs/reference/approval-contract.md` · `docs/reference/approval-states.md` · `docs/reference/channels.md` · `docs/reference/escalation-and-flood.md`

---

## Milestone M7 — Approve: operations & scenario proof

**Goal:** the approval stage can be run, owned, backed up and audited by one person, and it is proven: every requirement has a fixture with an exact verdict, and the zero-context approver study meets its bar.

**Journeys:** J3, J10, J21 · **PRDs:** [05](../../prd/05-features.md) §3.6, [07](../../prd/07-success-metrics.md), [17](../../prd/17-test-strategy.md), [23](../../prd/23-approver-identity-and-authority.md), [26](../../prd/26-ownership.md)

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 7.D0 | **Design docs first** | Export format, decision-story template, report metrics, reload semantics, deployment modes, service units, backup format, ownership map, alert hooks, setup wizard, writeback targets, scenario catalogue structure, study protocol | `docs/design/approve-ops.md` | reviewed before code | #345 | — | AP-70 |
| 7.1 | Export | `agentgovern export --session <id> \| --request <id> [--format jsonl\|csv]` with every transition, deliveries, escalations, floods, rejected answers and the chain; export is itself an event | CLI | export verifies offline; CSV matches JSONL | #346 | J10 | AP-70 |
| 7.2 | Decision story | Deterministic story per resolved request built only from the record | CLI | story fixtures match expected text | #347 | J10 | AP-71 |
| 7.3 | Local reports | `agentgovern report approvals --json`: response-time percentiles, expiries, escalations, floods, rejected-answer causes, deny rate by class, tiers, taxonomy; nothing leaves the machine | report | report computed from fixtures matches expected | #348 | — | AP-72 |
| 7.4 | Reload | Config reload via `agentgovern reload` / SIGHUP; invalid keeps last good; `config-changed` with digest and key names | daemon | invalid reload leaves routing unchanged | #349 | J21 | AP-73 |
| 7.5 | Deployment modes | Inline CLI (no daemon; a later daemon adopts pending requests), local daemon, CI sidecar | modes | adoption fixture keeps request ids | #350 | J15 | AP-74 |
| 7.6 | Service install | `agentgovern serve --install` writes user-scoped launchd / systemd units; SIGTERM drains and closes cleanly; in-flight checkpoints get exit 4 | units | install / uninstall round-trip on macOS and Linux | #351 | — | AP-75 |
| 7.7 | Backup + restore | `agentgovern doctor --backup out.tar` (WAL-safe, references only); restore verifies the chain before serving | CLI | corrupted backup refuses to restore | #352 | — | AP-76 |
| 7.8 | Ownership of rules | Owners for deadlines, rosters, ladders and flood limits; `doctor --explain` shows effective routing per class | docs + `doctor` | routing explanation fixture | #353 | J21 | AP-77 |
| 7.9 | Local alert hooks | `[hooks.<event>]`: flood, chain failure, reload failure, channel down with irreversible pending, clock skew | hooks | each alert fires once on its fixture | #354 | — | AP-78 |
| 7.10 | Single-principal shape | Per-user `AGENTGOVERN_HOME` on shared machines; documented limit | docs + test | two users on one host do not share a store | #355 | — | AP-79 |
| 7.11 | `agentgovern approvers init` | Wizard for classes, deadlines, rosters, channels, ladder and flood limits; writes commented config; runs a test request end to end | CLI | three classes set up in under 15 min (J21) | #356 | J21 | AP-82 |
| 7.12 | Writeback | Post-decision side effects (GitHub checks, tickets, hooks, attestation export), best-effort, idempotent by `event_id + target`; failure is `*-failed` and delays nothing | `approve/writeback` | dead target never delays a decision | #357 | — | AP-96 |
| 7.13 | Scenario catalogue | Fixture per approval requirement with trigger, cast, steps, expected events and exact verdict; release blockers: spoof/replay/forge matrix, poisoned corpus, flood pack, illegal transitions, self-asserted trust, console forgery | `tests/scenarios/approve/` | all blockers green (G30) | #358 | J3 | AP-81 |
| 7.14 | Approver study | 12 cards + 12 degraded cards, answers pre-registered by the owner and frozen by checksum; run with participants; ≥ 9/10 correct, median < 15 s, p90 < 25 s | study kit + results file | results file meets the bar (G24) | #359 | J3 | AP-80 |
| 7.T | Tests | Export, story, report, reload, modes, units, backup, ownership, alerts, single-principal, wizard, writeback, scenarios | tests | all new paths covered | #360 | — | — |
| 7.C | Coverage gate | Coverage ≥ 95% on M7 modules | report | ≥ 95% | #361 | — | — |
| 7.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #362 | — | — |
| 7.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #363 | — | — |
| 7.D | Docs | Operating guide, export format, reports, deployment, backup, runbook sections for approvals, study protocol; traceability rows | docs | docs updated + linked here | #364 | — | — |
| 7.CI | Commit & push | On `main` | git | pushed | — | — | — |
| 7.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] Every approval scenario blocker is green (G30); the approver study meets its bar (G24)
- [ ] Export verifies offline; backup restores only with a verifying chain

**Docs (7.D, planned):** `docs/design/approve-ops.md` · `docs/guides/operating-approvals.md` · `docs/reference/approval-export.md` · `docs/testing/approver-study.md`

---

Part 4 green ⇒ irreversible actions wait for the right human, provably; proceed to [Part 5 (M8–M9)](wbs-v0.1.0-part5-credentials-stop.md).
