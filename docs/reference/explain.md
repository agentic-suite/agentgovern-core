# Explain

`agentgovern explain` says why a call got its outcome and names the one change that would flip it. Source: `src/agentgovern/decide/explain.py` and `flip.py`. Design: [design/decision-controls.md](../design/decision-controls.md) §3. Requirements: DE-3, DE-50. Gate: G5 (every deny and ask is actionable).

`explain` reads the policy, decides the call as the engine does, and prints the Decision's fields plus a `suggested_change`. It does not record anything and it does not run the call.

## Command

```
agentgovern explain ACTION_JSON [--policy PATH] [--json] [--home PATH]
```

| Part | What |
|---|---|
| `ACTION_JSON` | The call, as a JSON string. `-` reads it from stdin. |
| `--policy PATH` | A policy root, which must have a `policy.toml`. The default is `AGENTGOVERN_POLICY_PATH`, then `<store>/policy`, as `agentgovern check` finds it. When the store has no policy files, the `[policy] posture` preset decides. |
| `--json` | Print the `agentgovern.explain.v1` document instead of the text form. |
| `--home PATH` | Store root override, as for every command. |

`--yes` is not accepted: `explain` changes nothing.

### The call

`ACTION_JSON` is a golden-case call (`testing/golden.py`, [policy guide](../guides/policy.md#golden-decisions)). `explain` builds the Action with the same code the golden replay and intake use. It accepts two shapes:

- **A flat call.** The call fields sit at the top level, with an optional `agent` object beside them.
- **A whole golden case.** An object with a `call` key (and an optional `agent` and `name`). `expect` is ignored in both shapes.

```json
{"tool": "write_file", "declaration": {"action_class": "write", "action": "fs.write"}, "environment": "prod"}
```

| Field | Rule |
|---|---|
| `tool` | Required. The tool name. |
| `harness` | `raw` (default), `langgraph` or `claude_code`. A `claude_code` call is a hook call: it takes no `declaration`, `annotations` or `data_class`. |
| `args`, `command` | The tool's arguments. `command` is short for `args.command`; give one of them. |
| `environment` | `dev`, `test`, `staging`, `prod` or `unknown`. It stands for `[policy] environment` for this call. |
| `data_class` | `public`, `internal`, `customer` or `secret`. It needs a `declaration`. |
| `declaration` | `{action_class, action, human_gate, credential}`, as `@agentgovern.tool` makes it. See [tool declarations](tool-declaration.md). |
| `annotations` | MCP hints (`readOnlyHint` and the rest). |
| `agent` | `{agent_class, status, subagent}`: the session state the rules read. |

Unknown keys and wrong types are refused. A call that is not JSON, not an object, or not a valid call exits 2:

```
the call is not JSON. Nothing was evaluated and nothing was written. Give a golden-case call as JSON (design/decide.md §17.1), with an optional agent object.
```

## What it does and does not do

- It evaluates the call with the engine's own code (`Engine.evaluate_detailed`). The outcome is the one a real call gets. Nothing in `explain` can change an outcome.
- It writes no ledger record and no event (`test_explain_writes_nothing`).
- It needs no signature. It reports the signature state of the policy root in the last line and does not gate on it. `policy verify` and the loader gate. See [policy signing](policy-signing.md).
- It does not print `permitted_alternatives`. They are on the Decision a real call records, and in the refusal text. See [refusals](refusals.md#allowed-instead).
- `Decision.suggested_change` stays `null` in the ledger and on the hot path. The sentence is computed here only.
- A policy that does not load is explained as the deny-all it is (see [Failures](#failures)), not refused.

### Exit codes

| Exit | When |
|---|---|
| 0 | An explanation was produced. This includes an explained deny, an ask and a failure deny: the command succeeded. |
| 2 | The input is not a valid call, or the call cannot be built. Nothing was evaluated. |
| 4 | `explain` cannot run: the policy cannot be read at all, or the engine raised. No document is printed. |

## Text form

Real output, from a scratch policy where a forbid rule denies `fs.write` in `prod`:

```
$ agentgovern explain --policy ./policy '{"tool":"write_file","declaration":{"action_class":"write","action":"fs.write"},"environment":"prod"}'
Denied by rule demo.no_prod_write for fs.write in environment prod.
outcome: deny (reason policy_match, criticality med)
rule: demo.no_prod_write (forbid, rules.cedar:7)
factors:
  tool_category = fs (input)
  action_class = write (input)
  environment = prod (matched)
  data_class = unknown (input)
  agent_class = unknown (input)
  session_state = {"agent_status":"unknown","is_subagent":false} (input)
  action = fs.write (matched)
  risk = med (input)
policy: demo-1 sha256:56be31685113f2d338136c1fe06e80c065f1a3f28b869bc9aad6ec6579ff898d (balanced)
shadow: false
suggested change: Make the call in environment dev instead of prod: the policy then allows it.
signature: single-signer
```

The lines are: the Decision's explanation; outcome, reason code and criticality; the rule; the factors; the policy version, hash and posture; whether the decision is shadow; the suggested change; the signature state. For an `allow` the suggested change is `none (the outcome is allow)`.

## JSON document

`--json` prints one `agentgovern.explain.v1` document with sorted keys. There is no schema file, the same as `agentgovern.check.v1`.

| Field | Meaning |
|---|---|
| `schema` | `"agentgovern.explain.v1"` |
| `outcome`, `reason_code`, `criticality` | From the Decision. |
| `explanation` | The Decision's own sentence. |
| `factors` | The Decision's factors: `{dimension, value, contribution}`. `contribution` is `matched` when the deciding rule reads that dimension, otherwise `input`. |
| `matched_rule` | The rule id, or a reserved `engine.*` id: `engine.default_deny`, `engine.default_ask`, `engine.unknown_action`, `engine.policy_unavailable` and the other failure ids. |
| `rule` | The matched rule, or `null` (see below). |
| `policy` | `{version, hash, posture, packs}`. |
| `shadow` | `true` when the policy is a shadow policy and an owner rule or the default decided. See [shadow mode](../guides/shadow-mode.md). |
| `suggested_change` | One sentence, or `null` for an `allow`. |
| `change` | `{kind, dimension, from, to, verified}`, or `null` for an `allow`. |
| `signature` | `signed`, `single-signer`, `unsigned` or `unchecked`. |

`rule` is `{id, effect, file, line, column, reads, annotations}`:

- `file`, `line` and `column` say where the rule is in the policy root. For a shipped gate rule `file` is `agentgovern:gate.cedar`.
- `reads` lists the dimensions the rule reads.
- `annotations` is `{reason_code, criticality, human_gate, tags}` as the rule wrote them.
- `rule` is `null` when no rule in the policy files decided: the manifest default, an unknown action, a failure and a contributor. Then `matched_rule` is an `engine.*` id.

`signature` is `unchecked` when there are no policy files (the shipped preset applies and needs no signature) or when the state cannot be worked out. `unchecked` never means the policy is fine. An under-signed or invalid policy shows as `unsigned`, because the loader refuses it.

Two runs on the same inputs give the same document (`test_two_runs_give_the_same_document`).

## `suggested_change`

The sentence is action-side first, then policy-side. `change.kind` says which.

| `change.kind` | When | `verified` |
|---|---|---|
| `action` | One change to the call's `environment` or `data_class` turns the outcome into `allow`. The search re-evaluated it. | `true` |
| `policy` | An owner rule, a gate rule or the default decided, and no single change to the call flips it. The sentence names the rule and what to change in it. It is built from a template, not re-evaluated. | `false` |
| `operator` | A failure, an unknown action or a contributor decided. There is no rule to edit. The sentence is the refusal hint for the reason code, with a command or a path. | `false` |

`dimension`, `from` and `to` are `null` unless `kind` is `action`.

### The action-side search

`flip_search` runs only when the winner is an owner rule, a gate rule or the default. It:

1. Takes the dimensions that the Decision shows as `matched`, in this order: `environment`, then `data_class`.
2. For each, tries the other values in a fixed order: `dev`, `test`, `staging`, `prod` for the environment; `public`, `internal`, `customer`, `secret` for the data class. It skips the current value and never tries `unknown`. A current value of `unknown` is changed like any other.
3. Re-evaluates the changed call through the engine. The first value that gives `allow` is the change.

At most 8 evaluations run. The search changes one dimension at a time and never a combination. It never varies `path_scope`, `target`, `agent_class` or `session_state`. If an evaluation raises, the search ends and the policy-side sentence stands.

`data_class` is tried only for a tool the owner's code declared (a `declaration` with `source` `builder`, which a golden call or `@agentgovern.tool` makes). A call with no such declaration cannot carry a data class, so a change to it could not be applied. Tests: `tests/decide/test_explain_flip.py`.

### Sentences

Action change:

```
Make the call in environment dev instead of prod: the policy then allows it.
Declare the call's data class as public instead of secret: the policy then allows it.
```

Policy change, by what decided:

| Winner | Sentence |
|---|---|
| A `forbid` rule | `Edit rule <id> in <file>:<line>, which denies <pair>: a forbid wins over every permit, so the forbid itself has to change.` |
| A rule that asks | `Edit rule <id> in <file>:<line>, which makes <pair> ask a human, so it no longer asks.` |
| The default | `Add a permit rule for <pair> to the policy: no rule decides it, so engine.default_deny denies it.` (`engine.default_ask ... asks a human.` for an ask) |
| A shipped gate rule | `Rule <id> is a shipped gate rule that denies <pair>, and no owner rule can lower it, so the call has to change.` For an ask: `... asks a human about <pair>, and no owner rule can lower it, so a person has to run it.` |

When no policy files exist and the shipped preset decides, the sentence starts `Run agentgovern init --posture <posture> to copy the preset into the policy root, then` and drops the file and line.

A policy change that no test re-evaluates is a pointer, not a promise. Editing the rule may need more than the sentence says.

### Failures

A failure deny is explained, not refused. The change is `operator`: the refusal hint for the code, made specific:

```
$ agentgovern explain --policy ./badpol '{"tool":"read_file","declaration":{"action_class":"read","action":"fs.read"}}'
Denied: the policy could not be loaded (policy_unavailable).
outcome: deny (reason policy_unavailable, criticality high)
rule: engine.policy_unavailable (not a rule in the policy files)
factors:
policy: unavailable sha256:9f081b653309b743a84047acac7d9cd7890268c6fb7e2e72b43e095ace4420b8 (balanced)
shadow: false
suggested change: Ask the owner to fix the policy; agentgovern check names the problem.
signature: unsigned
```

An unknown action points to the declaration page:

```
suggested change: Use a known tool for the task, or ask the owner to declare this tool. See docs/reference/tool-declaration.md.
```

A refusal hint that names no command or path gets `Run agentgovern doctor.` added, or `If it keeps failing, run agentgovern doctor.` for a retryable code.

An explicit policy path that cannot be read at all exits 4. A folder given with `--policy` that has no `policy.toml` is such a path: an explicit root never falls back to the preset.

```
the policy at nonexistent cannot be read (the policy path set in AGENTGOVERN_POLICY_PATH is not a directory). No explanation was made and nothing was written. Run agentgovern check to see the policy problem, or agentgovern doctor.
```

## G5: every deny is actionable

`tests/decide/test_actionability.py` checks, for every `deny` and `ask`, that the `explain --json` document and the call are enough to act on. The oracle reads only that document. For each case it requires:

1. `matched_rule` is a rule of the policy (the `rule` block holds it) or an `engine.*` id.
2. `suggested_change` is a non-empty sentence.
3. An `action` change flips the outcome: applying `from -> to` to the call and explaining again gives `allow`. The `from` value must be the one the factors show.
4. A `policy` change names the matched rule id.
5. An `operator` change names an `agentgovern` command or a path or file.

The cases are every `deny` and `ask` of the acceptance matrix in all three presets (`test_every_deny_and_ask_of_the_acceptance_matrix_is_actionable`), of the golden sets (`test_every_deny_and_ask_of_the_golden_sets_is_actionable`), of every failure code (`test_every_failure_code_is_actionable`), and of `tests/fixtures/decide/actionability.toml`. The run prints counts: cases, allows, and cases with an action, policy or operator change.

What a pass does not prove: it shows that every deny and ask has a sentence, that an action change flips the outcome and that a policy change names the rule. It does not prove a person understood the sentence, and a policy change is not re-evaluated.

## Related

- [Refusals](refusals.md): what the agent is told, which is not what `explain` prints.
- [Policy guide](../guides/policy.md): rules, presets and golden decisions.
- [Reason codes](reason-codes.md): every code and its exit.
- [Design](../design/decision-controls.md) §3.
