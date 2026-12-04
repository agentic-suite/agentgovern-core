# Adapter contract

What an intake adapter declares, how it is registered and loaded, and how it is checked. Source: `src/agentgovern/intake/contract.py`, `intake/registry.py` and `testing/conformance/`. Design: [design/intake.md](../design/intake.md) §17 to §20. Requirements: IN-36, IN-80 to IN-83.

An adapter turns what a harness or framework gives it into an Action and, for a hook adapter, turns a Decision back into the harness's own answer. It classifies, normalizes and answers. It never decides, and it does not import `decide/`.

## Two kinds

| Kind | Input | Output | Built in |
|---|---|---|---|
| `hook` (`HookAdapter`) | the hook's raw stdin bytes | an `Inbound`, and a `HookAnswer` for a Decision | `claude_code` |
| `framework` (`FrameworkAdapter`) | framework objects, in process | an Action | `langgraph` |

The contract version is `CONTRACT_VERSION = 1`. A change to the protocols below is a new contract version.

```python
class HookAdapter(Protocol):
    manifest: AdapterManifest
    def classify(self, raw: bytes, ctx: RunContext) -> Inbound: ...
    def to_action(self, raw: bytes, ctx: RunContext) -> Action: ...
    def answer(self, decision: Decision, surface: str) -> HookAnswer: ...

class FrameworkAdapter(Protocol):
    manifest: AdapterManifest
    def to_action(self, call: object, ctx: RunContext) -> Action: ...
```

`classify` returns one of three results:

| Result | Meaning | What the daemon does |
|---|---|---|
| `ToolCall(action, surface, span_id)` | a tool call about to run or that has run | decides (on a pre frame) and records |
| `Lifecycle(event_type, payload, surface)` | a session, subagent, prompt, compaction or similar event | records it |
| `Unknown(reason, surface?)` | input the adapter could not classify | writes one `hook-error`; a guard-mode hook is denied |

`answer` is used in guard mode only. It returns `HookAnswer(stdout, exit_code)`. A surface the adapter cannot guard must be answered with empty output and exit 0.

## Manifest

Every adapter has a `manifest`, an `AdapterManifest` (`agentgovern.adapter.v1`), built with the field rules below.

| Field | Type | Rule |
|---|---|---|
| `contract` | `1` | the contract version |
| `name` | string | `^[a-z][a-z0-9_]{0,63}$`; must equal the entry-point name |
| `harness` | `HarnessName` | one of `claude_code`, `codex_cli`, `langgraph`, `openai_agents`, `mcp`, `raw` |
| `kind` | `hook` or `framework` | decides which methods are required |
| `version` | string | the adapter's own version |
| `tested_versions` | string | a non-empty PEP 440 specifier of the harness or framework versions the adapter was tested against, for example `>=2.1.295,<3` |
| `capabilities` | set of strings | `<stage>:<surface>` |
| `known_gaps` | set of strings | `<kind>:<what>` |

### Capabilities

A capability is `<stage>:<surface>`. The stage is one of `guard`, `record`, `approve`, `credential`, `stop`. The surface is the harness event or framework surface, for example `guard:PreToolUse`, `record:SessionEnd`, `guard:tool_call`. The surface matches `[A-Za-z0-9_.-]+`.

`AdapterManifest.can_guard(surface)` is true only when the manifest holds `guard:<surface>`. This is the one source of truth for what may be shown as enforced (G31). The adapter and the pipeline both use it, and the conformance runner checks it.

### Known gaps

A known gap is `<kind>:<what>`, matching `^[a-z_]+:[A-Za-z0-9_.:-]+$`. It names something the adapter does not do. Gaps are declared, never left to be found.

The first part is not a fixed set, except where the table generator reads it:

| Gap | Read by |
|---|---|
| `<stage>:<what>`, where the stage is `guard`, `record`, `approve`, `credential` or `stop` (for example `approve:not-built`) | the [compatibility table](compatibility.md): a stage with no capability and at least one gap with that prefix is `not supported`, and the cell shows the gaps |
| `event:<name>` (for example `event:PostToolBatch`) | the conformance runner: each needs a corpus case that proves it is reported (check 3) |
| any other kind (for example `session_end:errored`, `surface:tools_called_outside_toolnode`) | documentation only; the runner checks it only when a corpus case names it |

A stage with no capability and no gap with that prefix has no evidence label, and the table build fails. So an adapter must either provide a stage or declare a `<stage>:<what>` gap for it.

## Registration and loading

Adapters register under the entry-point group `agentgovern.adapters`. The built-in ones register through the package's own `pyproject.toml`:

```toml
[project.entry-points."agentgovern.adapters"]
claude_code = "agentgovern.intake.claude_code.adapter:ADAPTER"
langgraph = "agentgovern.intake.langgraph.adapter:LangGraphAdapter"
```

An entry point may name an adapter instance (as `claude_code` does) or a callable that builds one with no arguments (as `langgraph` does).

`load_adapters()` loads every entry point and validates it. The first failure fails the whole load with `adapter_invalid` (exit 2). An adapter is refused when:

