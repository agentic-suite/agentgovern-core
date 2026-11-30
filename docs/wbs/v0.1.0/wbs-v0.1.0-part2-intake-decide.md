# WBS 0.1.0 — Part 2: Intake & Policy Engine (M2–M3)

**BLUF:** **M2** gets every agent action into the product: the Claude Code and Codex CLI adapters in guard and record modes, the daemon with its spool, session and subagent records, the Python SDK and the LangGraph, OpenAI Agents SDK and PydanticAI adapters, the adapter contract and conformance runner, the golden harness corpus, event emit, and the generated compatibility table. **M3** decides: the deterministic Cedar engine with six outcomes, fail-closed reason codes, policy loading and checking, posture presets, budgets and rate limits with the pricing table, and the p99 < 100 ms budget.

> **Standard exit criteria + closure apply to every milestone** — see the [index](wbs-v0.1.0-index.md): **`.D0`** first, then implement one ticket at a time (test first), then **`.T` · `.C` ≥ 95% · `.L` · `.CR` · `.D` · `.CI` (push to `main`) · `.W`**.

---

## Milestone M2 — Intake: hooks, daemon, SDK & adapters

**Goal:** every input becomes one canonical Action with one RunContext, redacted before anything is written. Hooks guard (block and answer) or record (return at once) per harness event, and every decision says which layer enforced it. Adapters are thin, versioned, conformance-tested and listed honestly in a generated compatibility table.

