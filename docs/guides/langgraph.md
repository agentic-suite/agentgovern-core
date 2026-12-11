# Govern a LangGraph agent

Put every tool call of a LangGraph agent through agentgovern by swapping one node. Source: `src/agentgovern/langgraph.py` and `intake/langgraph/` (`toolnode.py`, `adapter.py`, `recorder.py`). Design: [design/intake.md](../design/intake.md) §16. Requirements: IN-31, BX-6.

> **0.1.0-M3 state.** The default decider is the store's policy engine ([design/decide.md](../design/decide.md) §16). You can pass your own `Decider` to the guard (see [Use your own guard](#use-your-own-guard)). An action the policy asks about raises one approval request and pauses the graph until a person answers (see step 7).

## Install

```
pip install 'agentgovern-core[langgraph]'
```

The extra installs `langgraph` and `langgraph-prebuilt`. `import agentgovern.langgraph` without them fails with an `ImportError` that names this command. `import agentgovern` alone never loads LangGraph or LangChain.

## Use it

Replace `ToolNode(tools)` with `GovernedToolNode(tools)`. It takes the arguments `ToolNode` takes.

```python
from agentgovern.langgraph import GovernedToolNode

tools_node = GovernedToolNode(tools)   # instead of ToolNode(tools)
```

Pass a `thread_id` as you do for any checkpointed graph. It becomes the record's `session_id`, unchanged:

```python
graph.invoke(inputs, {"configurable": {"thread_id": "support-4411"}})
```

Without a `thread_id` a session id is generated and the run is labelled `session_source: generated`. A subgraph's records name their parent run (`checkpoint_ns` levels separated by `|`). The framework's run id is kept as the record's `run_id`, written as ULID text.

To declare what each tool is, see [tool declarations](../reference/tool-declaration.md). A tool with no declaration is `unknown.unknown` and is never allowed.

### Compose with your own wrapper

If you already use `ToolNode(tools, wrap_tool_call=...)`, either pass it to `GovernedToolNode` as before, or add ours to a plain `ToolNode`:

```python
from langgraph.prebuilt import ToolNode
import agentgovern.langgraph as ag

node = ToolNode(tools, wrap_tool_call=ag.wrap_tool_call, awrap_tool_call=ag.awrap_tool_call)
```

With `GovernedToolNode`, a wrapper you pass runs inside ours, so governance is always outermost. A sync-only wrapper still works in an async graph: it runs in a worker thread.

### Use your own guard

`wrap_tool_call` and `awrap_tool_call` use a default guard that decides with the one decider and records to the store the CLI would pick (`AGENTGOVERN_HOME`, then the nearest `.agentgovern/`, then `~/.agentgovern/`). To change either, build a guard:

```python
from agentgovern.langgraph import GovernedToolNode, LangGraphGuard

guard = LangGraphGuard(decider=my_decider, agent="refund-bot", version="1.4", end_user="u-17")
tools_node = GovernedToolNode(tools, guard=guard)
```

`set_default_guard(guard)` replaces the guard behind the module-level wrappers, and `set_default_guard(None)` resets it.

## What happens on each call

Parallel calls and calls inside subgraphs each pass through the guard.

