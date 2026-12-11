# Use agentgovern as a library

Call agentgovern from Python code: decide an action, ask for approval, and record runs and steps. No daemon is needed. Source: `src/agentgovern/sdk.py` and `intake/library.py`. Design: [design/intake.md](../design/intake.md) §13. Requirements: IN-30, BX-11.

> **0.1.0-M3 state.** The default decider is the store's policy engine ([design/decide.md](../design/decide.md) §16). `ask` raises one approval request through the approval stage and `wait` reads its resolution (see below). `stop` is not in 0.1.0.

## Install

```
pip install agentgovern-core
```

The base install has fewer than 15 dependencies. The LangGraph adapter is an extra: `pip install 'agentgovern-core[langgraph]'`. Without it, `import agentgovern.langgraph` fails with an `ImportError` that names that command. See [govern a LangGraph agent](langgraph.md).

## Names

`import agentgovern` is light. These names load on first use:

| Name | What it is |
|---|---|
| `evaluate(action, ctx=None)` | Decide an action and record the decision. Returns a `Decision`. |
| `enforce(action, ctx=None)` | Decide like `evaluate`. Returns the `Decision` for `allow` and `redact`, otherwise raises `Refused`. |
| `Refused` | The one exception `enforce` raises. `str(exc)` is the refusal for the model. |
| `ask(action, ctx=None, *, expires_in=300)` | Ask for approval. Returns an `ApprovalRequest`: `wait()` / `wait_sync()` give its `resolution/1.0` and `cancel()` / `acancel()` withdraw it. |
| `trace_agent(name, version=None, *, session_id=None, end_user=None)` | One agent run. |
| `span(kind, name)` | One step of the run. `kind` is `plan`, `tool`, `retrieval`, `memory` or `approval`. |
| `aevaluate`, `aenforce`, `aask` | Async twins. Same code, run off the event loop. |
| `tool`, `govern_tools`, `action_from_tool_call`, `context_from_config`, `context` | See [tool declarations](../reference/tool-declaration.md). |

`import agentgovern` never loads the CLI, the service, `doctor`, the Claude Code or LangGraph adapters, `langgraph` or `langchain_core`.

## Decide an action

```python
import agentgovern

ctx = agentgovern.context(agent="triage", version="1.2")
action = agentgovern.action_from_tool_call({"name": "search_docs", "args": {"q": "refund"}}, ctx=ctx)

decision = agentgovern.evaluate(action)
if decision.outcome != "allow":
    print(decision.reason_code)   # for example policy_unavailable
```

`evaluate` and `ask` do not raise for a failure on the decide path. Any error becomes a deny, never an allow. When the record cannot be written the reason is `audit_sink_error`. A value that is not an `Action` is a deny with `intake_adapter_failed`.

The context used is, in order: the `ctx` you pass, the innermost `trace_agent`, the action's own context.

## Enforce in a custom loop

`enforce` is for an agent loop you write yourself. It raises `agentgovern.Refused` for every outcome except `allow` and `redact`, failures included, after the decision is recorded:

```python
try:
    agentgovern.enforce(action)
    result = run_the_tool()
except agentgovern.Refused as exc:
    result = str(exc)            # hand this to the model as the tool result
```

`str(exc)` is one line: `agentgovern refused this action (<reason_code>). <message> <hint> retryable=<true|false>`. It never holds the call's arguments or the rule id, so the model can read it and choose another action. `exc.refusal` has the same fields (`code`, `outcome`, `message`, `hint`, `retryable`, `retry_after`, `alternatives`), and `exc.decision` is the full `Decision` for your own logs. `retryable=true` means the same call may succeed later unchanged (`engine_unavailable`, `evaluation_timeout`, `session_store_unavailable`, `rate_limited`). Design: [design/decide.md](../design/decide.md) §15.

```python
request = agentgovern.ask(action)
resolution = request.wait_sync()        # or: await request.wait()
resolution.outcome, resolution.reason_code   # "allow", "allow_approved" once a person approved; else a deny
request.cancel()                        # withdraw it: the resolution is "deny", "request_cancelled"
```

`ask` evaluates the action first. When policy denies it, the resolution is that deny and no request is raised. Any other outcome raises one request, bound to the action (the tool, the arguments, the run and the session, never the call id), so asking again for the same call returns the same request. `wait` returns when the request is answered, cancelled or past its deadline (`human_approval_timeout`); only an approval is an `allow`. A request that cannot be recorded resolves `deny` with `audit_sink_error`. `expires_in` must be a positive integer, otherwise `ask` raises `ValueError`.

## Record runs and steps

`trace_agent` and `span` work as context managers (sync and async) and as decorators.

```python
with agentgovern.trace_agent("triage", version="1.2"):
    with agentgovern.span("tool", "lookup"):
        ...

@agentgovern.span("plan", "pick_next")
async def pick_next(): ...
```

- `trace_agent` writes `run.started` on entry and `run.ended` on exit, with status `ok`, `error` or `interrupted`.
- A run nested in a run is a child run in the same session.
- `span` writes one `step` record at exit with `span_id`, `parent_span_id`, `duration_ms` and status. A span outside any run uses the agent `agentgovern-sdk`.
- An exception ends the run and span as `error` and propagates. Cancellation and `KeyboardInterrupt` end them as `interrupted`.
- If `run.started` cannot be written, `trace_agent` raises an `AgentgovernError` and the run does not start. A failed write at exit is raised too, unless an exception is already on its way up.
- An empty name, or a span kind not in the list, raises `ValueError`.

## No daemon needed

`evaluate` runs the same intake pipeline as the daemon, in your process. The first call opens the store and takes the ledger's single-writer lock. One engine per store is shared by the SDK and the LangGraph recorder in a process.

| Situation | What happens |
|---|---|
| No daemon holds the store | This process is the writer. |
| A daemon holds the writer lock | Frames go to the daemon over its socket (5 second timeout). |
| Neither works | Deny with `audit_sink_error`. The next call tries again. |

The store is the one the CLI would pick: `AGENTGOVERN_HOME`, then the nearest project `.agentgovern/`, then `~/.agentgovern/`.

## Flush on exit

Records are written synchronously, so there is nothing to flush by hand. An `atexit` hook closes runs and spans that are still open as `interrupted`, innermost first, then frees the ledger. A normal exit loses no span. A `SIGKILL` loses only open spans, and the run shows `end: absent`.

## Configure

```python
from agentgovern import sdk

sdk.configure(store=Path("/tmp/store"))   # choose the store
sdk.configure(decider=my_decider)         # tests: replace the default decider
sdk.configure()                           # close the engine and free the lock
```

`configure` closes the open engine, so the next call reopens it. Call it with no arguments to release the writer lock before another process opens the store.

## Weight caps

CI runs `scripts/check_library_caps.py`:

- `import agentgovern` takes under 200 ms (median of 20 runs);
- it loads none of the heavy modules above;
- `pip install agentgovern-core` pulls in fewer than 15 distributions, counted transitively, excluding itself.

## Not in 0.1.0

- `stop` is 0.1.1.
- `ask` needs the approval stage of the store; where it is not available the request resolves `deny`.
