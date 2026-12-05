# Cedar schema

What a policy rule can name and read: the entities, the actions and the context attributes of every request. Source: `src/agentgovern/decide/schema.py` and `decide/context.py`. The schema text is `src/agentgovern/data/policy/schema.cedarschema`, with a copy in `schemas/agentgovern.cedar-schema.v1.cedarschema`. Design: [design/decide.md](../design/decide.md) §5.3, §6 and §10.3. Requirements: DE-13, DE-63, BX-3.

Rules are written in [Cedar](https://www.cedarpolicy.com/) 4, against this schema. The engine validates every rule against it when the policy loads; a rule that names an action, an attribute or a declared tool the schema does not have refuses the load, and `agentgovern check` names the file, line and column. How to write rules is in the [policy guide](../guides/policy.md).

## Name and version

The schema is `agentgovern.cedar-schema.v1`. Its first line is `// agentgovern.cedar-schema.v1`. A policy's `policy.toml` names the schema its rules were written for (`schema = "agentgovern.cedar-schema.v1"`); without the key, v1 is assumed. A name this engine does not support refuses the load, and `check` reports it as a breaking change (exit 2).

Versioning (Q30):

- Adding an entity, an attribute, an action, an action group or an applies-to type keeps v1.
- Removing or retyping any of them needs `agentgovern.cedar-schema.v2`, a new file with a changelog entry. The committed v1 file is never edited to remove anything.
- `make check-schemas` (`scripts/check_schema_changes.py`) enforces both: it compares the copy in `schemas/` with the one at the merge base and fails when a declaration was lost or retyped within v1. The changelog is `schemas/CHANGELOG.agentgovern.cedar-schema.v1.md`.

## Entities

Everything is in the `Agentgovern` namespace.

| Entity | Id | Attributes |
|---|---|---|
| `Agentgovern::Agent` | `RunContext.agent_id` | none |
| `Agentgovern::Tool` | the tool name of the call (a harness tool, an MCP tool, or an undeclared tool) | none |
| `Agentgovern::DeclaredTool` | a declared tool's name; only when the policy root has a `tools.toml` (see [Declared tools](#declared-tools)) | none |

Agents and tools carry no attributes, so the engine passes no entity data. Every dimension a rule reads is in `context`.

## Actions

One action per vocabulary pair (`domain.verb`, from `data/vocabulary.toml`), each a member of an action group named after its domain. There are 14 groups:

`fs`, `shell`, `http`, `db`, `git`, `email`, `cloud`, `secrets`, `iam`, `payment`, `approval`, `search`, `notify`, `tool`.

Every action applies to `principal: [Agent]`, `resource: [Tool]` (plus `DeclaredTool` when tools are declared) and `context: Context`.

A rule can name one action or a whole group:

```cedar
permit (principal, action == Agentgovern::Action::"fs.read", resource);
permit (principal, action in Agentgovern::Action::"payment", resource);
permit (principal, action in [Agentgovern::Action::"git.commit", Agentgovern::Action::"git.branch"], resource);
```

`unknown.unknown` has no action. A call that is not a known pair, or is in a domain disabled by `[vocabulary] disabled_domains`, never reaches Cedar: it is denied `unknown_action`.

To print the full action list of the installed version:

```
python -c "from agentgovern.decide.schema import base_text; print(base_text())"
```

The action list is generated from the vocabulary by `make generate`; a test checks that the schema file and the vocabulary agree.

## Context

Every request carries the same context. Each attribute has one source, and a fixed value when the source is missing or holds a value outside its set. The engine never passes arguments, prompts, transcripts or tool output.

| Attribute | Type | Values | Source | When missing or not in the set |
|---|---|---|---|---|
| `tool_category` | String | a vocabulary domain | the pair's domain | never missing |
| `action_class` | String | `read`, `write`, `external_send`, `irreversible`, `money`, `unknown` | the call's declaration | `unknown` |
| `environment` | String | `dev`, `test`, `staging`, `prod`, `unknown` | the Action's `resource.environment` when it is not `unknown`, else `[policy] environment` | `unknown` |
| `data_class` | String | `public`, `internal`, `customer`, `secret`, `unknown` | the Action's `resource.data_class` (from a declaration or MCP annotations) | `unknown` |
| `agent_class` | String | the class an owner set in the agent registry | registry entry of the agent | `unknown` |
| `risk` | Long | 0 none, 1 low, 2 med, 3 high, 4 critical | the pair's risk from the vocabulary, after `[vocabulary]` overrides | never missing |
| `human_gate` | String | `required`, `default` | the declaration's `human_gate` | `default` |
| `declared` | Bool | | a declaration exists | `false` |
| `target` | String | the short, non-secret target: a command word, a URL host, a redacted path or the tool name | the Action's `resource.target` | `unknown` |
| `path_scope` | String | `project`, `store`, `outside`, `none`, `unknown` | `target` against the project, the store and the policy root (below) | see below |
| `harness` | String | `claude_code`, `codex_cli`, `langgraph`, `openai_agents`, `mcp`, `raw` | `RunContext.harness.name` | never missing |
| `session.is_subagent` | Bool | | `RunContext.parent_run_id` is set | never missing |
| `session.agent_status` | String | `probation`, `classified`, `retired`, `unknown` | registry entry of the agent | `unknown` for an agent the registry does not know |

Notes:

- A declaration counts only when it came from the builder (`@agentgovern.tool`, `govern_tools`) or from MCP annotations. See [tool declarations](tool-declaration.md).
- An `environment` outside the set is `unknown`, never widened. The shipped gate and presets treat `unknown` like `prod`.
- `agent_class` comes from the registry only, never from the harness.
- If the registry cannot be read, the call is denied `session_store_unavailable`; no request is built.

### `path_scope`

Worked out from the text of `target` alone: no filesystem access, symbolic links not followed, `..` resolved.

| Value | When |
|---|---|
| `store` | the path is inside the store, or inside the policy root (`AGENTGOVERN_POLICY_PATH`, or the root the loader resolved). Compared ignoring case and Unicode form, so another spelling of the same directory on macOS is still caught |
| `project` | the path is inside `RunContext.project`, compared exactly |
| `outside` | any other path |
| `none` | the target has no `/` (a command word, a host, a tool name) |
| `unknown` | the target holds a redaction placeholder, or starts with `~` |

A relative path is read against the project. The shipped `gate.self_protect` rule denies file writes, moves, deletes and mode changes with `path_scope == "store"`.

## Declared tools

When the policy root has a `tools.toml`, the loader reads one `[tools.<name>]` table per tool and keeps the names whose `action_class` is not `"unknown"`. It reads no other key. It then adds them to the schema, inside the same namespace block:

```cedarschema
entity DeclaredTool enum ["lookup_order", "refund", "send_receipt"];
```

and adds `DeclaredTool` to every action's resource list (`resource: [Tool, DeclaredTool]`). The names are sorted and de-duplicated. With no declared names, `DeclaredTool` is left out of the schema.

A rule can then name one declared tool:

```cedar
permit (principal, action, resource == Agentgovern::DeclaredTool::"refund");
```

A rule that names a tool missing from `tools.toml` refuses the load, with the rule named. A call uses `DeclaredTool` as its resource only when it carries a declaration and its name is in `tools.toml`; any other call uses `Tool`, and its classes still reach the rules through `context`.

`agentgovern policy init --from-tools` writes `tools.toml` and one rule per declared tool: see [policy init](policy-init.md).

The composed schema text (base plus declared tools) is what Cedar loads and what the policy hash covers.

## Related

- [Policy guide](../guides/policy.md): files, annotations, presets, the gate, `check`.
- [Reason codes](reason-codes.md): `unknown_action`, `policy_unavailable`, `policy_invalid`.
- [Tool declarations](tool-declaration.md): where `action_class`, `data_class` and `human_gate` come from.
