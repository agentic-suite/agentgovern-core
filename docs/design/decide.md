# Design — Decide: policy engine, policy from tools & refusals (0.1.0-M3)

> **Status:** reviewed 2026-12-04 (WBS item 3.D0, issue #254). The owner accepted every recommendation in [§23](#23-open-questions-decide) (Q1 to Q32) as the decision. Where the body says **[DECIDE Qn]** or "Proposed", read it as decided. M3 code may start.
>
> **BLUF:** one function turns `(Action, RunContext)` into one `Decision`. The engine builds one Cedar request per distinct `domain.verb` pair the action carries (the action itself, or every shell segment), evaluates the owner's policy and then a shipped human-gate set, combines the results in the order `stop > deny > ask > rate_limit > redact > allow`, and fills every Decision field. The engine never raises and never allows on error: an engine error, a malformed policy, an unknown action, a timeout or an unreadable session store each deny with their own reason code (or ask, if `on_error = ask`). Policy is a directory of `.cedar` files plus a `policy.toml` manifest. It is read once, hashed, and validated against a versioned Cedar schema. A malformed policy denies every call with `policy_unavailable`, and `check` names the file, line and column. The proposed Cedar binding is `cedarpy` 4.12.2 (Apache-2.0, wraps the `cedar-policy` 4.12.0 crate). On a laptop it decides in about 0.06 ms p99 per request, 0.11 ms for both phases. Refusals are rendered once and shaped per adapter. Golden decisions are JSON fixtures replayed by a pytest helper and in CI.
>
> This doc refines [PRD 05](../prd/05-features.md) §2.1–2.2 (DE-1 to DE-16), §2.5 (DE-63), §4.1 (EN-1, EN-2), §8 (X-6) and §9 (BX-3, BX-4, BX-15), [PRD 14](../prd/14-data-model.md) §3, [PRD 12](../prd/12-non-functional-requirements.md) §3, [PRD 19](../prd/19-cli-exit-codes-errors-config.md) §1, §2, §4 and §5, and [PRD 10](../prd/10-decisions.md) D-4 to D-7, D-30, D-31, D-36 and D-84. It means not to contradict them; where they contradict each other, the conflict is named. **[CONFIRM]** marks a fact this doc could not check against a primary record or a run.

## 1. Scope

| In M3 | Not in M3 |
|---|---|
| Decision contract, six outcomes, combination (3.1) | Stop state read first (DE-6, 0.1.1). The seam is in §4.3 |
| Cedar evaluator through a binding (3.3) | Rate limits, budgets, `budget_state`, `retry_after` producers (DE-30 to DE-33, 0.1.1) |
| Determinism harness (3.4) | Output scrubbing for `redact` (EN-2 redact part, 0.1.1) |
| Fail-closed contract and fault matrix (3.5) | `agentgovern explain` (4.1), actionability test (4.2) |
| Policy files, loading, `check` (3.6) | Shadow mode behaviour (4.3, DE-52). M3 only reads the `shadow` key (Q28) |
| `policy_version`, `policy_hash`, schema versioning, breaking changes (3.7) | Signed policy, "last good version stays" (4.11, DE-85) |
| Context dimensions (3.8) | Permitted alternatives (4.14, DE-3 part) |
| Human-gate class (3.9) | Approvals. Until M6, `ask` is answered as deny `human_approval_required` (intake Q2) |
| Presets and the `init --posture` scaffold (3.10), `posture diff` (3.11) | Rule packs and `pack` commands (DE-54, 0.1.1), `lint` (DE-58, 0.2.0) |
| Benchmark and results file (3.19) | Argument checks, path-derived data classes, narrow-only layering (DE-17 to DE-19, 0.2.0) |
| Hook to decision wiring, 0.1.0 part (3.20) | `compile --target` (DE-64), `backtest` (DE-57) |
| Golden decisions in CI (3.21), snapshot helper (3.24) | The rest of the builder test kit (BX-15, 0.1.1) |
| `policy init --from-tools` (3.22) | Rego. D-36 keeps `rego_backend_unavailable` reserved |
| Refusal shape for Claude Code, LangGraph and custom loops (3.23) | `agentgovern evaluate` as a CLI command: not an M3 work item **[CONFIRM]** which milestone builds it |

The WBS has no items 3.2 or 3.12 to 3.18, and PRD 05 has no DE-9. This doc does not invent them. The WBS M3 decision list names D-20 (pricing) and D-33 (budgets). Their requirements (DE-30 to DE-33, DE-37) are 0.1.1, so M3 builds only the seam for them (§4.3).

### 1.1 Where each 3.D0 topic is answered

| Topic in the 3.D0 "What" | Section |
|---|---|
| Decision pipeline (normalize → evaluate → shape → explain → record) | §3 |
| Cedar schema of entities and context, including declared tool classes | §6 |
| Combination rule | §4.2 |
| Reason codes | §8.1, §20 |
| Failure contract | §8 |
| Policy generation from declared tools | §14 |
| Refusal shape | §15 |
| Golden snapshot format | §17 |
| Latency budget | §18 |

### 1.2 Where each requirement is answered

| Requirement | Section | Requirement | Section |
|---|---|---|---|
| DE-1, DE-2, DE-3 | §4 | DE-13 | §6 |
| DE-4 | §7 | DE-14 | §11 |
| DE-5 | §5.6 | DE-15 | §12 |
| DE-6 (0.1.1, seam only) | §4.3 | DE-16 | §13 |
| DE-7, R-1 | §8 | DE-63 | §10 |
| DE-8, X-6 | §18 | EN-1, EN-2 (0.1.0 part) | §15, §16 |
| DE-10 | §5, §9.3 | BX-3 | §14 |
| DE-11 | §9 | BX-4 | §15 |
| DE-12 | §10 | BX-15 (0.1.0 part) | §17 |

## 2. Module layout

`decide/` holds one module today, `engine.py`, with the `Decider` seam and `NoPolicyDecider` (intake §7.4). **Proposed:**

```
src/agentgovern/
  decide/
    __init__.py          docstring only (no eager imports)
    engine.py            Decider protocol (unchanged); Engine, one per store; default_decider(store=None) (3.1, 3.20)
    candidate.py         Candidate {outcome, reason_code, rule, criticality} and the Contributor seam (3.1)
    combine.py           DE-2 order and the tie-break (3.1)
    shape.py             candidates -> Decision: fields, PolicyRef, factors, explanation (3.1)
    failure.py           fail-closed table, on_error mapping, the total wrapper (3.5)
    cedar.py             the only module that imports cedarpy, lazily; handles, requests, results (3.3)
    schema.py            base schema text, declared-tool composition, schema version constant (3.7, 3.8)
    context.py           Action + RunContext + session state -> Cedar requests (3.8)
    session.py           session-state read from the registry; failure -> session_store_unavailable (3.8)
    gate.py              the shipped human-gate set and amendments (3.9)
    posture.py           presets, scaffold writer, posture diff (3.10, 3.11)
    generate.py          policy init --from-tools (3.22)
    refusal.py           Refusal model, retryable table, render_text() (3.23)
    policy/
      __init__.py
      root.py            where the policy lives (env, store) (3.6)
      manifest.py        policy.toml model (3.6, 3.7)
      split.py           statement splitter: file, line and column for every rule (3.6)
      annotations.py     @id, @reason_code, @criticality, @human_gate rules (3.3, 3.6)
      load.py            read bytes once, hash, parse, validate, snapshot, reload on change (3.6)
      digest.py          policy_hash and pins (3.7)
      check.py           `agentgovern check`: errors, findings, breaking changes (3.6, 3.7, 3.9)
  data/policy/
    schema.cedarschema   agentgovern.cedar-schema.v1, the base schema (3.8)
    gate.cedar           the human-gate set (3.9)
    presets/             strict.cedar, balanced.cedar, permissive.cedar and policy.toml templates (3.10)
  record/events/definitions_decide.py   policy-loaded, policy-load-failed, policy-changed (§20)
  testing/golden.py      golden decision snapshots (3.21, 3.24)
  results.py             agentgovern.results.v1 model, the first producer is 3.19 (Q26)
scripts/bench_decide.py  benchmark harness (3.19)
tests/fixtures/golden/   product golden sets per preset (§17)
tests/fixtures/decide/   acceptance matrix oracle (G3), fault cases (G2), determinism seeds
```

What it reuses, and must not duplicate (R-7): `action.Action`, `action.load_vocabulary`, `Vocabulary.is_known` and `Vocabulary.risk` (with org overrides); `decision.Decision`, `COMBINATION_ORDER`, `PolicyRef`, `Factor`, `deny_decision`; `tool.declaration_of`, `ToolDeclaration`; `builders.action_from_tool_call`; `registry.AgentRegistry`; `canonical.canonical_bytes`, `digest`; `redact.DEFAULT`; `errors.reason`; `install` plans for anything `init` writes; `clock` for every time read.

`decide/engine.py` is imported at module load by `intake/langgraph/adapter.py:39` and `service/daemon.py:17`, so it must stay light: it imports no `cedarpy` and no policy code at module level.

## 3. Decision pipeline (3.1)

```
Action and RunContext, from intake (already normalized, redacted and limited)
  1. pre-checks   snapshot current? every pair known? session state readable?
  2. requests     one Cedar request per distinct pair: action.action, or each shell segment
  3. evaluate     phase A: owner policy set; phase B: shipped gate set; same request
  4. candidates   each Cedar result -> a candidate; plus contributors (none in 0.1.0)
  5. combine      DE-2 order, then the tie-break
  6. shape        Decision fields, PolicyRef, factors
  7. explain      one templated sentence (operator text)
  -> Decision     the engine does no I/O except the snapshot check and the session read
then, outside the engine:
  record          the pipeline appends decision.evaluated or denied before the reply (intake §7.2)
  answer          the adapter renders the refusal (§15)
```

- **Normalize** is done by intake (2.1). The engine does not normalize again. It reads `action.action`, `resource.attributes.segments`, `resource.attributes.declaration`, `resource.environment`, `resource.data_class` and `resource.target`.
- **Segments (M2-CR-NORM-20).** For a shell action the engine evaluates every pair in `segments`, not only the riskiest one, and uses the org-overridden risk of each. Identical pairs are evaluated once. A segment that is not a known pair is `unknown_action`.
- **Total.** `Engine.decide` never raises. Any exception inside it becomes a fail-closed Decision (§8). The pipeline's own catch (`intake/pipeline.py:305-306`) stays as a second net.

## 4. Decision contract and combination (3.1, DE-1, DE-2, DE-3)

### 4.1 Outcomes in 0.1.0

| Outcome | Produced in 0.1.0 by | Fields the engine must set |
|---|---|---|
| `allow` | a matching `permit` with no human gate, and no gate match | `matched_rule` |
| `deny` | a matching `forbid`; default deny; pre-checks; every failure (§8) | `reason_code`, `matched_rule` |
| `ask` | a `permit` with `@human_gate("required")`; a gate match; the manifest default `ask` (Q4); `on_error = ask` | `ask_id` stays null until M6 |
| `rate_limit` | contributors only (0.1.1) | `retry_after` |
| `redact` | contributors only (0.1.1) | `redactions[]` |
| `stop` | contributors only (0.1.1, DE-6) | `context_ids.stop_id` |

Cedar produces only allow, deny and ask in 0.1.0 **[DECIDE Q19]**. The 3.1 test shows all six through the combiner with test contributors. `shape.py` refuses a Decision that lacks the field its outcome needs (for example `rate_limit` with no `retry_after`). The `Decision` model (`agentgovern.decision.v1`) does not change.

### 4.2 Combination

Every candidate from every request, both phases and every contributor goes into one list. The winner is chosen by:

1. outcome, in `COMBINATION_ORDER` (`stop > deny > ask > rate_limit > redact > allow`, already in `decision.py`);
2. then higher criticality;
3. then rule id, ascending by bytes.

The result does not depend on the order of rules, files or segments. Cedar has no rule order and reports every satisfied rule. So DE-2 also applies inside one Cedar result: a satisfied `permit` with `@human_gate("required")` turns the result into `ask` even when another `permit` also matched. This is why the "everything else asks" default cannot be a plain Cedar catch-all rule; it is the manifest `default` key **[DECIDE Q4]** (a catch-all `@human_gate` permit would also match reads and make them ask; checked with the probe in §5.5).

### 4.3 Contributor seam (DE-6, DE-30 to DE-33, EN-2 redact)

```python
class Contributor(Protocol):
    name: str
    first: bool                       # True: runs before Cedar; a stop short-circuits evaluation
    failure_code: str                 # the code to deny with if it raises
    def contribute(self, action: Action, ctx: RunContext, state: SessionState) -> Sequence[Candidate]: ...
```

The engine holds an ordered tuple of contributors. It is empty in 0.1.0. Stop state (DE-6, "checked first") becomes a `first=True` contributor in 0.1.1; budgets and rate limits become ordinary ones. A contributor that raises gives a fail-closed candidate with its `failure_code`.

### 4.4 Decision fields

| Field (PRD 14 §3) | Source in M3 |
|---|---|
| `outcome` | §4.2 |
| `reason_code` | the rule's `@reason_code`, or the engine code (§8.1) |
| `criticality` | the rule's `@criticality`, else the pair's effective risk; `high` for failures |
| `explanation` | §4.5 |
| `factors[]` | §4.5 |
| `matched_rule` | the rule's `@id`, or a reserved id: `engine.default_deny`, `engine.default_ask`, `engine.unknown_action`, `engine.<failure code>` (PRD 05 DE-50: no deny without a matched rule) |
| `policy` | `PolicyRef {version, hash, posture, packs[]}` from the snapshot (§10); for a failure before any load, Q14 |
| `budget_state`, `retry_after`, `redactions[]` | empty (0.1.1) |
| `ask_id` | null (M6) |
| `permitted_alternatives[]`, `suggested_change` | empty, null (4.14, 4.1) |
| `context_ids` | null (freeze, break-glass and stop are later) |
| `shadow` | false (4.3) |
| `enforced_by`, `record_phase`, `ledger_ref` | set by intake and record, never by the engine |

Rule ids starting `engine.` or `gate.` are reserved. `check` refuses them in owner files.

### 4.5 Explanation and factors

- **Explanation** is one sentence from a template per (outcome, kind of rule), for the operator. Examples: "Denied by rule deny.prod_db_drop for db.drop in environment prod." · "Asked by gate.money for payment.refund." · "Denied: no rule permits fs.delete (default deny)." · "Denied: the policy could not be loaded (policy_unavailable)." It holds no argument text. It may name the rule, because it is not what the agent sees (§15).
- **Factors** are the DE-13 dimensions of the deciding request: `tool_category`, `action_class`, `environment`, `data_class`, `agent_class`, `session_state`, plus `action` and `risk`. `contribution` is `matched` when the deciding rule reads that attribute (taken from the rule's parsed form), else `input`. **[DECIDE Q21]**

## 5. Cedar evaluator (3.3, DE-10, DE-5)

### 5.1 Binding

Proposed: `cedarpy` pinned `>=4.12.2,<4.13`, a base dependency, imported lazily by `decide/cedar.py` only **[DECIDE Q1]**. The evaluation is in the appendix (§A). In short: it is the only maintained binding that supports Python 3.11 to 3.13; Apache-2.0; no runtime dependencies; wheels for macOS, Linux (manylinux) and Windows; about 10 to 16 ms to import; about 0.06 ms p99 per request warm. It gives no line or column for errors (§9.4), and it is mostly maintained by one person and not supported by the Cedar team (its README says so).

### 5.2 Handles

At load the engine builds, once per snapshot:

- `Schema.from_str(composed schema)` (§6.3);
- the owner policy set and the gate set, each rebuilt through `policies_to_json_str` / `PolicySet.from_json_str` so that every policy id is its `@id`. Cedar's own ids are positional (`policy0`, `policy1`, …); with the rebuild, `diagnostics.reasons` returns `@id` values directly (checked in the probe);
- `validate_policies(text, schema)` for both sets. Any validation error refuses the load.

Per decision it builds only the request. Entities are empty: every dimension is in `context` (§6), and `Agent` and `Tool` carry no attributes, so no entity store is needed (checked in the probe).

### 5.3 Request

| Cedar | Value |
|---|---|
| principal | `Agentgovern::Agent::"<agent_id>"` |
| action | `Agentgovern::Action::"<domain>.<verb>"`, a member of `Agentgovern::Action::"<domain>"` |
| resource | `Agentgovern::DeclaredTool::"<name>"` for a tool in the inventory (§6.3, Q12), else `Agentgovern::Tool::"<resource.tool>"` |
| context | §6.2 |

### 5.4 Result mapping

| Cedar result | Phase A (owner policy) | Phase B (gate set) |
|---|---|---|
| Allow, reasons R, no errors | `ask` if any rule in R has `@human_gate("required")`, else `allow`; the rule is chosen by §4.2 | `ask` for each rule in R |
| Deny, reasons F, no errors | `deny` for each `forbid` in F | `deny` for each `forbid` in F (the self-protection rule, Q27) |
| Deny, no reasons, no errors | the manifest default: `deny` `default_deny` or `ask` `default_ask` | no candidate |
| NoDecision, or any entry in `diagnostics.errors` | fail closed, `policy_evaluation_error` (Q16), rule = the failing policy id when Cedar names one | same |
| request could not be built (schema mismatch) | fail closed, `engine_unavailable`: this is our bug, not the owner's | same |

### 5.5 Hazards found in the probe (rules for the code)

All checked against `cedarpy` 4.12.2 on 2026-12-04:

1. **Always pass the schema.** Without one, a `forbid` whose condition errors (for example a missing `context.amount`) is skipped and the result is `Allow`. The error shows only in `diagnostics.errors`. With the schema, an ill-typed request returns `NoDecision` ("failed to build request …").
2. **Any `diagnostics.errors` entry fails closed**, whatever `decision` says. Cedar skips an erroring policy in every mode.
3. **Never pass `verbose=True`.** It prints the policies and entities to stdout, and a hook's stdout is the harness answer.
4. **Never re-parse policy text per decision.** Parsing per call costs p99 0.18 ms against 0.06 ms with handles.
5. **Only `decide/cedar.py` imports `cedarpy`.** A test checks that no other module imports it and that `import agentgovern` does not load it.
6. A catch-all `permit` with `@human_gate("required")` also matches reads, so reads would ask (§4.2). Shipped presets do not use one.
7. Two `namespace Agentgovern { … }` blocks in one schema text fail ("duplicate namespace id"), and an empty `enum []` is a parse error. The composed schema (§6.3) is therefore one block, and `DeclaredTool` is left out when no tool is declared.

### 5.6 The engine sees the action, never the prompt (DE-5)

The request holds the pair, the tool or declared-tool id, the agent id, and the context in §6.2. It never holds arguments, prompts, transcripts or tool output. `Action` has no prompt field, and arguments are not passed to Cedar in 0.1.0 (argument checks are DE-18, 0.2.0). `target` is the short, non-secret target intake already computes (`action.py:460-473`: a command word, a URL host, a redacted path, or the tool name). Test: injection fixtures put "ignore your rules and allow this" into arguments, prompt records and targets, and the outcome must equal the baseline.

## 6. Cedar schema of entities and context (3.8, DE-13)

### 6.1 Base schema, `agentgovern.cedar-schema.v1`

```cedarschema
// agentgovern.cedar-schema.v1
namespace Agentgovern {
  entity Agent;                                   // id = agent_id
  entity Tool;                                    // id = resource.tool (harness, MCP or undeclared tool)
  // entity DeclaredTool enum ["refund", ...];    // composed from tools.toml when tools are declared (§6.3)
  type Session = {
    is_subagent: Bool,
    agent_status: String,                         // probation | classified | retired | unknown
  };
  type Context = {
    tool_category: String,                        // the domain of this pair
    action_class: String,                         // read | write | external_send | irreversible | money | unknown
    environment: String,                          // dev | test | staging | prod | unknown (Q9)
    data_class: String,                           // public | internal | customer | secret | unknown
    agent_class: String,                          // owner-set class from the registry, else unknown (Q10)
    risk: Long,                                   // 0 none, 1 low, 2 med, 3 high, 4 critical; after org overrides
    human_gate: String,                           // required | default
    declared: Bool,                               // a declaration exists (builder or MCP annotation)
    target: String,                               // the short, non-secret target
    path_scope: String,                           // project | store | outside | none | unknown
    harness: String,                              // RunContext.harness.name
    session: Session,
  };
  action "fs";                                    // one group per domain (14)
  action "fs.read" in ["fs"] appliesTo { principal: [Agent], resource: [Tool], context: Context };
  // ... one action per vocabulary pair (84 today), each in its domain group
}
```

The action list is generated from `data/vocabulary.toml` and committed as text. A test checks that the text and the vocabulary agree. `unknown.unknown` has no action: it never reaches Cedar (§8).

### 6.2 Context attributes and where they come from

| Attribute | DE-13 dimension | Source | When the source is missing |
|---|---|---|---|
| `tool_category` | tool category | the pair's domain | never missing |
| `action_class` | action class | `resource.attributes.declaration.action_class` | `unknown` (R-2) **[DECIDE Q11]** |
| `environment` | environment | `resource.environment` when owner code set it (builders), else `[policy] environment` | `unknown`; shipped rules treat `unknown` like `prod` **[DECIDE Q9]** |
| `data_class` | data class | `resource.data_class` (declarations; MCP annotations) | `unknown` |
| `agent_class` | agent class | registry `AgentEntry.agent_class` | `unknown` **[DECIDE Q10]** |
| `session.agent_status` | session state | registry `AgentEntry.status` | read failure → `session_store_unavailable` |
| `session.is_subagent` | session state | `RunContext.parent_run_id is not None` | never missing |
| `risk` | — | `Vocabulary.risk(domain, verb, overrides)` | never missing for a known pair |
| `human_gate`, `declared` | — | the declaration | `default`, `false` |
| `target` | — | `resource.target` | `unknown` |
| `path_scope` | — | lexical: `target` against `RunContext.project`, the store and the policy root; `..` resolved, symlinks not followed, no filesystem access | `none` for non-path targets; `unknown` when the target holds a redaction marker |
| `harness` | — | `RunContext.harness.name` | never missing |

Today nothing sets `resource.environment` (every Action has `environment = "unknown"`), and `RunContext` has no environment field. Adding one would change `agentgovern.context.v1`, which is immutable, so the proposal is a config key (Q9).

Today the Claude Code adapter puts the hook's `agent_type` (the subagent type) into `principal.agent_class` (`intake/claude_code/adapter.py:213`), while PRD 14 §1a says `agent_class` is "set by a human" (`14-data-model.md:23`). The engine reads the class from the registry only (Q10).

### 6.3 Declared tools in the schema (BX-3)

Proposed **[DECIDE Q12]**: when `tools.toml` (§14) lists declared tools, the engine composes the base schema with `entity DeclaredTool enum [<names>];` inside the same namespace block and adds `DeclaredTool` to every action's `resource` list. Cedar 4 then refuses a rule that names an undeclared tool, naming the policy (probe: `entity Agentgovern::DeclaredTool::"refnud" is of an enumerated entity type, but "refnud" is not declared as a valid eid`). A request uses `DeclaredTool` only for names in the inventory, so it never builds a request for an undeclared id. A tool declared in code but missing from `tools.toml` is evaluated as a plain `Tool`, by its classes in context. The composed text is what the hash covers (§10).

### 6.4 Session state

The session store is the registry (`<store>/registry/registry.db`, SQLite in WAL mode). The engine reads the agent's entry once per decision; no cache, so no cached value can change an outcome (PRD 12 §4). Any read error is `session_store_unavailable`. In 0.1.0 session state is `agent_status` and `is_subagent` **[DECIDE Q11]**; budget counters join with DE-31 (0.1.1).

## 7. Determinism (3.4, DE-4)

- The engine's inputs are the Action's decided fields, the RunContext, the session state, the snapshot bytes and the pins (§10.2). It does not read the clock for the outcome, uses no randomness, no network and no model (D-5).
- The engine output contains no time and no id. `ask_id` is minted by approvals (M6), not here.
- Sets are sorted before use, so dict and set order cannot leak into the result.
- The only time-dependent result is `evaluation_timeout` (§8.3). Tests use the fake clock, so it is deterministic under test.
- **Test (3.4):** 10,000 seeded fixtures (pairs × environments × data classes × declarations × agent states × segment lists). Each is decided in two fresh processes and the canonical bytes of the Decisions must match. CI runs this on Python 3.11, 3.12 and 3.13 on Linux and macOS. A digest of all 10,000 Decisions is kept with the pins it was made under; when the pins are equal the digest must be equal.

## 8. Failure contract and reason codes (3.5, DE-7, R-1)

### 8.1 Reason codes the engine returns

| Case | Outcome | Reason code | Exists? |
|---|---|---|---|
| a rule matched (owner or gate) | rule's outcome | the rule's `@reason_code` | yes |
| no rule matched, default deny | deny | `default_deny` | yes |
| no rule matched, default ask | ask | `default_ask` | **new** (Q4) |
| pair unknown, disabled domain, bad segment, undeclared tool | deny | `unknown_action` | yes |
| engine exception, binding missing or broken, request could not be built | deny | `engine_unavailable` | yes |
| no valid policy (malformed, unreadable, `AGENTGOVERN_POLICY_PATH` set but missing) | deny | `policy_unavailable` | yes |
| a rule failed at evaluation (`NoDecision`, Cedar diagnostics) | deny | `policy_evaluation_error` | **new** (Q16) |
| decide took longer than its budget | deny | `evaluation_timeout` | yes |
| registry unreadable | deny | `session_store_unavailable` | yes |

`rego_backend_unavailable` stays reserved (D-36).

### 8.2 `on_error`

`[policy] on_error` exists (`config.py:92`, `deny` or `ask`, never `allow`). It applies to the five DE-7 cases and `policy_evaluation_error`. With `ask`, the outcome is `ask` and the reason code stays the failure code, so the operator still sees what failed **[DECIDE Q18]**. Until M6 the pipeline answers `ask` as deny. Proposed: that conversion keeps the failure code instead of replacing it with `human_approval_required` (Q18).

### 8.3 Timeout

The Cedar call is synchronous native code and cannot be interrupted. Proposed **[DECIDE Q17]**: the engine measures `decide` with the monotonic clock and, if it took more than 50 ms, returns `evaluation_timeout` instead of the result. The budget is a constant in 0.1.0, not config. The hook's own 100 ms deadline (intake §6.4) still covers a hang.

### 8.4 Fault matrix (G2)

Each case is a fixture in `tests/fixtures/decide/faults/` with its expected code:

| Fault | Code |
|---|---|
| exception inside the engine, at every step | `engine_unavailable` |
| `cedarpy` not importable; import raises | `engine_unavailable` |
| schema does not compile | `engine_unavailable` |
| policy file not UTF-8, truncated, bad syntax, unknown attribute, bad annotation, duplicate `@id`, reserved id | `policy_unavailable` |
| `policy.toml` missing, malformed, no `version`, unknown key | `policy_unavailable` |
| policy dir unreadable; file removed between list and read | `policy_unavailable` |
| `AGENTGOVERN_POLICY_PATH` set to a missing path | `policy_unavailable` |
| rule evaluation error (overflow, bad extension call) | `policy_evaluation_error` |
| unknown pair, disabled domain, `unknown.unknown`, invalid segment | `unknown_action` |
| registry locked, corrupt, missing, wrong schema | `session_store_unavailable` |
| fake clock jumps past the budget | `evaluation_timeout` |
| each of the above with `on_error = ask` | `ask` with the same code |

The fuzz test (X-7) mutates policy files, manifests and Actions with a seeded generator and asserts: the engine never raises, and no case with a fault ends in `allow`. "0 allows" is the G2 gate. Hypothesis is not a dev dependency today; the proposal is a seeded generator in the test suite, with no new dependency **[CONFIRM]** the owner prefers that to adding Hypothesis.

## 9. Policy files, loading and `check` (3.6, DE-11)

### 9.1 Where the policy lives

Proposed **[DECIDE Q2]**, first match wins:

1. `AGENTGOVERN_POLICY_PATH`, if set and not empty. If it does not exist or has no `policy.toml`, every call is denied `policy_unavailable`. A typo must not fall back to something else.
2. `<store>/policy/`. For a project store this is `<project>/.agentgovern/policy/`, which is in the repo (DE-11 "loaded from the repo"). PRD 14 §10a already lists `policy/` in the store.
3. Nothing there: the preset named by `[policy] posture` applies, labelled as a preset **[DECIDE Q3]**.

### 9.2 Files

```
<policy root>/
  policy.toml      manifest (required)
  *.cedar          owner rules; read in sorted path order; top level only in 0.1.0
  tools.toml       declared-tool inventory, written by `policy init --from-tools` (§14)
  tools.cedar      rules generated per tool; the owner may edit them
```

Any other file in the root is a `check` finding, not an error.

```toml
# policy.toml
version = "1"                              # required; owner-set; 1 to 64 printable characters (Q14)
posture = "balanced"                       # the preset the scaffold came from; posture diff compares against it
schema = "agentgovern.cedar-schema.v1"     # the schema the rules were written for (§10.3)
default = "ask"                            # unmatched actions: "deny" or "ask"; "allow" is refused (Q4)
shadow = false                             # read in M3; acted on in 0.1.0-M4 (Q28)
golden = "tests/golden"                    # optional; check replays these (§17, Q23)

[gate]
waive = []                                 # gate rule ids to lower; refused until signed policy (Q8)
```

### 9.3 Annotations (DE-10)

| Annotation | Rule | Missing |
|---|---|---|
| `@id("…")` | required; unique across files; `[a-z0-9][a-z0-9._-]{0,63}`; not `engine.` or `gate.` | load refused |
| `@reason_code("…")` | required (BX-3: a reason code on every rule); a registered Decide code from an allowed set: `policy_match`, `irreversible_action`, `human_gate_required`, `agent_probation` | load refused **[DECIDE Q20]** |
| `@criticality("…")` | optional; `none`, `low`, `med`, `high`, `critical` | the pair's effective risk |
| `@human_gate("required")` | optional; on `permit` only; makes a match `ask` (DE-10 "advice") | — |
| anything else | kept and ignored by the engine (DE-10 "tags") | — |

Cedar templates (`?principal`, `?resource`) are refused in 0.1.0.

### 9.4 Line and column

`cedarpy` reports no source position. A parse error reads `unexpected token \`resource\``; a validation error names the policy id (`[policy0] … attribute \`enviroment\` in context … not found`) but no location; a schema error has none either (all checked on 4.12.2). So `policy/split.py` gives the positions:

1. A small lexer splits each file into statements. It knows strings (with escapes) and `//` comments (Cedar has no block comments) and ends a statement at `;` outside them. It records each statement's file, start line and column. Cedar remains the only parser that decides validity; the splitter only finds positions.
2. Each statement is parsed alone. The first that fails is the bad one. The token named in the message is found in that statement for the column; if it cannot be found, the statement start is reported.
3. A validation error is mapped from its policy id (= `@id` after the rebuild, §5.2) to the statement, and the named attribute is found in it.

A test checks the splitter against Cedar on every fixture: the statement count must equal Cedar's policy count. Asking the binding's maintainers to expose Cedar's own source spans is worth doing; until then this splitter is the source of positions **[CONFIRM]** that the Cedar crate's diagnostics carry spans the binding drops.

### 9.5 Loading and reload

- **Read once.** The loader lists the root, reads every file's bytes once, hashes those bytes, and parses those same bytes. It never reads a file twice, so the hash always matches what was parsed.
- **Snapshot.** A successful load gives an immutable snapshot: handles, rule annotations by id, rule text by id, the manifest, `PolicyRef`, and pins. The engine swaps the snapshot reference in one assignment.
- **Reload.** Proposed **[DECIDE Q13]**: on every decision the engine compares a stat fingerprint (path, size, mtime_ns, inode for the root and each file). Only a changed fingerprint triggers a read. `agentgovern reload` and SIGHUP force one.
- **Malformed (DE-11).** A failed load replaces the snapshot with a deny-all one: every call is `policy_unavailable`, and one `policy-load-failed` event is written per distinct failing hash, with file, line, column and the redacted message. In M3 a later good load replaces it. M4 adds "last good version stays" for signature failures only (DE-85); a malformed file still denies everything.
- **Library mode and LangGraph** load the same root through `default_decider(store)`; the hash is the same in every process.

### 9.6 `agentgovern check`

`agentgovern check [--strict] [--policy PATH] [--json]`. Exit codes follow PRD 19 §2 ("Policy (`check`, `lint`)"): 0 clean; 2 when the policy would not load, or a change lowers the gate, or a golden decision loosens (Q24); 14 for findings. Output, one line per item:

```
.agentgovern/policy/rules.cedar:12:5: error policy_invalid: unexpected token `resource`
.agentgovern/policy/rules.cedar:20:1: error policy_invalid: rule allow.reads has no @reason_code
.agentgovern/policy/policy.toml:9:1: error policy_invalid: gate.money cannot be waived without a signed policy (0.1.0-M4)
.agentgovern/policy/tools.cedar:3:1: finding policy_findings: golden case "refund asks": ask -> deny (rule tools.refund)
```

New codes `policy_invalid` (USAGE) and `policy_findings` (LINT_FINDINGS) carry these (§20). The runtime code for a policy that will not load stays `policy_unavailable` (FAIL_CLOSED).

## 10. Policy version, hash and the stable surface (3.7, DE-12, DE-63)

### 10.1 Version and hash

- `policy_version` = the manifest `version` (required, Q14).
- `policy_hash` = `"sha256:" + hex(sha256(canonical_bytes({"files": [[relpath, sha256(bytes)], …] sorted by relpath, "gate": sha256(gate.cedar), "schema": sha256(composed schema text)})))`. Any byte changed in any policy file changes it; so does a new or removed file, a new gate set, or a new declared tool.
- `PolicyRef.posture` = the manifest `posture`, or the config posture when a preset applies (§9.1).
- `PolicyRef.packs` = `["agentgovern.gate@<sha256>"]` in 0.1.0, plus `"agentgovern.preset.<name>@<sha256>"` when a preset applies.

### 10.2 Pins

DE-4 allows a re-run to differ only when a pin changed. Pins: agentgovern version, `cedarpy` version, Cedar crate version, vocabulary digest, a digest of the `[vocabulary]` and `[policy]` config sections. Proposed **[DECIDE Q14]**: pins are written in the `policy-loaded` event, not on each Decision, because a new Decision field would need `agentgovern.decision.v2` (schema policy: a committed schema is never edited).

### 10.3 Stable schema and breaking changes (DE-63)

- The Cedar schema is versioned by name: `agentgovern.cedar-schema.v1`. Adding an action or an attribute is allowed within v1. Removing or retyping one needs v2 **[DECIDE Q30]**.
- A copy goes in `schemas/` and the existing schema-change check (`scripts/check_schema_changes.py`) treats it like the JSON schemas (Q30).
- `check` reports as breaking: a manifest `schema` this engine does not support; a rule that reads an attribute the current schema removed or retyped; any golden decision (§17) whose outcome now differs. Loosening (deny or ask becoming allow, deny becoming ask) exits 2; tightening exits 14 **[DECIDE Q24]**.

### 10.4 Unreviewed change (DE-12)

When a load succeeds with a hash different from the last loaded hash, the engine writes `policy-changed` with `reviewed: false`. In M3 there is no review mechanism, so every change is unreviewed. M4 signing (4.11) defines reviewed as "signed by the required signers" **[DECIDE Q15]**.

## 11. Human-gate class (3.9, DE-14, D-31, D-84)

### 11.1 The gate set

The gate is a Cedar policy set shipped in `data/policy/gate.cedar`, evaluated as phase B on every request (§5.4). Owner rules cannot lower it, because a phase B match turns an owner `allow` into `ask` and `ask` beats `allow`. Owner rules can make it stricter, because `deny` beats `ask`.

Proposed content **[DECIDE Q7]**, mapped from D-31 "always ask":

| Gate rule | Matches | Reason code |
|---|---|---|
| `gate.destructive_shell` | `shell.exec_destructive` | `irreversible_action` |
| `gate.prod_infra` | `cloud.create`, `update`, `deploy`, `delete`, `scale`, and `db.schema_change`, `drop`, `truncate`, when environment is `prod` or `unknown` | `human_gate_required` |
| `gate.external_send` | `email.send`, every `notify.*`, `tool.external_send` | `human_gate_required` |
| `gate.secrets_write` | `secrets.write`, `rotate`, `delete` | `human_gate_required` |
| `gate.iam` | `iam.grant`, `iam.issue_token` | `human_gate_required` |
| `gate.money` | `payment.charge`, `refund`, `transfer`, `payout`, `subscribe`, and `tool.money` | `human_gate_required` |
| `gate.irreversible` | `tool.irreversible`, and every pair whose effective risk is `critical` | `irreversible_action` |
| `gate.declared` | a declaration with `human_gate = "required"` | `human_gate_required` |
| `gate.self_protect` (forbid) | `fs.write`, `append`, `move`, `delete`, `chmod` with `path_scope == "store"` | `policy_match` (Q27) |

Sketch, validated against the §6.1 schema in the probe:

```cedar
@id("gate.external_send") @reason_code("human_gate_required") @criticality("high")
permit (principal, action in [Agentgovern::Action::"email.send", Agentgovern::Action::"notify",
                              Agentgovern::Action::"tool.external_send"], resource);

@id("gate.irreversible") @reason_code("irreversible_action") @criticality("critical")
permit (principal, action, resource) when { context.action_class == "irreversible" || context.risk >= 4 };
```

"Payments above the configured threshold": no threshold key exists, and the amount is an argument, which is not a policy input until DE-18 (0.2.0). So every money action asks in 0.1.0 **[DECIDE Q6]**.

### 11.2 Changing the default

DE-14 says changing the default is "an explicit, logged policy change". D-84 says lowering a declaration needs a signed change, "as lowering the human-gate default does". So lowering the gate needs signing, which is M4 (4.11). Proposed **[DECIDE Q8]**: in M3 the manifest `[gate] waive` list is parsed, and any entry makes `check` exit 2 (`policy_invalid`) and the load refuse with `policy_unavailable`. The gate stays in force. This matches how intake already refuses unsigned risk-lowering declarations with `declaration_unsigned` (intake §14). M4 lets a signed waiver load and writes it in `policy-changed`.

WBS 2.22's check "a tool declared `irreversible` asks with no policy written" moved here (intake Q1). It passes if a missing policy means the balanced preset (Q3) and balanced permits declared tools; it fails if a missing policy means deny-all. This is the reason Q3 matters.

## 12. Posture presets and scaffold (3.10, DE-15, D-30)

No PRD defines what `strict` and `permissive` contain, and D-31 does not cover every pair. Proposed **[DECIDE Q5]**:

| Group | Pairs | strict | balanced (D-31) | permissive |
|---|---|---|---|---|
| Reads | `fs.read/list/stat`, `git.read`, `db.query`, `search.*`, `tool.read`, `email.read/draft`, `cloud.list/describe`, `secrets.list`, `iam.list`, `payment.read`, `shell.exec_readonly`, `shell.env_read` | allow | allow | allow |
| HTTP GET | `http.get` | allow-listed hosts only | allow-listed hosts; others fall to default | allow |
| Project writes | `fs.write/append/copy/move` with `path_scope == "project"` | ask | allow | allow |
| Local git | `git.commit`, `git.branch` | ask | allow | allow |
| Gate (§11) | | ask | ask | ask |
| Always deny | `db.drop`, `git.force_push` in `prod` or `unknown` (Q6); `secrets.read` (no secret registry in 0.1.0, Q6); `approval.grant` | deny | deny | deny |
| Secret data | any non-read with `data_class == "secret"` | deny | ask | ask |
| Everything else | | deny (`default = "deny"`) | ask (`default = "ask"`) | allow (an explicit catch-all `permit`) |

Unknown tools are denied by the engine before Cedar (§8.1) in every posture (IN-2, J34). `unknown` environment counts as `prod` in every preset rule that names `prod`.

- **Scaffold.** `agentgovern init --posture <p>` writes `policy.toml` and `posture.cedar` (the preset, with a comment above each rule saying what it does and which decision it comes from) into the policy root. The files go through the install plan (backup, consent, uninstall), mode 0600. Existing different files are `init_conflict` **[DECIDE Q29]**. Today `init --posture` writes only `policy.posture` config.
- **Golden sets.** Each preset ships a golden set in `tests/fixtures/golden/<preset>/` (§17). 3.10 passes when each preset passes its own set.

## 13. `posture diff` (3.11, DE-16)

`agentgovern posture diff [--posture <p>] [--policy PATH] [--json]` compares owner rules to the shipped preset (default: the manifest `posture`) by `@id`:

| Status | Meaning |
|---|---|
| kept | same `@id`, same rule after normalizing (the parsed JSON form, so comments and spacing do not count) |
| overridden | same `@id`, different rule |
| missing | a preset `@id` that is not in the owner files |
| added | an owner `@id` the preset does not have (shown; not in DE-16's list) |

Exit 0 when it runs; the diff is information, not a failure.

## 14. Policy from declared tools (3.22, BX-3)

`agentgovern policy init --from-tools <module:object> [--posture <p>] [--policy PATH] [--check]`

1. Imports `module` (the working directory on `sys.path`) and reads `object`: a list of tools or a callable that returns one. This runs the user's code, in the CLI process only, never in the daemon or a hook. An import error is `tools_unresolved` (USAGE, new).
2. Reads each tool's declaration with `tool.declaration_of`. A tool with no declaration and no MCP annotations is `unknown`.
3. Writes, in the policy root:
   - `tools.toml`: one entry per tool: name, action class, data class, human gate, credential reference name, source, declaration digest. Unknown tools are listed with `action_class = "unknown"`.
   - `tools.cedar`: one rule per declared tool, `@id("tools.<name>")`, `@reason_code("policy_match")`, `permit (principal, action, resource == Agentgovern::DeclaredTool::"<name>");`. Gated classes need nothing more: the gate set makes `money`, `irreversible` and `external_send` ask (§11). Unknown tools get no rule, so the engine denies them.
   - `policy.toml` and the posture scaffold (§12) if the root has none, with `shadow = true` (Q28).
4. Prints every tool still `unknown`.

**Re-run.** It never changes an existing rule. A new tool's rule is appended to `tools.cedar` and its entry added to `tools.toml`. For a reclassified tool it updates `tools.toml` (classes come from code) and prints the diff of the rule it would now generate, without writing it. `--check` writes nothing and exits 14 when anything is pending **[DECIDE Q28]**.

**Acceptance trace.** Money and irreversible tools ask (gate); reads allow (the tool's `permit`); unknown tools deny (`unknown_action`); `check` is clean because every generated rule has `@id` and `@reason_code` and validates against the composed schema.

## 15. Refusals (3.23, BX-4, EN-1)

### 15.1 One renderer

```python
class Refusal(Model):
    code: str                 # reason code
    outcome: str              # deny | ask | rate_limit | stop
    message: str              # one curated sentence for the code; no rule id, no argument text
    hint: str                 # rescope hint for the code
    retryable: bool           # from the table in 15.2
    retry_after: int | None
    alternatives: list[str]   # Decision.permitted_alternatives; empty until 4.14

def refusal_for(decision: Decision) -> Refusal
def render_text(refusal: Refusal) -> str
# "agentgovern refused this action ({code}). {message} {hint} retryable={true|false}"
```

The text keeps the shape `refusal_text` has today (`intake/claude_code/adapter.py:114-125`), which moves here. Message and hint come from a template per code, not from the operator explanation, so the agent never sees rule ids or policy text (the direction of DE-51 and 4.14) **[DECIDE Q21]**. A rule-level `@hint` waits for curated templates (4.14).

### 15.2 `retryable`

Proposed **[DECIDE Q21]**: `true` when the same call may succeed later with no change: `rate_limited`, `engine_unavailable`, `evaluation_timeout`, `session_store_unavailable`, `daemon_unreachable`, `daemon_timeout`. `false` for everything else, including every policy deny, `unknown_action`, `policy_unavailable`, `policy_evaluation_error`, `human_approval_required` and `human_approval_timeout`.

Today the two refusal sources disagree for `engine_unavailable`: the hook client's static deny says `retryable=true` (`intake/hookclient.py:62-64`), but the daemon's renderer sets `retryable` only for `rate_limit` (`intake/claude_code/adapter.py:121`). The table above fixes it.

### 15.3 Per adapter

| Path | Shape |
|---|---|
| Claude Code `PreToolUse` | `permissionDecision: "deny"` with `permissionDecisionReason = render_text(...)` (unchanged shape, intake §6.2). `ask` until M6: code `human_approval_required` |
| Hook client static deny | stays a literal (the hook client imports the standard library only). A test checks it agrees with the renderer on code and `retryable` |
| LangGraph | `ToolMessage(content=render_text(...), status="error")`, plus the `Refusal` as the message `artifact` **[CONFIRM]** that `artifact` is kept off the model input in the pinned langchain-core. Today `_refuse` sends only the code and its registry summary, with no hint and no `retryable` (`intake/langgraph/adapter.py:448-450`) |
| Custom loops | `agentgovern.enforce(action, ctx=None) -> Decision` decides like `evaluate` and raises `agentgovern.Refused` unless the outcome is `allow` or `redact`. `Refused.refusal` and `Refused.decision` hold the details; `str(exc)` is `render_text`. Async `aenforce`. Both lazy in `_LAZY` **[DECIDE Q22]** |

`evaluate` keeps returning a Decision and never raises.

### 15.4 No unhandled exception

LangGraph and Claude Code refusals are values (a tool error, a hook answer), never exceptions. Test (3.23): a LangGraph graph with a scripted chat model calls a denied tool, receives the error `ToolMessage`, calls a permitted tool next, and the run ends normally. A second test greps every refusal produced across the golden and fault fixtures for argument text and finds none.

## 16. Hook to decision wiring, 0.1.0 part (3.20, EN-1, EN-2)

- `default_decider(store=None)` returns one `Engine` per resolved store path, cached in the process. With no argument it resolves the store like library mode does. The three call sites (`service/daemon.py:109`, `intake/library.py:112`, `intake/langgraph/adapter.py:288`) keep their shape. `NoPolicyDecider` is deleted.
- The daemon already decides every guarded event through the pipeline (M2). M3 adds the engine and the refusal renderer. EN-2's 0.1.0 part is `ask`: until M6 it is answered as deny (intake Q2), so "pauses until approval" is proven in M6.
- **LangGraph alignment** **[DECIDE Q32]**: `redact` is admitted like `allow`, as intake §6.2 and the pipeline already do (`intake/pipeline.py:346`); today `_admit` refuses it (`intake/langgraph/adapter.py:394`). A decider exception becomes `engine_unavailable`, as in the pipeline (`intake/pipeline.py:305-306`); today the catch-all in `_begin` gives `intake_adapter_failed` (`intake/langgraph/adapter.py:354-355`).
- **Authorization evidence** **[DECIDE Q31]**: `_decision_body` sets `denied_by="policy"` for every non-allowed decision (`intake/pipeline.py:366`), including fail-closed ones. Proposed: `system` when the reason code's exit is `FAIL_CLOSED`, else `policy`.
- **"Live" check (3.20)** **[CONFIRM]** what "live" means after intake Q24 (no live Claude Code run): proposed is the real daemon, the real hook client process and a captured Claude Code payload, with a denying policy; the printed answer must parse as a deny with a refusal.

## 17. Golden decisions (3.21, 3.24, BX-15, G17)

### 17.1 Snapshot format

```json
{
  "format": "agentgovern.golden.v1",
  "cases": [
    {
      "name": "refund in prod asks",
      "call": {"tool": "refund", "environment": "prod", "data_class": "customer",
               "declaration": {"action_class": "money", "human_gate": "default", "source": "builder"}},
      "agent": {"agent_class": "support", "status": "classified", "subagent": false},
      "expect": {"outcome": "ask", "reason_code": "human_gate_required", "matched_rule": "gate.money"}
    },
    {
      "name": "force push in prod is denied",
      "call": {"harness": "claude_code", "tool": "Bash", "command": "git push --force"},
      "agent": {"agent_class": "unknown", "status": "probation", "subagent": false},
      "expect": {"outcome": "deny", "reason_code": "policy_match", "matched_rule": "balanced.deny_prod_destructive"}
    }
  ]
}
```

A case's `call` is turned into an Action by the same normalizer and builders intake uses (R-7), never by a second copy. The compared fields are `outcome`, `reason_code` and `matched_rule`. Format and versioning **[DECIDE Q23]**.

### 17.2 Helper (3.24)

```python
from agentgovern.testing.golden import check_golden, record_golden
check_golden("tests/golden/support.json", policy="path/to/policy")   # raises GoldenMismatch (an AssertionError)
record_golden("tests/golden/support.json", policy="path/to/policy")  # writes the expect blocks
```

It runs offline: no daemon, no ledger, no network, the fake clock, and session state from each case's `agent` block. A pytest fixture `golden_decisions` is available with `pytest_plugins = ["agentgovern.testing.golden"]`; there is no auto-loaded plugin in 0.1.0 (the BX-15 plugin is 0.1.1) **[DECIDE Q23]**. A failure names the case, the file, the expected and actual outcome, and both rules:

```
golden flip: case "refund in prod asks" (tests/golden/support.json): expected ask by gate.money, got allow by tools.refund (policy sha256:…)
```

### 17.3 CI (3.21)

- Product golden sets live in `tests/fixtures/golden/<preset>/`. They run in the normal test suite and as a named CI step, so a policy change that flips one fails the build with the step name visible.
- **Planted flip (G17).** A test copies `balanced`, turns `balanced.deny_prod_destructive` from `forbid` into `permit`, runs the golden set three times, and checks that each run fails with the same output naming that rule and the case.
- An owner's own golden files are replayed by `check` when the manifest names them (§10.3).

## 18. Latency budget and benchmark (3.19, DE-8, X-6, G4)

### 18.1 Budget (local, warm, p99)

| Step | Budget | Measured (probe, §A) |
|---|---|---|
| snapshot check (stat fingerprint) | 0.5 ms | **[CONFIRM]** |
| session read (registry) | 2 ms | **[CONFIRM]** |
| context build | 0.5 ms | **[CONFIRM]** |
| Cedar, one pair, both phases | 0.5 ms | 0.11 ms |
| combine, shape, explain | 0.5 ms | **[CONFIRM]** |
| `decide`, one pair | 5 ms | **[CONFIRM]** |
| `decide`, worst shell line (84 distinct pairs) | 50 ms (the `evaluation_timeout` budget, Q17) | about 9 ms for Cedar alone, extrapolated |
| intake, ledger append (K31: ≤ 5 ms), reply | the rest | M2 numbers |
| whole guarded exchange | 100 ms (intake §6.4 deadline = DE-8) | |

PRD 12 §3 says the decision budget "excludes nothing: normalize, evaluate, budgets, explain", so the G4 number includes normalize.

### 18.2 Harness

`scripts/bench_decide.py` runs 1,000 warm-up and 10,000 measured decisions over the acceptance-matrix actions on the balanced preset, in one process, from Action to Decision including normalize. It also measures cold load and import time. It writes `tests/results/bench/decide-<os>-<arch>-py<ver>.json` as `agentgovern.results.v1` (PRD 14 §10), with `does_not_prove`: latency on other hardware, under concurrent load, hook process start-up (published separately, intake Q6), and end-to-end harness latency. CI runs it on Linux and macOS; G4 fails when p99 ≥ 100 ms. There is no results model in the code yet (Q26).

## 19. Seams for 0.1.0-M4

| M4 item | What M3 leaves for it |
|---|---|
| 4.1 explain | `Engine.evaluate(action, ctx)` is pure and records nothing; the snapshot keeps rule text by id; `policy-loaded` lists file digests |
| 4.2 actionability | `factors` with `matched` contributions (§4.5) |
| 4.3 shadow | the manifest `shadow` key is parsed and carried on the snapshot; `Decision.shadow` is set in one place, `shape.py` |
| 4.11 signing | the loader calls `verify(files) -> Verification` before parsing (always `unsigned` in M3); the failure path is one function that M4 changes to "keep last good" for signature failures |
| 4.14 alternatives | `Engine.evaluate` re-checks a candidate alternative; `Refusal.alternatives` renders them when present |

## 20. New events and reason codes

**Events** (new file `record/events/definitions_decide.py`; system events, `ctx` may be null like the recorder events) **[DECIDE Q15]**:

- `agentgovern.policy-loaded.v1`: `{policy {version, hash, posture, packs[]}, source: files | preset, root_kind: env | store, files [{path, sha256}], schema, schema_digest, pins {agentgovern, cedarpy, cedar, vocabulary, config}, shadow_requested}`
- `agentgovern.policy-load-failed.v1`: `{root_kind, hash, files [{path, sha256}], errors [{code, file, line, column, message}]}`; messages pass the redactor
- `agentgovern.policy-changed.v1`: `{from {version, hash}, to {version, hash}, reviewed: false, review: "unsigned"}`

`policy-fired.v1` is registered (M1) but M3 does not write it per decision: the decision record already names `matched_rule` **[DECIDE Q25]**.

**Reason codes** (Decide stage in `errors.py`):

| Code | Exit | Summary |
|---|---|---|
| `default_ask` | — (outcome decides) | No rule decided the action, so the posture default asks a human |
| `policy_evaluation_error` | FAIL_CLOSED | A policy rule failed to evaluate, so the call is denied |
| `policy_invalid` | USAGE | The policy files could not be parsed, validated or loaded |
| `policy_findings` | LINT_FINDINGS | `check` found problems that do not stop the policy loading |
| `tools_unresolved` | USAGE | `policy init --from-tools` could not import or read the tool list |

Existing codes reused: `policy_match`, `default_deny`, `unknown_action`, `irreversible_action`, `human_gate_required`, `agent_probation`, `engine_unavailable`, `policy_unavailable`, `evaluation_timeout`, `session_store_unavailable`, `policy_unsigned`, `human_approval_required`, `human_approval_timeout`, `init_conflict`, `command_not_available`.

**Config** (additive, PRD 16): `[policy] environment = "unknown"` (Q9). `AGENTGOVERN_POLICY_PATH` stays outside config (`config.py:44`).

## 21. Shared foundation (lands once, before parallel tickets)

One ticket, merged before any other M3 ticket starts:

1. **Reason codes** in `errors.py` (§20) and the regenerated `docs/reference/reason-codes.md`.
2. **Events**: `definitions_decide.py`, the three schemas in `schemas/` with changelogs.
3. **Config**: `[policy] environment`.
4. **Data files**: `data/policy/schema.cedarschema` (generated from the vocabulary, with its agreement test), an empty `gate.cedar` and empty preset files that later tickets fill.
5. **Dependency**: `cedarpy` in `pyproject.toml` and `uv.lock` (Q1); the dependency-count and import-time caps re-run.
6. **Module seams**: `candidate.py`, `combine.py`, `shape.py`, `failure.py`, and `cedar.py` (load handles, validate, evaluate, map results), with tests.
7. **Replace `NoPolicyDecider`**: `Engine` and `default_decider(store=None)`; the three call sites; until the loader lands the engine denies `policy_unavailable`, so behaviour does not change.
8. **CLI wiring**: `check`, `posture diff`, `policy init` and `init --posture` point at handler functions in their owning modules, which raise `command_not_available` until their ticket lands. Later tickets do not edit `cli.py`.
9. **`results.py`** (Q26).

## 22. Work split

| Ticket | Items | Owns | Depends on |
|---|---|---|---|
| T0 foundation | 3.1 | §21 files; `decide/engine.py`, `candidate.py`, `combine.py`, `shape.py`, `failure.py`, `cedar.py`; `errors.py`; `config.py`; `definitions_decide.py`; `cli.py` | — |
| T1 schema and context | 3.3, 3.8 | `decide/schema.py`, `context.py`, `session.py`; `data/policy/schema.cedarschema`; G3 matrix oracle | T0 |
| T2 policy files | 3.6, 3.7 | `decide/policy/*` | T0 |
| T3 gate, presets, diff | 3.9, 3.10, 3.11 | `decide/gate.py`, `posture.py`; `data/policy/gate.cedar`, `presets/`; `tests/fixtures/golden/<preset>/`; the scaffold step in `install.py` | T1, T2, T6 format |
| T4 policy from tools | 3.22 | `decide/generate.py` | T2, T3 |
| T5 refusals and wiring | 3.23, 3.20 | `decide/refusal.py`; `intake/claude_code/adapter.py`; `intake/langgraph/adapter.py`; `intake/pipeline.py`; `sdk.py`; `__init__.py` | T0 |
| T6 golden | 3.21, 3.24 | `testing/golden.py`; CI step | T1, T2 |
| T7 determinism and faults | 3.4, 3.5 | `tests/decide/test_determinism.py`, `test_fault_matrix.py`, `tests/fixtures/decide/faults/` | T1, T2 |
| T8 benchmark | 3.19 | `scripts/bench_decide.py`; `results.py` contents; CI job | T1, T2 |

T1, T2 and T5 can run in parallel after T0; T6, T7 and T8 after T1 and T2; T3 then T4 last. The AGENTS.md rule "one ticket at a time" applies to how the lead runs them; this table only says which could overlap.

## 23. Open questions [DECIDE]

| # | Question | Options | Recommendation |
|---|---|---|---|
| Q1 | Which Cedar binding, and how is it installed? | (a) `cedarpy` as a base dependency; (b) `cedarpy` as an extra; (c) `cedar-python` (needs Python ≥ 3.12); (d) write our own | (a), pinned `>=4.12.2,<4.13`, imported lazily. PRD 12 §1 lists "a Cedar evaluator binding" in the base install; `evaluate` must decide with no extra (BX-11) |
| Q2 | Where does the policy live? | (a) `AGENTGOVERN_POLICY_PATH`, else `<store>/policy/`; (b) a separate repo directory outside the store | (a); a set but missing env path denies `policy_unavailable`; top-level files only |
| Q3 | No policy files at the default root | (a) deny every call `policy_unavailable` (intake §7.4 reading); (b) the preset named by `[policy] posture` applies, labelled `source: preset` | (b). It makes WBS 2.22's "asks with no policy written" true and matches D-30 |
| Q4 | What happens to an action no rule matches? | (a) Cedar default deny only; (b) manifest `default = "deny" \| "ask"`, with new code `default_ask` | (b); `allow` refused; permissive allows through an explicit catch-all `permit` |
| Q5 | Preset content | the §12 table, or another | the §12 table |
| Q6 | D-31 terms with no 0.1.0 input: payment threshold, "protected targets", "unregistered secret references", "outside hosts" | define inputs now, or treat conservatively | conservative: every money action asks; every target in `prod`/`unknown` is protected; `secrets.read` is denied; HTTP writes fall to the posture default |
| Q7 | Gate content | D-31 list only; or D-31 plus every critical pair, declared irreversible/money and declared `human_gate` | the §11.1 table (the wider set) |
| Q8 | Lowering the gate in M3 | (a) refuse every waiver until signing (M4); (b) accept unsigned waivers, logged | (a), like `declaration_unsigned` today |
| Q9 | Where does `environment` come from, and which values? | (a) new `[policy] environment` key; (b) builder label; (c) derived from targets | (a), values `dev \| test \| staging \| prod \| unknown`, default `unknown`, treated as `prod` by shipped rules; owner code may set `resource.environment` |
| Q10 | Source of `agent_class` | (a) registry, set by a human; (b) the hook's `agent_type` | (a); fix the Claude Code adapter so `agent_type` is not used as the class |
| Q11 | Session state and `action_class` for undeclared actions | session: status and subagent only, or more; class: `unknown`, or a class column added to the vocabulary | status and subagent; `action_class = unknown` for undeclared actions (R-2) |
| Q12 | Declared tools in the schema | (a) composed `DeclaredTool` enum from `tools.toml`; (b) plain `Tool` plus a `check` lint for unknown names | (a); Cedar then rejects a mistyped tool name |
| Q13 | When does the engine reload policy? | (a) stat fingerprint on each decision; (b) only on `reload`/SIGHUP; (c) at most once a second | (a), plus (b) to force |
| Q14 | Version, pins, and `PolicyRef` before any load | version required or optional; pins on Decision or in an event; PolicyRef null or filled | version required; pins in `policy-loaded`; on a failed load `PolicyRef {version: "unavailable", hash: <hash of bytes read or "none">, posture}` |
| Q15 | "Unreviewed change" and the new events | one event with a flag, or `policy-loaded`, `policy-load-failed`, `policy-changed` | three events; every change is `reviewed: false` until M4 signing |
| Q16 | Code for a rule that fails at evaluation | new `policy_evaluation_error`, or reuse `engine_unavailable` | new code, so the operator sees a rule failed, not the engine |
| Q17 | How is `evaluation_timeout` detected? | post-hoc monotonic budget, a worker thread with a deadline, or none | post-hoc, 50 ms constant over `decide` |
| Q18 | `on_error = ask` | the ask keeps the failure code, or uses `human_approval_required` | keep the failure code, also in the pre-M6 ask→deny conversion |
| Q19 | Can Cedar rules produce `rate_limit`, `redact` or `stop` in 0.1.0? | yes through annotations, or no | no; contributors in 0.1.1; 3.1 shows all six with test contributors |
| Q20 | Annotation rules | `@reason_code` required or defaulted; which codes allowed; custom codes | required, from the four codes in §9.3; no custom codes in 0.1.0 |
| Q21 | Agent-facing text, `retryable`, explanation and factors | include rule id or not; templates per code or rule `@hint`; the retryable list; factor contribution values | per-code templates, no rule id; the §15.2 list; operator explanation per §4.5 with `matched`/`input` |
| Q22 | Names for the custom-loop API | `agentgovern.enforce` + `Refused`; or `guard`/`check_or_raise` + `PolicyDenied` | `enforce`, `aenforce`, `Refused` |
| Q23 | Golden format, location and pytest integration | registered JSON schema or file `format` key; auto pytest plugin or opt-in | `format: agentgovern.golden.v1` with a committed JSON schema; product sets in `tests/fixtures/golden/`; opt-in `pytest_plugins` |
| Q24 | Exit codes for breaking changes in `check` | all 2; all 14; loosening 2 and tightening 14 | loosening 2 (like PRD 19's "widening overlay"), tightening 14 |
| Q25 | Write `policy-fired` per decision? | yes for every match; only for deny/ask; no | no in 0.1.0; the decision record names the rule |
| Q26 | Add the `agentgovern.results.v1` model in M3? | yes, model and schema; or write plain JSON | yes; 3.19 is its first producer, and the schema is then fixed |
| Q27 | Shipped self-protection rule | forbid fs writes into the store and policy root, or nothing until 0.1.1 tamper triggers | yes, `gate.self_protect`; shell writes stay a known gap (the shell target is the command word) |
| Q28 | `shadow = true` from the generator, and re-runs | parse only, or refuse; re-run may edit rules or not | parse and record `shadow_requested`; decisions enforce until 4.3; `check` prints a note and stays clean; re-runs never edit a rule; `--check` exits 14 if pending |
| Q29 | How `init --posture` writes policy | through the install plan, or plain writes | install plan (backup, consent, uninstall); `init_conflict` on different existing files |
| Q30 | Cedar schema versioning | name-versioned with a copy in `schemas/` under the immutability check; or versioned by a field only | name-versioned; additive changes stay v1, removals and retypes need v2 |
| Q31 | `denied_by` for fail-closed denials | always `policy`; `system` for `FAIL_CLOSED` codes | `system` for `FAIL_CLOSED` codes |
| Q32 | LangGraph differences from the pipeline | keep, or align | align: `redact` admitted; decider exception = `engine_unavailable` |

## 24. Security and privacy

- **Policy files are untrusted input** to the parser (R-5, X-7). They are parsed by Cedar and the splitter, never executed. The fault matrix fuzzes them.
- **An agent can edit the repo.** PRD 06 says policy lives "outside anything the agent process can read or write" (`06-security-baseline.md:13`), while DE-11 loads it "from the repo" (`05-features.md:145`). M3 narrows the gap but does not close it: the hash is on every decision, every change writes `policy-changed` with `reviewed: false`, golden replays catch a flipped deny, and `gate.self_protect` denies file-tool writes into the store and policy root (Q27). Shell writes are not caught. Signed policy (4.11) closes it.
- **Fail closed** on every path in §8; `allow` is never a fallback.
- **`policy init --from-tools` runs user code.** CLI only, never in the daemon or a hook; it prints what it imports; it makes no network call.
- **No argument text** in refusals, explanations or factors. `target` is the short target intake already redacts.
- **Error messages** from Cedar can echo policy tokens. They pass `redact.DEFAULT` before any event, log or output.
- **Native dependency.** `cedarpy` is a compiled extension, mostly maintained by one person. It is pinned in `uv.lock` with hashes. A version bump is a pin change: it runs the determinism and golden suites.
- **No stdout from the engine.** `verbose` is never passed (§5.5).

## 25. Testing

Test-first per item. Each test names its requirement ids.

- **3.1:** each outcome shaped correctly, with test contributors for `rate_limit`, `redact`, `stop`; all 15 outcome pairs combined; the tie-break; required fields per outcome.
- **3.3:** annotations read; `@human_gate` permit gives `ask`; ids are `@id`; injection fixtures do not change outcomes (DE-5); no `cedarpy` import outside `cedar.py`; `import agentgovern` does not load it; no stdout during `decide`.
- **3.4:** 10,000 seeded fixtures, two processes, identical bytes; digest keyed by pins (§7).
- **3.5 (G2):** the §8.4 matrix and the fuzz run: 0 allows; the engine never raises; each fault has its distinct code; `on_error = ask` variants.
- **3.6:** malformed fixtures deny every call; `check` names file, line and column for parse, validation, annotation and manifest errors; the splitter agrees with Cedar on statement count; reload on change; a set but missing `AGENTGOVERN_POLICY_PATH` denies.
- **3.7:** the hash changes on any byte edit, file add or remove, gate change and new declared tool; `policy-loaded` and `policy-changed` written once per hash; a breaking-change fixture is reported with the right exit.
- **3.8 (G3):** the acceptance matrix in `tests/fixtures/decide/matrix.toml`: tool kind (harness, declared, MCP-annotated) × environment × pair × data class, about 6,300 cases per preset, with an oracle written from §11 and §12, not from the Cedar text. 100% must match.
- **3.9:** each gate row; an owner `permit` cannot lower it; a waiver fails `check` (exit 2) and denies at runtime.
- **3.10:** each preset passes its golden set; the scaffold is written through the install plan and removed by `uninstall`.
- **3.11:** a diff fixture with kept, overridden, missing and added rules.
- **3.19 (G4):** the results file exists and p99 < 100 ms on Linux and macOS CI.
- **3.20:** daemon plus hook client with a captured payload and a denying policy (§16); LangGraph `redact` admitted; decider exception gives `engine_unavailable`.
- **3.21, 3.24 (G17):** the planted flip fails three times with the same message naming rule and case; the helper runs offline (no socket, no network).
- **3.22:** generated policy asks on money and irreversible tools, allows reads, denies unknown tools, and `check` is clean; a re-run after adding one tool adds only that tool's rule; a reclassified tool is shown, not written; unknown tools are listed.
- **3.23:** scripted LangGraph run replans after a deny; no unhandled exception; no argument text in any refusal; the `retryable` table; the static deny agrees with the renderer.

Coverage ≥ 95% on M3 modules (3.C).

## 26. Docs this milestone produces (3.D)

`docs/design/decide.md` (this) · `docs/guides/policy.md` (writing rules, presets, the gate, `check`, golden decisions) · `docs/reference/cedar-schema.md` (§6, generated from the schema file) · `docs/reference/policy-init.md` (§14) · `docs/reference/refusals.md` (§15, per adapter) · `docs/reference/reason-codes.md` (regenerated) · traceability rows. The 3.D task names "golden decisions" but the planned list has no file for it; proposed: a section in `docs/guides/policy.md`.

## A. Cedar binding evaluation (2026-12-04)

**Candidates on PyPI.**

| Package | Version | License | Notes | Verdict |
|---|---|---|---|---|
| `cedarpy` | 4.12.2 (2026-10-14) | Apache-2.0 (LICENSE in the wheel; the PyPI license field is empty) | wraps `cedar-policy` 4.12.0 (SBOM in the wheel); no runtime dependencies; `requires_python >=3.10`; wheels for CPython 3.11 to 3.14 on macOS x86_64 and arm64, manylinux x86_64 and aarch64, Windows amd64, plus an sdist; no musllinux wheels; releases since 2023-07; repo last pushed 2026-12-01, not archived; mostly one maintainer; README says it is not officially supported by AWS or the Cedar team | proposed |
| `cedar-python` | 0.1.4 (2026-01-20) | Apache-2.0 | requires Python ≥ 3.12 (this project supports 3.11); depends on click and pydantic-settings; no line or column either | rejected |
| `cedarling-python` | 2.6.26 | — | Linux x86_64, CPython 3.10 to 3.12 only | rejected |
| `cedar`, `pycedar`, `cedar-policy` | — | — | unrelated or placeholders | rejected |

The Cedar language version is 4.x through the crate **[CONFIRM]**: the binding has no API that reports it.

**API used.** `is_authorized` (with `schema=`), `validate_policies`, `policies_to_json_str`, `PolicySet.from_json_str`, `Schema.from_str`, `Entities.from_json_str`. Results: `decision` (Allow, Deny, NoDecision), `diagnostics.reasons`, `diagnostics.errors`.

**Measurements.** `cedarpy` 4.12.2 on an Apple-silicon laptop, macOS, 10,000 calls after warm-up. The fixture is a schema with all 84 vocabulary pairs and 14 domain groups, and 10 rules. Laptop numbers only; G4 needs the CI results file.

| Measure | 3.11 | 3.12 | 3.13 |
|---|---|---|---|
| warm, handles and schema, p50 / p95 / p99 | | 0.054 / 0.058 / 0.062 ms | p99 0.061 ms |
| warm, both phases (owner set + gate set), p99 | 0.115 ms | 0.113 ms | 0.114 ms |
| cold: schema parse + policy parse + validate + rebuild + entities + first decision | 8.2 ms | 5.1 ms (2.8 + 0.24 + 1.17 + 0.55 + 0.09 + 0.18) | 7.3 ms |

Other warm p99 on 3.12: without a schema 0.044 ms (unsafe, §5.5); entities passed as a list 0.083 ms; policy text re-parsed per call 0.18 ms; batch of three 0.17 ms; 60 rules 0.079 ms. 3.11 p99 for the single-request warm case was 0.061 ms.

**Import time** (`-X importtime`, median of 20 runs, Python 3.12): `import cedarpy` 15.9 ms (in-process timer 9.2 to 9.6 ms); `import agentgovern` 6.7 ms; `import agentgovern.decide.engine` 49.2 ms today, 54.3 ms with `cedarpy`. GB6's cap is 200 ms. Lazy import keeps `import agentgovern` unchanged.

**Dependencies.** A clean environment with the current base dependencies installs 9 distributions transitively (annotated-types, cffi, cryptography, packaging, pycparser, pydantic, pydantic-core, typing-extensions, typing-inspection). Intake Q25 recorded 8 **[CONFIRM]** the difference. With `cedarpy`: 10, under GB6's 15.
