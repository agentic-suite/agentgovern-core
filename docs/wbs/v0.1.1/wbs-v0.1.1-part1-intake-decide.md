# WBS 0.1.1 — Part 1: Intake & Decide (0.1.1-M0–0.1.1-M1)

**BLUF:** **0.1.1-M0** — Intake: frameworks, model calls & MCP. **0.1.1-M1** — Decide: budgets, rule packs & task manifests.

> **Standard exit criteria + closure apply to every milestone** — see the [index](wbs-v0.1.1-index.md): **design docs first (`.D0`)**, then implement one ticket at a time (test first), then close with **`.T` tests · `.C` coverage ≥ 95% · `.L` lint + `mypy --strict` · `.CR` review · `.D` docs · `.CI` commit + push to `feat-v0.1.0` · `.W` WBS checkpoint**.

---

## Milestone 0.1.1-M0 — Intake: frameworks, model calls & MCP

**Goal:** Every 0.1.1 framework and MCP client enters the same flow: the LangChain `create_agent` middleware, the PydanticAI and OpenAI Agents SDK adapters with framework-native refusals, model-call intake with cost, the local MCP proxy with description scanning and surface snapshots, the supply-chain lockfile, `event emit`, and the outside intake paths for approval requests.

**Journeys:** J30, J34 · **PRDs:** [05](../../prd/05-features.md) §1, §9 · [15](../../prd/15-interface-contracts.md) · [16](../../prd/16-versioning-and-compatibility.md)

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 0.D0 | **Design docs first** | Adapter design for the LangChain middleware, PydanticAI and OpenAI Agents SDK (hook points, ask mapping, session ids, usage source, tested ranges); model-call record; MCP proxy and lock file format | `docs/design/adapters-0.1.1.md` · `docs/design/mcp-proxy.md` | reviewed before implementation starts | #301 | — | — |
| 0.1 | LangChain `create_agent` middleware | One middleware entry decides every tool call before it runs and records every model call; a governed replacement for the stock human-in-the-loop middleware keeps approve, edit and reject, decides an edited call again, binds the answer and times out to deny; works beside the builder's other middleware; declared tested version range, fail closed when degraded | `agentgovern.adapters.langchain` | the PR agent on `create_agent` is governed by one middleware entry (GB2); an edited call is decided again; green on min and latest LangChain (GB3) | #591 | J34 | BX-5 |
| 0.2 | PydanticAI adapter | Governed tools and toolsets; approval-required or deferred tools mapped to a bound approval request; run usage recorded; declared tested version range; fail closed when degraded | `agentgovern.adapters.pydantic_ai` | the minimal PydanticAI agent is governed by registering governed tools only; passes the conformance runner on min and latest (GB3) | #240 | J34 | IN-32 |
| 0.3 | OpenAI Agents SDK adapter | Governed function tools; the SDK's tool approval surface mapped to a bound request; a tracing processor links SDK traces to ledger records; declared tested version range; fail closed when degraded | `agentgovern.adapters.openai_agents` | passes the conformance runner on min and latest (GB3); a denied call reaches the model as a tool error | #592 | — | IN-32 |
| 0.4 | Refusals for the 0.1.1 adapters | Framework-native refusals with reason code, explanation, rescope hint and a correct `retryable` for the LangChain middleware, PydanticAI and the OpenAI Agents SDK; refusal text never carries argument text | adapters | no 0.1.1 adapter turns a deny into an unhandled exception; a scripted denied refund leads the model to a permitted alternative | #593 | J2 | BX-4 |
| 0.5 | Model-call intake + cost | Every model call recorded with provider, model, token counts and cost, from LangChain usage metadata, PydanticAI usage, OpenAI Agents SDK usage or a direct recording call; joined to session and run; cost from the pricing table with its version stamped; no usage data → `unknown`, never zero | intake + library call | a run's model cost matches provider usage at table prices; a call without usage shows `unknown` | #594 | J14, J34 | BX-7 |
| 0.6 | MCP proxy | `agentgovern init --mcp-proxy` points the harness's MCP servers at a local proxy that decides every `tools/call` on its arguments before it leaves and records both directions with server attribution; unknown servers denied; fail closed when the proxy cannot decide; uninstall restores the harness config byte for byte | `agentgovern.mcp` | a LangGraph agent using LangChain's MCP adapters is governed through the proxy with no adapter-specific code; an unknown server is denied naming it | #302 | J30 | IN-40, IN-9, X-7 |
| 0.7 | Description scanning | On connect, tool descriptions are scanned for poisoning, shadowing and lookalike names; the verdict is a decision input | scanner | poisoned, shadowing and lookalike fixtures each produce a verdict the policy uses | #303 | J30 | IN-42 |
| 0.8 | Tool-surface snapshots | Snapshots per server and session; a change emits `tool-surface-changed` with added, removed and both digests; a description changed after approval is a new surface | snapshots | every surface change emits the event with both digests | #304 | J30 | IN-43 |
| 0.9 | `agentgovern lock` | `agentgovern.lock` pins by digest every MCP server (command, version, tool-surface digest), skill, plugin, hook and instruction file the project's agents load | CLI + lock format | lock written deterministically; committed file round-trips | #305 | J30 | IN-90 |
| 0.10 | Drift at load | At session start and on every load, compare with the lock; drift is a decision input: `ask` by default, `deny` in `strict`, with the diff on the card | drift check | every case in the lock drift pack is caught before use (G36) | #306 | J30 | IN-91 |
| 0.11 | `lock --update` | Shows added, removed and changed digests and tool descriptions; needs a reviewed commit; writes `config-changed` | CLI | an update without review is refused; the diff names every change | #307 | J30 | IN-92 |
| 0.12 | `agentgovern event emit` | Deliver a validated security event into the record, chained with its session; an invalid event is rejected naming the field and moved to the rejects store | CLI | valid events chain; invalid events are rejected with the field named | #245 | — | IN-52 |
| 0.13 | Outside intake paths for approval requests | `agentgovern ask --exec "<cmd>"`, `agentgovern ask --file req.json`, loopback HTTP `POST /v1/requests`, and a spool directory where loopback HTTP is not allowed; each goes through the request contract | CLI + loopback endpoint + spool | each path raises a request that is bound, idempotent and rejected when malformed | #595 | J3 | IN-60 |
| 0.T | Tests | Tests for every new path, each naming its requirement id | tests | all new paths covered | #310 | — | — |
| 0.C | Coverage gate | Coverage ≥ 95% on this milestone's modules | report | ≥ 95% | #311 | — | — |
| 0.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #312 | — | — |
| 0.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #313 | — | — |
| 0.D | Docs | Design and reference docs updated; traceability rows in [PRD 11](../../prd/11-traceability.md) | docs | docs updated + linked here | #314 | — | — |
| 0.CI | Commit & push | On `feat-v0.1.0`; `git show --stat` checked before push | git | pushed | — | — | — |
| 0.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] LangChain, PydanticAI and OpenAI Agents SDK adapters green on min and latest (GB3); LangGraph stays green
- [ ] Every lock drift case caught before use (G36)