1. Build the Action and the RunContext from the call and the run config.
2. If the installed LangGraph is outside the tested range, deny with `adapter_degraded` (below).
3. Read the record for this call. If the call already has a result, deny with `already_executed`. If it started and has no result, deny with `outcome_unknown`. Neither runs the tool again (see [Crash resume](#crash-resume)).
4. Ask the decider and record the decision before anything runs. A decider that raises is a deny with `engine_unavailable`.
5. **Allow, redact:** record `tool.started`, run the tool, record `tool.result`, and return the result. Output scrubbing for `redact` is 0.1.1.
6. **Deny, rate limit, stop:** return an error `ToolMessage` and do not run the tool.
7. **Ask:** the approval stage raises one request for the call and the store mints its `request_id`, so a graph node that runs again finds the same request. The guard pauses the graph with `interrupt()`; the payload is `{"agentgovern": {"request_id", "action_identity", "card"}}`. On resume the resume value is never read: it is only a pointer. The guard reads the stored resolution by `request_id`. Only an approval of this exact call lets it run, and it is used once: the identity covers the tool, the pair, the arguments, the run, the session and the tool declaration, never the call id, so a retried call finds its approval and a call with other arguments does not. Anything else is a deny and the tool does not run: `deny_request_pending` (nobody answered), `deny_denied`, `human_approval_timeout`, `request_cancelled` or `flood_throttled`. Through `GovernedToolNode` an approved call is checked again on the request that reaches the tool, after your own `wrap_tool_call` ran: a changed argument is `deny_action_identity_mismatch`. A wrapper you compose below an opaque `execute` yourself is not seen; use `GovernedToolNode` to have it checked.

Any error in agentgovern's own code is a deny with `intake_adapter_failed`. A failure to open or write the record is a deny with `audit_sink_error`. The tool is never called after an error. The guard opens the store's ledger in your process and writes to it directly.

A refusal is a `ToolMessage` with `status="error"`. Its content is the one line the model reads:

```
agentgovern refused this action (<reason_code>). <message> <hint> retryable=<true|false>
```

The message and the hint come from a template per reason code. The content never holds the call's arguments or the rule that matched. `retryable=true` means the same call may succeed later unchanged; otherwise the model should choose another action. The message's `artifact` holds the same refusal as a dict (`code`, `outcome`, `message`, `hint`, `retryable`, `retry_after`, `alternatives`) for your code; LangChain does not send `artifact` to the model. The graph keeps running and nothing is raised. Design: [design/decide.md](../design/decide.md) §15. The reason codes are in [reason-codes.md](../reference/reason-codes.md).

If the tool itself raises, the guard records `tool.result` with `ok: false` and the exception's type name, then re-raises, so your own `handle_tool_errors` setting applies as before. If the tool pauses the graph with its own `interrupt()` (`GraphBubbleUp`), the guard records the result as `is_interrupt: true` and re-raises it untouched. On resume that tool may run again.

## Crash resume

The guard keeps one record per step of a call, keyed by `(thread_id, tool_call_id, step)`. A step written twice is one record. Before the tool runs it writes `tool.started`. After it runs it writes `tool.result`.

When a graph is resumed from a checkpoint and re-enters the node for the same call:

| What the record holds | What the guard does | Reason code |
|---|---|---|
| a `tool.result` | does not run the tool; returns an error `ToolMessage`. The result is in the record, but its content is not replayed | `already_executed` |
| `tool.started` and no result | does not run the tool; returns an error `ToolMessage`. The effect may or may not have happened | `outcome_unknown` |
| a record for this `tool_call_id`, but the arguments differ from the recorded ones | does not run the tool; returns an error `ToolMessage`. The id was used for a different call | `tool_call_id_reused` |
| neither | decides and runs as usual | |

The guard keeps the argument digest in `tool.started`. The same id with the same arguments is a re-entry (`already_executed` or `outcome_unknown`). The same id with other arguments is `tool_call_id_reused`, so a model that reuses an id cannot get a different call refused as if it had run.

**The 24 h window.** These markers are dedup rows, kept for `[ledger] dedup_window_seconds` (default 86 400 s, 24 h). Inside the window a call that already ran is not run again. After it the row is gone, so a crash-resume that comes more than 24 h after the call can run the tool again, and the id can be used again. Resume a graph inside the window if the side effect must not repeat.

So a crash during or after `execute` never runs a side effect twice. A re-entry is recorded as a `denied` record at the step `decision.reentry`. Your checkpointer keeps agent durability. agentgovern keeps only the truth about approvals and execution.

## Tested range and the degraded state

The adapter is tested against `langgraph >=1.2.24,<1.3` and `langgraph-prebuilt >=1.1.3,<1.2`. That range is in the adapter's manifest, and the CI legs that check it are in [live-records.md](live-records.md).

When the guard is created (on the first guarded call, for the default guard) it compares the installed versions with the range. If either is outside it, or not installed, the adapter is **degraded**: every guarded call is denied with `adapter_degraded`, and the decision is recorded. `adapter_status()` returns the state and the reason, for example `langgraph 1.3.0 is outside the tested range >=1.2.24,<1.3`. Widening the range needs a check of each version.

## Run records and the table

The adapter declares `guard:tool_call`, `record:tool_call` and `approve:interrupt`. It declares these gaps:

| Gap | Meaning |
|---|---|
| `surface:tools_called_outside_toolnode` | a tool called by your own code, not through a governed node, is not seen |
| `credential:not-built`, `stop:not-built` | these stages are not built in 0.1.0; they ship in 0.1.1 |

The [compatibility table](../reference/compatibility.md) shows the evidence for each stage. A cell is `live-verified` only when a run record from a green CI run is committed. How those records are made and committed is in [live-records.md](live-records.md). The adapter contract and the conformance runner are in [adapter-contract.md](../reference/adapter-contract.md).
