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
| `flood.burst` | int >= 1 | `20` |
| `flood.per_minute` | int >= 1 | `10` |
| `flood.window_s` | int >= 1 | `30` |

Built-in classes:

| Class | `ttl` |
|---|---|
| `irreversible` | `300` |
| `external-send` | `900` |
| `bulk` | `1800` |

Settings merge key by key, so `approval.class.bulk.ttl = 600` changes only that key. A new class must set `ttl`; without it the config is invalid.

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