---

## Milestone 0.1.1-M1 — Decide: budgets, rule packs & task manifests

**Goal:** Decisions see cost and scope: rate and burst limits, budgets as policy objects including model spend and steps, soft and hard limits, the pricing table, budgets on the framework's own units, the rule-pack format and launch packs, task manifests that are approved once, and the reference demo agent.

**Journeys:** J12, J14, J29 · **PRDs:** [05](../../prd/05-features.md) §2, §9 · [14](../../prd/14-data-model.md)

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 1.D0 | **Design docs first** | Budget engine (dimensions, scopes, counters, fail closed), pricing table format, rule-pack format, task-manifest model and matching | `docs/design/budgets.md` · `docs/design/rule-packs.md` · `docs/design/task-manifests.md` | reviewed before implementation starts | #596 | — | — |
| 1.1 | Rate and burst limits | Per-session and per-agent ceilings; a throttled call gets `rate_limit` with `retry_after` | limiter | throttled calls carry `retry_after`; limits survive restart | #268 | J14 | DE-30 |
| 1.2 | Budgets | Versioned budget objects: files modified, external requests, money (Decimal), tool calls, tokens, wall time, steps, custom counters; cumulative per session from the action stream so splitting does not evade | budget engine | splitting an action into many small ones does not evade the cap | #269 | J14 | DE-31 |
| 1.3 | Soft and hard limits | Soft limit → `rate_limit`; hard limit → `stop` with `budget_exhausted`; counters that cannot be read fail closed | budget outcomes | each limit gives its outcome; an unreadable counter denies | #270 | J14 | DE-32 |
| 1.4 | Budget state in every decision | `budget_state` (remaining per dimension) in every decision and in `explain` | decision field | every decision carries remaining budget | #271 | J14 | DE-33 |
| 1.5 | Pricing table | Versioned pricing table shipped and overridable in config; table version stamped on every cost figure and decision that used it; an unknown model is tokens only | pricing data + loader | every cost figure carries the table version; an unknown model never reads as zero cost | #272 | J14 | DE-37 |
| 1.6 | Budgets on framework units | Scopes for the LangGraph thread and the builder's task id beside session and agent; exhaustion surfaces as a framework-native `budget_exhausted` result in each adapter | budget scopes | a scripted looping agent stops at its step budget with `budget_exhausted` in its last message; a money budget counts model spend and refund amounts together | #597 | J14, J34 | BX-8 |
| 1.7 | Rule-pack format + tooling | Versioned, signed, incident-anchored sets of Cedar rules, validators and tests; `agentgovern pack validate` and `pack test`. The incident-replay proof with witnesses is not in 0.1.1 | pack format + CLI | a malformed or unsigned pack is refused; `pack test` runs a pack's own tests | #266 | J12 | DE-54 |
| 1.8 | Launch rule packs | Destructive commands in production (deny or ask), secret in output (redact), MCP allow-list (deny unknown servers) | packs | each pack's own tests pass; `agentgovern test` runs them against declared tools | #267 | J12 | DE-55 |
| 1.9 | Task manifest model + approval | Goal, tools, paths, hosts, data classes, budget and duration; submitted by the agent or the user; approved once through the approval flow; becomes a scoped, expiring grant bound to the run | manifest model | a manifest raises one ask and binds to its run | #286 | J29 | DE-80 |
| 1.10 | Manifest matching | Actions inside an approved manifest run without asks, except the human-gate class; anything outside asks, naming the manifest line | matcher | 0 actions outside an approved manifest run without an ask; the human-gate class still asks (G35) | #288 | J29 | DE-81 |
| 1.11 | Narrow-only, expiry and revoke | A manifest only narrows policy; expires with the run or its duration; revocable at once | manifest lifecycle | a widening manifest is refused; a revoked manifest takes effect on the next action | #289 | J29 | DE-82 |
| 1.12 | Manifest usage report | `authorization.source=manifest` per action; `agentgovern report manifests` shows declared versus used scope | report | over-broad manifests are visible in the report | #290 | J29 | DE-83 |
| 1.13 | Manifest templates | Templates per task type shipped with the posture presets; builders add their own | templates | each template loads and validates | #291 | J29 | DE-84 |
| 1.14 | Reference demo agent | A demo agent with fs, shell, http, db and git tools that exercises all six outcomes, used in quickstart, docs and tests | `examples/demo-agent` | every outcome is produced by a scripted run | #285 | — | DE-65 |
| 1.T | Tests | Tests for every new path, each naming its requirement id | tests | all new paths covered | #598 | — | — |
| 1.C | Coverage gate | Coverage ≥ 95% on this milestone's modules | report | ≥ 95% | #599 | — | — |
| 1.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #600 | — | — |
| 1.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #601 | — | — |
| 1.D | Docs | Design and reference docs updated; traceability rows in [PRD 11](../../prd/11-traceability.md) | docs | docs updated + linked here | #602 | — | — |
| 1.CI | Commit & push | On `feat-v0.1.0`; `git show --stat` checked before push | git | pushed | — | — | — |
| 1.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] 0 actions outside an approved manifest run without an ask; the human-gate class still asks (G35)
- [ ] Splitting an action does not evade a budget; budget state in every decision
