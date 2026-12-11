# Configuration reference

Config is TOML, layered, and strict. The schema is in `src/agentgovern/config.py`; every key is a declared field. In M0 only the sections 0.1.0 reads are declared. Later releases add theirs.

Reason codes for the errors below are in [reason-codes.md](reason-codes.md).

## Layers and precedence

Lowest first. A later layer overrides an earlier one, key by key.

| # | Layer | Where |
|---|---|---|
| 1 | defaults | in code |
| 2 | system | `/etc/agentgovern/config.toml` |
| 3 | user | `$AGENTGOVERN_HOME/config.toml`, else `~/.agentgovern/config.toml` |
| 4 | project | `config.toml` in the nearest `.agentgovern/` at or above the working directory |
| 5 | environment | `AGENTGOVERN_<SECTION>__<KEY>` |
| 6 | flags | command-line flags (no M0 command passes any) |

A missing file is skipped. The project layer is skipped if the nearest `.agentgovern/` is the same directory as the user directory. `AGENTGOVERN_HOME` does not affect the search for the project directory.

Tables merge key by key. A list set at a higher layer replaces the list below it as a whole.

## Environment variables

`AGENTGOVERN_<SECTION>__<KEY>`, with a double underscore between levels. Names are lowercased.

| Variable | Sets |
|---|---|
| `AGENTGOVERN_POLICY__POSTURE=strict` | `policy.posture` |
| `AGENTGOVERN_POLICY__SIGNING__REQUIRED_SIGNERS=3` | `policy.signing.required_signers` |
| `AGENTGOVERN_APPROVAL__CLASS__BULK__TTL=600` | `approval.class.bulk.ttl` |
| `AGENTGOVERN_APPROVAL__ROSTER__BUDDY__MEMBERS='["alice"]'` | `approval.roster.buddy.members` |
| `AGENTGOVERN_BUS__DRIVER=spool` | `bus.driver` |

The value is read as a TOML scalar or array (`true`, `30`, `["a","b"]`); if it does not parse, it is the raw string (`AGENTGOVERN_LOG__LEVEL=DEBUG` is the string `DEBUG`).

Not config, and ignored: `AGENTGOVERN_HOME`, `AGENTGOVERN_POLICY_PATH` and `AGENTGOVERN_RUN_ID` (the run marker). Every other `AGENTGOVERN_*` variable must map to a declared key. One with no `__` in it (`AGENTGOVERN_LOG_LEVEL`, a typo for `AGENTGOVERN_LOG__LEVEL`) stops the load with `config_unknown_key`; the message names the variable and never its value. A name with an empty part (`AGENTGOVERN_LOG____LEVEL`) is `config_invalid`.

An environment segment cannot contain a dot; set such a key (for example `vocabulary.risk."fs.delete"`) in a file or with a flag.

## Key paths and dotted keys

A key is a path of TOML key segments, not a dotted string, so a segment may contain a dot: `[vocabulary.risk]` with `"fs.delete" = "high"`, or `[approval.class."a.b"]`. Wherever a key is written as one string (flags, `config explain KEY`, error messages, provenance), levels are separated by dots and a segment that is not a bare key (letters, digits, `_`, `-`) is quoted: `vocabulary.risk."fs.delete"`, `approval.class."a.b".ttl`. Use single quotes for a segment that contains a double quote. A key that does not parse (`vocabulary.risk."open`) is `config_invalid`.

## Strictness

Any of these stops the command with exit 2 (`USAGE`) and a message that names the file and the key. Nothing is started.

| Problem | Reason code |
|---|---|
| unknown key, in any layer | `config_unknown_key` |
| wrong type (no coercion; `"5"` is not `5`, `true` is not `1`, a float is not an int) or out of range | `config_invalid` |
| invalid TOML, or a file that is not UTF-8 or cannot be read | `config_invalid` |
| `policy.on_error = "allow"` | `config_invalid` |
| a string value that looks like a secret | `config_secret_literal` |

The secret check runs the redactor's secret rules over every string in every layer, including the environment. The value is never shown in the message. Keep secrets in a credential store and put a reference such as `ref:name` in the config.

## Sections and keys

Types: `int >= 1` is a positive integer; `int >= 0` is a non-negative integer.

### `[capture]`

| Key | Type | Default |
|---|---|---|
| `privacy` | `metadata-only`, `truncated`, `hashed`, `full` | `metadata-only` |
| `enforce` | bool | `false` |
| `capture_prompts` | bool | `false` |
| `capture_arguments` | bool | `false` |
| `max_field_bytes` | int >= 1 | `65536` |
| `max_record_bytes` | int >= 1 | `262144` |

