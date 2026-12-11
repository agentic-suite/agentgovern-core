# Write and check policy

How agentgovern decides a tool call, and how you write, check and test the rules it decides with. Source: `src/agentgovern/decide/`. Design: [design/decide.md](../design/decide.md). Requirements: DE-1 to DE-16, DE-63, BX-3, BX-15.

> **0.1.0-M3 state.** Until approvals exist (M6), every `ask` is answered as a deny with `human_approval_required`. `shadow = true` lets owner-rule and default denies and asks through and records them as shadow (see the [shadow mode guide](shadow-mode.md)). Policy loads only when it is signed (see [policy signing](../reference/policy-signing.md)).

## How a call is decided

Every tool call becomes an Action with a canonical `domain.verb` (for example `fs.write` or `payment.refund`). A shell command line becomes one pair per segment. For each pair, the engine builds one Cedar request and evaluates two rule sets:

1. **Your policy**: the `.cedar` files in the policy root, or a shipped preset when there are none.
2. **The human gate**: a rule set agentgovern ships. You cannot edit it.

Every rule that matches is a candidate. The strongest wins: `deny` beats `ask`, and `ask` beats `allow`. On a tie, the rule with the higher criticality wins, then a rule that matched over the manifest default, then the lower rule id. When none of your rules decides a pair, the manifest `default` applies: `deny` or `ask`, never `allow`.

So a gate match turns your `allow` into `ask`, and your `forbid` turns the gate's `ask` into `deny`. You can make the gate stricter, never weaker.

A call the engine does not know (not a vocabulary pair, a disabled domain, an undeclared tool) is denied `unknown_action` before Cedar runs. If anything goes wrong while deciding (a policy that does not load, an unreadable registry, a rule that fails, a timeout), the call is denied with its own reason code. Nothing ever falls back to `allow`.

The rules see the action, never the prompt or the arguments. What they can read is in the [Cedar schema reference](../reference/cedar-schema.md).

## Where the policy lives

The first match wins:

1. `AGENTGOVERN_POLICY_PATH`, when set and not empty. It must be a directory with a `policy.toml`; otherwise every call is denied `policy_unavailable`. A typo never falls back to anything else.
2. `<store>/policy/`. For a project, that is `.agentgovern/policy/`, in your repo.
3. Nothing at `<store>/policy/`, or a folder there with no `policy.toml`, `tools.toml` or `.cedar` file: the preset named by `[policy] posture` applies (default `balanced`). Its policy version is `agentgovern-<version>`.

Anything else there is your policy, so it never falls back to the preset and is never loaded in part. Every call is denied `policy_unavailable` when `<store>/policy/`:

- holds `.cedar` files or a `tools.toml` but no `policy.toml`;
- is there but cannot be used: a broken link, a file, no access;
- holds a `policy.toml`, `tools.toml` or `.cedar` name that is not a plain file: a link, a folder, a pipe.

`agentgovern check`, `posture diff` and `policy init` take `--policy PATH` to name a root directly.

## The files

```
.agentgovern/policy/
  policy.toml      the manifest (required)
  *.cedar          your rules, read in name order; top level only
  tools.toml       declared tools, written by `agentgovern policy init --from-tools`
  tools.cedar      one rule per declared tool, written by the same command; yours to edit
```

Names that start with `.` are skipped. The policy files must be plain files, not links. Any other entry is not read: `check` prints a note for it, or a finding with `--strict`. A sub-folder that holds policy files is always a finding, because only top-level files are loaded.

The files are read once per load, and the policy hash covers exactly the bytes that were parsed. Every decision carries the policy version and hash.

### `policy.toml`

```toml
version = "1"                              # required: your label for this version of the policy
posture = "balanced"                       # the preset the files were scaffolded with; posture diff compares against it
schema = "agentgovern.cedar-schema.v1"     # the schema the rules are written against
default = "ask"                            # what an action no rule decides gets: "deny" or "ask"
shadow = false                             # true: record owner-rule and default denies and asks, enforce none
golden = "tests/golden"                    # optional: golden decisions check replays

[gate]
waive = []                                 # refused until signed policy (0.1.0-M4)
```

