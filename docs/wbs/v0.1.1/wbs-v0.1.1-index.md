# WBS — agentgovern 0.1.1 (Index)

**BLUF:** agentgovern 0.1.1 is the builder MVP: a Python agent on LangGraph, LangChain, PydanticAI or the OpenAI Agents SDK is governed from its first line, tested, and shipped as one container for one tenant. This WBS delivers every requirement in [PRD 05](../../prd/05-features.md) whose Release column names 0.1.1 (134 rows, including the builder path BX rows) and the [PRD 07](../../prd/07-success-metrics.md) gate rows marked 0.1.1, with GB1–GB8. **Eleven milestones (0.1.1-M0–0.1.1-M10)**, ordered by the flow (intake → decide → approve → enforce → record → investigate → attack testing), then operate, field tests and release readiness, in six detail files. **126 work items** plus 88 standing gate items. **0.1.1-M10 tags `v0.1.1`**; the date is set at the 0.1.0 release ([PRD 10](../../prd/10-decisions.md) D-81).

> This WBS is the operational source of truth for 0.1.1; the PRDs remain the requirement source of truth. A change to a requirement marked 0.1.1 updates the work item that names it in the same commit.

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
   - [ ] **Committed & pushed** — on `feat-v0.1.0` (the working branch), `git show --stat` checked before push — `.CI`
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
7. **No regression of earlier gates** — every gate green at 0.1.0 stays green, and once a 0.1.1 gate is green, no later milestone closes with it red.
8. **Field tests (0.1.1-M9) and release readiness (0.1.1-M10) are the final milestones** — **0.1.1-M10 tags `v0.1.1`**.

> **One ticket at a time:** per work item, write the test first (RED) → implement (GREEN) → next. Do **not** run the full suite between tickets; run it at milestone end.

## When 0.1.1 work starts

- After `v0.1.0` is tagged. Nothing in 0.1.1 starts while a 0.1.0 must is open ([PRD 09 §6](../../prd/09-roadmap.md)).
- Milestones run in order 0.1.1-M0 → 0.1.1-M10. 0.1.1-M3 (credentials) closes before 0.1.1-M4 (stop), because kill revokes; 0.1.1-M4 closes before 0.1.1-M8, because headless mode supervises the run.
- These decisions in [PRD 10](../../prd/10-decisions.md) settle what the milestones need:

| Decision | Applies to |
|---|---|
| D-75 Credential leases are not TLS interception; the non-goal says so | 0.1.1-M3 |
| D-77 Environment-source backend ships as a lower assurance tier | 0.1.1-M3 |
| D-79 Database credentials for in-process drivers are a stated gap until 0.2.0 | 0.1.1-M3 |
| D-76 Headless roster is a signed roster file; approvers identified by their channel | 0.1.1-M2, 0.1.1-M8 |
| D-80 Recruit the design partner now; without one, GB8 ships open as a miss | 0.1.1-M9 |
| D-71 Cut order if 0.1.1 cannot ship all of its musts | 0.1.1-M0 |
| D-81 The 0.1.1 date is set at the 0.1.0 release | 0.1.1-M0 |

## Milestones

| M | Name | Work items | Detail file |
|---|---|---|---|
| 0.1.1-M0 | Intake: frameworks, model calls & MCP | 13 + 8 | [Part 1](wbs-v0.1.1-part1-intake-decide.md) |
| 0.1.1-M1 | Decide: budgets, rule packs & task manifests | 14 + 8 | [Part 1](wbs-v0.1.1-part1-intake-decide.md) |
| 0.1.1-M2 | Approve: webhook, CI checkpoint & operations | 13 + 8 | [Part 2](wbs-v0.1.1-part2-approve-credentials.md) |
| 0.1.1-M3 | Enforce: credentials | 17 + 8 | [Part 2](wbs-v0.1.1-part2-approve-credentials.md) |
| 0.1.1-M4 | Enforce: stop & containment | 27 + 8 | [Part 3](wbs-v0.1.1-part3-stop-record.md) |
| 0.1.1-M5 | Record: redaction receipts, retention & metrics | 11 + 8 | [Part 3](wbs-v0.1.1-part3-stop-record.md) |
| 0.1.1-M6 | Investigate & report | 6 + 8 | [Part 4](wbs-v0.1.1-part4-investigate-attack.md) |
| 0.1.1-M7 | Attack testing & builder tests | 5 + 8 | [Part 4](wbs-v0.1.1-part4-investigate-attack.md) |
| 0.1.1-M8 | Operate: headless container, runbooks & upgrade | 4 + 8 | [Part 5](wbs-v0.1.1-part5-operate-fieldtest.md) |
| **0.1.1-M9** | **Field tests** | 9 + 8 | [Part 5](wbs-v0.1.1-part5-operate-fieldtest.md) |
| **0.1.1-M10** | **Release readiness (tags `v0.1.1`)** | 7 + 8 | [Part 6](wbs-v0.1.1-part6-release.md) |

## Issues & milestones (GitHub)

Every work item ships as a **GitHub issue** under milestone `0.1.1-M<n> <name>` (labels `0.1.1`, `wbs`). Body standard: Context · Why · What · How · Data & schema impact · Security & privacy · Edge cases · Testing · Risks & mitigations · Acceptance criteria · Dependencies · References · Definition of done; marker `<!-- wbs-0.1.1:<item> -->`. The `Issue` column in each part file holds the live number. The two process items per milestone (`.CI` commit, `.W` WBS checkpoint) are tracked here, not as issues.

**192 open issues** (`agentic-suite/agentgovern-core`), one per work item except `.CI` and `.W`, created or moved here on 2026-11-30.

