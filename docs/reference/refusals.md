# Refusals

What the agent is told when agentgovern does not let a tool call run, and how each adapter delivers it. Source: `src/agentgovern/decide/refusal.py`, the adapters in `src/agentgovern/intake/`, and `sdk.py` (`enforce`). Design: [design/decide.md](../design/decide.md) §15. Requirements: BX-4, EN-1.

A refusal is written for the agent, so it can replan: one fixed sentence about what happened, one hint about what to do instead, for a deny the other actions the same policy would allow, and whether the same call may work later. It never names the rule that matched, never shows policy text, and never holds argument text from the refused call. The operator sees the full Decision in the record, with the rule and the explanation, and can run [`agentgovern explain`](explain.md) for the one change that would flip it.

## One renderer

Every adapter uses the same two functions:

- `refusal_for(decision) -> Refusal` builds the refusal of a Decision that does not let the call run. It raises `ValueError` for `allow` and `redact`.
- `render_text(refusal) -> str` gives the one line the agent reads:

```
agentgovern refused this action ({code}). {message} {hint} retryable={true|false}
```

A denied call with permitted alternatives has one more sentence before `retryable=`: `Allowed instead: ...` (see [Allowed instead](#allowed-instead)).

For example:

```
agentgovern refused this action (policy_match). The policy does not allow this action. Choose a different action or a narrower target, or ask the owner to change the policy. retryable=false
```

`Refusal` fields:

| Field | What |
|---|---|
| `code` | the reason code the refusal shows (see [Which code](#which-code)) |
| `outcome` | the Decision's own outcome: `deny`, `ask`, `rate_limit` or `stop` |
| `message` | one sentence for the code, from the template table |
| `hint` | one sentence: what to do instead |
| `retryable` | `true` when the same call may succeed later with no change |
| `retry_after` | seconds, from the Decision; null when it has none |
| `alternatives` | for a `deny`, the Decision's `permitted_alternatives`: `domain.verb` pairs the same policy allows (see [Allowed instead](#allowed-instead)); empty for every other outcome |

The model is strict and frozen.

## Which code

`refusal_code(decision)` picks the code:

- Until approvals exist (0.1.0-M6), an `ask` is refused as `human_approval_required`.
- An `ask` that `[policy] on_error = "ask"` made from a failure keeps the failure code, so the operator still sees what failed. These are the codes `on_error` applies to: `engine_unavailable`, `policy_unavailable`, `unknown_action`, `evaluation_timeout`, `session_store_unavailable`, `policy_evaluation_error`.
- Every other outcome shows its own reason code.

The daemon and library pipelines record the `ask` the same way: the Decision is recorded as a `deny` with that code, and keeps its rule, policy, criticality and factors.

## `retryable`

`retryable` is `true` for exactly these codes, and `false` for every other code:

| Code | Why the same call may work later |
|---|---|
| `rate_limited` | the limit window passes |
| `engine_unavailable` | agentgovern could not decide; the fault may clear |
| `evaluation_timeout` | the decision took longer than its 50 ms budget |
| `session_store_unavailable` | the registry could not be read |
| `daemon_unreachable` | the hook could not reach the daemon |
| `daemon_timeout` | the daemon did not answer in time |

Every policy deny, `unknown_action`, `policy_unavailable`, `policy_evaluation_error`, `human_approval_required` and `human_approval_timeout` are not retryable: the same call gets the same answer until someone changes the policy, the declaration or the approval.

When a retryable Decision has `retry_after`, the hint is "Retry after N seconds." instead of the template hint.

## Allowed instead

For a `deny`, the refusal can name other actions the same policy would allow, so the agent can pick one instead of guessing. Source: `src/agentgovern/decide/alternatives.py`, `decide/data/alternatives.toml`, and `engine.py`. Design: [design/decision-controls.md](../design/decision-controls.md) §6. Requirements: DE-3 (`permitted_alternatives`), EN-1.

```
agentgovern refused this action (policy_match). The policy does not allow this action. Choose a different action or a narrower target, or ask the owner to change the policy. Allowed instead: Append to a file (fs.append). retryable=false
```

That is real output for a policy that forbids `fs.write` and permits `fs.append`. A deny with no alternative has no extra sentence:

```
agentgovern refused this action (default_deny). No policy rule allows this action. Choose an action the policy allows, or ask the owner to add a rule for this one. retryable=false
```

**The text.** `Allowed instead: <description> (<domain.verb>); <description> (<domain.verb>).` The description is the vocabulary's curated text for that verb, with the trailing full stop removed (for example `Read file contents (fs.read)`). It holds no rule id, no policy detail and no argument text. A pair the vocabulary does not know is left out, and when none is left there is no sentence. Tests: `tests/decide/test_refusal.py` (`test_a_deny_with_alternatives_adds_one_line_with_the_curated_verb_descriptions`, `test_a_pair_the_vocabulary_does_not_know_is_not_shown`, `test_the_alternatives_line_never_shows_the_rule_the_explanation_or_argument_text`).

**Only a deny.** An `ask`, `rate_limit` or `stop` shows no alternatives, whatever the Decision holds (`test_only_a_deny_offers_alternatives`).

**Where the list comes from.** A curated table, `decide/data/alternatives.toml`, maps a denied pair to up to 8 candidate pairs, best first (54 denied pairs in 0.1.0). A table that names a pair the vocabulary does not know, lists a pair twice or lists itself is refused when it loads. A candidate is only a candidate: the engine offers it after it has decided it.

For a `deny` that an owner rule, a gate rule or the manifest default decided, the engine, after it has shaped the Decision:

1. Takes the candidates for the denied pair, in table order.
2. Builds the same call with the pair replaced and its shell segments removed, so the engine decides exactly one pair.
3. Decides each with the full engine, owner policy and gate. A pair that the gate would ask about is not allowed, so it is not listed.
4. Keeps the pairs whose decision is `allow`, at most 3, in table order.

It stores them in `Decision.permitted_alternatives`, which is recorded with the decision. The list holds pair ids only.

The step is best effort and never changes the outcome. Any error, or more than a quarter of the 50 ms decision budget (12.5 ms), gives an empty list. It does not run for a failure, an unknown action or a contributor, because then the engine could not decide as the policy would. A shadow deny gets alternatives too. A candidate is never given alternatives in turn. Tests: `tests/decide/test_alternatives.py`, `test_alternatives_run.py`, `test_alternatives_engine.py`.

Not in 0.1.0: curated agent-facing wording for every action (DE-51, 0.2.0) and rewriting a call into a safe variant (DE-86, 0.2.0). The one template above is all there is.

## Templates

The message and hint per reason code (`TEMPLATES` in `decide/refusal.py`). A registered code with no template shows its registry summary as the message and the hint "Use a narrower action or ask the owner to change the policy." A code that is not registered shows "The action was refused." with that hint.

| Code | Message | Hint | Retryable |
|---|---|---|---|
| `policy_match` | The policy does not allow this action. | Choose a different action or a narrower target, or ask the owner to change the policy. | no |
| `default_deny` | No policy rule allows this action. | Choose an action the policy allows, or ask the owner to add a rule for this one. | no |
| `default_ask` | No policy rule decides this action, so a human must approve it. | Continue without this action, or ask the user to run it. | no |
| `unknown_action` | This action or tool is not one agentgovern knows, so it is not allowed. | Use a known tool for the task, or ask the owner to declare this tool. | no |
| `irreversible_action` | The action cannot be undone, so it may not run without a human. | Choose a reversible action, or ask the user to run this one. | no |
| `human_gate_required` | A human must confirm this kind of action before it can run. | Continue without this action, or ask the user to run it. | no |
| `agent_probation` | This agent is on probation, so stricter rules apply to it. | Use a read-only or narrower action, or ask the owner to classify the agent. | no |
| `rate_limited` | The action was rate limited. | Wait, then retry the same call. | yes |
| `engine_unavailable` | agentgovern could not reach a decision, so the action is refused. | Retry the same call shortly; if it keeps failing, ask the owner to run agentgovern doctor. | yes |
| `policy_unavailable` | No valid policy is loaded, so every action is refused. | Ask the owner to fix the policy; agentgovern check names the problem. | no |
| `policy_evaluation_error` | A policy rule failed to evaluate, so the action is refused. | Ask the owner to fix the policy; agentgovern check names the problem. | no |
| `evaluation_timeout` | The decision took too long, so the action is refused. | Retry the same call. | yes |
| `session_store_unavailable` | agentgovern could not read the session state, so the action is refused. | Retry the same call shortly. | yes |
| `human_approval_required` | A human must approve this action before it can run. | No approval can be requested yet; continue without this action, or ask the user to run it. | no |
| `human_approval_timeout` | No approval arrived in time, so the action is refused. | Continue without this action, or ask the user. | no |
| `deny_request_pending` | An approval request for this exact action is still pending, so it is refused. | Stop and ask the user to approve the request with `agentgovern pending`, then retry the same call. | no |
| `deny_request_unknown` | No approval request with that id exists, so the action is refused. | Make the call again to raise a new request, or continue without this action. | no |
| `deny_denied` | A human denied this action. | Do not repeat it; choose a different approach. | no |
| `deny_action_identity_mismatch` | The approved action differs from this one, so it is refused. | Make exactly the call that was approved, or ask for a new approval. | no |
| `request_not_decisionable` | The approval for this action was already used or can no longer be decided, so it is refused. | Make the call again to raise a new request, or ask the user. | no |
| `request_cancelled` | The approval request was withdrawn, so the action is refused. | Make the call again if it is still needed, or continue without this action. | no |
| `flood_throttled` | Too many approval requests came in at once, so this one was denied. | Stop repeating requests; wait, then make a different call or ask the user. | no |
| `crash_recovered` | The approval could not be recorded, so nothing was approved and the action is refused. | Make the call again to raise a new request, or ask the owner to run agentgovern doctor. | no |
| `daemon_unreachable` | The hook could not get a decision in time. | Check that the agentgovern daemon is running (agentgovern doctor), then retry. | yes |
| `daemon_timeout` | The hook could not get a decision in time. | Check that the agentgovern daemon is running (agentgovern doctor), then retry. | yes |
| `intake_adapter_failed` | agentgovern could not read this call, so it is refused. | Ask the owner to run agentgovern doctor. | no |
| `adapter_degraded` | The agent framework version is outside the range agentgovern was tested with, so every call is refused. | Ask the owner to install a tested version; agentgovern doctor names it. | no |
| `already_executed` | This tool call already ran, so it is not run again. | Do not repeat it; its result is in the record. | no |
| `outcome_unknown` | This tool call started before but its outcome was not recorded, so it is not run again. | Check the state of the target before making a new call. | no |
| `tool_call_id_reused` | This tool call id was used before for a different call, so the call is not run. | Make the call again with a new id. | no |
| `audit_sink_error` | The decision could not be recorded, so the action is refused. | Ask the owner to run agentgovern doctor. | no |

What each code means for the operator, and its exit code, is in [reason-codes.md](reason-codes.md).

## Per adapter

### Claude Code hook

A `PreToolUse` guard hook answers `deny`, `rate_limit`, `stop` and `ask` with a deny on stdout, exit 0:

```json
{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"agentgovern refused this action (human_approval_required). A human must approve this action before it can run. No approval can be requested yet; continue without this action, or ask the user to run it. retryable=false"}}
```

`permissionDecisionReason` is `render_text(refusal_for(decision))`. `allow`, `redact` and every non-guard event print nothing.

When the hook client cannot get an answer from the daemon in time, it prints a fixed deny that needs no daemon and no imports beyond the standard library:

```
agentgovern refused this action (engine_unavailable). The hook could not get a decision in time. Check that the agentgovern daemon is running (agentgovern doctor), then retry. retryable=true
```

`tests/decide/test_refusal.py` checks that this text agrees with the renderer on its code and `retryable`.

### LangGraph guard

A refused call becomes an error tool message, never an exception, so the graph keeps running and the model can choose another tool:

```python
ToolMessage(
    content=render_text(refusal),          # what the model reads
    artifact=refusal.model_dump(mode="json"),  # the Refusal, kept off the model input
    name=<tool name>,
    tool_call_id=<tool call id>,
    status="error",
)
```

The artifact is not sent to the model, and a checkpointer keeps it as it is. `redact` runs the tool, like `allow`. A decider that raises gives `engine_unavailable`, which is recorded.

An `ask` pauses the graph with a LangGraph `interrupt`. Until approvals exist (0.1.0-M6), resuming finds no approval and the call is refused with `refusal_code`: `human_approval_required`, or the failure code when `on_error = "ask"` made the ask. See [govern a LangGraph agent](../guides/langgraph.md).

### Custom loops: `enforce`, `aenforce`, `Refused`

```python
import agentgovern

try:
    agentgovern.enforce(action)
except agentgovern.Refused as exc:
    tool_result = str(exc)          # hand this to the model as the tool result
    exc.refusal.retryable           # the Refusal fields
    exc.decision.matched_rule       # the full Decision, for your own logs
else:
    tool_result = run_the_tool()
```

`enforce(action, ctx=None)` decides like `evaluate` and records the decision. It returns the Decision for `allow` and `redact`. For every other outcome, and for every failure (which `evaluate` turns into a deny), it raises `Refused`. `aenforce` is the async twin.

`Refused` is the one exception: `exc.decision` is the full Decision, `exc.refusal` is the `Refusal`, and `str(exc)` is `render_text(exc.refusal)`. A copy or a pickle of it (for example one a worker process sends back) is rebuilt from its Decision, so all three are still there. All three names load on first use; `import agentgovern` stays light.

`evaluate` and `aevaluate` keep returning a Decision and never raise. See [use as a library](../guides/library.md).

## Related

- [Reason codes](reason-codes.md): every code, its stage and its exit code.
- [Policy guide](../guides/policy.md): where the rules and reason codes come from.
- [Socket protocol](socket-protocol.md): how the hook client reaches the daemon.
