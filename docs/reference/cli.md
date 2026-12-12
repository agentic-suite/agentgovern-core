# CLI reference

The command is `agentgovern`. Every command in the PRD 19 command map is registered once, in `src/agentgovern/cli.py`. The parser, the top-level help, the shell completions and the man page are all generated from that one registry.

Exit codes are in [exit-codes.md](exit-codes.md). Reason codes are in [reason-codes.md](reason-codes.md).

## Generated files

`make generate` writes these. Do not edit them by hand.

| File | What |
|---|---|
| `share/man/man1/agentgovern.1` | the man page, one entry per command with its flags |
| `share/completions/agentgovern.bash` | bash completion |
| `share/completions/_agentgovern` | zsh completion |
| `share/completions/agentgovern.fish` | fish completion |

## Global flag

| Flag | What |
|---|---|
| `--version` | prints `agentgovern <version> (otel-genai-semconv <version>)` and exits 0 |
| `--help` | on the top level and on every command and group |

`agentgovern` with no command prints the help and exits 0. A group name with no subcommand (for example `agentgovern pack`) prints that group's help and exits 2.

## Common flags and their scope

Common flags are not global. Each command takes only the ones its kind allows.

| Flag | Which commands take it |
|---|---|
| `--plain` | every command (one fact per line) |
| `--no-color` | every command |
| `--json` | read commands only (schema-versioned JSON) |
| `--dry-run` | commands that write |
| `--yes` | `init`, `uninstall`, `demo`, and the destructive Record commands (`rejects clear`, `purge`, `retention apply`, `archive`). Never on approvals or stops. |

In M0, `--plain` changes the output of `doctor` only. `--no-color` is accepted, but M0 prints no colour, and `NO_COLOR` is not read.

An unknown flag on a built command is an error (exit 2, argparse message).

## Commands built in M0

| Command | Group | Flags beyond the common ones |
|---|---|---|
| `redact` | Record | `--preview` |
| `doctor` | Setup | `--explain` |
| `init` | Setup | `--enforce`, `--profile`, `--posture`, `--set` |
| `uninstall` | Setup | none |

`--home PATH` is accepted on every command (before or after the command name). It is the first step of store resolution, described in [state-layout.md](state-layout.md). In M0 only `doctor` reads it; `init` and `uninstall` always use the project directory.

### `agentgovern redact`

Reads stdin, writes the redacted text to stdout. Flags: `--plain`, `--no-color`, `--json`, `--preview`.

| Flag | Output |
|---|---|
| none | the redacted text |
| `--preview` | one line per class: `class`, `count`, `rule id`, tab separated; or `nothing to redact`. Never prints values. |
| `--json` | one JSON document, schema `agentgovern.redact.v1`, with `text` and `receipts`. `--json` wins over `--preview`. |

Exit 0 always.

### `agentgovern doctor`

Runs the ordered health checks and prints one result per check. It is read-only: it creates, writes and changes nothing. Flags: `--plain`, `--no-color`, `--json`, `--explain`.

| Flag | Output |
|---|---|
| none | `status  id  detail`, then `fix:` (and `why:` with `--explain`) indented under it |
| `--plain` | tab separated lines: `status`, `id`, `detail`; then `fix` and `why` lines |
| `--json` | one JSON document, schema `agentgovern.doctor.v1`, with a `checks` list of `id`, `status`, `detail`, `fix` (and `explain`) |
| `--explain` | adds why each check exists |

