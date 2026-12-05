# WBS 0.1.0 — Part 2: Intake & Policy Engine (0.1.0-M2–0.1.0-M3)

**BLUF:** **0.1.0-M2** gets every agent action into the product: the Claude Code adapter in guard and record modes, the daemon with its spool, session and subagent records, the Python library in lightweight library mode, governed tool declarations and the action and context builders, the LangGraph adapter with its governed ToolNode, the adapter contract and conformance runner, the golden harness corpus, and the generated compatibility table. **0.1.0-M3** decides: the deterministic Cedar engine with six outcomes, fail-closed reason codes, policy loading and checking, posture presets, policy generated from declared tools, refusals the model can replan around, golden decisions, and the p99 < 100 ms budget.

> **Standard exit criteria + closure apply to every milestone** — see the [index](wbs-v0.1.0-index.md): **`.D0`** first, then implement one ticket at a time (test first), then **`.T` · `.C` ≥ 95% · `.L` · `.CR` · `.D` · `.CI` (push to `feat-v0.1.0`) · `.W`**.

---

## Milestone 0.1.0-M2 — Intake: hooks, daemon, SDK & adapters — **Done (2026-12-04)**

**Goal:** every input becomes one canonical Action with one RunContext, redacted before anything is written. Hooks guard (block and answer) or record (return at once) per harness event, and every decision says which layer enforced it. Builders declare each tool's risk where they define it, and never hand-assemble an Action. Adapters are thin, versioned, conformance-tested, fail closed when degraded, and are listed honestly in a generated compatibility table.