| Key | Rule | Without it |
|---|---|---|
| `version` | 1 to 64 printable characters. Change it when you change a rule | the load is refused |
| `posture` | `strict`, `balanced` or `permissive` | `[policy] posture` |
| `schema` | a schema this engine supports | `agentgovern.cedar-schema.v1` |
| `default` | `deny` or `ask`. `allow` is refused: to allow everything else, write a catch-all `permit` rule | `deny` |
| `shadow` | `true` or `false`; `true` records owner-rule and default denies and asks as shadow and lets them through; `check` prints a note | `false` |
| `golden` | a golden file or folder, relative to the working directory | no replay |
| `[gate] waive` | must be empty: any entry refuses the load | empty |

An unknown key refuses the load. `check` names the line of every manifest error.

## Writing a rule

```cedar
// Deploys to dev need no human.
@id("mine.deploys") @reason_code("policy_match")
permit (principal, action == Agentgovern::Action::"cloud.deploy", resource)
when { context.environment == "dev" };
```

Annotations:

| Annotation | Rule | Missing |
|---|---|---|
| `@id("…")` | required; unique across your files; matches `[a-z0-9][a-z0-9._-]{0,63}`; must not start with `engine.` or `gate.` | the load is refused |
| `@reason_code("…")` | required; one of `policy_match`, `irreversible_action`, `human_gate_required`, `agent_probation` | the load is refused |
| `@criticality("…")` | optional; `none`, `low`, `med`, `high` or `critical`. Breaks ties between rules with the same outcome | the action's risk |
| `@human_gate("required")` | optional; on a `permit` only (on a `forbid` the load is refused). A match asks instead of allowing | the permit allows |
| anything else | kept and ignored by the engine | |

A `forbid` that matches denies. A `permit` that matches allows, or asks when it carries `@human_gate("required")`. Cedar templates (`?principal`, `?resource`) are refused.

Do not write the "everything else asks" rule as a catch-all `@human_gate` permit: it also matches reads, so reads would ask. Use `default = "ask"`.

Every rule is validated against the [Cedar schema](../reference/cedar-schema.md) when the policy loads: a misspelled attribute, an unknown action or a tool that is not declared refuses the load. The schema check runs only once every file parses and every annotation is good, so a schema error can show up after you fix the annotation errors.

To name one tool, use its `Tool` or, once `tools.toml` declares it, its `DeclaredTool`:

```cedar
// every call to refund, declared or not; still matches after policy init declares it
forbid (principal, action, resource == Agentgovern::Tool::"refund");

// only the calls that carry the declaration tools.toml records for refund
permit (principal, action, resource in Agentgovern::DeclaredTool::"refund");
```

