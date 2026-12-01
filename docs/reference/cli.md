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

Checks, in order: `config.loads`, `store.resolved`, `store.writable`, `store.modes`, `store.disk_free`, `sockets.dir_modes`, `clock.skew`, `python.version`, `os.supported`. What each looks at is in [state-layout.md](state-layout.md#what-doctor-reports).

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
| `--posture` | `strict`, `balanced` or `permissive`; overrides the profile |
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

Restores every file `init` changed and removes what it created. Flags: `--dry-run`, `--yes`, `--plain`, `--no-color`. It prints the plan first. The consent rules are the same as for `init`.

| Situation | Exit |
|---|---|
| restored, or `--dry-run` | 0 |
| terminal, prompt declined | 4 (`confirmation_required`) |
| no terminal, no `--yes` | 4 (`confirmation_required`) |
| no install record under `.agentgovern/install/` | 2 (`uninstall_nothing_to_restore`) |
| install record or a saved copy fails its checks | 2 (`init_conflict`) |

## Commands not built yet

Every other registered command has a working `--help`. Running it prints this to stderr and exits 2 (`USAGE`, reason `command_not_available`). It does nothing and changes nothing.

```
agentgovern <command> is not built yet in agentgovern <version>. Nothing was run and nothing changed. See docs/prd/09-roadmap.md for the release that ships it.
```

The full list, by group, is in `agentgovern --help` and in the man page.

## Errors

A failure prints three sentences to stderr: what happened, what it means now, and what to do next. On a command that takes `--json`, with `--json` given, it prints the error envelope instead. The exit code is the code of the reason.

Any other exception is caught: it prints three sentences (or the envelope with `--json`) with reason `internal_error` and exits 1. It never prints a traceback unless `AGENTGOVERN_DEBUG` is set to a non-empty value; the traceback is then printed after the message, passed through the redactor.