### `[policy]`

| Key | Type | Default |
|---|---|---|
| `posture` | `strict`, `balanced`, `permissive` | `balanced` |
| `on_error` | `deny`, `ask` (`allow` is never valid) | `deny` |
| `environment` | `dev`, `test`, `staging`, `prod`, `unknown`; shipped rules treat `unknown` like `prod` | `unknown` |
| `signing.required_signers` | int >= 1 | `2` |

`signing.required_signers` is read only from the defaults, the user config and the environment. The project layer, the system layer and flags never set it, so a cloned repo cannot lower the number of reviewers ([policy signing](policy-signing.md)).

### `[approval]`

| Key | Type | Default |
|---|---|---|
| `class.<name>.ttl` | int >= 1, seconds | no default per name; see below |
| `class.<name>.warning_s` | int >= 0, seconds | `60` |
| `class.<name>.floor_s` | int >= 1, seconds, or unset | unset: `warning_s` + 60 |
| `class.<name>.ceiling_s` | int >= 1, seconds, or unset | unset: the class `ttl` |
| `class.<name>.critical` | bool: the class needs 2 distinct approvers (D-51); its roster must have at least 2 members or intake refuses it | `false` |
| `class.<name>.roster` | name of an `[approval.roster.<name>]`, or unset | unset: the store owner, see the default roster below |
| `class.<name>.channels` | list of channel names | `["terminal"]` |
| `class.<name>.ladder` | list of tiers, see below | `[]` |
| `roster.<name>.members` | list of non-blank strings (OS user names) | `[]` |
| `mapping.rule`, `mapping.reason_code`, `mapping.declared_class` | table of name to class name | `{}` |
| `max_request_bytes` | int >= 1 | `262144` |
| `flood.burst` | int >= 1: tokens of the agent and session buckets, the only ones that trip | `20` |
| `flood.per_minute` | int >= 1: their refill | `10` |
| `flood.window_s` | int >= 1: how long a tripped key is held | `30` |
| `flood.env_burst` | int >= 1: tokens of the environment bucket, which caps volume and never trips | `100` |
| `flood.env_per_minute` | int >= 1 | `50` |
| `flood.uid_burst` | int >= 1: tokens of the uid bucket, which caps volume and never trips | `100` |
| `flood.uid_per_minute` | int >= 1 | `50` |

Built-in classes:

| Class | `ttl` |
|---|---|
| `irreversible` | `300` |
| `external-send` | `900` |
| `bulk` | `1800` |

Settings merge key by key, so `approval.class.bulk.ttl = 600` changes only that key. A new class must set `ttl`; without it the config is invalid. Class, roster and channel names are lowercase words with `-` and `_`.

**Deadlines (Q3).** An internal `ask` gets the class `ttl`. A producer's `expires_in` is clamped between the floor and the ceiling, never rejected: the floor is `floor_s`, or `warning_s` + 60 when unset (120 s by default); the ceiling is `ceiling_s`, or the class `ttl` when unset, so a producer can only shorten the wait unless the owner raises `ceiling_s`. If a class has a ceiling below its floor, the ceiling wins.

**Roster and ladder (Q8).** `[approval.roster.<name>] members = [...]` defines a named roster. A class refers to its tier-1 roster with `roster` and to its channels with `channels`; tier 1 starts at creation. `ladder` lists the later tiers, each `{delay, roster, channels}`, as `[[approval.class.<name>.ladder]]`. `delay` is the offset in seconds from the creation of the request, so the delays are positive and strictly increasing; a ladder that is not stops the load. `channels` of a tier defaults to `["terminal"]`.

```toml
[approval.roster.buddy]
members = ["alice"]
[approval.roster.oncall]
members = ["carol"]

[approval.class.irreversible]
ttl = 300
roster = "buddy"

[[approval.class.irreversible.ladder]]
delay = 120
roster = "oncall"
```

**Default roster (owner decision 2026-12-10, AP-79).** A class with no `roster` set has one approver: the OS user who owns the store, which is the daemon's user and the principal the terminal channel authenticates. This is the single-principal store of AP-79, so a fresh install can answer its own requests with no roster file. A roster set in a trusted layer (Q7) replaces the default; it is not added to it. The project layer cannot add anyone, so it neither replaces the default nor extends it. `[CONFIRM]` The code at `519ea377` does not have this default yet: a class with no roster is refused there with `config_invalid`. The default is built in parallel and this page describes the result.