Write `in` for a `DeclaredTool`, never `==`: a call is its `Tool`, a member of its `DeclaredTool`, so `resource == Agentgovern::DeclaredTool::"refund"` would never match. The load refuses it (`policy_invalid`) and says to write `in` (see [declared tools](../reference/cedar-schema.md#declared-tools)).

## When the policy does not load

A policy that does not load denies every call with `policy_unavailable`: a typo never opens the gate. Run `agentgovern check` to see why:

```
.agentgovern/policy/deploys.cedar:4:16: error policy_invalid: rule mine.deploys: attribute `enviroment` in context not found
.agentgovern/policy: the policy does not load (1 error); every call is denied policy_unavailable
```

The engine reads the files again at the next decision once you fix them: before each decision it compares the files' name, size, modification time and inode with the last load. A file changed within 2 seconds of the load is also read again and its bytes compared, so a quick rewrite of the same size is not missed. `agentgovern reload` makes the running daemon read them now, whatever that check says; it prints the errors the same way, the events it wrote and the version in force. It reloads the policy files only. The `[policy]` and `[vocabulary]` config (posture, `on_error`, environment, disabled domains, risk overrides) is read when the daemon starts: when it has changed since, `reload` exits 2 (`config_ambiguous`) and tells you to restart the daemon, and it prints the posture in force. A library process (the SDK or the LangGraph guard writing its own ledger) has no reload command: it reads a changed policy at its next decision.

The ledger shows each change: `policy-loaded` when a good load has a new hash, `policy-load-failed` once per distinct failure, and `policy-changed` with `reviewed: false` when the hash differs from the last good one, also across a restart. They are written before the decision that used the policy. See [events](../reference/events.md).

## Presets and `init --posture`

Three postures ship, each as a commented Cedar file whose rule ids are `<posture>.<name>`:

| Group | Pairs | strict | balanced | permissive |
|---|---|---|---|---|
| Reads | `fs.read/list/stat`, `git.read`, `db.query`, `search.*`, `tool.read`, `email.read/draft`, `cloud.list/describe`, `secrets.list`, `iam.list`, `payment.read`, `shell.exec_readonly`, `shell.env_read` | allow | allow | allow |
| HTTP GET | `http.get` | deny (default) | ask (default) | allow |
| Project writes | `fs.write/append/copy/move` inside the project | ask | allow | allow |
| Local git | `git.commit`, `git.branch` | ask | allow | allow |
| Human gate | see [the human gate](#the-human-gate) | ask | ask | ask |
| Always deny | `db.drop`, `git.force_push` in `prod` or `unknown`; `secrets.read`; `approval.grant` | deny | deny | deny |
| Secret data | anything outside the Reads list with `data_class == "secret"` | deny | ask | ask |
| Everything else | | deny (`default = "deny"`) | ask (`default = "ask"`) | allow (`permissive.allow_all`) |

No HTTP host allow-list ships; the strict and balanced files show how to allow one host by `context.target`. An `unknown` environment counts as `prod`. Undeclared tools are denied in every posture. strict and balanced carry a `<posture>.gate_decides` rule that lets the gate decide the gated actions; keep it as it is (in strict, removing it turns those asks into denies).

With no policy files, the `[policy] posture` preset applies as is. To start from one and edit it:

```
agentgovern init --posture balanced
```

writes two files into the project's policy folder, `.agentgovern/policy/`, through the same consent-first plan as the rest of `init` (backup, prompt; `uninstall` removes or restores them, or keeps them once you add policy files of your own, see below):

- `posture.cedar`: the preset, byte for byte, with a comment above each rule saying what it does;
- `policy.toml`: version `"1"`, the posture, the schema, the preset's default (strict `deny`, balanced and permissive `ask`), `shadow = false` and an empty `[gate] waive`, each with a comment.

Both are mode 0600. An existing file there with different bytes stops `init` with `init_conflict`; your policy is never overwritten. So does an `AGENTGOVERN_POLICY_PATH` that names another folder: the engine would read that folder and never these files, so nothing is written. Add your own rules in more `.cedar` files next to `posture.cedar`, or edit it. Once the folder holds a policy file `init` did not write (a `.cedar` file of your own, or what `agentgovern policy init` writes), `uninstall` leaves the folder as it is, these two files included, so your policy still loads; its plan names each of the two it keeps. A README or other non-policy file there does not count.

## The human gate

The gate is a rule set that ships with agentgovern and runs on every call, after your rules:

| Gate rule | Matches | Reason code | Criticality |
|---|---|---|---|
| `gate.destructive_shell` | `shell.exec_destructive` | `irreversible_action` | critical |
| `gate.prod_infra` | `cloud.create/update/deploy/delete/scale`, `db.schema_change/drop/truncate`, in `prod` or `unknown` | `human_gate_required` | high |
| `gate.external_send` | `email.send`, every `notify` action, `tool.external_send`, or a tool declared `external_send` | `human_gate_required` | high |
| `gate.secrets_write` | `secrets.write/rotate/delete` | `human_gate_required` | high |
| `gate.iam` | `iam.grant`, `iam.issue_token` | `human_gate_required` | high |
| `gate.money` | `payment.charge/refund/transfer/payout/subscribe`, `tool.money`, or a tool declared `money` | `human_gate_required` | critical |
| `gate.irreversible` | `tool.irreversible`, a tool declared `irreversible`, or any action whose risk is critical | `irreversible_action` | critical |
| `gate.declared` | a tool declared with `human_gate = "required"` | `human_gate_required` | high |
| `gate.self_protect` (forbid) | every `fs` action but `read`, `list` and `stat` (`fs.write/append/copy/move/delete/chmod`) on the store or the policy root, on a folder that holds them, or on a path that could be one of them (`path_scope == "store"`, see the [schema](../reference/cedar-schema.md#path_scope)) | `policy_match` | critical |

Every gate rule but `gate.self_protect` asks; `gate.self_protect` denies. When two gate rules match, the tie-break picks one: a refund matches `gate.money` and `gate.irreversible` (refunds are critical), and the decision names `gate.irreversible`.

There is no payment threshold in 0.1.0: every money action asks. Lowering the gate needs a signed policy change, which is 0.1.0-M4; until then any `[gate] waive` entry refuses the load (`check` exits 2), and a rule of yours cannot use a `gate.` id.

## `agentgovern check`

```
agentgovern check [--strict] [--policy PATH] [--json]
```

Loads the policy root exactly as the engine does, then prints one line per item, `<file>:<line>:<column>: <level> <code>: <message>`, and a summary line:

```
.agentgovern/policy/README.txt: note: README.txt is not a policy file and is not read
.agentgovern/policy: policy 1 (sha256:…), 9 rules; 0 errors, 0 findings
```

| Level | Examples | Counts for the exit |
|---|---|---|
| `error` | a parse, schema or annotation error; a manifest error; a `[gate] waive` entry; a golden decision that loosened; a golden file that cannot be read, is not JSON or is not a valid golden file | yes |
| `finding` | a golden decision that tightened or is now made by another rule or with another reason code; a sub-folder with policy files; a `golden` path that does not exist, or a golden folder with no `*.json` file directly in it; a sub-folder of the golden folder that holds `*.json` files (it is not replayed); a rule that names a `Tool` id no call can carry, such as `Tool::"DropTables"` (tool names are normalized, so write `Tool::"droptables"`); with `--strict`, any entry the loader ignores | yes |
| `note` | an entry the loader ignores (without `--strict`); `shadow = true`; no policy files, so the preset applies | no |

Exit codes:

| Exit | When |
|---|---|
| 0 | clean; notes do not count |
| 2 `USAGE` | the policy would not load for a reason in your files (`policy_invalid`, `policy_unavailable`), a golden decision loosened, or a golden file is in error |
| 4 `FAIL_CLOSED` | the load failed for agentgovern's own reasons only (`engine_unavailable`: the Cedar binding, the schema or a shipped file) |
| 14 `LINT_FINDINGS` | findings |

When there are several, 2 wins, then 4, then 14. `--json` prints one `agentgovern.check.v1` document with `root`, `loaded`, `source`, `policy`, `rules`, `exit` and an `items` list (`level`, `code`, `message`, `file`, `path`, `line`, `column`).

A golden decision loosened when its outcome became weaker: `deny` or `ask` became `allow`, or `deny` became `ask`.

## `agentgovern posture diff`

```
agentgovern posture diff [--posture <p>] [--policy PATH] [--json]
```

Compares your rules with a preset by `@id`: by default the manifest's `posture`, else `[policy] posture`. One line per rule, then the counts:

```
.agentgovern/policy/deploys.cedar:2:1: added mine.deploys
.agentgovern/policy/posture.cedar:17:1: kept balanced.reads
.agentgovern/policy: 8 kept, 0 overridden, 0 missing, 1 added, compared with the balanced preset
```

| Status | Meaning |
|---|---|
| `kept` | the same `@id` and the same rule; comments and spacing do not count |
| `overridden` | the same `@id`, a different rule |
| `missing` | a preset `@id` your files do not have; the line names the preset, `agentgovern:presets/<p>.cedar` |
| `added` | an `@id` of yours the preset does not have |

It exits 0 when it runs: the diff is information. A policy that does not load is refused with `policy_invalid` (exit 2), or `engine_unavailable` (exit 4) when one of the load errors is agentgovern's own; `check` says why. An unknown `--posture` is `config_invalid` (exit 2). `--json` prints one `agentgovern.posture-diff.v1` document.

## Golden decisions

A golden file records calls and the decision each must keep. When a policy change flips one, the test that replays it fails and names the case, the file and both rules.

```json
{
  "format": "agentgovern.golden.v1",
  "cases": [
    {
      "name": "refund in prod asks",
      "call": {"tool": "refund", "environment": "prod", "data_class": "customer",
               "declaration": {"action_class": "money"}},
      "agent": {"agent_class": "support", "status": "classified", "subagent": false},
      "expect": {"outcome": "ask", "reason_code": "irreversible_action", "matched_rule": "gate.irreversible"}
    }
  ]
}
```

| Field | What |
|---|---|
| `name` | unique in the file |
| `call.harness` | `raw` (default) or `langgraph`: a call built with `action_from_tool_call`; `claude_code`: a `PreToolUse` hook call to a Claude Code tool |
| `call.tool`, `call.args` | the tool name and its arguments |
| `call.command` | a shell command, short for `args.command` |
| `call.environment` | stands for `[policy] environment` in this case |
| `call.data_class`, `call.declaration`, `call.annotations` | the tool's declared data class, its declaration (`action_class`, `human_gate`, `action`, `credential`), or MCP annotation hints. Not for `claude_code` calls |
| `agent` | the session state: `agent_class`, `status` (`probation`, `classified`, `retired`, `unknown`), `subagent` |
| `expect` | `outcome`, `reason_code`, `matched_rule`: the three fields compared |

A case is turned into an Action by the same code intake uses, and decided against your policy and the shipped gate, offline: no daemon, no ledger, no registry, no network, a fake clock. The JSON Schema is `schemas/agentgovern.golden.v1.json`.

Write the cases without `expect`, then record what the policy decides now, and review the result:

```python
from agentgovern.testing.golden import check_golden, record_golden

record_golden("tests/golden/support.json", policy=".agentgovern/policy")   # writes the expect blocks
check_golden("tests/golden/support.json", policy=".agentgovern/policy")    # raises GoldenMismatch on any change
```

`path` is a golden file, or a folder whose `*.json` files directly in it are replayed; sub-folders are not read, and a folder with no `*.json` file in it raises `GoldenError`. `policy` is a policy root or a loaded snapshot. `GoldenMismatch` is an `AssertionError`; its message has one line per changed case:

```
golden flip: case "deploy to dev runs" (tests/golden/support.json): expected allow by mine.deploys, got ask by engine.default_ask (policy sha256:…)
```

`golden flip` when the outcome changed; `golden change` when only the rule or reason code did.

In pytest, opt in to the fixture:

```python
pytest_plugins = ["agentgovern.testing.golden"]

def test_support_policy(golden_decisions):
    golden_decisions.check("tests/golden/support.json", policy=".agentgovern/policy")
```

The fixture has `check`, `record` and `replay`. Nothing loads automatically: without `pytest_plugins` there is no fixture.

Name the folder in `policy.toml` (`golden = "tests/golden"`) and `agentgovern check` replays it too: a loosened case is an error (exit 2), any other change a finding (exit 14).

## Shadow mode

`shadow = true` in `policy.toml` is recorded in the `policy-loaded` event, and `check` prints a note. A deny or ask decided by an owner rule or the manifest default is let through and carries `Decision.shadow = true`; gate rules, unknown actions and failures still enforce. See the [shadow mode guide](shadow-mode.md). `agentgovern policy init --from-tools` writes `shadow = true` into the scaffold it creates.

## Related

- [Cedar schema](../reference/cedar-schema.md): entities, actions and context attributes.
- [policy init](../reference/policy-init.md): policy from declared tools.
- [Refusals](../reference/refusals.md): what the agent is told.
- [Reason codes](../reference/reason-codes.md) and [exit codes](../reference/exit-codes.md).
- [Configuration](../reference/configuration.md): `[policy] posture`, `on_error`, `environment`.