**Journeys:** J1, J19, J22 · **PRDs:** [04](../../prd/04-users-and-cujs.md), [05](../../prd/05-features.md) §1.1–1.5, §1.8, [15](../../prd/15-interface-contracts.md), [22](../../prd/22-evidence-completeness.md) · **Decisions:** D-19, D-47

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 2.D0 | **Design docs first** | Adapter contract, guard vs record mode per event, hook latency budget, daemon intake path, spool format, session and subagent model, SDK API, framework adapter shapes, conformance runner, golden corpus layout, compatibility-table generator | `docs/design/intake.md` | reviewed before code | #227 | — | IN-36 |
| 2.1 | Normalizer | Raw input (hook payload, MCP `tools/call`, tool node, SDK call, HTTP, shell string) → Action; tool-name normalization (case, whitespace, confusables); dispatcher parsing (`bash: "git push --force"` → `git.force_push`); MCP name parsing `mcp__<server>__<tool>`; unknown name → deny | `action.py` | normalizer fixture suite incl. obfuscation cases; unknown tool denies | #228 | — | IN-1, IN-2, IN-3, IN-5 |
| 2.2 | Producer + record limits | Required `producer {kind, name, version}`; per-record size, field, depth and line limits with visible truncation markers | intake | unknown producer kind rejected; over-limit record truncated with marker and still recorded | #229 | — | IN-6, IN-7 |
| 2.3 | Daemon intake path | Socket server for hook frames; normalize → redact → decide → record; dedup (from 1.19); backpressure | daemon | 10k frames/min soak with no loss and stable memory | #230 | — | IN-8, X-6 |
| 2.4 | Hook spool | Size-bounded owner-only spool when the daemon is unreachable; ordered drain with original timestamps and `recovered` marks; oldest dropped with a marker when full; in guard mode an unreachable daemon denies | spool | kill-daemon fixture: records recovered in order; guard mode denies | #231 | — | IN-13, IN-14 |
| 2.5 | Claude Code adapter | `PreToolUse`, `PostToolUse`, failures, denials, prompts (double-gated), session start/end, subagents, compaction, permission prompts; guard mode returns the harness-native answer; record mode never answers blocking events | adapter | golden corpus replay passes; live run records a guarded call | #232 | J1 | IN-10, IN-12 |
| 2.6 | Codex CLI adapter | Config, approval and sandbox surfaces; rollout logs incl. `.jsonl.zst`, dedup of repeats, `crashed/inferred` end state | adapter | golden corpus replay passes; live run records a guarded call | #233 | J1 | IN-11, IN-12 |
| 2.7 | Guard vs record per event + `enforced_by` | Per-harness capability table of which events can be guarded; decisions on record-only events still made, recorded with `enforced_by` = lower layer or `none`; hook latency budget inside the decision budget, timeout denies | intake | no record shows a decision as enforced when it was not (gate G31) | #234 | J22 | IN-12a, IN-12b |
| 2.8 | Hook errors | Any hook failure writes `hook-error` with reason; in guard mode it denies | intake | injected hook fault yields exactly one `hook-error` and a deny | #235 | — | IN-13 |
| 2.9 | Session + subagent records | Start and end records with distinct reasons (`completed`, `interrupted-by-user`, `errored`, `abandoned`, `unknown`); no synthetic start; resumed and forked sessions link to parent; subagent identity on records; shared trace id | intake | lifecycle fixtures for each reason; parent chain followed | #236 | — | IN-15, IN-16 |
| 2.10 | Usage extraction | Token usage and model per turn from an allow-list of transcript fields; canary proves no content reaches a record | intake | canary-seeded transcript yields zero canary hits | #237 | — | IN-17 |
| 2.11 | Python SDK | `agentgovern.evaluate`, `ask`, `stop`, `trace_agent` and span helpers (plan, tool, retrieval, memory, approval); async-first with sync wrappers; flush on exit; no function returns a secret | SDK | SDK conformance pack passes; process exit loses no span | #238 | — | IN-30 |
| 2.12 | LangGraph adapter | Guard a tool node; `interrupt()` ↔ approval request; `Command(resume=…)` ↔ answer; resume by request id after crash with no re-execution | adapter | crash-resume fixture never runs the tool twice | #239 | — | IN-31 |
| 2.13 | OpenAI Agents SDK + PydanticAI adapters | Tool guard and approval mapping (`needs_approval`, approval hooks) | adapters | each passes the conformance kit | #240 | — | IN-32 |
| 2.14 | Sampling rule | Security-relevant records never sampled; ordinary steps ratio-sampled by session hash; sampled-out steps visible as `gap:sampled` | intake | no denial, secret, error, approval or stop is ever sampled | #241 | — | IN-35 |
| 2.15 | Adapter contract + registry | Versioned contract: capabilities, known gaps, tested version range; entry-point registration; unknown adapter is a config error | `intake/` | contract schema validated at load | #242 | — | IN-36 |
| 2.16 | Conformance runner | Shared runner for every adapter, reader and ingest path; deliberately broken sample adapter must fail; blocking CI gate | `testing/conformance` | broken sample fails; real adapters pass | #243 | — | IN-82 |
| 2.17 | Golden harness corpus | Version-tagged, scrubbed payloads and transcripts per harness with a replay runner; minimum fixture count per adapter; scheduled drift check | `tests/fixtures/harness/` | adapters verified without harness installed; drift job opens an issue | #244 | — | IN-83 |
| 2.18 | Event emit | `agentgovern event emit` and the socket `event` phase: validated security events chained with their session; invalid events rejected naming the field and moved to the rejects store | CLI | invalid event rejected; valid event chained | #245 | — | IN-52 |
| 2.19 | Compatibility table generator | Harness/framework × stage × version × evidence label generated from adapter metadata and run records; an unlabelled cell fails the build | generator | table regenerates from CI; `live-verified` needs a run record | #246 | J19 | IN-80, IN-81 |
| 2.20 | Live-verification legs | Claude Code and Codex CLI live runs in nightly CI for record and guard (approve, credential and stop legs added in M6, M8, M9) | CI jobs | live rows recorded with run ids | #247 | — | IN-81, D-47 |
| 2.21 | `doctor` intake checks | Hooks installed and effective per harness, incl. managed policy ("blocked by managed policy" never shown as installed), harness version vs tested range, drift canary | `doctor` | managed-policy fixture reports correctly | #248 | J19 | X-3 |
| 2.T | Tests | Normalizer, limits, spool, both adapters, guard/record semantics, `enforced_by`, sessions, usage canary, SDK, three framework adapters, sampling, conformance runner, corpus, event emit, table | tests | all new paths covered | #249 | — | — |
| 2.C | Coverage gate | Coverage ≥ 95% on M2 modules | report | ≥ 95% | #250 | — | — |
| 2.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #251 | — | — |
| 2.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #252 | — | — |
| 2.D | Docs | Intake reference, adapter contract, SDK guide, harness recipes, compatibility table; traceability rows | docs | docs updated + linked here | #253 | — | — |
| 2.CI | Commit & push | On `main` | git | pushed | — | — | — |
| 2.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] Claude Code and Codex CLI record and guard live; golden corpora replay without the harness
- [ ] Every decision carries `enforced_by`; none is shown enforced when it was not (G31)
- [ ] The conformance runner blocks a broken adapter; the compatibility table is generated, never hand-edited