The checks that need the whole picture run when a class is used, not when the config loads, so the shipped defaults (no roster) load: every tier has a roster with a member and an enabled channel that can answer (`channel_not_configured` otherwise, IN-65), a roster name is defined, and the last tier starts before the class `ttl`. A tier that names no roster uses the default roster above. A `critical` class still needs 2 distinct members, and the default roster has one, so it needs a roster set in a trusted layer (`[CONFIRM]`: follows from the quorum rule, not from the owner decision). A shorter deadline set by a project file does not make a ladder invalid; the tiers it cannot reach are dropped at run time.

**Class mapping (Q1).** How an `ask` maps to a class is a shipped table that the owner overrides key by key: the matched gate rule id (`mapping.rule`, such as `"gate.external_send"`), the reason code (`mapping.reason_code`) and the declared tool class (`mapping.declared_class`). The most specific key wins, in that order. Shipped: `gate.external_send` is `external-send`; `irreversible_action` and the declared classes `irreversible` and `money` are `irreversible`; every other ask is `irreversible`. A mapping must name a class that exists.

**Which layers count (Q7).** `approval_routing()` in `agentgovern.config` is the one reader. Rosters, ladders, channels, floors, ceilings, warnings, the class mapping and `max_request_bytes` are read only from the defaults, the system file, the user config and the environment. The project layer comes from a repository an agent can write, so it never adds an approver, a tier, a channel or a mapping, and it cannot move a floor or a ceiling. It may only set a *shorter* `ttl` for a class the trusted layers already define; the result is still clamped to the floor. A project file is still read and must be valid. A roster that only a project file defines does not exist, and a class that names it fails with `config_invalid`.

### `[channels.<name>]`

| Key | Type | Default |
|---|---|---|
| `terminal.enabled` | bool | `true` |

Only `terminal` exists in 0.1.0. Any other channel name is `config_unknown_key`.

### `[bus]`

| Key | Type | Default |
|---|---|---|
| `driver` | `inproc`, `spool` | `inproc` |
| `attempts` | int >= 1 | `3` |
| `backoff_s` | non-empty list of int >= 1, seconds | `[1, 5, 25]` |

Delivery tries a channel `attempts` times, waiting `backoff_s` between tries, then fails over to the next channel of the tier (Q16).

### `[ledger]`

| Key | Type | Default |
|---|---|---|
| `checkpoint_every` | int >= 1 | `1000` |
| `durability` | `per-record` | `per-record` |

### `[retention]`

| Key | Type | Default |
|---|---|---|
| `activity_days` | int >= 1 | `30` |
| `activity_mb` | int >= 1 | `1024` |
| `evidence_days` | int >= 1 | `90` |

### `[export]`

| Key | Type | Default |
|---|---|---|
| `enabled` | bool | `false` |

### `[redaction]`

| Key | Type | Default |
|---|---|---|
| `extra_key_names` | list of strings | `[]` |

Key names whose values are always masked, on top of the built-in rules.

### `[service]`

| Key | Type | Default |
|---|---|---|
| `bind` | string | `127.0.0.1` |
| `health_port` | int, 1 to 65535 | `9100` |

### `[log]`

| Key | Type | Default |
|---|---|---|
| `level` | `DEBUG`, `INFO`, `WARNING`, `ERROR` | `INFO` |

### `[clock]`

| Key | Type | Default |
|---|---|---|
| `skew_tolerance_s` | int >= 0, seconds | `60` |

### `[agent]`

| Key | Type | Default |
|---|---|---|
| `name` | string matching `^[a-zA-Z0-9_.:-]{1,128}$`, or unset | unset |

### `[vocabulary]`

| Key | Type | Default |
|---|---|---|
| `disabled_domains` | list of strings | `[]` |
| `risk` | table of name to `none`, `low`, `med`, `high`, `critical` | `{}` |

## Digest

`config_digest` is `sha256:` plus the hex SHA-256 of the canonical JSON of the effective config (every key with its effective value, aliases such as `class` used). Canonical JSON sorts keys and rejects floats, so the digest does not depend on key order or on which layer set a value. `doctor` shows it in the `config.loads` check.

## Provenance

For every effective key the loader records the layer, the file, and a best-effort line number. The line number is for display only and never used for a decision. `agentgovern config explain`, which shows this, is registered but not built in M0.
