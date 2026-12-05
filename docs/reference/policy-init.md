# `agentgovern policy init --from-tools`

Write policy from the tools your code declares: a tool inventory and one rule per declared tool. Source: `src/agentgovern/decide/generate.py`. Design: [design/decide.md](../design/decide.md) §14. Requirements: BX-3.

```
agentgovern policy init --from-tools <module:object> [--posture <p>] [--policy PATH] [--check] [--dry-run]
```

The command imports your module, reads each tool's declaration, and writes two files into the policy root: `tools.toml` (the inventory) and `tools.cedar` (the rules). A root with no `policy.toml` also gets the posture scaffold. It prints the exact change before it writes. Re-runs never change a rule you have edited.

It does not decide anything about a tool by itself. Each tool gets a plain `permit`; the shipped human gate still asks for money, irreversible and external-send tools, and tools with no declaration get no rule, so they are denied.

## Flags

| Flag | What |
|---|---|
| `--from-tools <module:object>` | required. `module` is imported with the working directory on `sys.path`; `object` is a list of tools, or a callable that returns one |
| `--posture <p>` | `strict`, `balanced` or `permissive`: the posture of a new scaffold. Default: `[policy] posture`. Not applied when the root already has a `policy.toml`; a note says so when it differs from the manifest's posture |
| `--policy PATH` | the policy root. Default: `AGENTGOVERN_POLICY_PATH`, then `<store>/policy` |
| `--check` | write nothing; exit 14 while anything is pending, 0 when there is nothing to do |
| `--dry-run` | print the change, write nothing; exit as a normal run would |
| `--home PATH` | store root override |
| `--plain`, `--no-color` | accepted |

The import runs your code, in the CLI process only, never in the daemon or a hook. The command says so first: `policy init: importing <module:object> (this runs its code)`.

A tool is named by its `name` (LangChain and MCP tools), else its `__name__` (a function). Its declaration is read with `agentgovern.tool.declaration_of`, as the LangGraph guard reads it. See [tool declarations](tool-declaration.md).

## What it writes

### `tools.toml`

One table per tool, sorted by name, under a comment header:

```toml
[tools.refund]
action_class = "money"
data_class = "customer"
human_gate = "default"
credential = "ref:payments"
source = "builder"
digest = "sha256:…"

[tools.send_receipt]
action_class = "external_send"
data_class = "unknown"
human_gate = "default"
action = "email.send"
source = "builder"
digest = "sha256:…"

[tools.summarize]
action_class = "unknown"
data_class = "unknown"
human_gate = "default"
source = "default"
digest = "sha256:…"
```

Keys, in this order: `action_class`, `data_class`, `human_gate`, `credential` (only when declared), `action` (the declared `domain.verb`, only when declared), `source`, `digest`. A tool with no declaration and no MCP annotations is listed with `action_class = "unknown"`.

The engine's loader reads only `action_class`. Every name whose class is not `"unknown"` joins the Cedar schema as a `DeclaredTool` (see [Cedar schema](cedar-schema.md#declared-tools)). The other keys are for the owner and for re-runs.

### `tools.cedar`

One rule per declared tool, under a comment header:

```cedar
@id("tools.refund") @reason_code("policy_match")
permit (principal, action, resource == Agentgovern::DeclaredTool::"refund");
```

- The rule id is `tools.<name>` when that is a valid rule id (`[a-z0-9][a-z0-9._-]{0,63}`). Otherwise it is `tools.` plus the name in lower case, with any other character as `_`, cut to fit, then `-` and the first 8 hex digits of the SHA-256 of the exact name. For example, `Refund` gets `tools.refund-` and 8 hex digits. The id is stable and differs for every name; two names that would still get one id are refused (`tools_unresolved`).
- The rules have their own file and their own id prefix, apart from the posture's `<preset>.<name>` rules.
- Tools with `action_class = "unknown"` get no rule.

What the generated policy decides, with no hand edits:

| Tool | Decision |
|---|---|
| read, write | `allow` by `tools.<name>` (unless a posture rule or the gate says otherwise) |
| money | `ask` through the gate: `gate.money` or `gate.irreversible` (`tool.money` is a critical action) |
| irreversible | `ask`, `irreversible_action`, `gate.irreversible` |
| external_send | `ask`, `human_gate_required`, `gate.external_send` |
| no declaration | `deny`, `unknown_action`, rule `engine.unknown_action` |