| Milestone | Issues |
|---|---|
| 0.1.1-M0 | 19 |
| 0.1.1-M1 | 20 |
| 0.1.1-M2 | 19 |
| 0.1.1-M3 | 23 |
| 0.1.1-M4 | 33 |
| 0.1.1-M5 | 17 |
| 0.1.1-M6 | 12 |
| 0.1.1-M7 | 11 |
| 0.1.1-M8 | 10 |
| 0.1.1-M9 | 15 |
| 0.1.1-M10 | 13 |

## Progress

No milestone started.

### Checkpoints

- **2026-11-30 — Owner decisions D-70 to D-85 applied.** No open questions remain for 0.1.1. Eight 0.1.0 rows also have 0.1.1 parts (IN-9, IN-9a, RE-4, RE-32, AT-4, X-3, X-6, X-7) and are attached to 0.6, 3.1, 3.2, 3.8, 3.9, 3.17, 4.5, 4.17, 4.23 and 7.1. Verified by script: all 142 rows marked 0.1.1 are covered.
- **2026-11-30 — WBS written.** Index + six part files (0.1.1-M0–0.1.1-M10, 126 work items + 88 standing gate items). Verified by script: every requirement in PRD 05 whose Release column names 0.1.1 (134 rows) maps to at least one work item. Not yet committed.

## PRD coverage matrix

| PRD | Topic | Milestone(s) |
|---|---|---|
| [PRD 02](../../prd/02-architecture.md) | Architecture | 0.1.1-M0, 0.1.1-M3, 0.1.1-M4, 0.1.1-M8 |
| [PRD 04](../../prd/04-users-and-cujs.md) | Users and journeys (0.1.1 journeys and J34) | 0.1.1-M0–0.1.1-M9; field-validated in 0.1.1-M9 |
| [PRD 05](../../prd/05-features.md) | Features (rows marked 0.1.1, §9 builder path) | 0.1.1-M0–0.1.1-M10 — see the requirement table below |
| [PRD 06](../../prd/06-security-baseline.md) | Security baseline | 0.1.1-M3, 0.1.1-M4, 0.1.1-M10 (security audit) |
| [PRD 07](../../prd/07-success-metrics.md) | Success metrics (rows marked 0.1.1, GB1–GB8) | every milestone; release gate 0.1.1-M10 — see the gate table below |
| [PRD 08](../../prd/08-risks.md) | Risks | see the risk table below |
| [PRD 09](../../prd/09-roadmap.md) | Roadmap (0.1.1 scope, §6 order) | 0.1.1-M10 |
| [PRD 10](../../prd/10-decisions.md) | Decisions and open questions | see the decision table below |
| [PRD 11](../../prd/11-traceability.md) | Traceability | every milestone (`.D`) |
| [PRD 12](../../prd/12-non-functional-requirements.md) | Non-functional requirements | 0.1.1-M3, 0.1.1-M4, 0.1.1-M8 |
| [PRD 13](../../prd/13-non-goals.md) | Non-goals | 0.1.1-M3 (TLS non-goal, D-75), 0.1.1-M4 |
| [PRD 14](../../prd/14-data-model.md) | Data model | 0.1.1-M1, 0.1.1-M3, 0.1.1-M4 |
| [PRD 15](../../prd/15-interface-contracts.md) | Interface contracts | 0.1.1-M0, 0.1.1-M2, 0.1.1-M3, 0.1.1-M4 |
| [PRD 16](../../prd/16-versioning-and-compatibility.md) | Versioning (0.1.x patch exception) | 0.1.1-M8 (upgrade), 0.1.1-M10 |
| [PRD 17](../../prd/17-test-strategy.md) | Test strategy | every milestone, 0.1.1-M7, 0.1.1-M9 |
| [PRD 18](../../prd/18-standards-and-claims.md) | Standards & claims | 0.1.1-M6 (claims lint), 0.1.1-M10 (claims audit) |
| [PRD 19](../../prd/19-cli-exit-codes-errors-config.md) | CLI, exit codes, errors & config | each milestone adds its commands |
| [PRD 20](../../prd/20-keys-and-trust.md) | Keys & trust | 0.1.1-M3, 0.1.1-M4 |
| [PRD 21](../../prd/21-retention-holds-erasure.md) | Retention, holds & erasure | 0.1.1-M5 |
| [PRD 22](../../prd/22-evidence-completeness.md) | Evidence completeness | 0.1.1-M4, 0.1.1-M5 |
| [PRD 23](../../prd/23-approver-identity-and-authority.md) | Approver identity & authority | 0.1.1-M2, 0.1.1-M8 (D-76) |
| [PRD 24](../../prd/24-schemas-release-supply-chain.md) | Schemas, release & supply chain | 0.1.1-M10 |
| [PRD 25](../../prd/25-threat-model.md) | Threat model | 0.1.1-M4, 0.1.1-M7, 0.1.1-M10 |
| [PRD 26](../../prd/26-ownership.md) | Ownership (cut order, D-71) | 0.1.1-M10 |

## Requirements → work items (all 142 rows marked 0.1.1 in PRD 05)

The Release cell is copied from PRD 05; a row that ships in parts is delivered here only for its 0.1.1 part. BX-4 and IN-80 are marked 0.1.0 in PRD 05; their 0.1.1 parts (refusals for the 0.1.1 adapters, the 0.1.1 rows of the compatibility table) are listed too.