- the entry point cannot be imported, or building the adapter raises;
- it has no `AdapterManifest`, or the manifest fails validation when re-checked;
- the manifest `name` is not the entry-point name;
- the name is registered twice;
- a `hook` adapter lacks `classify`, `to_action` or `answer`, or a `framework` adapter lacks `to_action`.

`AdapterRegistry.get(name)` of a name that is not registered raises `adapter_unknown` (exit 2). The message lists the registered names. Both codes are in [reason-codes.md](reason-codes.md#intake).

The daemon builds its Claude Code adapter again from the store's `[capture]` settings (`privacy`, `capture_prompts`) and a store-keyed digest, replacing the entry-point instance. Other adapters are used as registered.

## Conformance runner

`agentgovern.testing.conformance.run(adapter, corpus_dir, work_dir, *, decode=None)` checks one adapter against its golden corpus and returns a `Report`. Every adapter uses this one runner. A report with any finding does not pass.

| Check | What it proves | Hook | Framework |
|---|---|---|---|
| 1 | The manifest and adapter pass the same validation as load (`adapter_invalid` otherwise). A failure here ends the run | yes | yes |
| 2 | Every corpus case replays to its expected action, record and answers, equal in canonical bytes; `to_action` and `classify` give the same action | yes | action only |
| 3 | A case that stands for a known gap is reported as `Unknown` naming the gap, and the gap is in `known_gaps`; every `event:` gap has at least one such case | yes | no |
| 4 | Replaying a frame twice gives one record (through the real dedup path) | yes | no |
| 5 | The fault matrix fails closed: malformed JSON, empty input, a non-object, missing fields, wrong types, an oversize input (over the 1 MiB frame cap) and an unknown event name each give a deny plus one `hook-error` and never an allow; an injected adapter exception gives `intake_adapter_failed`. A framework adapter must raise on each fault input | yes | yes |
| 6 | G31: no corpus record claims `enforced_by: hook` on a surface the manifest cannot guard, and a record-only surface answers with empty output and exit 0 whatever the decision | yes | no |

A framework adapter receives objects, so its caller passes `decode`, a function from the bytes of a corpus input to the object `to_action` takes. A framework adapter without `decode` fails check 2.

### Golden corpus

```
<root>/<event>/<case>.input.json      the raw payload, byte for byte
<root>/<event>/<case>.expected.json   {inbound, action?, record?, answer?, gap?}
```

- `inbound` is `tool_call`, `lifecycle` or `unknown`.
- `answer` maps `allow` and `deny` to the `{stdout, exit_code}` the adapter must give for a Decision with that outcome.
- `gap` names the `known_gaps` entry an `unknown` case stands for.

An input with no expected file, an unreadable expected file, a bad `inbound`, or an empty corpus is a failure, never a skip. `expected_case(adapter, raw)` builds the expected document from what the adapter does today; the owner reviews it before it is committed, so a wrong behaviour is not pinned by accident.

The Claude Code corpus is `tests/fixtures/harness/claude_code/<harness-version>/`. The LangGraph corpus is `tests/fixtures/langgraph/corpus/`. Sample adapters used to test the runner itself are in `tests/fixtures/adapters/`: `good/` passes, and `broken/` answers `allow` on malformed input and sets `hook` on a record-only event, so the runner must fail it.

### Adding an adapter to the conformance list

`tests/conformance/test_conformance.py` holds the list `PASSING`, a list of `(adapter, corpus directory)` pairs that must pass. To add an adapter:

1. Write its corpus under `tests/fixtures/` (scrubbed; never commit unscrubbed input).
2. Add `(YourAdapter(), CORPUS_DIR)` to `PASSING`. One row per corpus directory, so a harness with several versions gets one row each.
3. For a framework adapter, add its name to `DECODERS` with the decode function.
4. Write the result the table reads, with `Report.write_result(root)`: it writes `tests/results/conformance/<adapter>.json` as `{"passed": true}` or `{"passed": false}`. Commit that file. No script calls `write_result` for you.

CI runs the list as the blocking job `conformance` (`pytest tests/conformance`).

## Compatibility table

[compatibility.md](compatibility.md) and `compatibility.json` are generated by `scripts/gen_compat.py` (`make generate`). Do not edit them. Rows are adapters. Columns are the stages `guard`, `record`, `approve`, `credential`, `stop`. Each cell has exactly one label:

| Label | Comes from |
|---|---|
| `live-verified` | the manifest has a capability for the stage, and a run record in `tests/results/live/` names the adapter and the stage (see [live-records.md](../guides/live-records.md)) |
| `fixture-verified` | a capability for the stage, and `tests/results/conformance/<adapter>.json` says `passed: true` |
| `documented` | a capability for the stage in the manifest, nothing more |
| `not supported` | no capability for the stage, and at least one `<stage>:<what>` known gap |

An unlabelled cell fails the build (IN-81). A run record that names a harness in the no-live set is rejected, not trusted. In 0.1.0 that set holds `claude_code`: Claude Code is not run live, so its cells are at best `fixture-verified`. CI regenerates the table and fails if the committed copy differs.