**Docs (2.D, planned):** `docs/design/intake.md` · `docs/reference/adapter-contract.md` · `docs/reference/socket-protocol.md` · `docs/guides/sdk.md` · `docs/recipes/<harness>.md` · `docs/reference/compatibility.md`

---

## Milestone M3 — Decide: policy engine, packs & budgets

**Goal:** the deterministic decision function `(principal, action, resource, context) → Decision` with six outcomes, stop state checked first, Cedar policy loaded, checked and versioned, contextual decisions over environment and data class, the mandatory human-gate class, posture presets, the three launch rule packs, cumulative budgets and rate limits priced from a versioned table, fail-closed on every error, and p99 under 100 ms.

**Journeys:** J2, J14 · **PRDs:** [05](../../prd/05-features.md) §2.1–2.3, [12](../../prd/12-non-functional-requirements.md) §3, [14](../../prd/14-data-model.md) §3, §7 · **Decisions:** D-4, D-5, D-6, D-7, D-20, D-30, D-31, D-33, D-36

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 3.D0 | **Design docs first** | Decision pipeline (normalize → stop state → evaluate → budgets → shape → explain → record), Cedar schema of entities and context, combination rule, reason codes, failure contract, budget counters and storage, pricing table format, latency budget | `docs/design/decide.md` | reviewed before code | #254 | — | DE-1 |
| 3.1 | Decision contract | Six outcomes; combination `stop > deny > ask > rate_limit > redact > allow`; full Decision fields (PRD 14 §3) | `decide/` | every outcome demonstrated by a test; combination pairs tested | #255 | J2 | DE-1, DE-2, DE-3 |
| 3.2 | Stop state first | Local read of the stop store by scope before policy, seconds-scale cache | `decide/` | a stopped scope denies within one cache TTL | #256 | — | DE-6 |
| 3.3 | Cedar evaluator | Cedar binding; `permit`/`forbid` with `@id`, `@reason_code`, `@criticality`, advice `human_gate`; engine sees the action, never the prompt | `decide/cedar` | prompt-injection fixtures do not change outcomes | #257 | — | DE-10, DE-5 |
| 3.4 | Determinism | No randomness, no network, no model; re-run test produces identical decisions unless a pin changed | test harness | determinism test green across 10k fixtures | #258 | — | DE-4 |
| 3.5 | Fail closed + reason codes | Engine error, malformed policy, unknown action, timeout, session-store failure → deny with distinct codes; configurable to `ask`, never `allow`; fuzzed fault matrix | `decide/` | fuzz matrix: 0 allows on any failure (G2) | #259 | — | DE-7, R-1 |
| 3.6 | Policy loading + `check` | Load from repo or `AGENTGOVERN_POLICY_PATH`; malformed policy refuses to load with line and column; meanwhile every call denies | `decide/policy` | malformed fixture denies everything and `check` names the line | #260 | — | DE-11 |
| 3.7 | Policy version + hash | `policy_version` and `policy_hash` on every decision; unreviewed change flagged as an event; stable Cedar schema; breaking changes reported by `check` | `decide/policy` | hash changes on any edit; breaking-change fixture reported | #261 | — | DE-12, DE-63 |
| 3.8 | Context dimensions | Tool category, action class, environment, data class, agent class, session state as Cedar context; acceptance matrix | `decide/` | acceptance matrix 100% correct (G3) | #262 | J2 | DE-13 |
| 3.9 | Human-gate class | Irreversible classes default to `ask` (D-31); changing the default is an explicit logged policy change | presets | changing the default without the amendment fails `check` | #263 | — | DE-14 |
| 3.10 | Posture presets + scaffold | `agentgovern init --posture strict \| balanced \| permissive` writes a commented, filled-in policy; `balanced` default (D-30) | presets | each preset passes its own golden set | #264 | J13 | DE-15 |
| 3.11 | `posture diff` | Kept, overridden and missing rules against the preset | CLI | diff fixture matches expected | #265 | — | DE-16 |
| 3.12 | Rule-pack format + tooling | Versioned, signed, incident-anchored packs (rules, validators, tests); `agentgovern pack validate \| test \| list \| info`; identifier safety | `decide/packs` | pack with a failing test is rejected | #266 | — | DE-54 |
| 3.13 | Launch rule packs | Destructive commands in production (deny or ask), secret in output (redact), MCP allow-list (deny unknown servers); each blocks its incident replay with zero false positives on the benign twin | packs | incident replays pass (G16) | #267 | — | DE-55 |
| 3.14 | Rate and burst limits | Per-session and per-agent ceilings; `rate_limit` with `retry_after` | `decide/budget` | runaway-loop fixture throttled at the ceiling | #268 | — | DE-30 |
| 3.15 | Budgets | Versioned budget objects: files modified, external requests, money (Decimal), tool calls, tokens, wall time, steps, custom counters; cumulative per session from the action stream; parent draw for subagents (D-33) | `decide/budget` | splitting an action into many does not evade a cap | #269 | J14 | DE-31, D-33 |
| 3.16 | Soft and hard limits | Soft → `rate_limit`; hard → `stop` with `budget_exhausted` (wired to the stop path in M9) | `decide/budget` | hard-limit fixture yields `stop` | #270 | J14 | DE-32 |
| 3.17 | Budget state in decisions | Remaining per dimension on every decision | `decide/` | present on 100% of decisions | #271 | — | DE-33 |
| 3.18 | Pricing table | Versioned pricing table shipped and overridable; table version stamped on cost and budget figures; unknown model = tokens only | `decide/pricing` | stamped version on every money figure | #272 | — | DE-37, D-20 |
| 3.19 | Latency budget | Benchmark harness writing results files; p50/p95/p99 published; p99 < 100 ms local warm | benchmark | results file shows p99 < 100 ms (G4) | #273 | — | DE-8, X-6 |
| 3.20 | Hook to decision wiring | Daemon calls the engine for every guarded event and returns the shaped answer; structured, model-readable refusal | daemon | live guarded deny returns a refusal the agent can read | #274 | J2 | EN-1, EN-2 |
| 3.21 | Golden decisions in CI | Golden decision fixtures replayed on every policy change; a golden deny → allow flip fails the build naming the rule and fixture; incident replays run beside them | CI job | planted flip fails deterministically (G17) | #275 | J12 | DE-54, DE-55 |
| 3.T | Tests | Contract, combination, stop-first, Cedar, determinism, fail-closed fuzz, loading, hashes, matrix, gate class, presets, diff, packs, rate limits, budgets, pricing, latency | tests | all new paths covered | #276 | — | — |
| 3.C | Coverage gate | Coverage ≥ 95% on M3 modules | report | ≥ 95% | #277 | — | — |
| 3.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #278 | — | — |
| 3.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #279 | — | — |
| 3.D | Docs | Policy guide, Cedar schema reference, reason codes, budgets, packs, pricing; traceability rows | docs | docs updated + linked here | #280 | — | — |
| 3.CI | Commit & push | On `main` | git | pushed | — | — | — |
| 3.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] All six outcomes demonstrated; acceptance matrix 100% (G3); determinism test green
- [ ] Fault matrix: zero allows on any failure (G2); p99 < 100 ms in a results file (G4)
- [ ] The three launch packs block their incident replays with zero false positives (G16)

**Docs (3.D, planned):** `docs/design/decide.md` · `docs/guides/policy.md` · `docs/reference/cedar-schema.md` · `docs/reference/budgets.md` · `docs/reference/rule-packs.md` · `docs/reference/pricing.md`

---

Part 2 green ⇒ agent actions arrive and get deterministic decisions; proceed to [Part 3 (M4–M5)](wbs-v0.1.0-part3-controls-supplychain.md).