| Req | Priority | Requirement | Release (PRD 05) | Work items |
|---|---|---|---|---|
| AP-40 | must | Channels: at 0.1.0, terminal (`a` approve, `d` deny, `?` detail, `q` leave pending) and the `agentgovern pendi… | 0.1.0 · 0.1.1 · 0.2.0 | 2.1, 2.2 |
| AP-45 | must | `agentgovern checkpoint --ask <id> --wait --timeout <s>` for CI: exit 0 approved, 3 denied or expired, 4 servi… | 0.1.1 | 2.2 |
| AP-70 | must | `agentgovern export --session <id> \| --request <id> [--format jsonl\|csv]`: every transition with principal,… | 0.1.1 | 2.3 |
| AP-71 | must | Decision story for any resolved request: request, evidence present or missing with its label, the rule that as… | 0.1.1 | 2.4 |
| AP-72 | must | `agentgovern report approvals --json`: local metrics only (response-time percentiles, expiries, escalations, f… | 0.1.1 | 2.5 |
| AP-73 | must | Approval config is reviewed like code. | 0.1.1 | 2.6 |
| AP-74 | must | Deployment modes of the same stage: inline CLI with no daemon (a daemon started later adopts pending requests)… | 0.1.1 | 2.7 |
| AP-75 | must | `agentgovern serve --install` writes user-scoped launchd (macOS) or systemd (Linux) units, no root. | 0.1.1 | 2.8 |
| AP-76 | must | Backup and restore: `agentgovern doctor --backup out.tar` uses the store's online backup (WAL-safe) plus confi… | 0.1.1 | 2.9 |
| AP-77 | must | Ownership of approval rules is explicit: deadlines and warning windows (platform owner), rosters (team lead, c… | 0.1.1 | 2.10 |
| AP-78 | must | Local alert hook on the product itself (`on-event`, not telemetry): flood, chain verification failure, config… | 0.1.1 | 2.11 |
| AP-82 | must | `agentgovern approvers init` walks through setup: action classes with their deadlines, rosters per class, chan… | 0.1.1 | 2.12 |
| AP-96 | must | Outbound side effects (writeback to GitHub checks, tickets, hooks, attestation export) happen after the decisi… | 0.1.1 | 2.13 |
| AT-4 | must | Targets are the real enforcement path: decision, approval, credential, MCP proxy, stop. Each target is labelle… | 0.1.0 (decision, approval) · 0.1.1 (credential, MCP proxy, stop) | 7.1 |
| AT-8 | must | The product's own self-attack pack (policy tamper, normalization bypass, approval replay, budget splitting, le… | 0.1.0 (policy tamper, normalization bypass, approval replay, ledger truncation, event forgery) · 0.1.1 (budget splitting, stop suppression, receipt forgery) | 7.1, 9.6, 10.3 |
| AT-23 | must | Rehearsal: `agentgovern rehearse [--case] [--platform] [--target] [--all]` runs raise → resolve → fan out → co… | 0.1.1 (reduced: the three examples) · 0.2.0 (full method, G25) | 7.3, 9.6 |
| AT-31 | must | Sanctioned exceptions: a waiver is signed, hash-chained, scoped, names approvers, has a tested compensating co… | 0.1.1 | 7.2 |
| BX-4 | must | Refusals in each adapter's own shape (a tool error the model reads), with reason code, short explanation, resc… | 0.1.0 | 0.4 |
| BX-5 | must | LangChain `create_agent` middleware: decides every tool call before it runs, records every model call, and off… | 0.1.1 | 0.1 |
| BX-7 | must | Model-call intake: every model call is recorded with provider, model, token counts and cost, from the framewor… | 0.1.1 | 0.5 |
| BX-8 | must | Budgets scoped to the framework's units: the LangGraph thread and the builder's task id, as well as session an… | 0.1.1 | 1.6 |
| BX-9 | must | Credential leases for in-process tools: `lease_credential(ref, audience, tool)` returns a handle, not a secret… | 0.1.1 | 3.12 |
| BX-10 | must | Container credential backends: a mounted secret file, and an environment source read only by the credential se… | 0.1.1 | 3.10 |
| BX-12 | must | Headless single-container mode: `agentgovern run --headless -- <cmd>` as the entrypoint; config from environme… | 0.1.1 | 8.1 |
| BX-13 | must | Webhook approvals and events: signed outbound events (`approval.requested`, `approval.resolved`, `decision.den… | 0.1.1 | 2.1 |
| BX-14 | should | Operational metrics over OTLP: decisions by outcome, decision latency, pending approvals and the oldest one's… | 0.1.1 | 5.11 |
| BX-15 | must | Builder test kit: a pytest plugin with `governed(policy=..., approver=...)`, assertion helpers, a fake credent… | 0.1.0 · 0.1.1 | 7.4 |
| BX-16 | must | `agentgovern test`: one command runs the builder's governance tests, the golden decisions and the launch polic… | 0.1.1 | 7.5 |
| BX-17 | must | Three reference examples in `examples/`, each with a Dockerfile, tests, a README and the expected `agentgovern… | 0.1.1 | 9.1 |
| BX-18 | must | Integration contract page, linked first from the README: what the builder brings, what agentgovern provides, t… | 0.1.1 | 10.1 |
| BX-19 | must | Builder journey J34 ([PRD 04](../../prd/04-users-and-cujs.md)) and gates GB1–GB8 ([PRD 07](../../prd/07-success-metrics.md)). | 0.1.1 | 9.5, 9.7 |
| DE-6 | must | Stop state is checked first, by scope, from a local read with a cache of seconds, never minutes. | 0.1.1 † (stop state first exists with the stop ladder) | 4.5 |
| DE-30 | must | Per-session and per-agent rate and burst ceilings; a throttled call gets `rate_limit` with `retry_after`. | 0.1.1 | 1.1 |
| DE-31 | must | Budgets as versioned policy objects with dimensions: files modified, external requests, money spent (Decimal),… | 0.1.1 | 1.2 |
| DE-32 | must | Soft limit → `rate_limit`; hard limit → `stop` with `reason_code=budget_exhausted`. | 0.1.1 | 1.3 |
| DE-33 | must | `budget_state` (remaining per dimension) is in every decision. | 0.1.1 | 1.4 |
| DE-37 | must | Cost is computed from recorded token usage against a versioned pricing table shipped with agentgovern and over… | 0.1.1 | 1.5 |
| DE-54 | must | Rule packs: versioned, signed, incident-anchored sets of Cedar rules, validators and tests. | 0.1.1 (incident-replay proof: 0.2.0, G16) | 1.7 |
| DE-55 | must | Launch packs: destructive commands in production (deny or ask), secret in output (redact), MCP allow-list (den… | 0.1.1 | 1.8 |
| DE-65 | must | A reference demo agent (fs, shell, http, db, git tools) that exercises all six outcomes, used in quickstart, d… | 0.1.1 | 1.14 |
| DE-80 | must | Before a task, the agent (or the user) submits a task manifest: goal, tools, paths, hosts, data classes, budge… | 0.1.1 | 1.9 |
| DE-81 | must | Inside an approved manifest, actions that match it are allowed without further asks, unless they are in the ma… | 0.1.1 | 1.10 |
| DE-82 | must | A manifest can only narrow what policy allows; it never widens policy. | 0.1.1 | 1.11 |
| DE-83 | must | Manifest usage is recorded per action (`authorization.source=manifest`, manifest id); `agentgovern report mani… | 0.1.1 | 1.12 |
| DE-84 | must | Manifest templates per task type (for example "fix a failing test", "upgrade a dependency") ship with the post… | 0.1.1 | 1.13 |
| EN-2 | must | `ask` pauses the call until the approval resolves; `rate_limit` returns `retry_after`; `redact` lets the call… | 0.1.0 (`ask`) · 0.1.1 | 4.26 |
| EN-10 | must | Agents and their configs carry only **references** (`ref:<backend>/<path>`, or a backend-native handle such as… | 0.1.1 | 3.1 |
| EN-11 | must | The credential service is a long-lived local process reached over an OS-authenticated channel (owner-only sock… | 0.1.1 | 3.1 |
| EN-12 | must | Issuance pipeline, in order, stopping at the first failure: caller authenticated → session live and bound to t… | 0.1.1 | 3.2 |
| EN-13 | must | Every issued credential is short-lived (per-class TTL within a floor and ceiling), bound to one audience (RFC… | 0.1.1 | 3.3 |
| EN-14 | must | Three egress drivers behind one interface: **env virtualization** (a child process or stdio MCP server is laun… | 0.1.1 | 3.4 |
| EN-15 | must | Injector rules: never widen audience or scope beyond the binding; never pass a client token upstream; enforce… | 0.1.1 | 3.5 |
| EN-16 | must | Idempotent and exactly-once: a retry of the same binding inside its window returns the same issuance; at most… | 0.1.1 | 3.6 |
| EN-17 | must | Step-up: a credential of a higher class needs a decision; `ask` → human approves → a credential with a **tight… | 0.1.1 | 3.7 |
| EN-18 | must | One session binds exactly one agent. | 0.1.1 | 3.8 |
| EN-19 | must | Backends: OS keychain (macOS Keychain, Linux Secret Service) and a credential file (with a loud `doctor` warni… | 0.1.1 | 3.9, 3.10 |
| EN-20 | must | Rotating a secret in its backend needs no agent restart: the next resolution uses the new value; tokens minted… | 0.1.1 | 3.11 |
| EN-25 | must | Honest limit: a stdio server that shares a readable runtime with arbitrary agent code cannot be fully protecte… | 0.1.1 | 3.13 |
| EN-30 | must | `agentgovern credential revoke <agent\|session\|all>`: the next exchange refuses and session-bound tokens stop… | 0.1.1 | 3.15 |
| EN-31 | must | Mechanism is an epoch, not an enumeration: one compare-and-set on the session's `revoke_epoch`, checked on eve… | 0.1.1 | 3.15 |
| EN-32 | must | Kill time: issue → revoke → replay of the earlier credential fails in 1 s or less, gated in CI on every commit… | 0.1.1 | 3.17 |
| EN-33 | must | Scoped revokes never over-kill; `all` is explicit. | 0.1.1 | 3.16 |
| EN-34 | must | Revocation is never gated on policy or approval; any operator may revoke. | 0.1.1 | 3.15 |
| EN-35 | must | How revoke time is measured: t0 is a monotonic timestamp taken immediately before `revoke` is dispatched; the… | 0.1.1 | 3.17 |
| EN-40 | must | One mode ladder, each a strict superset of the one below: **pause** (new actions blocked; process tree suspend… | 0.1.1 | 4.6 |
| EN-41 | must | Scopes: `session`, `agent`, `run`, `subtree`, `tenant`, `global`, plus soft scopes `tool:<name>` and `writes-d… | 0.1.1 | 4.5 |
| EN-42 | must | Block new first: the synchronous part of every mode is the stop-state write that blocks new actions; suspensio… | 0.1.1 | 4.7 |
| EN-43 | must | Kill order is fixed: block new → suspend → cut network → finish snapshot → terminate → revoke → receipt. | 0.1.1 | 4.7 |
| EN-44 | must | Executors: process tree (through the platform's process-group primitive, behind one executor contract), creden… | 0.1.1 | 4.8 |
| EN-45 | must | Network cut where no sandbox exists: the egress proxy (EN-90) cuts proxied traffic on every platform; direct s… | 0.1.1 | 4.9 |
| EN-46 | must | An executor failure escalates to a stronger mode and the partial state is reported. | 0.1.1 | 4.10 |
| EN-47 | must | Survivor probe after every stop: liveness of every enumerated member plus outbound-connection observation; the… | 0.1.1 | 4.11 |
| EN-48 | must | Idempotent: re-raising a finished stop returns its receipt; re-raising an active stop cuts again under the sam… | 0.1.1 | 4.12 |
| EN-49 | must | Same request and state give the same stop plan (`steps[{layer, adapter, action, order, timeout_ms}]`); the pla… | 0.1.1 | 4.12 |
| EN-50 | must | `escalate --to <mode>` is one journaled step on the same stop id; `lift` releases only what that stop cut and… | 0.1.1 | 4.13 |
| EN-51 | must | A pause has a maximum life (default 24 h); at expiry it becomes a kill with `reason_code=pause_expired`. | 0.1.1 | 4.13 |
| EN-52 | must | `kill` and `--all` need `--reason`. | 0.1.1 | 4.14 |
| EN-53 | must | Readout (`agentgovern status --stop <id>`): unconfirmed descendants, live credentials with residual windows, q… | 0.1.1 | 4.15 |
| EN-54 | must | The receipt carries a compensation list of side effects already committed (emails sent, records written). | 0.1.1 | 4.15 |
| EN-55 | must | Store unreachable, executor failure or lineage gap → deny new high-impact actions with `stop_store_unavailable… | 0.1.1 | 4.16 |
| EN-56 | must | With every harness hook removed, a stop still stops the agent through the process, credential and network laye… | 0.1.1 | 4.16 |
| EN-63 | must | Credential handling works below the harness: no hook, plugin, fork or harness permission is required. | 0.1.1 | 3.14 |
| EN-64 | must | Harness recipes are configuration and docs only (edits to files the user owns: `.mcp.json`, harness settings,… | 0.1.1 | 3.14 |
| EN-65 | must | Each recipe has five parts: launch wiring (MCP servers start under `agentgovern credential run` so their env h… | 0.1.1 | 3.14 |
| EN-66 | must | Generic recipes: any stdio MCP client (`credential run --server <cmd>`), any HTTP API tool (reference bound to… | 0.1.1 | 3.14 |
| EN-67 | must | The SDK is an out-of-process control-plane client (resolve, issue, revoke); it is never a secret library. | 0.1.1 | 3.1 |
| EN-70 | must | The stop clock: `T_stop` = the latest of (choke blocks the scope, subtree suspended, revocations confirmed) mi… | 0.1.1 | 4.17 |
| EN-71 | must | Phase budgets at p95 inside a 1000 ms default deadline: trigger auth and journal write ≤ 50 ms (synchronous);… | 0.1.1 | 4.17 |
| EN-72 | must | CLI output for stops: a one-line receipt ("complete in 0.61s – release-bot subtree (4 members) killed, 2 grant… | 0.1.1 | 4.18 |
| EN-73 | must | With no `--mode` on an interactive terminal, one line suggests `pause` first. | 0.1.1 | 4.18 |
| EN-82 | must | Prompt-adjacent "kill switches" (a `KILLSWITCH.md`, a system-prompt plea, an in-loop "stop if unsafe") are not… | 0.1.1 | 4.19 |
| EN-90 | must | A local forward proxy enforces each run's allowed network destinations by host (HTTP `CONNECT` and plain HTTP)… | 0.1.1 | 4.25 |
| EN-91 | must | A denied destination returns a clear refusal and a `denied` event naming the host and the rule; no request bod… | 0.1.1 | 4.25 |
| EN-92 | must | The proxy is also the network cut for `quarantine` when no sandbox layer exists, so the receipt can report a c… | 0.1.1 | 4.25 |
| IN-9 | must | **One agent registry.** Every agent gets one `agent_id` the first time any path sees it (hook, SDK, `agentgove… | 0.1.0 (hook, SDK) · 0.1.1 (`agentgovern run`, MCP proxy, credential sessions) | 0.6, 3.1 |
| IN-9a | must | **One session model.** A harness session, an approval's session, a credential session and a stop's scope all u… | 0.1.0 (harness and approval sessions) · 0.1.1 (credential sessions, stop scope) | 3.8, 4.5 |
| IN-30 | must | Python library: `agentgovern.evaluate(...)`, `agentgovern.ask(...)`, `agentgovern.stop(...)`, a `trace_agent`… | 0.1.0 (`evaluate`, `ask`, `trace_agent`, span helpers) · 0.1.1 (`stop`) | 4.27 |
| IN-32 | must | Adapters for the OpenAI Agents SDK and PydanticAI. | 0.1.1 | 0.2, 0.3 |
| IN-40 | must | `agentgovern init --mcp-proxy` points the harness's MCP servers at a local proxy that evaluates every `tools/c… | 0.1.1 | 0.6 |
| IN-42 | must | On connect, tool descriptions are scanned for poisoning, shadowing and lookalike names; the verdict is an inpu… | 0.1.1 | 0.7 |
| IN-43 | must | Tool-surface snapshots per server and session; a change emits `tool-surface-changed` with added, removed and b… | 0.1.1 | 0.8 |
| IN-52 | must | `agentgovern event emit`: deliver a validated security event into the record, chained with its session. | 0.1.1 | 0.12 |
| IN-60 | must | Any system that can pause for a human can raise an approval request: an `ask` decision inside the product, `ag… | 0.1.0 (`ask` decisions in the product) · 0.1.1 † | 0.13 |
| IN-70 | must | `agentgovern run -- <cmd>` launches an agent under a supervisor that owns its process group (macOS) or cgroup… | 0.1.1 | 4.1 |
| IN-71 | must | Every spawn records a parent → child edge (run, process, MCP server, delegated agent; grants attach to a membe… | 0.1.1 | 4.2 |
| IN-72 | must | Lineage edges are append-only and hash-chained; the head is checkpointed so a deleted newest record or rebuilt… | 0.1.1 | 4.3 |
| IN-73 | must | Stop triggers: CLI, signed alert webhook (HMAC, ±5 min replay window, per-source rate limit), on-call tool act… | 0.1.1 | 4.20 |
| IN-74 | must | Self-tamper triggers: stop store unreachable or truncated, hook or harness config hash changed under an enroll… | 0.1.1 | 4.21 |
| IN-75 | must | Remote trigger listeners bind to localhost by default, are opt-in, and are capped at `max_scope: agent`. | 0.1.1 | 4.22 |
| IN-76 | must | Credential inventory is declared at enrollment (`--grant`). | 0.1.1 | 4.4 |
| IN-77 | must | Processes found only by the `AGENTGOVERN_RUN_ID` environment marker are cut if they belong to the same user an… | 0.1.1 | 4.4 |
| IN-80 | must | Every release publishes a generated table: harness or framework × stage (guard, record, approve, credential, s… | 0.1.0 † | 9.2 |
| IN-81 | must | Claude Code is live-verified end to end: guard and approve at 0.1.0; credential and stop at 0.1.1, when those… | 0.1.0 · 0.1.1 | 9.3 |
| IN-90 | must | `agentgovern.lock` pins, by content digest, every MCP server (command, version, tool-surface digest), skill, p… | 0.1.1 | 0.9 |
| IN-91 | must | At session start and on every load, agentgovern compares what is loaded with the lock. | 0.1.1 | 0.10 |
| IN-92 | must | `agentgovern lock --update` shows the diff (added, removed, changed digests, tool descriptions) and needs a re… | 0.1.1 | 0.11 |
| IV-1 | must | `agentgovern sessions` (complete or interrupted, project, tag and time filters, visible `source`), `agentgover… | 0.1.1 | 6.1 |
| IV-2 | must | `agentgovern search` by tool, outcome, decision, session, time, project, producer, approval source, mode, capa… | 0.1.1 | 6.2 |
| IV-3 | must | `agentgovern explain <decision \| session>`: deterministic breakdown always; an optional model narrative over… | 0.1.1 | 6.3 |
| IV-7 | must | `agentgovern cost [--by session\|project\|model\|tool\|day]`: a deterministic rollup from stored usage and a v… | 0.1.1 | 6.4 |
| IV-8 | must | `agentgovern status [--stop <id>]` and the stop readout (EN-53), built only from observed data; a field with n… | 0.1.1 | 6.5 |
| IV-20 | must | Claims lint: every public capability sentence maps to a claim id with a green artifact; forbidden phrases fail… | 0.1.1 | 6.6, 10.4 |
| RE-4 | must | Atomic writes where the flow needs them: credential resolution + issuance + ledger append in one transaction; … | 0.1.0 (approval answer) · 0.1.1 (credential issuance) | 3.2 |
| RE-23 | must | Enforcement confirmations (stop executors, credential revocation) are signed by the layer that made the cut; c… | 0.1.1 | 4.24 |
| RE-32 | must | Flow events: `decision.evaluated`; `approval.requested`, `approval.delivered`, `approval.delivery-failed`, `ap… | 0.1.0 (decision, approval, hold and ledger events) · 0.1.1 (`credential.*`, `stop.*`, `trigger.*`) | 3.2, 4.23 |
| RE-42 | must | Redaction receipts per record: fields kept, fields dropped and the rule id, as paths, never values. | 0.1.1 | 5.1 |
| RE-43 | must | `agentgovern verify-privacy` runs the secret corpus through the current config and scans the store and spool f… | 0.1.1 | 5.2 |
| RE-45 | must | Canary test: canary secrets planted in argv, tool arguments, connection strings and transcripts appear zero ti… | 0.1.1 | 5.3 |
| RE-50 | must | Retention caps by time and size (defaults 30 days and 1024 MB for activity records; 90 days hot for stop journ… | 0.1.1 | 5.4 |
| RE-51 | must | `agentgovern purge <session> --reason … --yes` tombstones every record of a session and its linked ids and wri… | 0.1.1 | 5.5 |
| RE-52 | must | Legal holds: `agentgovern hold add \| list \| release` over a session, project, time range or principal. | 0.1.1 | 5.6 |
| RE-53 | must | Erasure removes content but keeps chain hashes as non-reversible commitments; the erasure is itself a recorded… | 0.1.1 | 5.7 |
| RE-66 | must | Health endpoint on loopback (`GET 127.0.0.1:9100/healthz`): state `recording \| degraded \| stopped` with the… | 0.1.1 | 5.8 |
| RE-73 | must | Stop receipts (`agentgovern.receipt.v1`): status `complete \| incomplete \| partial-layer \| failed` (preceden… | 0.1.1 | 4.23 |
| RE-74 | must | Stop evidence snapshot (`agentgovern.evidence.v1`), captured before termination: redacted trace window, proces… | 0.1.1 | 4.23 |
| RE-75 | must | `agentgovern prove --receipt r.json --evidence e.tar.gz` re-derives the receipt offline and returns exactly on… | 0.1.1 | 4.23 |
| RE-77 | must | `agentgovern ledger export --session <id> \| --reference <id>`: deterministic, ordered credential and approval… | 0.1.1 | 5.9 |
| RE-79 | must | Recorder attestation at session start: effective hook sources, a digest of hook and permission config (no valu… | 0.1.1 | 5.10 |
| X-3 | must | `agentgovern doctor` runs ordered checks `{id, status: ok\|warn\|fail, detail, fix}` with `--json`: config, ho… | 0.1.0 · 0.1.1 (keychain, stop store, enrolled runs) | 3.9, 4.5 |
| X-6 | must | Performance budgets: decision p99 < 100 ms; hook overhead per tool call published per OS and harness with a CI… | 0.1.0 (decision, hook overhead) · 0.1.1 (credential injection, stop, revoke) | 3.17, 4.17 |
| X-7 | must | Every untrusted-input parser is fuzzed (hook JSON, socket frames, ledger lines, transcripts, MCP and A2A messa… | 0.1.0 · 0.1.1 (MCP messages) · 0.2.0 (A2A, OTLP) | 0.6 |
| X-10 | must | Runbooks ship with the product (`agentgovern runbook --print [--section]`), each as symptom → immediate action… | 0.1.1 | 8.2 |
| X-11 | must | Manual fallback per layer, tested as rehearsal legs: suspend then kill the process group with the platform's o… | 0.1.1 | 8.3 |
| X-12 | must | Upgrade procedure: stop services → back up → install → `doctor` → `verify` → start. | 0.1.1 | 8.4 |

## Journeys → milestone

The journeys that pass in 0.1.1 ([PRD 04 §2](../../prd/04-users-and-cujs.md#journeys-by-release)). The 0.1.0 journeys are re-run in 0.1.1-M9.

| Journey | Name | Milestone(s) |
|---|---|---|
| J1 | First guarded call in 15 minutes | 0.1.1-M6, 0.1.1-M9; field-validated 0.1.1-M9 |
| J6 | Stop one agent and everything it spawned | 0.1.1-M4, 0.1.1-M7, 0.1.1-M9; field-validated 0.1.1-M9 |
| J7 | Pause, look, then decide | 0.1.1-M4, 0.1.1-M6; field-validated 0.1.1-M9 |
| J8 | The agent never holds a secret (scan and import are 0.2.0) | 0.1.1-M3, 0.1.1-M9; field-validated 0.1.1-M9 |
| J9 | Revoke everything an agent can reach in one second | 0.1.1-M3; field-validated 0.1.1-M9 |
| J10 | Investigate and hand over evidence (impact and coverage are 0.2.0) | 0.1.1-M2, 0.1.1-M5, 0.1.1-M6; field-validated 0.1.1-M9 |
| J12 | A policy change cannot un-block a known attack (attack packs on a deployed stack are 0.2.0) | 0.1.1-M1, 0.1.1-M7; field-validated 0.1.1-M9 |
| J14 | Budget the blast radius | 0.1.1-M0, 0.1.1-M1, 0.1.1-M6; field-validated 0.1.1-M9 |
| J15 | CI waits for a human | 0.1.1-M2; field-validated 0.1.1-M9 |
| J18 | Erase on request and prove it | 0.1.1-M5; field-validated 0.1.1-M9 |
| J19 | Fleet rollout | 0.1.1-M5, 0.1.1-M9; field-validated 0.1.1-M9 |
| J21 | Set up who approves what | 0.1.1-M2; field-validated 0.1.1-M9 |
| J24 | Rotate a secret without restarting the agent | 0.1.1-M3; field-validated 0.1.1-M9 |
| J29 | Approve the plan once, not every step | 0.1.1-M1; field-validated 0.1.1-M9 |
| J30 | Catch a changed tool before the agent uses it | 0.1.1-M0; field-validated 0.1.1-M9 |
| J31 | Keep an agent to its hosts | 0.1.1-M4; field-validated 0.1.1-M9 |
| J34 | Govern my LangGraph agent from line 1 | 0.1.1-M0, 0.1.1-M1, 0.1.1-M2, 0.1.1-M3, 0.1.1-M7, 0.1.1-M8, 0.1.1-M9, 0.1.1-M10; field-validated 0.1.1-M9 |

## Release gates → milestone

Every PRD 07 row whose Release column names 0.1.1, and GB1–GB8. Every gate green at 0.1.0 is re-checked at 0.1.1-M10 and must still be green.

| Gate | Name | Proven in |
|---|---|---|
| G1 | Journeys (0.1.1 journeys) | 0.1.1-M9; checked at 0.1.1-M10 |
| G8 | Secrets in context | 0.1.1-M3; checked at 0.1.1-M10 |
| G9 | Revoke time | 0.1.1-M3; checked at 0.1.1-M10 |
| G10 | Stop time (reduced: three examples) | 0.1.1-M4, 0.1.1-M7; checked at 0.1.1-M10 |
| G11 | Survivors (reduced: three examples) | 0.1.1-M4, 0.1.1-M7; checked at 0.1.1-M10 |
| G12 | Hooks removed | 0.1.1-M4; checked at 0.1.1-M10 |
| G14 | Leak-free | 0.1.1-M5; checked at 0.1.1-M10 |
| G15 | Self-attack (all cases) | 0.1.1-M7, 0.1.1-M9; checked at 0.1.1-M10 |
| G18 | Compatibility (Claude Code credential and stop) | 0.1.1-M9; checked at 0.1.1-M10 |
| G19 | Time to value | 0.1.1-M9; checked at 0.1.1-M10 |
| G21 | Claims | 0.1.1-M6, 0.1.1-M10; checked at 0.1.1-M10 |
| G22 | Supply chain | 0.1.1-M10; checked at 0.1.1-M10 |
| G23 | Offline | 0.1.1-M9; checked at 0.1.1-M10 |
| G26 | Phase budgets | 0.1.1-M4; checked at 0.1.1-M10 |
| G27 | Revoke method | 0.1.1-M3; checked at 0.1.1-M10 |
| G32 | Runbooks and fallbacks | 0.1.1-M8; checked at 0.1.1-M10 |
| G35 | Task manifests | 0.1.1-M1; checked at 0.1.1-M10 |
| G36 | Lockfile | 0.1.1-M0; checked at 0.1.1-M10 |
| G37 | Egress allow-list | 0.1.1-M4; checked at 0.1.1-M10 |
| GB1 | Time to governed agent | 0.1.1-M9; checked at 0.1.1-M10 |
| GB2 | Graph unchanged (both examples) | 0.1.1-M0, 0.1.1-M9; checked at 0.1.1-M10 |
| GB3 | Adapter matrix (all four) | 0.1.1-M0; checked at 0.1.1-M10 |
| GB4 | Container | 0.1.1-M8; checked at 0.1.1-M10 |
| GB5 | No secret in process | 0.1.1-M3; checked at 0.1.1-M10 |
| GB7 | Builder tests | 0.1.1-M7; checked at 0.1.1-M10 |
| GB8 | Design partner | 0.1.1-M9; checked at 0.1.1-M10 |

## Decisions → milestone

Every decision in [PRD 10](../../prd/10-decisions.md) applies. These shape 0.1.1 directly:

| Decision | Summary | Milestone(s) |
|---|---|---|
| D-60 | 0.1.x split: 0.1.0 governs LangGraph and Claude Code locally; 0.1.1 completes the builder MVP | all |
| D-61 | Claude Code is the one live-verified coding agent in 0.1.x; credential and stop verified in 0.1.1 | 0.1.1-M3, 0.1.1-M4, 0.1.1-M9 |
| D-62 | A 0.1.x patch release may add features and additive schema fields | all, 0.1.1-M10 |
| D-63 | Builder path BX-1 to BX-19, J34 and GB1–GB8 | 0.1.1-M0–0.1.1-M10 |
| D-64 | Answerable webhook; container credential backends; desktop and IDE channels in 0.2.0 | 0.1.1-M2, 0.1.1-M3 |
| D-65 | `sessions` and `replay` ship in 0.1.1 | 0.1.1-M6 |
| D-70 | Eight 0.1.0 rows also have 0.1.1 parts (IN-9, IN-9a, RE-4, RE-32, AT-4, X-3, X-6, X-7) | 0.1.1-M0, 0.1.1-M3, 0.1.1-M4, 0.1.1-M7 |
| D-71 | Cut order: metrics, then PydanticAI and OpenAI adapters, then task manifests, then the MCP proxy | all, 0.1.1-M10 |
| D-74 | Labelled `single-signer` posture for a solo builder | 0.1.1-M8 |
| D-75 | Credential leases are not TLS interception | 0.1.1-M3 |
| D-76 | Headless roster is a signed roster file; approvers identified by their channel | 0.1.1-M2, 0.1.1-M8 |
| D-77 | Environment-source backend is a lower assurance tier | 0.1.1-M3 |
| D-79 | Database credentials for in-process drivers are a stated gap | 0.1.1-M3, 0.1.1-M10 |
| D-80 | Design partner recruited now; without one GB8 ships open as a miss | 0.1.1-M9 |
| D-81 | The 0.1.1 date is set at the 0.1.0 release | 0.1.1-M0 |
| D-82 | Framework adapters ship as core extras | 0.1.1-M0 |
| D-83 | Examples are documentation and test fixtures, never agents users run | 0.1.1-M7 |
| D-85 | LangChain middleware, PydanticAI deferred tools and the OpenAI Agents SDK tool-approval hook checked before their work | 0.1.1-M0 |

## Risks → milestone

| Risk | Milestone(s) |
|---|---|
| K1 Scope is too large for one release | all (cut order, PRD 10 D-71) |
| K4 Approval fatigue | 0.1.1-M1, 0.1.1-M2 |
| K6 Harness and framework churn | 0.1.1-M0, 0.1.1-M9 |
| K7 A stop leaves survivors | 0.1.1-M4, 0.1.1-M7 |
| K8 Credentials leak through a co-located stdio server | 0.1.1-M3 |
| K10 Policy drift un-blocks a known attack | 0.1.1-M1, 0.1.1-M7 |
| K12 Claims run ahead of evidence | 0.1.1-M6, 0.1.1-M10 |
| K13 Single maintainer | 0.1.1-M9, 0.1.1-M10 |
| K18 Rubber-stamping approvals | 0.1.1-M2 |
| K19 Prompt injection through request text | 0.1.1-M2 |
| K20 Noise leads people to mute channels | 0.1.1-M2, 0.1.1-M5 |
| K21 Escalation exists on paper only | 0.1.1-M2 |
| K22 Lineage gap leaves a descendant unstopped | 0.1.1-M4 |
| K23 macOS children escape the process group | 0.1.1-M4 |
| K24 False success | 0.1.1-M4 |
| K25 The stop button is abused | 0.1.1-M4 |
| K26 Direct provider connection bypasses the MCP proxy | 0.1.1-M0, 0.1.1-M4 |
| K27 Unrevocable credentials survive a stop | 0.1.1-M3, 0.1.1-M4 |
| K28 Pause limbo | 0.1.1-M4 |
| K32 Developers keep pasting keys | 0.1.1-M3 |
| K34 "Yet another observability tool" | 0.1.1-M5, 0.1.1-M10 |

## 0.1.1 release gate (all milestones)

- [ ] G1 Journeys (0.1.1 journeys)
- [ ] G8 Secrets in context
- [ ] G9 Revoke time
- [ ] G10 Stop time (reduced)
- [ ] G11 Survivors (reduced)
- [ ] G12 Hooks removed
- [ ] G14 Leak-free
- [ ] G15 Self-attack (all cases)
- [ ] G18 Compatibility (Claude Code credential and stop)
- [ ] G19 Time to value
- [ ] G21 Claims
- [ ] G22 Supply chain
- [ ] G23 Offline
- [ ] G26 Phase budgets
- [ ] G27 Revoke method
- [ ] G32 Runbooks and fallbacks
- [ ] G35 Task manifests
- [ ] G36 Lockfile
- [ ] G37 Egress allow-list
- [ ] GB1 Time to governed agent
- [ ] GB2 Graph unchanged
- [ ] GB3 Adapter matrix
- [ ] GB4 Container
- [ ] GB5 No secret in process
- [ ] GB6 Library weight (still green)
- [ ] GB7 Builder tests
- [ ] GB8 Design partner
- [ ] Every gate green at 0.1.0 still green
- [ ] 0.1.1-M0–0.1.1-M10 exit criteria satisfied, including design docs first
- [ ] Every requirement in the table above delivered by its work items and covered by a test that names it
- [ ] Field tests pass (0.1.1-M9); field-test report hand-maintained; security audit, claims audit and release artifacts complete (0.1.1-M10)
- [ ] `v0.1.1` tagged; PyPI published

Review log: [codereview-log.md](codereview-log.md).