**Journeys:** J2, J22 · **PRDs:** [04](../../prd/04-users-and-cujs.md), [05](../../prd/05-features.md) §1.1–1.5, §1.8, §9, [15](../../prd/15-interface-contracts.md), [22](../../prd/22-evidence-completeness.md) · **Decisions:** D-19, D-61, D-65

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 2.D0 | **Design docs first** | Hook names as checked on 2026-11-30 (D-85: Claude Code hooks reference; LangGraph `interrupt()`, `Command(resume=…)`, `ToolNode(wrap_tool_call=…)`); adapter contract, guard vs record mode per event, hook latency budget, daemon intake path, spool format, session and subagent model, library API and lazy loading, tool declaration vocabulary, action and context builders, LangGraph ToolNode, conformance runner, golden corpus layout, compatibility-table generator | `docs/design/intake.md` | reviewed before code | #227 | — | IN-36 |
| 2.1 | Normalizer | Raw input (hook payload, MCP `tools/call`, tool node, SDK call, HTTP, shell string) → Action; tool-name normalization (case, whitespace, confusables); dispatcher parsing (`bash: "git push --force"` → `git.force_push`); MCP name parsing `mcp__<server>__<tool>`; unknown name → deny | `action.py` | normalizer fixture suite incl. obfuscation cases; unknown tool denies | #228 | — | IN-1, IN-2, IN-3, IN-5 |
| 2.2 | Producer + record limits | Required `producer {kind, name, version}`; per-record size, field, depth and line limits with visible truncation markers | intake | unknown producer kind rejected; over-limit record truncated with marker and still recorded | #229 | — | IN-6, IN-7 |
| 2.3 | Daemon intake path | Socket server for hook frames; normalize → redact → decide → record; dedup (from 1.19); backpressure | daemon | 10k frames/min soak with no loss and stable memory | #230 | — | IN-8, X-6 |
| 2.4 | Hook spool | Size-bounded owner-only spool when the daemon is unreachable; ordered drain with original timestamps and `recovered` marks; oldest dropped with a marker when full; in guard mode an unreachable daemon denies | spool | kill-daemon fixture: records recovered in order; guard mode denies | #231 | — | IN-13, IN-14 |
| 2.5 | Claude Code adapter | `PreToolUse`, `PostToolUse`, failures, denials, prompts (double-gated), session start/end, subagents, compaction, permission prompts; guard mode returns the harness-native answer; record mode never answers blocking events | adapter | golden corpus replay passes (Claude Code is not run live in 0.1.0, owner decision 2026-12-03, design Q24) | #232 | J1 | IN-10, IN-12 |
| 2.7 | Guard vs record per event + `enforced_by` | Per-harness capability table of which events can be guarded; decisions on record-only events still made, recorded with `enforced_by` = lower layer or `none`; hook latency budget inside the decision budget, timeout denies | intake | no record shows a decision as enforced when it was not (gate G31) | #234 | J22 | IN-12a, IN-12b |
| 2.8 | Hook errors | Any hook failure writes `hook-error` with reason; in guard mode it denies | intake | injected hook fault yields exactly one `hook-error` and a deny | #235 | — | IN-13 |
| 2.9 | Session + subagent records | Start and end records with distinct reasons (`completed`, `interrupted-by-user`, `errored`, `abandoned`, `unknown`); no synthetic start; resumed and forked sessions link to parent; subagent identity on records; shared trace id | intake | lifecycle fixtures for each reason; parent chain followed | #236 | — | IN-15, IN-16 |
| 2.10 | Usage extraction | Token usage and model per turn from an allow-list of transcript fields; canary proves no content reaches a record | intake | canary-seeded transcript yields zero canary hits | #237 | — | IN-17 |
| 2.11 | Python SDK (0.1.0 part) | `agentgovern.evaluate`, `ask`, `stop`, `trace_agent` and span helpers (plan, tool, retrieval, memory, approval); async-first with sync wrappers; flush on exit; no function returns a secret | SDK | SDK conformance pack passes; process exit loses no span | #238 | — | IN-30 |
| 2.12 | LangGraph adapter | Guard a tool node; `interrupt()` ↔ approval request; `Command(resume=…)` ↔ answer; resume by request id after crash with no re-execution | adapter | crash-resume fixture never runs the tool twice | #239 | — | IN-31 |
| 2.14 | Sampling rule | Security-relevant records never sampled; ordinary steps ratio-sampled by session hash; sampled-out steps visible as `gap:sampled` | intake | no denial, secret, error, approval or stop is ever sampled | #241 | — | IN-35 |
| 2.15 | Adapter contract + registry | Versioned contract: capabilities, known gaps, tested version range; entry-point registration; unknown adapter is a config error | `intake/` | contract schema validated at load | #242 | — | IN-36 |
| 2.16 | Conformance runner | Shared runner for every adapter, reader and ingest path; deliberately broken sample adapter must fail; blocking CI gate | `testing/conformance` | broken sample fails; real adapters pass | #243 | — | IN-82 |
| 2.17 | Golden harness corpus | Version-tagged, scrubbed payloads and transcripts per harness with a replay runner; minimum fixture count per adapter; scheduled drift check | `tests/fixtures/harness/` | adapters verified without harness installed; drift job opens an issue | #244 | — | IN-83 |
| 2.19 | Compatibility table generator | Harness/framework × stage × version × evidence label generated from adapter metadata and run records, for Claude Code and LangGraph; an unlabelled cell fails the build | generator | table regenerates from CI; `live-verified` needs a run record | #246 | J22 | IN-80, IN-81 |
| 2.20 | Live-verification legs | LangGraph adapter in CI on the minimum, latest and nightly versions of its tested range; no Claude Code leg (not run live in 0.1.0, design Q24) | CI jobs | live rows recorded with run ids; LangGraph green on minimum and latest (GB3, 0.1.0 part) | #247 | — | IN-81, D-61 |
| 2.21 | `doctor` intake checks | Hooks installed and effective per harness, incl. managed policy ("blocked by managed policy" never shown as installed), harness version vs tested range, drift canary | `doctor` | managed-policy fixture reports correctly | #248 | J19 | X-3 |
| 2.22 | Governed tool declaration | `@agentgovern.tool(...)` decorator and `agentgovern.govern_tools(tools, overrides=...)` for existing LangChain and LangGraph tool lists; action class (read, write, external send, irreversible, money), data class (public, internal, customer, secret), credential reference and human gate; defaults from MCP tool annotations; undeclared tools are `unknown` and never resolve to `allow`; every decision record shows the declared classes and their source; a declaration that lowers a tool's risk below its default loads only as a signed policy change (D-84) | `agentgovern.tool` | a tool declared `irreversible` asks with no policy written; an unsigned risk-lowering declaration does not load; an undeclared tool never allows; 20 existing LangChain tools governed with one call and no source edits | #662 | J2 | BX-1 |
| 2.23 | Action and context builders | One call turns a tool call into an Action using its declaration; one call turns a LangGraph or LangChain run config into a RunContext (`thread_id` → session, `checkpoint_ns` → subagent path, run id → run); a custom loop gets the same from agent name, version and session id; W3C trace context carried; optional end-user field | builders | a guarded call needs no hand-built agentgovern object; session ids in the ledger equal the `thread_id` values used; a subgraph's records are children of its parent session; a custom loop makes a guarded call in five lines or fewer (D-65) | #663 | J2 | BX-2 |
| 2.24 | Governed LangGraph ToolNode | A drop-in governed ToolNode and tool wrapper; subgraphs and parallel tool calls governed per call; agent durability left to the builder's checkpointer, approval truth reconciled by request id; a LangGraph version outside the tested range reports degraded and guarded calls fail closed | adapter | an existing graph is governed by replacing one node, with no other change (GB2, 0.1.0 part) | #664 | J2 | BX-6 |
| 2.25 | Lightweight library mode | `import agentgovern` decides and records in process with no daemon; CLI, local service and extras load lazily; extras `[langgraph]` and others fail with an install hint when missing; import time and base dependency count checked in CI against the caps (import under 200 ms, fewer than 15 base dependencies; D-78) | packaging | `evaluate` returns a decision with no daemon ever started; caps met in CI (GB6) | #665 | — | BX-11 |
| 2.T | Tests | Normalizer, limits, spool, Claude Code adapter, guard/record semantics, `enforced_by`, sessions, usage canary, library API, tool declarations, builders, LangGraph adapter and ToolNode, library mode, sampling, conformance runner, corpus, table | tests | all new paths covered | #249 | — | — |
| 2.C | Coverage gate | Coverage ≥ 95% on 0.1.0-M2 modules | report | ≥ 95% | #250 | — | — |
| 2.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #251 | — | — |
| 2.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #252 | — | — |
| 2.D | Docs | Intake reference, adapter contract, library guide, tool declaration reference, LangGraph guide, compatibility table; traceability rows | docs | docs updated + linked here | #253 | — | — |
| 2.CI | Commit & push | On `feat-v0.1.0` | git | pushed | — | — | — |
| 2.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [x] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed (4436 tests, 97.89%)
- [x] Claude Code records and guards against the golden corpus (fixture-verified; not run live in 0.1.0, design Q24); golden corpora replay without the harness (owner capture of Claude Code 2.1.337, #244)
- [x] A LangGraph graph is governed by replacing one node (GB2, 0.1.0 part) and passes on the minimum and latest LangGraph versions (GB3, 0.1.0 part); `evaluate` works with no daemon and the library stays under its caps (GB6)
- [x] Every decision carries `enforced_by`; none is shown enforced when it was not (G31)
- [x] The conformance runner blocks a broken adapter; the compatibility table is generated, never hand-edited

**Status:** every work item is done and its issue closed. 2.17 (#244) closed after the owner's local Claude Code 2.1.337 capture (`a710c8a7`), the scrub and replay fixes it led to (`d096679e`) and the two review findings it carried, M2-CR-SES-7 and M2-CR-SES-9 (`f716b056`). `.CI` pushed to `feat-v0.1.0`; `.W` checkpoint in the [index](wbs-v0.1.0-index.md#checkpoints).

**Docs (2.D, planned):** `docs/design/intake.md` · `docs/reference/adapter-contract.md` · `docs/reference/socket-protocol.md` · `docs/guides/library.md` · `docs/reference/tool-declaration.md` · `docs/guides/langgraph.md` · `docs/reference/compatibility.md`

---

## Milestone 0.1.0-M3 — Decide: policy engine, policy from tools & refusals — **Done (2026-12-05)**

**Goal:** the deterministic decision function `(principal, action, resource, context) → Decision` with six outcomes, Cedar policy loaded, checked and versioned, contextual decisions over environment, data class and the declared tool classes, the mandatory human-gate class, posture presets, a starting policy generated from declared tools, refusals the model can replan around, golden decisions that fail the build when a deny flips, fail-closed on every error, and p99 under 100 ms.

**Journeys:** J2 · **PRDs:** [05](../../prd/05-features.md) §2.1–2.2, §9, [12](../../prd/12-non-functional-requirements.md) §3, [14](../../prd/14-data-model.md) §3, §7 · **Decisions:** D-4, D-5, D-6, D-7, D-20, D-30, D-31, D-33, D-36

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 3.D0 | **Design docs first** | Decision pipeline (normalize → evaluate → shape → explain → record), Cedar schema of entities and context including declared tool classes, combination rule, reason codes, failure contract, policy generation from tools, refusal shape, golden snapshot format, latency budget | `docs/design/decide.md` | reviewed before code | #254 | — | DE-1 |
| 3.1 | Decision contract | Six outcomes; combination `stop > deny > ask > rate_limit > redact > allow`; full Decision fields (PRD 14 §3) | `decide/` | every outcome demonstrated by a test; combination pairs tested | #255 | J2 | DE-1, DE-2, DE-3 |
| 3.3 | Cedar evaluator | Cedar binding; `permit`/`forbid` with `@id`, `@reason_code`, `@criticality`, advice `human_gate`; engine sees the action, never the prompt | `decide/cedar` | prompt-injection fixtures do not change outcomes | #257 | — | DE-10, DE-5 |
| 3.4 | Determinism | No randomness, no network, no model; re-run test produces identical decisions unless a pin changed | test harness | determinism test green across 10k fixtures | #258 | — | DE-4 |
| 3.5 | Fail closed + reason codes | Engine error, malformed policy, unknown action, timeout, session-store failure → deny with distinct codes; configurable to `ask`, never `allow`; fuzzed fault matrix | `decide/` | fuzz matrix: 0 allows on any failure (G2) | #259 | — | DE-7, R-1 |
| 3.6 | Policy loading + `check` | Load from repo or `AGENTGOVERN_POLICY_PATH`; malformed policy refuses to load with line and column; meanwhile every call denies | `decide/policy` | malformed fixture denies everything and `check` names the line | #260 | — | DE-11 |
| 3.7 | Policy version + hash | `policy_version` and `policy_hash` on every decision; unreviewed change flagged as an event; stable Cedar schema; breaking changes reported by `check` | `decide/policy` | hash changes on any edit; breaking-change fixture reported | #261 | — | DE-12, DE-63 |
| 3.8 | Context dimensions | Tool category, action class, environment, data class, agent class, session state as Cedar context; acceptance matrix | `decide/` | acceptance matrix 100% correct (G3) | #262 | J2 | DE-13 |
| 3.9 | Human-gate class | Irreversible classes default to `ask` (D-31); changing the default is an explicit logged policy change | presets | changing the default without the amendment fails `check` | #263 | — | DE-14 |
| 3.10 | Posture presets + scaffold | `agentgovern init --posture strict \| balanced \| permissive` writes a commented, filled-in policy; `balanced` default (D-30) | presets | each preset passes its own golden set | #264 | J13 | DE-15 |
| 3.11 | `posture diff` | Kept, overridden and missing rules against the preset | CLI | diff fixture matches expected | #265 | — | DE-16 |
| 3.19 | Latency budget | Benchmark harness writing results files; p50/p95/p99 published; p99 < 100 ms local warm | benchmark | results file shows p99 < 100 ms (G4) | #273 | — | DE-8, X-6 |
| 3.20 | Hook to decision wiring (0.1.0 part) | Daemon calls the engine for every guarded event and returns the shaped answer; structured, model-readable refusal | daemon | live guarded deny returns a refusal the agent can read | #274 | J2 | EN-1, EN-2 |
| 3.21 | Golden decisions in CI | Golden decision fixtures replayed on every policy change; a golden deny → allow flip fails the build naming the rule and fixture | CI job | planted flip fails deterministically (G17) | #275 | J2 | BX-15 |
| 3.22 | Policy from declared tools | `agentgovern policy init --from-tools <module:object>` writes the schema of the declared tools and classes, a starter rule set for the chosen posture with a reason code on every rule, and shadow mode on; a re-run shows the diff for added or reclassified tools without overwriting edits; names every tool still `unknown` | CLI | generated policy asks on irreversible money actions, allows reads and denies unknown tools with no hand edits; `agentgovern check` reports it valid; re-run after adding a tool adds only that tool's rules | #666 | J2, J13 | BX-3 |
| 3.23 | Refusals the model can replan around | Deny and approval timeout reach the agent in the framework's own shape (a LangGraph tool error; a Claude Code hook answer), with reason code, explanation, rescope hint and a correct `retryable`; a typed exception for custom loops; refusal text never carries argument text | refusal shape | a scripted denied call leads the model to a permitted alternative; no deny ends the run as an unhandled exception; no refusal contains argument text | #667 | J2 | BX-4 |
| 3.24 | Golden decision snapshots for builders | Record the decisions for a set of calls and fail when one changes, offline and deterministic, usable from pytest | snapshot helper | a policy change that turns a golden deny into allow fails the snapshot naming the rule (G17) | #668 | J2 | BX-15 |
| 3.T | Tests | Contract, combination, Cedar, determinism, fail-closed fuzz, loading, hashes, matrix, gate class, presets, diff, policy from tools, refusals, golden decisions and snapshots, latency | tests | all new paths covered | #276 | — | — |
| 3.C | Coverage gate | Coverage ≥ 95% on 0.1.0-M3 modules | report | ≥ 95% | #277 | — | — |
| 3.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #278 | — | — |
| 3.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #279 | — | — |
| 3.D | Docs | Policy guide, Cedar schema reference, reason codes, `policy init --from-tools`, refusals, golden decisions; traceability rows | docs | docs updated + linked here | #280 | — | — |
| 3.CI | Commit & push | On `feat-v0.1.0` | git | pushed | — | — | — |
| 3.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [x] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [x] All six outcomes demonstrated; acceptance matrix 100% (G3); determinism test green
- [x] Fault matrix: zero allows on any failure (G2); p99 < 100 ms in a results file (G4)
- [x] A golden deny that flips to allow fails the build (G17); a generated policy loads and checks valid

**Status:** every work item is done and its issue closed. Gates: full suite 6443 passed, 2 skipped; coverage 98.40%, every M3 module at 95% or more; `ruff` and `mypy --strict` clean; CI run 47498808246 at `d25117a0` green on all 23 jobs. G2: the fault matrix gives 0 allows. G3: the acceptance matrix matches the oracle 100% for strict, balanced and permissive, each loaded as shipped. Determinism: 10,000 fixtures give the recorded digest. G4: whole-decision p99 0.93 to 1.38 ms on Linux and 3.9 to 7.3 ms on macOS, in the results files in `tests/results/bench/`. G17: a planted golden flip fails the build naming the rule and the case. A policy from `policy init --from-tools` loads and `check` reports it valid. Code review: 49 findings, all fixed ([codereview-log.md](codereview-log.md#010-m3)). `.CI` pushed to `feat-v0.1.0`; `.W` checkpoint in the [index](wbs-v0.1.0-index.md#checkpoints).

**Docs (3.D):** `docs/design/decide.md` · `docs/guides/policy.md` · `docs/reference/cedar-schema.md` · `docs/reference/policy-init.md` · `docs/reference/refusals.md`

---

Part 2 green ⇒ agent actions arrive and get deterministic decisions; proceed to [Part 3 (0.1.0-M4)](wbs-v0.1.0-part3-controls-supplychain.md).