### The scaffold

When the policy root has no `policy.toml`, the command also writes the posture scaffold of `--posture`: `policy.toml` and `posture.cedar`, the same files `agentgovern init --posture` writes (see the [policy guide](../guides/policy.md#presets-and-init---posture)), except that `policy.toml` has `shadow = true`. Shadow mode is read but not acted on until 0.1.0-M4: every decision is still enforced, and `agentgovern check` prints a note.

A `posture.cedar` already in the root with other bytes is the owner's file: the run stops with `init_conflict` and writes nothing. A root that has a `policy.toml` keeps it and its rules; the command writes only `tools.toml` and `tools.cedar`.

## Output

```
policy init: importing shop_tools:TOOLS (this runs its code)
policy init: tools from shop_tools:TOOLS, policy root .agentgovern/policy
  create directory .agentgovern/policy
  create policy.toml
  create posture.cedar
  create tools.toml
  create tools.cedar
added lookup_order: read, customer data; rule tools.lookup_order
added refund: money, customer data; rule tools.refund
added send_receipt: external_send; rule tools.send_receipt
unknown summarize: has no declaration, so every call to it is denied (unknown_action); declare it with @agentgovern.tool or govern_tools, then run this again

--- /dev/null
+++ b/.agentgovern/policy/tools.toml
…
wrote 4 files
```

First the files it creates or modifies, then one line per tool, then a unified diff of every file, then a summary: `wrote N files`, `nothing to change`, or `--check: N files would change; nothing was written` (`--dry-run:` the same). Held changes are counted: `1 held (see above)`. The output passes the redactor.

Line kinds:

| Kind | When | Written | Pending |
|---|---|---|---|
| `added` | a new tool; a declared one gets its rule | yes | |
| `declared` | a tool that was `unknown` now has a declaration: its entry is updated and its rule appended | yes | |
| `reclassified` | a declared tool's classes changed and risk did not go down: its entry is updated; its rule is not changed | entry only | |
| `refused` | a declared tool's classes changed and risk went down (`declaration_unsigned`) | no | yes |
| `held` | a declared tool has no declaration now; or a tool would be declared while a rule names it as `Agentgovern::Tool` | no | yes |
| `removed` | a tool in `tools.toml` is not in the list any more: its entry and rule stay | no | no |
| `unknown` | a tool with no declaration | listed with `unknown` | |
| `note` | a declaration in the code was refused for lowering risk; or `--posture` differs from the root's manifest | no | no |

## Re-runs

A re-run never changes an existing rule, so you can edit `tools.cedar` freely.

- **A new tool** gets its entry in `tools.toml` and its rule appended to `tools.cedar`. If a rule with its id already exists, no second rule is added.
- **A tool that gets its first declaration** is handled like a new tool: its entry is updated and its rule appended, because no rule could name it before.
- **A reclassified tool** gets its entry updated (the classes come from the code). Its rule is not written over: when the rule it would now get differs from the one in the file, or there is none, that rule is shown as a diff, not written.
- **A change that lowers risk** (for example `money` to `write`) is not written. It needs a signed policy change (D-84; signing is 0.1.0-M4), so the line says `refused … (declaration_unsigned)` and `tools.toml` keeps the old classes. The run exits 4.
- **A tool that lost its declaration** keeps its entry, because taking it out of the schema would refuse the rule that names it. Every call to it is already denied (`unknown_action`). The line says to remove the rule and the entry by hand, or declare the tool again. The run exits 14.
- **A tool that a rule names as `Agentgovern::Tool::"<name>"`** is not declared, new or first declared alike. Once a tool is in `tools.toml`, a call that carries its declaration is `Agentgovern::DeclaredTool::"<name>"`, so a rule that names its `Tool` (by `==`, `in`, in a set or in a condition, in any spelling the name normalizes to) would stop matching it, and an owner's `forbid` would no longer apply. The line names the rule and its place, and says to take `Tool` out of the rule, run the command again, then name `DeclaredTool` in it. Its entry and its rule are not written, the other tools are, and the run exits 14 until the rule changes. `agentgovern check` reports a rule that names a declared tool only as `Tool` as a finding (exit 14).
- **A tool no longer in the list** keeps its entry and its rule. It is named, and not pending.
- **A run that stopped early** (a crash or Ctrl-C after `tools.toml` was written and before `tools.cedar`) is finished by the next run: it writes the rules the stopped run owed, as `added … an earlier run stopped before writing its rule`, for each tool `tools.toml` still declares and no rule with its id exists. A rule you removed after a complete run is not written again. When the next run holds that tool's change (`refused` or `held`), its rule stays owed until the hold clears.

Changes to `tools.toml` are made in place: the tables that changed are replaced and new ones appended; comments and the rest of the file stay as written. A `tools.toml` that is not in the form this command writes (one `[tools.<name>]` table per tool) is refused with `policy_invalid`, and nothing is written.

## Safety

- **The root is read as the loader reads it.** Names that start with `.` and names that are not policy files are skipped. A `policy.toml`, `tools.toml` or `.cedar` entry that is not a regular file itself (a link, a folder or another kind) is not followed: the loader would deny every call for it, so the run stops with `policy_unavailable`, exit 4, and writes nothing. A root that is a link to nothing is `init_conflict`, exit 2.
- **The result must load.** Before writing, the files as they would be after the change are loaded the way the engine loads them. If they would not load, nothing is written: `policy_invalid`, exit 2, with the first error and its place.
- **No race.** If a file changed after the plan was made, or the root was created meanwhile, nothing is written: `init_conflict`, exit 2.
- **Owner-only files.** Files are written with mode 0600; a new policy root is created with mode 0700. The root's parent must exist (`store_unwritable`, exit 4, if not). Each file is written whole or not at all. The manifest goes first, then the posture rules, the inventory and the tool rules. Before the first file, the tools whose rules the run appends are listed in `.policy-init-pending.json` in the root; the file goes once `tools.cedar` is written, so only a run that stopped early leaves it. Its name starts with `.`, so the loader does not read it. One that is not a regular file is `policy_unavailable` (exit 4); one that is not the list this command writes is `policy_invalid` (exit 2).
- **Kept by uninstall.** These files are written directly, not through the plan `agentgovern init` keeps. They are your policy, so `agentgovern uninstall` keeps them: `tools.toml`, `tools.cedar`, and a `policy.toml` and `posture.cedar` this command scaffolded. When the store's policy root holds such files (a `.policy-init-pending.json` left by a run that stopped early counts too), uninstall also keeps the `policy.toml` and `posture.cedar` that `agentgovern init --posture` wrote there: it neither removes them nor puts a saved copy back over them, because the rules in the root do not load without a `policy.toml`. Their saved copies go with the install record. The plan says so in one line that names each of init's files it keeps: `keep <policy root>: it holds policy files agentgovern init did not write; init's policy.toml and posture.cedar stay with them so that policy still loads`. A root that holds only init's files is undone as usual: uninstall removes them, or restores the copies that were there before init.

## Exit codes

| Exit | When |
|---|---|
| 0 | written, or nothing to change; with `--check`, nothing pending |
| 2 `USAGE` | `tools_unresolved`: the spec is not `module:object`, the module cannot be imported, the object is missing, is not a list or a callable that returns one, calling it fails, a tool has no name, two tools share a name or a rule id, or a declaration cannot be read. `policy_invalid`: the result would not load, `tools.toml` cannot be read or is not in this command's form, or `.policy-init-pending.json` is not the list this command writes. `init_conflict`: a file changed during the run, the root is not a directory (or is a link to nothing), or a different `posture.cedar` is in a root with no manifest. `config_invalid`: an unknown `--posture` |
| 4 `FAIL_CLOSED` | a risk-lowering change was refused (`declaration_unsigned`); the root cannot be read, or a policy file in it is not a regular file (`policy_unavailable`); the root's parent does not exist (`store_unwritable`) |
| 14 `LINT_FINDINGS` | a tool is held: it lost its declaration, or a rule names it as `Agentgovern::Tool`; with `--check`, anything pending (a file would change, or a change is held) |

When there are several, the worst wins (see [exit codes](exit-codes.md)). Nothing is written in any case that exits 2.

## Related

- [Policy guide](../guides/policy.md): files, presets, the gate, `check`.
- [Cedar schema](cedar-schema.md): `DeclaredTool` and the context attributes.
- [Tool declarations](tool-declaration.md): `@agentgovern.tool` and `govern_tools`.
