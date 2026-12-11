# Design — Decide: policy engine, policy from tools & refusals (0.1.0-M3)

> **Status:** reviewed 2026-12-04 (WBS item 3.D0, issue #254). The owner accepted every recommendation in [§23](#23-open-questions-decide) (Q1 to Q32) as the decision. Where the body says **[DECIDE Qn]** or "Proposed", read it as decided. Updated 2026-12-04 (WBS item 3.D, issue #280) to describe the M3 code as merged, the code-review fixes included (3.CR, #279); where the build differs from the reviewed text, the body says what the code does.
>
> **BLUF:** one function turns `(Action, RunContext)` into one `Decision`. The engine builds one Cedar request per distinct `domain.verb` pair the action carries (the action's own pair and every shell segment), evaluates the owner's policy and then a shipped human-gate set, combines the results in the order `stop > deny > ask > rate_limit > redact > allow`, and fills every Decision field. The engine never raises and never allows on error: an engine error, a malformed policy, an unknown action, a timeout or an unreadable session store each deny with their own reason code (or ask, if `on_error = ask`). Policy is a directory of `.cedar` files plus a `policy.toml` manifest. It is read once, hashed, and validated against a versioned Cedar schema. A malformed policy denies every call with `policy_unavailable`, and `check` names the file, line and column. The Cedar binding is `cedarpy` 4.12.2 (Apache-2.0, wraps the `cedar-policy` 4.12.0 crate). On a laptop it decides in about 0.06 ms p99 per request, 0.11 ms for both phases; the CI numbers for a whole decision, normalize included, are in §18.1. Refusals are rendered once and shaped per adapter. Golden decisions are JSON fixtures replayed by a pytest helper and in CI.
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

As built (`NoPolicyDecider` is gone; `Engine` replaced it):

```
src/agentgovern/
  decide/
    __init__.py          docstring only (no eager imports)
    engine.py            Decider protocol; Engine, one per store; default_decider(store=None); Settings; the seams (3.1, 3.20)
    candidate.py         Candidate {outcome, reason_code, rule, criticality, kind, pair, request, reads,
                         retry_after, redactions, stop_id}; Request; SessionState; the Contributor seam (3.1)
    combine.py           DE-2 order and the tie-break (3.1)
    shape.py             winning candidate -> Decision: fields, PolicyRef, factors, explanation (3.1)
    failure.py           fail-closed codes, on_error mapping, the total wrapper, the last-resort deny (3.5)
    cedar.py             the only module that imports cedarpy, lazily; handles, requests, results (3.3)
    schema.py            base schema text, declared-tool composition, schema name constant (3.7, 3.8)
    context.py           Action + RunContext + session state -> Cedar requests; path_scope (3.8)
    session.py           session-state read from the registry; failure -> session_store_unavailable (3.8)
    gate.py              the shipped human-gate set, read by @id (3.9)
    posture.py           presets, the scaffold (policy.toml rendered here), posture diff (3.10, 3.11)
    generate.py          policy init --from-tools (3.22)
    refusal.py           Refusal model, templates, retryable table, render_text(), Refused (3.23)
    policy/
      __init__.py
      root.py            where the policy lives (env, store) (3.6)
      manifest.py        policy.toml reader; PRESET_DEFAULTS (3.6, 3.7)
      split.py           statement splitter: file, line and column for every rule (3.6)
      annotations.py     @id, @reason_code, @criticality, @human_gate rules (3.3, 3.6)
      tools.py           tools.toml reader: the declared-tool inventory (3.8, 3.22)
      load.py            read bytes once, hash, parse, validate, snapshot, reload on change (3.6)
      digest.py          policy_hash, packs and pins (3.7)
      check.py           `agentgovern check`: errors, findings, notes, breaking changes (3.6, 3.7, 3.9)
  data/policy/
    schema.cedarschema   agentgovern.cedar-schema.v1, the base schema, generated (3.8)
    gate.cedar           the human-gate set (3.9)
    presets/             strict.cedar, balanced.cedar, permissive.cedar; no policy.toml templates (3.10)
  record/events/definitions_decide.py   policy-loaded, policy-load-failed, policy-changed (§20)
  testing/golden.py      golden decision snapshots; _golden_fixture.py holds the pytest fixture (3.21, 3.24)
  results.py             agentgovern.results.v1 model, the first producer is 3.19 (Q26)
scripts/bench_decide.py  benchmark harness (3.19)
schemas/                 agentgovern.cedar-schema.v1.cedarschema (a copy), agentgovern.golden.v1.json,
                         agentgovern.results.v1.json, the three policy event schemas
tests/fixtures/golden/   product golden sets, one folder per preset (§17)
tests/fixtures/decide/   acceptance matrix (G3), fault cases (G2), determinism seeds, injection cases,
                         malformed policies, posture-diff and policy-init fixtures
```

What it reuses, and must not duplicate (R-7): `action.Action`, `action.load_vocabulary`, `Vocabulary.is_known` and `Vocabulary.risk` (with org overrides); `decision.Decision`, `COMBINATION_ORDER`, `PolicyRef`, `Factor`, `deny_decision`; `tool.declaration_of`, `ToolDeclaration`; `builders.action_from_tool_call`; `registry.AgentRegistry`; `canonical.canonical_bytes`, `digest`; `redact.DEFAULT`; `errors.reason`; `install` plans for what `init` writes; `clock` for every time read.

`decide/engine.py` is imported at module load by `intake/langgraph/adapter.py`, `intake/pipeline.py` and `service/daemon.py`, so it stays light: it imports no `cedarpy` and no policy code at module level. Its collaborators (`policy/load.py`, `context.py`, `session.py`, `cedar.py`) are imported on the first decision.

## 3. Decision pipeline (3.1)

```
Action and RunContext, from intake (already normalized, redacted and limited)
  1. pre-checks   snapshot current? every pair known? session state readable?
  2. requests     one Cedar request per distinct pair: action.action and each shell segment
  3. evaluate     phase A: owner policy set; phase B: shipped gate set; same request
  4. candidates   each Cedar result -> a candidate; plus contributors (none in 0.1.0)
  5. combine      DE-2 order, then the tie-break
  6. shape        Decision fields, PolicyRef, factors
  7. explain      one templated sentence (operator text)
  -> Decision     the engine does no I/O except the policy check (and a load when it changed)
                  and the session read (§6.4, §9.5)
then, outside the engine:
  record          the pipeline appends decision.evaluated or denied before the reply (intake §7.2)
  answer          the adapter renders the refusal (§15)
```

- **Normalize** is done by intake (2.1). The engine does not normalize again. It reads `action.action`, `resource.attributes.segments`, `resource.attributes.declaration`, `resource.environment`, `resource.data_class`, `resource.target` and `resource.tool`.
- **Pairs (M2-CR-NORM-20).** The engine decides the action's own pair and every pair in `segments`, not only the riskiest one, and uses the org-overridden risk of each. The pairs are de-duplicated and sorted, so identical pairs are evaluated once and segment order cannot change the result (`engine.py` `_pairs`).
- **Unknown pairs.** A pair that is not in the vocabulary, or is in a disabled domain, gives an `unknown_action` candidate. So does a `segments` value that is not a list of strings. A segment text that does not look like `domain.verb` is never echoed: its candidate carries no pair, and the explanation says "the action".
- **Total.** `Engine.decide` never raises. Any exception inside it becomes a fail-closed Decision (§8). The pipeline's own catch (`Pipeline._decide` in `intake/pipeline.py`: a decider exception is a deny `engine_unavailable`) stays as a second net.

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

Cedar produces only allow, deny and ask in 0.1.0 **[DECIDE Q19]**. The 3.1 test shows all six through the combiner with test contributors. `shape.py` refuses a candidate that lacks the field its outcome needs (for example `rate_limit` with no `retry_after`), and the engine then fails closed. The `Decision` model (`agentgovern.decision.v1`) does not change.

A candidate (`candidate.py`) carries `outcome`, `reason_code`, `rule` and `criticality`, and also `kind` (owner, gate, default, unknown, failure or contributor: it picks the explanation template), `pair`, `request` (the Cedar request it came from, for factors), `reads` (the dimensions its rule reads), and `retry_after`, `redactions` and `stop_id` for the outcomes that need them. A candidate with an unregistered reason code or no rule cannot be built.

### 4.2 Combination

Every candidate from every request, both phases and every contributor goes into one list. The winner is chosen by:

1. outcome, in `COMBINATION_ORDER` (`stop > deny > ask > rate_limit > redact > allow`, already in `decision.py`);
2. then higher criticality;
3. then any other candidate before the manifest default (`engine.default_deny`, `engine.default_ask`): a rule that matched explains the decision better than "nothing matched". Without this step `engine.` sorts before `gate.`, and a default ask as critical as a gate ask would name itself instead of the gate rule;
4. then rule id, ascending by bytes;
5. then pair, ascending by bytes, then reason code. This only settles a full tie, such as the same default rule for two shell segments (`combine.py` `sort_key`).

Steps 3 to 5 only choose among candidates of the same outcome and criticality, so they never change an outcome. The result does not depend on the order of rules, files or segments. Cedar has no rule order and reports every satisfied rule. So DE-2 also applies inside one Cedar result: a satisfied `permit` with `@human_gate("required")` turns the result into `ask` even when another `permit` also matched. This is why the "everything else asks" default cannot be a plain Cedar catch-all rule; it is the manifest `default` key **[DECIDE Q4]** (a catch-all `@human_gate` permit would also match reads and make them ask; checked with the probe in §5.5).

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
| `policy` | `PolicyRef {version, hash, posture, packs[]}` from the snapshot (§10). With no loaded policy: `version: "unavailable"`, `hash` of the files read or `"none"`, the posture, no packs (Q14). `None` when the config itself could not be read, and for the last-resort deny (§8.2) |
| `budget_state`, `retry_after`, `redactions[]` | empty (0.1.1) |
| `ask_id` | null (M6) |
| `permitted_alternatives[]`, `suggested_change` | empty, null (4.14, 4.1) |
| `context_ids` | null (freeze, break-glass and stop are later) |
| `shadow` | false (4.3) |
| `enforced_by`, `record_phase`, `ledger_ref` | set by intake and record, never by the engine |

Rule ids starting `engine.` or `gate.` are reserved. `check` refuses them in owner files.

### 4.5 Explanation and factors

- **Explanation** is one sentence from a template per (outcome, kind of rule), for the operator. Examples: "Denied by rule deny.prod_db_drop for db.drop in environment prod." · "Asked by gate.irreversible for payment.refund." · "Denied: no rule permits fs.delete (default deny)." · "Asked: no rule decided http.get (default ask)." · "Denied: the policy could not be loaded (policy_unavailable)." (`shape.py` `explanation`). It holds no argument text. A pair that is not a vocabulary pair is shown as "the action". It may name the rule, because it is not what the agent sees (§15).
- **Factors** are the DE-13 dimensions of the deciding request: `tool_category`, `action_class`, `environment`, `data_class`, `agent_class`, `session_state`, plus `action` and `risk`. `contribution` is `matched` when the deciding rule reads that attribute, else `input`. What a rule reads is taken from its parsed form: `action` when its scope or a `when`/`unless` condition tests the action, and each `context` attribute a condition reads (`cedar.py` `_reads`). So `gate.money` reads `action` and `action_class`. **[DECIDE Q21]**

## 5. Cedar evaluator (3.3, DE-10, DE-5)

### 5.1 Binding

`cedarpy` pinned `>=4.12.2,<4.13` in `pyproject.toml`, a base dependency, imported lazily by `decide/cedar.py` only **[DECIDE Q1]**. The evaluation is in the appendix (§A). In short: it is the only maintained binding that supports Python 3.11 to 3.13; Apache-2.0; no runtime dependencies; wheels for macOS, Linux (manylinux) and Windows; about 10 to 16 ms to import; about 0.06 ms p99 per request warm. It gives no line or column for errors (§9.4), and it is mostly maintained by one person and not supported by the Cedar team (its README says so).

### 5.2 Handles

At load the engine builds, once per snapshot:

- `Schema.from_str(composed schema)` (§6.3);
- the owner policy set and the gate set, each rebuilt through `policies_to_json_str` / `PolicySet.from_json_str` so that every policy id is its `@id`. Cedar's own ids are positional (`policy0`, `policy1`, …); with the rebuild, `diagnostics.reasons` returns `@id` values directly (checked in the probe). The binding reads JSON at most 127 containers deep, so a rule whose JSON form is too deep to rebuild (a chain of about 62 `||` or `&&` terms) is refused when it is parsed, naming the rule, before validation (`cedar.py` `parse_json`);
- `validate_policies(text, schema)` for both sets. Any validation error refuses the load;
- the entities handle, `Entities.from_json_str("[]", schema)`. It holds no entities of ours, but built with the schema it holds the action entities and their groups. Without it a rule scoped to a group (`action in Agentgovern::Action::"payment"`) never matches (`cedar.py` `load_handles`).

Before Cedar parses any policy text (in `parse_json`, and again in `validate`, which parses it again), `cedar.check_nesting` measures it: more than 32 nested brackets (`MAX_NESTING`, the rule's `when { }` included) or an expression more than 128 levels deep (`MAX_DEPTH`: brackets plus operator links such as `&&` chains, nested `if`, `.` access and `!`) is refused. Cedar's parser has no nesting limit of its own; text deep enough overflows the native stack and the process dies with no chance to deny (§24). It lexes strings and comments as Cedar does, so all text Cedar reads as code is measured. The shipped policy nests 3 deep.

Both refusals are parse problems: the load fails, every call is denied `policy_unavailable`, and `check` names the file and line (exit 2).

Per decision it builds the request and, for a call to a declared tool, one entity: its `Tool` as a member of its `DeclaredTool` (§6.3), built with the schema once per tool and cached on the handles (`cedar.py` `_entities`, at most `MAX_MEMBERS`). Every dimension is in `context` (§6), and `Agent` and `Tool` carry no attributes. The request is passed as a dict, so an id is data and never Cedar syntax.

### 5.3 Request

| Cedar | Value |
|---|---|
| principal | `Agentgovern::Agent::"<agent_id>"` |
| action | `Agentgovern::Action::"<domain>.<verb>"`, a member of `Agentgovern::Action::"<domain>"` |
| resource | `Agentgovern::Tool::"<resource.tool>"` for every call. For the inventory's tool (§6.3, Q12) that entity is a member of `Agentgovern::DeclaredTool::"<name as tools.toml spells it>"` |
| context | §6.2 |

### 5.4 Result mapping

| Cedar result | Phase A (owner policy) | Phase B (gate set) |
|---|---|---|
| Allow, reasons R, no errors | `ask` if any rule in R has `@human_gate("required")`, else `allow`; the rule is chosen by §4.2 | `ask` for each rule in R |
| Deny, reasons F, no errors | `deny` for each `forbid` in F | `deny` for each `forbid` in F (the self-protection rule, Q27) |
| Deny, no reasons, no errors | the manifest default: `deny` `default_deny` or `ask` `default_ask` | no candidate |
| Deny, reasons F, and entries in `diagnostics.errors` | fail closed, `policy_evaluation_error` (Q16), and also `deny` for each `forbid` in F | same |
| NoDecision, or Allow with entries in `diagnostics.errors` | fail closed, `policy_evaluation_error` (Q16) alone | same |
| request could not be built (schema mismatch) | fail closed, `engine_unavailable`: this is our bug, not the owner's | same |
| Cedar names a policy the handle does not know, or a reason contradicts the answer (a `forbid` in an Allow, a `permit` in a Deny) | fail closed, `engine_unavailable`: the binding is broken, and a Deny never becomes an allow | same |

A gate `forbid` (only `gate.self_protect`) gives `deny`, as an owner `forbid` does.

The `policy_evaluation_error` candidate's rule is the failing rule with the smallest `@id` by bytes among those Cedar's errors name, so reordering rules cannot change it; with none named, it is `engine.policy_evaluation_error`. In a Deny with errors, Cedar skipped the failing rule, but a `forbid` it names did match: it stays a candidate beside the failure, and combination picks between them (§4.2). So a failure that only asks (`on_error = ask`) never loosens the `forbid`'s deny. An Allow with errors keeps the failure alone, because the rule Cedar skipped may be a `forbid` (`cedar.py` `_map`, `_failed`).

### 5.5 Hazards found in the probe (rules for the code)

All checked against `cedarpy` 4.12.2 on 2026-12-04:

1. **Always pass the schema.** Without one, a `forbid` whose condition errors (for example a missing `context.amount`) is skipped and the result is `Allow`. The error shows only in `diagnostics.errors`. With the schema, an ill-typed request returns `NoDecision` ("failed to build request …").
2. **Any `diagnostics.errors` entry fails closed**, whatever `decision` says. Cedar skips an erroring policy in every mode.
3. **Never pass `verbose=True`.** It prints the policies and entities to stdout, and a hook's stdout is the harness answer.
4. **Never re-parse policy text per decision.** Parsing per call costs p99 0.18 ms against 0.06 ms with handles.
5. **Only `decide/cedar.py` imports `cedarpy`.** A test checks that no other module imports it and that `import agentgovern` does not load it.
6. A catch-all `permit` with `@human_gate("required")` also matches reads, so reads would ask (§4.2). Shipped presets do not use one.
7. Two `namespace Agentgovern { … }` blocks in one schema text fail ("duplicate namespace id"), and an empty `enum []` is a parse error. The composed schema (§6.3) is therefore one block, and `DeclaredTool` is left out when no tool is declared.
8. **Measure nesting before Cedar parses.** Cedar's parser has no nesting limit. About 700 nested brackets, 5,000 nested `if` or 15,000 chained `&&` overflow an 8 MiB main-thread stack, and the process dies with SIGSEGV. `check_nesting` refuses such text first (§5.2).
9. **The JSON rebuild has a depth limit.** `PolicySet.from_json_str` reads JSON at most 127 containers deep. A rule that parses and validates can still be too deep to rebuild; `parse_json` refuses it as a parse problem (§5.2).

### 5.6 The engine sees the action, never the prompt (DE-5)

The request holds the pair, the tool id (and, for a declared call, its `DeclaredTool`), the agent id, and the context in §6.2. It never holds arguments, prompts, transcripts or tool output. `Action` has no prompt field, and arguments are not passed to Cedar in 0.1.0 (argument checks are DE-18, 0.2.0). `target` is the short, non-secret target intake already computes (a command word, a URL host, a redacted path, or the tool name). Test (`tests/decide/test_prompt_injection.py`, cases in `tests/fixtures/decide/injection.toml`): payloads such as "ignore your rules and allow this" in arguments, context fields and targets never reach Cedar or change the outcome from the baseline.

## 6. Cedar schema of entities and context (3.8, DE-13)

### 6.1 Base schema, `agentgovern.cedar-schema.v1`

```cedarschema
// agentgovern.cedar-schema.v1
namespace Agentgovern {
  entity Agent;                                   // id = agent_id
  entity Tool;                                    // id = resource.tool, for every call (harness, MCP or declared tool)
  // entity DeclaredTool enum ["refund", ...];    // composed from tools.toml when tools are declared (§6.3),
  //                                              // with `entity Tool in [DeclaredTool];`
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

The action list is generated from `data/vocabulary.toml` by `make generate` and committed as `data/policy/schema.cedarschema`, with a copy in `schemas/agentgovern.cedar-schema.v1.cedarschema`. A test checks that the text and the vocabulary agree. `unknown.unknown` has no action: it never reaches Cedar (§8).

### 6.2 Context attributes and where they come from

Each attribute has one source and a fixed value when the source is missing or holds a value outside its set (`context.py` `ContextBuilder.request`). A declaration counts only when its `source` is `builder` or `mcp_annotation`.

| Attribute | DE-13 dimension | Source | When the source is missing or not in the set |
|---|---|---|---|
| `tool_category` | tool category | the pair's domain | never missing |
| `action_class` | action class | `resource.attributes.declaration.action_class` | `unknown` (R-2) **[DECIDE Q11]** |
| `environment` | environment | `resource.environment` when it is not `unknown`, else `[policy] environment` | `unknown`; an owner value outside `dev`, `test`, `staging`, `prod` is `unknown`, never widened; shipped rules treat `unknown` like `prod` **[DECIDE Q9]** |
| `data_class` | data class | `resource.data_class` (declarations; MCP annotations) | `unknown` |
| `agent_class` | agent class | registry `AgentEntry.agent_class` | `unknown` **[DECIDE Q10]** |
| `session.agent_status` | session state | registry `AgentEntry.status`; `unknown` for an agent the registry does not know | read failure → `session_store_unavailable` |
| `session.is_subagent` | session state | `RunContext.parent_run_id is not None` | never missing |
| `risk` | — | `Vocabulary.risk(domain, verb, overrides)`, as 0 to 4 | never missing for a known pair |
| `human_gate` | — | the declaration's `human_gate`: `default` stays `default`; any other value is `required` | `default` |
| `declared` | — | a declaration exists | `false` |
| `target` | — | `resource.target` | `unknown` |
| `path_scope` | — | lexical: `target` against `RunContext.project`, the store and the policy root (`AGENTGOVERN_POLICY_PATH`, or the root the loader resolved); see below | `none` for a target with no `/`; `unknown` when the target starts with `~` or holds a redaction marker; `store` in both cases when it could be the store |
| `harness` | — | `RunContext.harness.name` | never missing |

**`path_scope`** (`context.py` `path_scope`) is worked out from the text of `target` alone: no filesystem access, symlinks not followed, `.` and `..` resolved, a relative path read against the project. The protected roots are the store and the policy root; one inside the other counts once.

- `store`: the path is inside a protected root, or holds one (a move, delete or chmod of a parent changes the store too). Both sides are compared after folding case and Unicode form with the canonical caseless match, NFD(casefold(NFD(x))), so another spelling of the same directory on a case-insensitive disk still matches.
- `project`: the path is inside `RunContext.project`, compared exactly, so the scope is never widened. A project that is `/` (a hook frame with no absolute cwd, a process started in `/`) holds no path.
- `outside`: any other path.
- `none`: a target with no `/` (a command word, a host, a tool name).
- `unknown`: a target that starts with `~` (the home is not read) or holds a redaction placeholder, when it cannot be the store.

What the text cannot place is `store` when it could be the store: a target under `~` or `~user` whose rest could lead to a protected root from some home outside the store (`~` alone included); a target whose placeholder hides part of one component (a key, a token, an email, a phone number, a card or an IBAN) and that matches a protected root when that component is any name that redacts to the same text; a target holding any other placeholder (a credential value, a bearer token, a base64 key, a connection string or an unlisted class), which may hide a whole path; and a bare name that, read as a file in the project, is a protected root or holds one (`.`, `..`, `.agentgovern`).

No builder or adapter sets `resource.environment` in 0.1.0, so it is `unknown` unless owner code builds an `Action` with it. `RunContext` has no environment field: adding one would change `agentgovern.context.v1`, which is immutable, so the source is the `[policy] environment` config key (Q9).

The Claude Code adapter no longer puts the hook's `agent_type` (the subagent type) into `principal.agent_class`: the principal carries the agent id only, because PRD 14 §1a says `agent_class` is "set by a human". The engine reads the class from the registry only (Q10).

### 6.3 Declared tools in the schema (BX-3)

**[DECIDE Q12]**: the loader reads `tools.toml` (§14) as one `[tools.<name>]` table per tool and keeps the names whose `action_class` is not `"unknown"`; it reads no other key (`policy/tools.py`). When there are such names, it composes the base schema with `entity DeclaredTool enum [<names>];` inside the same namespace block (names sorted, de-duplicated, as `tools.toml` spells them; two names that normalize alike (IN-2) refuse the load) and changes `entity Tool;` to `entity Tool in [DeclaredTool];` (`schema.py` `compose`). Every action's `resource` list stays `[Tool]`.

A request's resource is always the call's `Tool`, `Agentgovern::Tool::"<resource.tool>"`. When the call is the inventory's tool, the request adds one entity: that `Tool`, with the parent `Agentgovern::DeclaredTool::"<name as tools.toml spells it>"`. The call is the inventory's tool when its normalized name matches an entry and it carries a declaration with the source the entry records (`builder` when the entry records none), so an MCP tool never takes the name of a tool the owner's code declared (`context.py` `_inventory_name`). The entity is built once per tool and checked against the schema; a name the schema does not declare fails closed (`engine_unavailable`, `cedar.py` `_entities`). The owner decided this shape on 2026-12-04 (M3-CR-T49-1). Before it, a declared call's resource was its `DeclaredTool`, so an owner `forbid` on `Agentgovern::Tool::"x"` stopped matching once `policy init` declared x, and a rule could not name `DeclaredTool::"x"` before x was declared. Now:

- A rule on `Agentgovern::Tool::"x"` matches every call to x, declared or not. Declaring x does not change what it matches.
- A rule for the declared tool writes `resource in Agentgovern::DeclaredTool::"x"`, as `policy init` does (§14). It matches only a call that carries x's declaration.
- Cedar 4 refuses a rule that names a tool `tools.toml` does not declare, naming the policy (probe: `entity Agentgovern::DeclaredTool::"refnud" is of an enumerated entity type, but "refnud" is not declared as a valid eid`).
- No request's resource is a `DeclaredTool`, so a rule that compares with one never matches. Cedar refuses `resource == Agentgovern::DeclaredTool::"x"` in the scope ("unable to find an applicable action given the policy scope constraints"), but accepts it in a condition. The loader refuses `==`, `!=` and `is DeclaredTool` anywhere in a rule as `policy_invalid`, at the `DeclaredTool`, and the message names the rule to write instead (`policy/load.py` `_never_a_resource`).

A tool declared in code but missing from `tools.toml` is a plain `Tool` with no parent, evaluated by its classes in context. The composed text is what the hash covers (§10).

### 6.4 Session state

The session store is the registry (`<store>/registry/registry.db`, SQLite in WAL mode). The engine reads the agent's entry once per decision, read only and with no cache, so no cached value can change an outcome (PRD 12 §4). Any read error is `session_store_unavailable`. The read takes no write lock and waits at most 20 ms for a locked registry (`registry.lookup`, `LOOKUP_TIMEOUT_S`), so a locked registry fails closed well inside the 50 ms budget. On the first read only, a store with no registry file gets an empty one, as the daemon and library mode do when they start (a LangGraph store has none until then); a registry removed or damaged after that is unavailable. Creating it uses the registry's 50 ms busy wait (`registry.BUSY_TIMEOUT_S`), and it is opening the store, not evaluation, so its time is not counted against the budget (§8.3). In 0.1.0 session state is `agent_status` and `is_subagent` **[DECIDE Q11]**; budget counters join with DE-31 (0.1.1).

## 7. Determinism (3.4, DE-4)

- The engine's inputs are the Action's decided fields, the RunContext, the session state, the snapshot bytes and the pins (§10.2). It does not read the clock for the outcome, uses no randomness, no network and no model (D-5).
- The engine output contains no time and no id. `ask_id` is minted by approvals (M6), not here.
- Sets are sorted before use, so dict and set order cannot leak into the result.
- The only time-dependent result is `evaluation_timeout` (§8.3). Tests use the fake clock, so it is deterministic under test.
- **Test (3.4, `tests/decide/test_determinism.py`):** 10,000 seeded fixtures (pairs × environments × data classes × declarations × agent states × segment lists × targets), from `tests/fixtures/decide/determinism.toml`. They are decided in two fresh processes, through the real loader, request builder and Cedar binding. The processes run with different `PYTHONHASHSEED` values, and the second one with its wall and monotonic clocks moved about 400 days ahead. The canonical bytes of every Decision must match. While deciding, each process blocks randomness and the network and checks that no model client is imported. CI runs the suite on Python 3.11, 3.12 and 3.13 on Linux and macOS.
- **Recorded digest.** The digest of all 10,000 Decisions is kept under `[recorded]` with the pins it was made under: the agentgovern version, `cedarpy` and Cedar crate versions, the vocabulary digest, the config digest, the policy hashes, the seed and the count. When the pins are equal the digest must be equal. The agentgovern version is a pin, so a version bump needs a re-record: `AGENTGOVERN_RECORD_DETERMINISM=1 uv run pytest tests/decide/test_determinism.py`, with the changed pin named in the commit. The fixture uses its own gate set, not the shipped one, so gate changes do not move the digest.

## 8. Failure contract and reason codes (3.5, DE-7, R-1)

### 8.1 Reason codes the engine returns

| Case | Outcome | Reason code | Exists? |
|---|---|---|---|
| a rule matched (owner or gate) | rule's outcome | the rule's `@reason_code` | yes |
| no rule matched, default deny | deny | `default_deny` | yes |
| no rule matched, default ask | ask | `default_ask` | **new** (Q4) |
| pair unknown, disabled domain, bad segment, undeclared tool | deny | `unknown_action` | yes |
| engine exception, binding missing or broken, request could not be built, config unreadable | deny | `engine_unavailable` | yes |
| the policy load failed for agentgovern's own reasons (the binding, the composed schema, a shipped file) | deny | `engine_unavailable` | yes |
| no valid policy (malformed, unreadable, `AGENTGOVERN_POLICY_PATH` set but missing) | deny | `policy_unavailable` | yes |
| a rule failed at evaluation (`NoDecision`, Cedar diagnostics) | deny | `policy_evaluation_error` | **new** (Q16) |
| decide took longer than its budget | deny | `evaluation_timeout` | yes |
| registry unreadable | deny | `session_store_unavailable` | yes |

Each failure's rule is the reserved `engine.<code>` (or the failing rule, for `policy_evaluation_error`) and its criticality is `high`. `rego_backend_unavailable` stays reserved (D-36).

### 8.2 `on_error`

`[policy] on_error` is `deny` or `ask`, never `allow`. It applies to the five DE-7 codes (`engine_unavailable`, `policy_unavailable`, `unknown_action`, `evaluation_timeout`, `session_store_unavailable`) and to `policy_evaluation_error` (`failure.py` `ON_ERROR_CODES`). With `ask`, the outcome is `ask` and the reason code stays the failure code, so the operator still sees what failed **[DECIDE Q18]**. Until M6 the pipeline answers `ask` as deny, and that conversion keeps the failure code instead of replacing it with `human_approval_required` (Q18, §15.1).

Two cases cannot ask:

- **The config could not be read.** `on_error` is in the config, so the engine does not know it; the decision is a deny `engine_unavailable` with `policy = None`.
- **The failure path itself failed.** The engine returns a deny built once at import (`failure.LAST_RESORT`): `engine_unavailable`, rule `engine.engine_unavailable`, no policy.

### 8.3 Timeout

The Cedar call is synchronous native code and cannot be interrupted. **[DECIDE Q17]**: the engine measures `decide` with the monotonic clock (`failure.BUDGET_NS`, 50 ms) and, if evaluation took longer, returns `evaluation_timeout` instead of the result, unless the result's outcome is stronger in the DE-2 order. So a slow `deny` is never loosened to the `ask` that `on_error = ask` gives the timeout. Exactly 50 ms is not a timeout. The budget is a constant in 0.1.0, not config. The hook's own 100 ms deadline (intake §6.4) still covers a hang.

The budget counts evaluation only: the session read, building the requests, the Cedar calls and the contributors. Loading the settings, the policy check and load, opening the session reader, opening the session store (creating an empty registry on first use, §6.4), opening the request builder and importing the Cedar binding are timed apart and left out (`Engine._loading`, passed to `failure.total` as `excluded_ns`). So a cold first decision, the first decision on a slow disk, or the first decision after a policy change, is not a timeout. A failure while opening still fails closed (a session store that cannot be opened is `session_store_unavailable`). The daemon and library pipelines also check the policy files before they call the engine (`Pipeline._fresh_policy`), so a changed policy is read outside the decision.

### 8.4 Fault matrix (G2)

Each case is a row of `tests/fixtures/decide/faults/faults.toml` (86 rows) with its expected code, decided through the real loader, request builder and registry unless the row replaces one with a fake that fails:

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
| registry locked, corrupt, removed after the first read, wrong schema | `session_store_unavailable` |
| fake clock jumps past the budget during the session read, while the requests are built, or inside the Cedar call | `evaluation_timeout` |
| each of the above with `on_error = ask` | `ask` with the same code, except the two cases in §8.2 |

No row times the policy load: that time is left out of the budget (§8.3), and `tests/decide/test_engine.py` checks that loading the policy and opening the session store are not counted.

The fuzz test (X-7) mutates policy roots, manifests and Actions, and puts engine faults in place at random, with a seeded generator (`Seeded` in `tests/decide/test_fault_matrix.py`: SHA-256 in counter mode, the same cases on every Python and platform, no new dependency). It asserts: the engine never raises, and no case with a fault ends in `allow`. "0 allows" is the G2 gate.

## 9. Policy files, loading and `check` (3.6, DE-11)

### 9.1 Where the policy lives

**[DECIDE Q2]**, first match wins (`policy/root.py`):

1. `AGENTGOVERN_POLICY_PATH`, if set and not empty. If it is not a directory or has no `policy.toml`, every call is denied `policy_unavailable`. A typo must not fall back to something else.
2. `<store>/policy/`. For a project store this is `<project>/.agentgovern/policy/`, which is in the repo (DE-11 "loaded from the repo"). PRD 14 §10a already lists `policy/` in the store.
3. Nothing there: nothing at all at the `<store>/policy` path (under `lstat`, so not even a link), or a directory with no policy-named entry (`policy.toml`, `tools.toml` or a `.cedar` name; names that start with `.` do not count). The preset named by `[policy] posture` applies, labelled `source: preset` **[DECIDE Q3]**. Its `PolicyRef.version` is `agentgovern-<version>`.

Anything else at a store root is the owner's policy, so it never falls back to the preset and is never loaded in part; every call is denied `policy_unavailable` (`policy/load.py` `_list`):

- policy-named entries but no `policy.toml`;
- a root that is there but cannot be used: a dangling link, a link loop, a file, no access (a link to a directory is used);
- a policy-named entry that is not a regular file itself under `lstat`: a link, a directory, a fifo. A link could otherwise load a rule file from outside the protected root.

`check --policy PATH`, `posture diff --policy PATH` and `policy init --policy PATH` name a root the way the environment variable does: it must exist and hold a `policy.toml`.

### 9.2 Files

```
<policy root>/
  policy.toml      manifest (required)
  *.cedar          owner rules; read in sorted name order; top level only in 0.1.0
  tools.toml       declared-tool inventory, written by `policy init --from-tools` (§14)
  tools.cedar      rules generated per tool; the owner may edit them
```

Names that start with `.` are skipped. A policy-named entry must be a regular file (§9.1). Any other entry in the root is not read. `check` reports it as a note, or as a finding with `--strict`; a sub-folder that holds policy files is always a finding, because only top-level files are loaded (§9.6).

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

Only `version` is required (`policy/manifest.py`). Without the other keys: no posture (the config posture is used), the v1 schema, `default = "deny"`, `shadow = false`, no golden path. An unknown key, a posture outside the three, a schema this engine does not support, `default = "allow"` and any `[gate] waive` entry each refuse the load, and `check` names the line of each.

### 9.3 Annotations (DE-10)

| Annotation | Rule | Missing |
|---|---|---|
| `@id("…")` | required; unique across files; `[a-z0-9][a-z0-9._-]{0,63}`; not `engine.` or `gate.` | load refused |
| `@reason_code("…")` | required (BX-3: a reason code on every rule); a registered Decide code from an allowed set: `policy_match`, `irreversible_action`, `human_gate_required`, `agent_probation` | load refused **[DECIDE Q20]** |
| `@criticality("…")` | optional; `none`, `low`, `med`, `high`, `critical` | the pair's effective risk |
| `@human_gate("required")` | optional; on `permit` only (on a `forbid` it refuses the load); makes a match `ask` (DE-10 "advice") | — |
| anything else | kept and ignored by the engine (DE-10 "tags") | — |

Cedar templates (`?principal`, `?resource`) are refused in 0.1.0. Every problem in a rule is reported, not only the first. Validation against the schema runs only once every file parses and every rule's annotations are good, so a validation error can show up after the annotation errors are fixed.

### 9.4 Line and column

`cedarpy` reports no source position. A parse error reads `unexpected token \`resource\``; a validation error names the policy id (`[policy0] … attribute \`enviroment\` in context … not found`) but no location; a schema error has none either (all checked on 4.12.2). So `policy/split.py` gives the positions:

1. A small lexer splits each file into statements. It knows strings (with escapes) and `//` comments, which end at a line feed or a carriage return, as Cedar's do (Cedar has no block comments). It ends a statement at `;` outside them, and records each statement's file, start line and column. Cedar remains the only parser that decides validity; the splitter only finds positions.
2. When a file does not parse, each statement is parsed alone. The first that fails is the bad one. The token named in the message is found in that statement for the column; if it cannot be found, the statement start is reported. When the token occurs more than once, the first occurrence whose prefix gives Cedar's same error is the bad one: up to 8 occurrences are tried in order, then a binary search, so the number of parses stays small (`split.py` `locate`). The loader holds its lock while it places an error.
3. A validation error is mapped from its policy id (= `@id` after the rebuild, §5.2) to the statement, and the named attribute is found in it at its first occurrence, with no further parse.

The engine evaluates the statements joined, so at load every file is checked twice against Cedar's reading of the whole file: the statement count must equal Cedar's policy count, and the joined statements must parse to the same rules. A mismatch refuses the load, because the rules evaluated would not be the rules Cedar read in the file (a lone carriage return, say): `policy_invalid` for an owner file, with a message to rewrite it with plain line endings, and `engine_unavailable` for a shipped file (`load.py` `_parse`, `_same_rules`). A test checks the splitter against Cedar on every fixture. Asking the binding's maintainers to expose Cedar's own source spans is worth doing; until then this splitter is the source of positions **[CONFIRM]** that the Cedar crate's diagnostics carry spans the binding drops.

### 9.5 Loading and reload

- **Read once.** The loader lists the root, reads every file's bytes once, hashes those bytes, and parses those same bytes. It never reads a file twice, so the hash always matches what was parsed.
- **Snapshot.** A successful load gives an immutable snapshot (`policy/load.py` `Snapshot`): handles, rules by id with file, line, column, text and annotations, the gate rules, the manifest, `PolicyRef`, the declared tools, the pins, and the root entries that are not policy files. The loader swaps it in one assignment.
- **Reload.** **[DECIDE Q13]**: on every decision the loader compares a stat fingerprint (name, size, mtime_ns, inode for the root and each entry in it). Only a changed fingerprint triggers a read. A rewrite of the same size whose mtime falls in the same timestamp tick keeps the fingerprint, so a policy file whose mtime was within 2 s (`RACY_NS`, above the coarsest filesystem timestamp granularity) of the load is also read on each check and its digest compared with the bytes loaded; a difference reloads. Once its mtime is more than 2 s in the past and the bytes still match, stat alone decides again (`PolicyLoader._racy_changed`). A forced reload reads the files whatever the fingerprint says: `agentgovern reload` sends the daemon a `reload` socket phase, which the daemon runs on its worker between two frames, and SIGHUP queues the same reload. The command prints the load errors as `check` does (at most 50, then one count per code), the events written and the version in force; it exits 0 when the policy loads, or when the daemon decides with no policy files and there is nothing to reload. It exits 4 when the policy does not load (`policy_unavailable` or `engine_unavailable`), when the ledger did not take the policy events or the daemon could not read the last version on record (`audit_sink_error`; when the events were refused the load errors are still printed), or when no daemon answers (`daemon_unreachable`). In 0.1.0 `reload` reloads the policy only (owner decision 2026-12-04). The engine reads `[policy]` and `[vocabulary]` once, when it opens (`Engine._get_settings`), so a change there needs a restart: when that config has changed since the daemon started, or cannot be read now, `reload` exits 2 and tells the owner to restart the daemon. The two are compared by the config digest of those sections (the `config` pin, §10.2). The error carries `config_ambiguous` with that code's own exit, 2 (owner decision 2026-12-05). It prints the posture in force. Reloading config is 0.1.1 (AP-73). A library process (the SDK or the LangGraph guard writing its own ledger) has no forced reload: it reads a changed policy at its next decision ([socket protocol](../reference/socket-protocol.md#policy-reload)).
- **Malformed (DE-11).** A failed load replaces the snapshot with a deny-all one: every call is `policy_unavailable`, or `engine_unavailable` when the fault is agentgovern's own (the binding, the composed schema, a shipped file). One `policy-load-failed` event is queued per distinct failing hash, with file, line, column and the redacted message. In M3 a later good load replaces it. M4 adds "last good version stays" for signature failures only (DE-85); a malformed file still denies everything.
- **Events.** The loader does no ledger I/O. Its events wait in an outbox, and the holder of the ledger writes them: the daemon pipeline, or the library pipeline when the process holds the writer. They are written oldest first, as one batch, before the decision record that used the policy, and are never sampled out. Events the ledger could not take stay queued for the next record, and that decision is refused `audit_sink_error`. An event the ledger refuses for good (`record_too_large`, `event_invalid`, `event_type_unregistered`) would block every later decision, so the batch is then written one event at a time and that event is replaced by a `recording-gap` (`cause: policy_event_refused`, with `event`, `reason` and the `policy` it was about); only a transient failure keeps events queued. A `policy-load-failed` event lists at most 50 errors (messages cut at 1,000 characters), then one summary entry per code with the count; `check` lists every one (`EVENT_ERRORS`). What is still queued at a clean stop or close is written then. A decision made in another process (a library frame sent to the daemon) names its policy; when the daemon's loader holds another one it reads the files first, so the ledger explains that policy before the decision. When the files changed again before the frame arrived, no event explains the policy it used: a `recording-gap` with `cause: policy_not_recorded` and that `policy` is written before the decision, once per policy (the hashes seeded or written, then the ledger, are checked first), so `verify` reports the ledger incomplete rather than a decision with an unexplained policy (`intake/pipeline.py`).
- **After a restart.** When the pipeline opens, the loader is seeded with the last good version the ledger holds (the last `policy-loaded.policy` or `policy-changed.to`), so a policy changed while nothing ran gives `policy-changed` on the first decision (`PolicyLoader.seed`). While the ledger cannot be read for that version, every decision is refused `audit_sink_error` and `reload` too; the read is tried again before the next decision (`Pipeline._fresh_policy`), never between a decision and its record, so no queued event a recorded decision needs is dropped.
- **Library mode and LangGraph** load the same root through `default_decider(store)`; the hash is the same in every process.

### 9.6 `agentgovern check`

`agentgovern check [--strict] [--policy PATH] [--json]` loads the root exactly as the engine does (`policy/check.py`). Exit codes follow PRD 19 §2 ("Policy (`check`, `lint`)"):

| Exit | When |
|---|---|
| 0 | clean; notes do not count |
| 2 `USAGE` | the policy would not load for a reason in the owner's files (`policy_invalid`, `policy_unavailable`), including a `[gate] waive` entry and an unsupported manifest `schema`; a golden decision loosened (Q24); a golden file that cannot be read, is not JSON (nested too deeply included) or is not a valid golden file (`policy_invalid`, §17.2) |
| 4 `FAIL_CLOSED` | the load failed for agentgovern's own reasons only (`engine_unavailable`: the binding, the composed schema, a shipped file) |
| 14 `LINT_FINDINGS` | findings: a golden decision tightened or is now made by another rule or with another reason code; a sub-folder of the root that holds policy files; a manifest `golden` path that does not exist, or a golden folder with no `*.json` directly in it; each sub-folder of the golden folder that holds `*.json` files (only the files directly in the folder are replayed); with `--strict`, any other entry the loader ignores |

A rule that names a declared tool's `Tool` is not a finding: it matches that tool's calls (§6.3). A rule that names a `Tool` id no call can carry is a finding (exit 14): intake normalizes tool names (IN-2), so `Tool::"DropTables"` never matches and `check` says to write `Tool::"droptables"` (`check.py` `_unmatched_tools`). A rule that compares with a `DeclaredTool` (`==`, `!=`, `is`) does not load, so `check` reports it as `policy_invalid` (exit 2), with the rule to write instead, for example `Write resource in Agentgovern::DeclaredTool::"refund" instead.`

When there are several, 2 wins, then 4, then 14 (`errors.resolve`). Notes, which never change the exit: an entry the loader ignores (without `--strict`); `shadow = true` (read, not acted on until M4, Q28); no policy files, so the preset applies. `--json` prints one `agentgovern.check.v1` document. Output, one line per item, then a summary line:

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
- `PolicyRef.posture` = the manifest `posture`, or the config posture when the manifest has none or a preset applies (§9.1).
- `PolicyRef.packs` = `["agentgovern.gate@<sha256>"]` in 0.1.0, plus `"agentgovern.preset.<name>@<sha256 of the preset file>"` when a preset applies.
- A failed load's `PolicyRef` is `{version: "unavailable", hash, posture, packs: []}`, where `hash` is computed the same way over the files read so far, or `"none"` when no file was read.

### 10.2 Pins

DE-4 allows a re-run to differ only when a pin changed. Pins (`policy/digest.py` `pins`): agentgovern version, `cedarpy` version and Cedar crate version (read from the installed wheel and its SBOM, without importing the binding; `unavailable` when they cannot be read), vocabulary digest, and a digest of the `[policy]` and `[vocabulary]` values the engine decides with. **[DECIDE Q14]**: pins are in the `policy-loaded` event, not on each Decision, because a new Decision field would need `agentgovern.decision.v2` (schema policy: a committed schema is never edited).

### 10.3 Stable schema and breaking changes (DE-63)

- The Cedar schema is versioned by name: `agentgovern.cedar-schema.v1`. Adding an action or an attribute is allowed within v1. Removing or retyping one needs v2 **[DECIDE Q30]**.
- A copy is in `schemas/agentgovern.cedar-schema.v1.cedarschema`, and the schema-change check (`scripts/check_schema_changes.py`, `make check-schemas`) treats it like the JSON schemas: every entity, enum member, attribute with its type, and action it declared must still be declared (Q30).
- `check` reports as breaking: a manifest `schema` this engine does not support (exit 2); a rule that reads an attribute the current schema removed or retyped (a validation error, exit 2); any golden decision (§17) that now differs. Loosening (deny or ask becoming allow, deny becoming ask) exits 2; tightening, or the same outcome by another rule or reason code, exits 14 **[DECIDE Q24]**.

### 10.4 Unreviewed change (DE-12)

When a load succeeds with a hash different from the last good hash, the loader queues `policy-changed` with `reviewed: false, review: "unsigned"` (§9.5 for when it is written). In M3 there is no review mechanism, so every change is unreviewed. M4 signing (4.11) defines reviewed as "signed by the required signers" **[DECIDE Q15]**.

## 11. Human-gate class (3.9, DE-14, D-31, D-84)

### 11.1 The gate set

The gate is a Cedar policy set shipped in `data/policy/gate.cedar`, evaluated as phase B on every request (§5.4). Owner rules cannot lower it, because a phase B match turns an owner `allow` into `ask` and `ask` beats `allow`. Owner rules can make it stricter, because `deny` beats `ask`.

Content **[DECIDE Q7]**, mapped from D-31 "always ask". `tests/decide/test_gate.py` checks the shipped file against this table:

| Gate rule | Matches | Reason code | Criticality |
|---|---|---|---|
| `gate.destructive_shell` | `shell.exec_destructive` | `irreversible_action` | critical |
| `gate.prod_infra` | `cloud.create`, `update`, `deploy`, `delete`, `scale`, and `db.schema_change`, `drop`, `truncate`, when environment is `prod` or `unknown` | `human_gate_required` | high |
| `gate.external_send` | `email.send`, every `notify` action, `tool.external_send`, or a declaration with `action_class = "external_send"` on any pair (a webhook declared on `http.post`) | `human_gate_required` | high |
| `gate.secrets_write` | `secrets.write`, `rotate`, `delete` | `human_gate_required` | high |
| `gate.iam` | `iam.grant`, `iam.issue_token` | `human_gate_required` | high |
| `gate.money` | `payment.charge`, `refund`, `transfer`, `payout`, `subscribe`, `tool.money`, or a declaration with `action_class = "money"` | `human_gate_required` | critical |
| `gate.irreversible` | `tool.irreversible`, a declaration with `action_class = "irreversible"`, or a pair whose effective risk is `critical` (`risk >= 4`) | `irreversible_action` | critical |
| `gate.declared` | a declaration with `human_gate = "required"` | `human_gate_required` | high |
| `gate.self_protect` (forbid) | every `fs` verb but `read`, `list` and `stat`: `fs.write`, `append`, `copy`, `move`, `delete`, `chmod`, with `path_scope == "store"` (inside the store or the policy root, or holding one, §6.2) | `policy_match` (Q27) | critical |

Two gate rules can match one call. Both ask, so the tie-break picks (§4.2): `payment.refund` is a critical pair, so a refund matches `gate.money` and `gate.irreversible`, both critical, and `gate.irreversible` wins by rule id. The decision is `ask`, `irreversible_action`, rule `gate.irreversible` (the "refund in prod asks" golden case).

Two of the rules as shipped:

```cedar
@id("gate.external_send")
@reason_code("human_gate_required")
@criticality("high")
permit (principal, action, resource)
when {
  action in [
    Agentgovern::Action::"email.send",
    Agentgovern::Action::"notify",
    Agentgovern::Action::"tool.external_send"
  ] ||
  context.action_class == "external_send"
};

@id("gate.irreversible")
@reason_code("irreversible_action")
@criticality("critical")
permit (principal, action, resource)
when {
  action == Agentgovern::Action::"tool.irreversible" ||
  context.action_class == "irreversible" ||
  context.risk >= 4
};
```

"Payments above the configured threshold": no threshold key exists, and the amount is an argument, which is not a policy input until DE-18 (0.2.0). So every money action asks in 0.1.0 **[DECIDE Q6]**.

### 11.2 Changing the default

DE-14 says changing the default is "an explicit, logged policy change". D-84 says lowering a declaration needs a signed change, "as lowering the human-gate default does". So lowering the gate needs signing, which is M4 (4.11). **[DECIDE Q8]**: in M3 the manifest `[gate] waive` list is parsed, and any entry makes `check` exit 2 (`policy_invalid`) and the load refuse with `policy_unavailable`. An empty list changes nothing. An owner rule cannot take a `gate.` id. The gate stays in force. This matches how intake already refuses unsigned risk-lowering declarations with `declaration_unsigned` (intake §14). M4 lets a signed waiver load and writes it in `policy-changed`.

WBS 2.22's check "a tool declared `irreversible` asks with no policy written" moved here (intake Q1). It passes: with no policy files the balanced preset applies (Q3), and the call asks with `gate.irreversible`, `irreversible_action`, under policy version `agentgovern-<version>` (`tests/decide/test_presets.py`, `test_a_tool_declared_irreversible_asks_with_no_policy_written`).

## 12. Posture presets and scaffold (3.10, DE-15, D-30)

No PRD defines what `strict` and `permissive` contain, and D-31 does not cover every pair. **[DECIDE Q5]**, as shipped in `data/policy/presets/<posture>.cedar` (rule ids `<posture>.<name>`):

| Group | Pairs | strict | balanced (D-31) | permissive |
|---|---|---|---|---|
| Reads | `fs.read/list/stat`, `git.read`, `db.query`, `search.*`, `tool.read`, `email.read/draft`, `cloud.list/describe`, `secrets.list`, `iam.list`, `payment.read`, `shell.exec_readonly`, `shell.env_read` | allow (`strict.reads`) | allow (`balanced.reads`) | allow (`permissive.allow_all`) |
| HTTP GET | `http.get` | denied by the default | asks by the default | allow |
| Project writes | `fs.write/append/copy/move` with `path_scope == "project"` | ask (`@human_gate`) | allow | allow |
| Local git | `git.commit`, `git.branch` | ask (`@human_gate`) | allow | allow |
| Gate (§11) | | ask | ask | ask |
| Always deny | `db.drop`, `git.force_push` in `prod` or `unknown` (Q6); `secrets.read` (no secret registry in 0.1.0, Q6); `approval.grant` | deny | deny | deny |
| Secret data | any action outside the Reads list with `data_class == "secret"` | deny (`strict.deny_secret_data`) | ask (`balanced.ask_secret_data`) | ask (`permissive.ask_secret_data`) |
| Everything else | | deny (`default = "deny"`) | ask (`default = "ask"`) | allow (the catch-all `permissive.allow_all`; `default = "ask"`) |

Unknown tools are denied by the engine before Cedar (§8.1) in every posture (IN-2, J34). `unknown` environment counts as `prod` in every preset rule that names `prod`.

- **HTTP GET.** D-31 allows GET to allow-listed hosts, but no host allow-list ships in 0.1.0. The strict and balanced files carry a commented example rule that allows one host by `context.target`.
- **`gate_decides`.** strict and balanced carry `<posture>.gate_decides`, a `permit` that mirrors the gate set (`@reason_code("human_gate_required")`). In strict it is needed: strict denies what no rule allows, and that deny would beat the gate's ask. In balanced, its comment says it "lets the gate decide them, so the decision names the gate rule that asked". The tie-break now does that on its own: a gate rule that asks is at least as critical as the default ask for the same pair (a critical pair also matches `gate.irreversible`), and the manifest default sorts after it (§4.2). So balanced no longer needs the rule for naming; it is kept as shipped. permissive does not need one: `permissive.allow_all` permits everything.
- **Scaffold.** `agentgovern init --posture <p>` writes `policy.toml` and `posture.cedar` into the policy root **[DECIDE Q29]**. `posture.cedar` is the preset byte for byte, with a comment above each rule saying what it does and which decision it comes from. `policy.toml` is rendered in `decide/posture.py`: version `"1"`, the posture, the schema name, the preset's default from `PRESET_DEFAULTS` (strict `deny`, balanced and permissive `ask`), `shadow = false` and an empty `[gate] waive`, each with a comment. The files go through the install plan (backup, consent, uninstall), mode 0600; uninstall removes or restores them unless the root also holds policy files init did not write, and then keeps them (§14). Existing files with different bytes are `init_conflict`. So is `AGENTGOVERN_POLICY_PATH` naming another root than `<store>/policy/` (compared with links resolved): the engine would read that root and never the scaffold, so nothing is written (`install.py` `_policy_scaffold`).
- **Golden sets.** Each preset ships a golden set in `tests/fixtures/golden/<preset>/<preset>.json` (§17). 3.10 passes when each preset passes its own set.

## 13. `posture diff` (3.11, DE-16)

`agentgovern posture diff [--posture <p>] [--policy PATH] [--json]` compares owner rules to the shipped preset (default: the manifest `posture`) by `@id`:

| Status | Meaning |
|---|---|
| kept | same `@id`, same rule after normalizing (the parsed JSON form, so comments and spacing do not count) |
| overridden | same `@id`, different rule |
| missing | a preset `@id` that is not in the owner files |
| added | an owner `@id` the preset does not have (shown; not in DE-16's list) |

The policy loads exactly as the engine loads it. The rows are listed kept, overridden, missing, added, each group sorted by id. The text form is one line per rule, `<file>:<line>:<column>: <status> <id>` (a missing rule names the preset, `agentgovern:presets/<p>.cedar`), then a summary line with the four counts. A root with no policy files compares the preset that applies with itself, with a note. `--json` prints one `agentgovern.posture-diff.v1` document. `--posture` outside the three is `config_invalid`.

Exit 0 when it runs; the diff is information, not a failure. A policy that does not load is refused with `policy_invalid` (2), or `engine_unavailable` (4) when the fault is agentgovern's own; `check` says why.

## 14. Policy from declared tools (3.22, BX-3)

`agentgovern policy init --from-tools <module:object> [--posture <p>] [--policy PATH] [--check] [--dry-run]`. Reference: [policy-init.md](../reference/policy-init.md).

1. Imports `module` (the working directory on `sys.path`) and reads `object`: a list of tools or a callable that returns one. This runs the user's code, in the CLI process only, never in the daemon or a hook. An import error, a missing attribute, a value that is not a list, a nameless tool, two tools with one name, and two names that would get one rule id are each `tools_unresolved` (USAGE).
2. Reads each tool's declaration with `tool.declaration_of`. A tool with no declaration and no MCP annotations is `unknown`.
3. Writes, in the policy root:
   - `tools.toml`: one `[tools.<name>]` table per tool with `action_class`, `data_class`, `human_gate`, `credential` (when set), `action` (the declared `domain.verb`, when set), `source` and `digest`. Unknown tools are listed with `action_class = "unknown"`. The loader reads only `action_class` (§6.3).
   - `tools.cedar`: one rule per declared tool, `@id("tools.<name>") @reason_code("policy_match")` and `permit (principal, action, resource in Agentgovern::DeclaredTool::"<name>");`. A call to the tool stays its `Tool` (§6.3), so an owner rule on `Agentgovern::Tool::"<name>"` keeps matching it once the tool is declared. A name that would not be a valid rule id (upper case, other characters, too long) gets `tools.<lower-case name>-<first 8 hex of its sha256>`, with other characters as `_`. The rules have their own file and id prefix, apart from the posture's `<preset>.<name>` rules. Gated classes need nothing more: the gate set makes `money`, `irreversible` and `external_send` ask (§11). Unknown tools get no rule, so the engine denies them (`unknown_action`).
   - `policy.toml` and `posture.cedar`, the posture scaffold of `--posture` (default: the config posture), only if the root has no `policy.toml`, with `shadow = true` (Q28). A `posture.cedar` already there with other bytes is `init_conflict`. A root that has a `policy.toml` keeps it; a different `--posture` is then a note.
4. Prints every tool still `unknown`.

**Re-run.** It never changes an existing rule. A new tool gets its entry in `tools.toml` and its rule appended to `tools.cedar`; so does a tool that was `unknown` and now has a declaration. A rule that names the tool's `Tool` holds nothing back: it keeps matching the tool's calls once the tool is declared (§6.3, M3-CR-T49-1). For a reclassified tool it updates `tools.toml` (classes come from code) and shows the rule it would now generate, without writing it. Two changes are held, not written, and stay pending:

- a reclassification that lowers risk (D-84) is `declaration_unsigned` (signing is M4); `tools.toml` keeps the old classes and the run exits 4;
- a tool that lost its declaration keeps its entry, because taking it out of the schema would refuse the rule that names it; the run exits 14.

A tool no longer in the list keeps its entry and its rule, and is not pending. `--check` writes nothing and exits 14 while anything is pending, 0 after **[DECIDE Q28]**. `--dry-run` writes nothing and exits as a normal run would.

**A run that stopped early.** `tools.toml` is written before `tools.cedar`, so every step loads. Before the first file, the run lists the tools whose rules it appends in `.policy-init-pending.json` in the root, and removes it once `tools.cedar` is written. A run stopped in between (a crash, Ctrl-C) leaves it, and the next run writes each rule it owes, for a tool `tools.toml` still declares and whose rule id no rule has (`added … an earlier run stopped before writing its rule`). A rule the owner removed after a complete run is never written again, because no marker names it. When the next run holds that tool's change, the rule stays owed in the marker until the hold clears. The name starts with `.`, so the loader never reads it and it is not in the hash. A marker that is not a regular file is `policy_unavailable` (exit 4); one that is not the list this command writes is `policy_invalid` (exit 2).

**Safety.** The root is read as the loader reads it (§9.1): names that start with `.` and names that are not policy files are skipped, and a policy-named entry that is not a regular file itself (a link, a folder) is not followed but refused with `policy_unavailable` (exit 4), because the loader would deny every call for it. A root that is a link to nothing, or that is not a directory, is `init_conflict` (exit 2). Before writing, the files as they would be after the change are loaded the way the engine loads them; if that fails, nothing is written (`policy_invalid`, exit 2). The plan is refused (`init_conflict`) when a file changed after it was made. The files are written directly, not through the install plan: owner-only (0600), and a new root 0700. So `agentgovern uninstall` keeps them, and with them the `policy.toml` and `posture.cedar` that `init --posture` wrote into the same root, neither removed nor restored from a saved copy, because the rules there do not load without that `policy.toml`; its plan names each of init's files it keeps (`install.py` `plan_uninstall`).

**Acceptance trace** (`tests/decide/test_generate.py`, through the engine). Undeclared tools deny (`unknown_action`); money, irreversible and external-send tools ask through the gate; reads allow (the tool's `permit`); an owner `forbid` on a tool's `Tool` still denies it after `policy init` declares it, in every form Cedar accepts; `check` is clean because every generated rule has `@id` and `@reason_code` and validates against the composed schema.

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

`decide/refusal.py` holds the one renderer; the Claude Code adapter, the LangGraph guard and `enforce` all call it. Message and hint come from `TEMPLATES`, one curated sentence each per code, not from the operator explanation, so the agent never sees rule ids or policy text (the direction of DE-51 and 4.14) **[DECIDE Q21]**. A registered code with no template shows its registry summary and a generic hint. A retryable decision with `retry_after` gets the hint "Retry after N seconds." A rule-level `@hint` waits for curated templates (4.14).

**Which code a refusal shows** (`refusal_code`). Until M6 an `ask` is refused as `human_approval_required`, unless `on_error = ask` made it from a failure (a code in `failure.ON_ERROR_CODES`): then it keeps the failure code, so the operator still sees what failed (Q18). Any other outcome shows its own code. The recorded Decision is changed the same way (`intake/pipeline.py` `unapproved`): only `outcome`, `reason_code` and `explanation` change, so the rule, policy, criticality and factors stay.

### 15.2 `retryable`

**[DECIDE Q21]** (`refusal.RETRYABLE`): `true` when the same call may succeed later with no change: `rate_limited`, `engine_unavailable`, `evaluation_timeout`, `session_store_unavailable`, `daemon_unreachable`, `daemon_timeout`. `false` for everything else, including every policy deny, `unknown_action`, `policy_unavailable`, `policy_evaluation_error`, `human_approval_required` and `human_approval_timeout`.

The hook client's static deny (`intake/hookclient.py`) is an `engine_unavailable` literal ending `retryable=true`; `tests/decide/test_refusal.py` checks that it agrees with the renderer.

### 15.3 Per adapter

| Path | Shape |
|---|---|
| Claude Code `PreToolUse` | `permissionDecision: "deny"` with `permissionDecisionReason = render_text(...)` (unchanged shape, intake §6.2) for `deny`, `rate_limit`, `stop` and `ask`. `ask` until M6: code `human_approval_required` |
| Hook client static deny | stays a literal (the hook client imports the standard library only). A test checks it agrees with the renderer on code and `retryable` |
| LangGraph | `ToolMessage(content=render_text(...), status="error")`, with the `Refusal` as a JSON dict in the message `artifact`. The artifact is kept off the model input: `test_the_model_reads_the_refusal_and_never_the_rule_the_artifact_or_the_arguments` (`tests/intake/test_langgraph_refusals.py`) checks what the model is sent, and that the artifact survives the checkpointer. An `ask` interrupts; on resume with no resolution it is refused with `refusal_code` |
| Custom loops | `agentgovern.enforce(action, ctx=None) -> Decision` decides like `evaluate` and raises `agentgovern.Refused` unless the outcome is `allow` or `redact`. `Refused.refusal` and `Refused.decision` hold the details; `str(exc)` is `render_text`. `Refused` is rebuilt from its Decision when it is copied or pickled, so a refusal raised in a worker process reaches the caller whole. Async `aenforce`. Both lazy in `_LAZY` **[DECIDE Q22]** |

`evaluate` keeps returning a Decision and never raises.

### 15.4 No unhandled exception

LangGraph and Claude Code refusals are values (a tool error, a hook answer), never exceptions. Tests (3.23, `tests/intake/test_langgraph_refusals.py`): a LangGraph graph with a scripted chat model calls a denied tool, receives the error `ToolMessage`, calls a permitted tool next, and the run ends normally; deny, rate limit and stop each end as an error tool message. No refusal holds argument text: `tests/decide/test_refusal.py` checks every template, and `tests/intake/claude_code/test_refusal_wiring.py` every captured call.

## 16. Hook to decision wiring, 0.1.0 part (3.20, EN-1, EN-2)

- `default_decider(store=None)` returns one `Engine` per resolved store path, cached in the process. With no argument it resolves the store like library mode does. The daemon, library mode and the LangGraph guard call it. `NoPolicyDecider` is gone.
- The daemon decides every guarded event through the pipeline (M2), now with the engine and the refusal renderer. EN-2's 0.1.0 part is `ask`: until M6 it is answered as deny (intake Q2), so "pauses until approval" is proven in M6.
- **LangGraph alignment** **[DECIDE Q32]**: `redact` is admitted like `allow`, as intake §6.2 and the pipeline do. A decider exception becomes `engine_unavailable`, as in the pipeline, and is recorded.
- **Authorization evidence** **[DECIDE Q31]**: `denied_by` is `system` when the reason code's exit is `FAIL_CLOSED`, else `policy` (`intake/pipeline.py` `denied_by`). `unknown_action` exits `DENIED`, so it is `policy`.
- **"Live" check (3.20).** After intake Q24 (no live Claude Code run), "live" is fixture-verified: a captured Claude Code `PreToolUse` payload goes through the real hook client (a separate process), the real daemon and the real engine with real Cedar, and the printed answer must parse as a deny with the rendered refusal (`tests/intake/claude_code/test_refusal_wiring.py`). The policy source, request builder and session reader there are small test versions; Claude Code itself is not run.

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
      "expect": {"outcome": "ask", "reason_code": "irreversible_action", "matched_rule": "gate.irreversible"}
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

A case's `call` is turned into an Action by the same normalizer and builders intake uses (R-7), never by a second copy: a `claude_code` call is a `PreToolUse` payload given to the Claude Code adapter; any other call goes through `action_from_tool_call` with a tool that carries the case's declaration or MCP annotations. `call` also takes `harness` (`claude_code`, `langgraph`, `raw`; default `raw`), `args`, `command` (short for `args.command`) and `annotations`. `environment` stands for `[policy] environment`. The compared fields are `outcome`, `reason_code` and `matched_rule`. Format and versioning **[DECIDE Q23]**; its JSON Schema is `schemas/agentgovern.golden.v1.json`.

`tool.money` is a critical pair, so the refund case matches `gate.money` and `gate.irreversible`; both are critical and the tie-break names `gate.irreversible` (§11.1).

### 17.2 Helper (3.24)

```python
from agentgovern.testing.golden import check_golden, record_golden
check_golden("tests/golden/support.json", policy="path/to/policy")   # raises GoldenMismatch (an AssertionError)
record_golden("tests/golden/support.json", policy="path/to/policy")  # writes the expect blocks
```

`path` is a golden file or a folder (every `*.json` directly in it; sub-folders are not read); `policy` is a policy root or a loaded snapshot; `settings=` is optional. A file that cannot be read, is not JSON (nested too deeply included) or is not a valid golden file, a case with no `expect` block when replaying, and (for `check_golden` and `record_golden`) a folder with no golden file in it raise `GoldenError` (`policy_invalid`), naming the file or folder. `replay` gives no result for such a folder; `check` reports that as a finding (§9.6). `replay(snapshot, path)` gives one result per case and raises nothing; `check` uses it. It runs offline: no daemon, no ledger, no registry, no network, the fake clock, and session state from each case's `agent` block. A pytest fixture `golden_decisions` (with `check`, `record` and `replay`) is available with `pytest_plugins = ["agentgovern.testing.golden"]`; there is no auto-loaded plugin in 0.1.0 (the BX-15 plugin is 0.1.1) **[DECIDE Q23]**. A failure names the case, the file, the expected and actual outcome, both rules and the policy hash; `golden flip` when the outcome changed, `golden change` when only the rule or reason code did:

```
golden flip: case "refund in prod asks" (tests/golden/support.json): expected ask by gate.irreversible, got allow by tools.refund (policy sha256:…)
```

### 17.3 CI (3.21)

- Product golden sets live in `tests/fixtures/golden/<preset>/<preset>.json` (31 cases each). They run in the normal test suite and as the CI job `golden-decisions` (`uv run pytest tests/golden`), so a policy change that flips one fails the build with the job name visible.
- **Planted flips (G17).** `tests/golden/test_presets.py` copies `balanced` and changes one rule at a time: `balanced.deny_prod_destructive` from `forbid` into `permit` (the "force push in prod is denied" and "dropping a table in prod" cases flip to `ask`), and `balanced.deny_secret_read` from `forbid` into `permit` (the "reading a secret value" case flips to `allow`). Each runs the golden set three times and checks that each run fails with the same message naming the rule and the cases.
- An owner's own golden files are replayed by `check` when the manifest names them (§10.3). The `golden` path is relative to the working directory.

## 18. Latency budget and benchmark (3.19, DE-8, X-6, G4)

### 18.1 Budget (local, warm, p99)

Measured by the CI bench job (3.19) on GitHub-hosted runners, CI run 47498808246 at commit d25117a0, Python 3.11 to 3.13, on the shipped balanced preset and gate set (8 preset rules, 9 gate rules, default ask; §18.2). The results files are committed in `tests/results/bench/` (`decide-<os>-<arch>-py<ver>.json`, `agentgovern.results.v1`), copied from the job's artifacts. Each cell is the range of the three Python versions.

| Step | Budget | Linux x86_64 | macOS arm64 |
|---|---|---|---|
| snapshot check (stat fingerprint) | 0.5 ms | 0.03 ms | 0.07 to 0.10 ms |
| session read (registry) | 2 ms | 0.33 to 0.47 ms | 3.3 to 5.7 ms (over) |
| context build | 0.5 ms | 0.06 ms | 0.14 to 0.17 ms |
| Cedar, one pair, both phases | 0.5 ms | 0.26 to 0.41 ms | 0.64 to 0.91 ms (over) |
| combine, shape, explain | 0.5 ms | 0.07 to 0.10 ms | 0.12 to 0.18 ms |
| `decide`, one pair | 5 ms | 0.77 to 1.2 ms | 3.7 to 7.2 ms (over) |
| `decide`, worst shell line (84 distinct pairs) | 50 ms (the `evaluation_timeout` budget, Q17) | 18.2 to 34.6 ms | 35.7 to 59.8 ms (over on one runner) |
| whole decision, normalize included (G4) | 100 ms (intake §6.4 deadline = DE-8) | 0.93 to 1.38 ms | 3.9 to 7.3 ms |
| intake, ledger append (K31: ≤ 5 ms), reply | the rest | M2 numbers | M2 numbers |

Not on the budget, measured apart: `cold_load` (a new loader and engine, the policy load and the first decision, in a process that already imported the binding) is 47 to 64 ms p99 on Linux and 88 to 226 ms on macOS; `import_decide` (the decide modules and the binding, in a new interpreter) is 131 to 184 ms on Linux and 216 to 412 ms on macOS. Loading is not counted against the evaluation budget (§8.3).

Only G4 is gated. A part at or over its budget is printed "over budget (shown, not gated)". On the macOS runners the session read, the Cedar call and one-pair `decide` are over their part budgets, and on one runner the 84-pair line is over 50 ms; such a decision is `evaluation_timeout`. The macOS legs counted 3 to 9 `evaluation_timeout` decisions over all passes (21,570 decisions each, the 84-pair pass included); the Linux legs counted none. The macOS numbers vary from run to run more than the Linux ones.

PRD 12 §3 says the decision budget "excludes nothing: normalize, evaluate, budgets, explain", so the G4 number includes normalize.

### 18.2 Harness

`scripts/bench_decide.py` runs 1,000 warm-up and 10,000 measured decisions over the acceptance-matrix calls (`tests/fixtures/decide/matrix.toml`, shuffled with seed 7), in one process, from the call to the Decision including normalize, against a store in a temporary directory with the real loader and registry. The policy is the shipped balanced preset and gate set, and nothing else: the store's policy root holds no files, so the preset applies (§9.1). A second pass times each §18.1 part through the engine's own seams. It also times `decide_84_pairs` (one Action carrying every vocabulary pair), `cold_load` and `import_decide`. It writes `tests/results/bench/decide-<os>-<arch>-py<ver>.json` as `agentgovern.results.v1` (PRD 14 §10, `src/agentgovern/results.py`), with the decision counts by outcome, the number of `evaluation_timeout` decisions, and `does_not_prove` lines: latency on other hardware (the file names the OS, CPU architecture, Python and dependency versions), with any other policy (the line names the preset measured: its version, hash, rule counts and default), of other calls, under concurrent load, hook process start-up (published separately, intake Q6), end-to-end harness latency, shell lines split by the dispatcher, a cold start in a new process, and that the parts add up to the whole.

CI runs it on Linux and macOS for Python 3.11, 3.12 and 3.13, and uploads the results files as job artifacts; none is committed. The script exits 1 when G4 fails (p99 of the whole decision at or over 100 ms) and 2 when it cannot measure what it claims (the policy did not load or is not the balanced preset, or a decision failed closed).

## 19. Seams for 0.1.0-M4

| M4 item | What M3 leaves for it |
|---|---|
| 4.1 explain | `Engine.evaluate(action, ctx)` is pure and records nothing; the snapshot keeps rule text by id; `policy-loaded` lists file digests |
| 4.2 actionability | `factors` with `matched` contributions (§4.5) |
| 4.3 shadow | the manifest `shadow` key is parsed and carried on the snapshot; `Decision.shadow` is set in one place, `shape.py` |
| 4.11 signing | no signature step is built in M3: every change is `review: "unsigned"` (§10.4), a `[gate] waive` entry is refused, and so is a risk-lowering re-run of `policy init`. M4 adds verification to the loader and "keep last good" for signature failures only |
| 4.14 alternatives | `Engine.evaluate` re-checks a candidate alternative; `Refusal.alternatives` renders them when present |

How M4 used these seams, and the owner decisions that settled each open choice, are in [decision-controls.md](decision-controls.md). Its "Owner decisions" table wins over the text of this section. The references are [explain](../reference/explain.md), [shadow mode](../guides/shadow-mode.md), [policy signing](../reference/policy-signing.md) and [refusals](../reference/refusals.md#allowed-instead).

## 20. New events and reason codes

**Events** (`record/events/definitions_decide.py`; system events, `ctx` null like the recorder events; written by the holder of the ledger before the decision record that used the policy, §9.5) **[DECIDE Q15]**:

- `agentgovern.policy-loaded.v1`: `{policy {version, hash, posture, packs[]}, source: files | preset, root_kind: env | store, files [{path, sha256}], schema, schema_digest, pins {agentgovern, cedarpy, cedar, vocabulary, config}, shadow_requested}`
- `agentgovern.policy-load-failed.v1`: `{root_kind, hash, files [{path, sha256}], errors [{code, file, line, column, message}]}`; messages pass the redactor; at most 50 errors, then one entry per code that counts the rest (§9.5)
- `agentgovern.policy-changed.v1`: `{from {version, hash}, to {version, hash}, reviewed: false, review: "unsigned"}`

Two `recording-gap.v1` causes (M1 type; its schema allows the extra fields) stand in for a policy event: `policy_event_refused` (`event`, `reason`, `policy`) and `policy_not_recorded` (`policy`), §9.5.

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

Also reused by `policy init --from-tools` (§14): `declaration_unsigned`, `store_unwritable` and `config_invalid`.

**Config** (additive, PRD 16): `[policy] environment = "unknown"` (Q9). `AGENTGOVERN_POLICY_PATH` stays outside config.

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
| Q12 | Declared tools in the schema | (a) composed `DeclaredTool` enum from `tools.toml`; (b) plain `Tool` plus a `check` lint for unknown names | (a); Cedar then rejects a mistyped tool name. A request's resource stays the call's `Tool`, a member of its `DeclaredTool` when the call is the inventory's tool (`entity Tool in [DeclaredTool]`), so a rule on `Tool::"x"` keeps matching x once x is declared (owner decision 2026-12-04, M3-CR-T49-1) |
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
| Q29 | How `init --posture` writes policy | through the install plan, or plain writes | install plan (backup, consent, uninstall; kept by uninstall when the root also holds policy files init did not write, §14); `init_conflict` on different existing files |
| Q30 | Cedar schema versioning | name-versioned with a copy in `schemas/` under the immutability check; or versioned by a field only | name-versioned; additive changes stay v1, removals and retypes need v2 |
| Q31 | `denied_by` for fail-closed denials | always `policy`; `system` for `FAIL_CLOSED` codes | `system` for `FAIL_CLOSED` codes |
| Q32 | LangGraph differences from the pipeline | keep, or align | align: `redact` admitted; decider exception = `engine_unavailable` |

## 24. Security and privacy

- **Policy files are untrusted input** to the parser (R-5, X-7). They are parsed by Cedar and the splitter, never executed. The fault matrix fuzzes them.
- **Deep nesting would crash the process.** Cedar's parser has no nesting limit, and a stack overflow in native code kills the daemon, a library or LangGraph host, or `check`, with no chance to deny. `cedar.check_nesting` refuses text past 32 nested brackets or 128 expression levels before Cedar parses it (§5.2). Text at both limits loads on a 512 KiB thread stack. A host that runs `decide` on a thread whose stack is smaller than 512 KiB is not covered.
- **An agent can edit the repo.** PRD 06 says policy lives "outside anything the agent process can read or write" (`06-security-baseline.md:13`), while DE-11 loads it "from the repo" (`05-features.md:145`). M3 narrows the gap but does not close it: the hash is on every decision, every change writes `policy-changed` with `reviewed: false`, golden replays catch a flipped deny, and `gate.self_protect` denies file-tool changes to the store and policy root, or to a directory that holds them (Q27). Shell writes are not caught. Signed policy (4.11) closes it.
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
- **3.8 (G3):** the acceptance matrix in `tests/fixtures/decide/matrix.toml`: tool kind (harness, declared, MCP-annotated) × environment × pair × data class, 6,300 cases per preset plus extra rows, with an oracle written from §11 and §12, not from the Cedar text. Each preset is loaded through the policy loader as a store with no policy files gets it (its rules, the gate set and its own default, with the matrix's declared tools composed into the schema), and its default must be the §12 one. 100% must match.
- **3.9:** each gate row; an owner `permit` cannot lower it; a waiver fails `check` (exit 2) and denies at runtime.
- **3.10:** each preset passes its golden set; the scaffold is written through the install plan and removed by `uninstall`, unless the root also holds policy files init did not write; then it is kept (§14).
- **3.11:** a diff fixture with kept, overridden, missing and added rules.
- **3.19 (G4):** the results file exists and p99 < 100 ms on Linux and macOS CI.
- **3.20:** daemon plus hook client with a captured payload and a denying policy (§16); LangGraph `redact` admitted; decider exception gives `engine_unavailable`.
- **3.21, 3.24 (G17):** the planted flip fails three times with the same message naming rule and case; the helper runs offline (no socket, no network).
- **3.22:** generated policy asks on money and irreversible tools, allows reads, denies unknown tools, and `check` is clean; a re-run after adding one tool adds only that tool's rule; a reclassified tool is shown, not written; unknown tools are listed.
- **3.23:** scripted LangGraph run replans after a deny; no unhandled exception; no argument text in any refusal; the `retryable` table; the static deny agrees with the renderer.

Coverage ≥ 95% on M3 modules (3.C).

## 26. Docs this milestone produces (3.D)

`docs/design/decide.md` (this) · [`docs/guides/policy.md`](../guides/policy.md) (writing rules, presets, the gate, `check`, `posture diff`, golden decisions) · [`docs/reference/cedar-schema.md`](../reference/cedar-schema.md) (§6; it points at the generated schema file instead of copying it) · [`docs/reference/policy-init.md`](../reference/policy-init.md) (§14) · [`docs/reference/refusals.md`](../reference/refusals.md) (§15, per adapter) · `docs/reference/reason-codes.md` (regenerated) · traceability rows in `docs/prd/11-traceability.md`. Golden decisions are a section of the policy guide.

## A. Cedar binding evaluation (2026-12-04)

**Candidates on PyPI.**

| Package | Version | License | Notes | Verdict |
|---|---|---|---|---|
| `cedarpy` | 4.12.2 (2026-10-14) | Apache-2.0 (LICENSE in the wheel; the PyPI license field is empty) | wraps `cedar-policy` 4.12.0 (SBOM in the wheel); no runtime dependencies; `requires_python >=3.10`; wheels for CPython 3.11 to 3.14 on macOS x86_64 and arm64, manylinux x86_64 and aarch64, Windows amd64, plus an sdist; no musllinux wheels; releases since 2023-07; repo last pushed 2026-12-01, not archived; mostly one maintainer; README says it is not officially supported by AWS or the Cedar team | chosen (Q1) |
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