Checks, in order: `config.loads`, `store.resolved`, `store.owner`, `store.writable`, `store.modes`, `store.disk_free`, `sockets.dir_modes`, `clock.skew`, `python.version`, `os.supported`. What each looks at is in [state-layout.md](state-layout.md#what-doctor-reports).

Status is `ok`, `warn` or `fail`.

| Exit | When |
|---|---|
| 0 | every check is `ok` or `warn` |
| 4 `FAIL_CLOSED` | any check is `fail` |

### `agentgovern init`

Installs agentgovern for the project in the current directory: it writes `.agentgovern/config.toml` and the store directories. It is consent-first: it prints the plan (every path, the action and a diff) before it writes anything.

| Flag | What |
|---|---|
| `--profile` | `solo` (default), `team`, `compliance` or `ci` |
| `--posture` | `strict`, `balanced` or `permissive`; overrides the profile. Since M3 it also writes the policy scaffold, `policy.toml` and `posture.cedar`, into `.agentgovern/policy/` through the same plan (see [the policy guide](../guides/policy.md#presets-and-init---posture)). A file there with different bytes is `init_conflict` (exit 2). So is `AGENTGOVERN_POLICY_PATH` naming a root other than `<store>/policy`, since the engine would read that root and never the scaffold; nothing is written. A profile alone writes no policy files |
| `--set KEY=VALUE` | sets a config key, repeatable; overrides the profile and `--posture`. The value is read as a TOML scalar, else kept as a string. |
| `--enforce` | sets `capture.enforce = true` |
| `--dry-run` | prints the plan, writes nothing; wins over everything else |
| `--yes` | writes without asking |
| `--plain`, `--no-color` | accepted |

Profiles are config presets only in M0:

| Profile | Settings |
|---|---|
| `solo` | `policy.posture = balanced` |
| `team` | `policy.posture = balanced`, `retention.activity_days = 90` |
| `compliance` | `policy.posture = strict`, `retention.activity_days = 365`, `retention.evidence_days = 365` |
| `ci` | `policy.posture = strict`, `log.level = WARNING`, `retention.activity_days = 7` |

Order of precedence: profile, then `--posture`, then `--set` and `--enforce`. The config is validated before it is planned, so an unknown key or a bad value stops with exit 2 and nothing is written.

Consent:

| Situation | Result | Exit |
|---|---|---|
| `--dry-run` | plan printed, nothing written | 0 |
| `--yes` | plan printed, then written | 0 |
| terminal, no `--yes` | asks `Write these files? [y/N]`; anything but `y` or `yes` writes nothing, reason `confirmation_required` | 4 |
| no terminal, no `--yes` | nothing written, reason `confirmation_required` | 4 |

An existing symlink or non-file at a target path stops init with `init_conflict` (exit 2). Before it touches a file, init saves the prior state under `.agentgovern/install/`. Running `init` again never overwrites that saved state. See [state-layout.md](state-layout.md#init-backups-and-uninstall).

M0 installs no harness hooks. That arrives in M2.

### `agentgovern uninstall`

Restores every file `init` changed and removes what it created. One exception: when the store's policy root (`.agentgovern/policy/`) holds policy files `init` did not write (what `agentgovern policy init` wrote, or your own rules), uninstall keeps them, and also keeps the `policy.toml` and `posture.cedar` that `init --posture` wrote there, so that policy still loads. Policy files are `policy.toml`, `tools.toml`, a `.cedar` file and `.policy-init-pending.json`; a README alone does not count. The plan prints one line naming the policy root and the files it keeps. Flags: `--dry-run`, `--yes`, `--plain`, `--no-color`. It prints the plan first. The consent rules are the same as for `init`.

| Situation | Exit |
|---|---|
| restored, or `--dry-run` | 0 |
| terminal, prompt declined | 4 (`confirmation_required`) |
| no terminal, no `--yes` | 4 (`confirmation_required`) |
| no install record under `.agentgovern/install/` | 2 (`uninstall_nothing_to_restore`) |
| install record or a saved copy fails its checks | 2 (`init_conflict`) |
| the policy root changed between the plan and the answer | 2 (`init_conflict`) |
| the policy root, or a file of init's in it, cannot be read | 4 (`policy_unavailable`) |

## Policy commands built in M3

| Command | Group | Flags beyond the common ones |
|---|---|---|
| `check` | Decide | `--strict`, `--policy PATH`, `--json` |
| `posture diff` | Decide | `--posture`, `--policy PATH`, `--json` |
| `policy init` | Decide | `--from-tools`, `--posture`, `--policy PATH`, `--check`, `--dry-run` |
| `reload` | Approve | `--dry-run` |

All four take `--home PATH`. `--policy PATH` names the policy root; without it the root is `AGENTGOVERN_POLICY_PATH`, then `<store>/policy`. How policy works is in [the policy guide](../guides/policy.md).

### `agentgovern check`

Loads the policy root exactly as the engine does and prints one line per item, `<file>:<line>:<column>: <level> <code>: <message>`, then a summary line. `--strict` also counts the entries the loader ignores as findings. `--json` prints one `agentgovern.check.v1` document.

| Exit | When |
|---|---|
| 0 | clean; notes do not count |
| 2 `USAGE` | the policy would not load for a reason in the owner's files (`policy_invalid`), or a golden decision loosened |
| 4 `FAIL_CLOSED` | the load failed for agentgovern's own reasons only (`engine_unavailable`) |
| 14 `LINT_FINDINGS` | findings (`policy_findings`) |

### `agentgovern posture diff`

Compares the owner's rules with a preset by `@id` (default: the manifest `posture`, else `[policy] posture`) and prints one line per rule, `kept`, `overridden`, `missing` or `added`, then the counts. `--json` prints one `agentgovern.posture-diff.v1` document. Exit 0 when it runs. A policy that does not load is `policy_invalid` (2), or `engine_unavailable` (4); an unknown `--posture` is `config_invalid` (2).

### `agentgovern policy init --from-tools <module:object>`

Imports the module (this runs its code), reads each tool's declaration, and writes `tools.toml` and one rule per declared tool in `tools.cedar`; a root with no `policy.toml` also gets the posture scaffold, with `shadow = true`. It prints the change first. `--check` writes nothing and exits 14 while anything is pending; `--dry-run` writes nothing. Full reference: [policy-init.md](policy-init.md).

| Exit | When |
|---|---|
| 0 | written, or nothing to change |
| 2 `USAGE` | `tools_unresolved`, `policy_invalid`, `init_conflict` or `config_invalid`; nothing is written |
| 4 `FAIL_CLOSED` | a risk-lowering change was refused (`declaration_unsigned`), the root cannot be read or created, or a policy file in the root is not a regular file (`policy_unavailable`) |
| 14 `LINT_FINDINGS` | a tool lost its declaration and is held; with `--check`, anything pending |

### `agentgovern reload`

Reload policy in the running daemon. It asks the daemon to read its policy files again now, whatever the files' stat fingerprint says, and to write the policy events at once. It prints the load errors as `check` does (the first 50, then a count per code), the events written, the posture in force and the policy version in force. `--dry-run` names the daemon socket and sends nothing. The frame is the `reload` phase of the [socket protocol](socket-protocol.md#policy-reload). A library process has no reload: it reads a changed policy at its next decision.

Reload reads policy files only. The `[policy]` and `[vocabulary]` settings stay the ones the daemon started with; reloading config arrives in 0.1.1. When those sections of the config differ from the ones in force (compared by digest), or the config cannot be read, reload says so, prints the posture in force and exits 2 (`config_ambiguous`): restart the daemon to apply them.

| Exit | When |
|---|---|
| 0 | the policy loads and the config's `[policy]` and `[vocabulary]` are the ones in force, or the daemon decides with no policy files |
| 4 `FAIL_CLOSED` | the policy does not load (`policy_unavailable` or `engine_unavailable`); the ledger refused the policy events (`audit_sink_error`, `store_full`, ...); the config's `[policy]` or `[vocabulary]` changed since the daemon started, or cannot be read (`config_ambiguous`, given exit 4 here); no daemon answers (`daemon_unreachable`); the daemon could not reload |

## Approval commands built in M6

The approver pulls: nothing is ever written to a terminal. Run `pending`, open a request by its number, read the card, and answer with a key. The flow needs the daemon, and the keys need a terminal on stdin and stdout.

| Command | Group | Flags beyond the common ones |
|---|---|---|
| `pending` | Approve | none (`--json`, `--plain`, `--no-color`) |
| `approve <id>` | Approve | none (`--dry-run`) |
| `deny <id>` | Approve | `--reason TEXT` (`--dry-run`) |
| `channels` | Setup | none (`--json`) |
| `conformance approvals` | Approve | none (`--json`) |

There is no `--yes`, `--force`, `--assume-approved` or any other flag that answers for the approver. No variable or config key turns the terminal requirement off.

**Keys.** On a card: `a` approve, `d` deny, `?` detail, `q` leave the request pending. Any other key does nothing. A class that needs it (`irreversible`) asks for the action's `domain.verb` typed in full before `a` counts, and for a reason before `d`. There is no approve-all and no multi-select. `pending` lists the id, class, age, time left, a one-line summary (the tool name is shown as quoted, escaped request text under a label) and the last 8 hex characters of the action identity.

**Without a terminal** (stdin or stdout is not one), and with `pending --json`, nothing is decided. `pending` prints `approval-pending/1.0` JSON and exits 5 when anything is pending (0 when nothing is). `approve` and `deny` print the request in the same document and exit 5, or 4 (`confirmation_required`) when the class needs a typed confirmation or a reason. A request that is already resolved prints its `resolution/1.0` and exits with its code (0 approved, 3 otherwise).

| Exit | When |
|---|---|
| 0 | `pending` ended, or an answer was recorded (approve or deny) |
| 3 `DENIED` | the request is unknown, already resolved without approval, or the answer was refused (`off_roster`, `self_review`, `late`, `claim_invalid`, ...) |
| 4 `FAIL_CLOSED` | no daemon answers (`daemon_unreachable`); no terminal and a typed confirmation or reason was required |
| 5 `PENDING` | no terminal, or the approver left with `q` or interrupted: nothing was decided |
| 14 `LINT_FINDINGS` | `conformance approvals`: a suite reported a finding |

`channels` lists the channels, whether each can answer, the assurance each gives, the release that builds it and whether it is enabled. `conformance approvals` runs the store suite for every shipped store driver and the bus suite for every shipped bus driver.

## Commands not built yet

Every other registered command has a working `--help`. Running it prints this to stderr and exits 2 (`USAGE`, reason `command_not_available`). It does nothing and changes nothing.

```
agentgovern <command> is not built yet in agentgovern <version>. Nothing was run and nothing changed. See docs/prd/09-roadmap.md for the release that ships it.
```

The full list, by group, is in `agentgovern --help` and in the man page.

## Errors

A failure prints three sentences to stderr: what happened, what it means now, and what to do next. On a command that takes `--json`, with `--json` given, it prints the error envelope instead. The exit code is the code of the reason.

Any other exception is caught: it prints three sentences (or the envelope with `--json`) with reason `internal_error` and exits 1. It never prints a traceback unless `AGENTGOVERN_DEBUG` is set to a non-empty value; the traceback is then printed after the message, passed through the redactor.
