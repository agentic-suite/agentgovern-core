# Schema policy

> **BLUF:** every event type is a JSON Schema in `schemas/`, named `agentgovern.<event>.v<N>`. A schema that is committed on the base branch is never edited and never removed. A change is a new version file plus a changelog entry. CI fails otherwise. Schemas carry no floats. The list of types is [events.md](events.md), generated from the registry. Checked against `record/events/registry.py`, `scripts/check_schema_changes.py` and the tests, not against the design.

## Names

| Rule | Detail |
|---|---|
| Type | `agentgovern.<event>.v<N>` |
| `<event>` | One or more dot-separated segments of lowercase `a-z`, digits and `-`; each starts with a letter |
| `N` | A positive integer, no leading zero |
| Pattern | `^agentgovern\.[a-z][a-z0-9-]*(\.[a-z][a-z0-9-]*)*\.v[1-9][0-9]*$` |
| Examples | `agentgovern.approval.decided.v1`, `agentgovern.recording-gap.v1` |
| File | `schemas/<type>.json` |
| Changelog | `schemas/CHANGELOG.<type>.md` |

A new version is a new type. Old types stay readable, and a verifier never needs the registry to check a hash. A stored type this build does not know is a warning (`unregistered_type`), never a break, so an old binary still verifies a newer ledger.

The shared records (`context`, `action`, `decision`, `agent`) and the envelope follow the same naming and the same rules. The envelope schemas are built from the constants in `envelope.py`, never copied by hand.

## The envelope: validate against v2

| Schema | Status |
|---|---|
| `agentgovern.event.v2` | current |
| `agentgovern.event.v1` | superseded; shipped and unchanged. Its `pattern` values use Python anchors (`\A`, `\Z`), which ECMA-262 validators reject |

Both describe the same record. The hash rule, the stored bytes and a record's `type` do not change, and nothing is migrated.

A published `pattern` is an ECMA-262 regex: `^...$`, `[0-9]` rather than `\d`, no Python-only syntax. A test checks every published schema (`tests/test_event_schemas.py`). The writer's own Python regexes are not changed.

## `ctx` and values

| Rule | Detail |
|---|---|
| `ctx` | A RunContext object (`agentgovern.context.v1`). `null` only for a type that opted in. Anything else is `event_invalid` and nothing is written |
| Floats | A float anywhere in `ctx` or a payload, unknown fields included, is `event_invalid` |

## `$id`

`$id` is the bare type name, for example `"$id": "agentgovern.decision.v1"`. The registry refuses a schema whose `$id` differs from its type. It is not a URL. No URL form exists yet.

## Immutability

A registered schema never changes.

- The registry refuses to register an existing type again with a different schema, `ctx` rule, `since` or payload model (`SchemaPolicyError`). Registering the same thing again is a no-op.
- A correction to recorded data is a new event that points at the `seq` it corrects, never an edit.

## Shipped means committed at the merge base

The rule is strict. A schema is **shipped** as soon as its file is committed at the merge base of the base branch and `HEAD`. It does not have to be in a release. From then on:

| Change to a shipped schema | Result |
|---|---|
| Edit, even one character or an additive field | fails |
| Remove | fails |
| New `v<N+1>` file next to it | allowed, with its changelog |

A schema that is new in your branch is not shipped yet, and you may still change it before the merge.

`scripts/check_schema_changes.py` compares `schemas/*.json` and every file under `schemas/vectors/` in the tree with the same files at the merge base, byte for byte (a line-ending change is an edit). New vector files are free. It also checks:

- A schema's `$id` equals its file name without `.json`.
- `v<N>` differs from `v<N-1>` in more than `$id`.
- Every schema has a `CHANGELOG.<type>.md` with an entry for its own version.
- A changelog with no schema fails.
- `v3` without `v2` is a gap and fails.

Run it with `make check-schemas`, or `make check-schemas BASE=<ref>`. The script prints one line per problem.

| Exit | Meaning |
|---|---|
| 0 | clean |
| 1 | at least one problem |
| 2 | the base ref cannot be resolved (a shallow clone needs full history) |

The base it uses:

| Where | Base |
|---|---|
| CI, pull request | `origin/<target branch>` |
| CI, push | the commit before the push (`origin/main` for a new branch). Each push has its own concurrency group, so no push run is cancelled or replaced and every pushed range is checked |
| Local default | the first that exists of `origin/feat-v0.1.0`, `feat-v0.1.0`, `origin/main`, `main` |

## Decision records: the default is the contract

Design §7.3 says every decision record carries `record_phase` and `enforced_by`. The shipped v1 schemas of the decision events give both a default of `unknown` but do not list them under `required`:

`agentgovern.decision.evaluated.v1`, `agentgovern.denied.v1`, `agentgovern.decision-rejected.v1`, `agentgovern.standing-rule-applied.v1`, `agentgovern.approval.decided.v1`, `agentgovern.approval.expired.v1`

| Side | Contract |
|---|---|
| Writer | A writer opened with the event registry (the default) stores both fields on every decision record, `unknown` when the producer did not observe them |
| Reader | A missing field means `unknown`. Never infer another value |

No v2 was published for this. A new version is a new `type` in stored records: six types would be replaced while v1 stays registered and readable, so readers would still need the rule above, and the stored bytes would be no different. A later v2 of any of these events, published for another reason, lists both under `required`.

## Add a new event type

1. Write one payload model in the `definitions_*` module that fits its domain (`record/events/`: `definitions_flow.py`, `definitions_ledger.py`, `definitions_recorder.py`, `definitions_security.py`). Subclass `EventPayload` and set:
   - `SCHEMA_ID = "agentgovern.<event>.v1"`
   - `CTX_NULLABLE = True` only for system events with no run
   - `SINCE = "<release>"` when it is not `0.1.0`
2. Add the class to that module's `EVENTS` tuple.
3. Run `make generate`. It writes `schemas/<type>.json` and `docs/reference/events.md`. Commit both. Do not edit them by hand.
4. Write `schemas/CHANGELOG.<type>.md` (format below).
5. Run `make check-schemas` and the tests.

## Add a new version of an event

1. Leave the `v1` model and `schemas/<type>.v1.json` exactly as they are.
2. Add a new model with `SCHEMA_ID = "agentgovern.<event>.v2"` and add it to `EVENTS`.
3. Run `make generate`.
4. Add a `## v2 - <release>` entry to `schemas/CHANGELOG.agentgovern.<event>.v2.md`. Each version has its own changelog file.
5. Run `make check-schemas`.

Under the strict rule there is no "minor" edit of a shipped schema. Even an additive field is a new version. A deprecation flag and dual writing are not built; the registry entry has no `deprecated` field.

## Changelog format

One file per schema version, `schemas/CHANGELOG.<type>.md`:

```
# agentgovern.ledger.genesis.v1 changelog

## v1 - 0.1.0
- Initial publication.
```

| Rule | Detail |
|---|---|
| Heading | `## v<N> - <release>`, where `<N>` is the version of the schema in the file name |
| Body | At least one line starting with `- ` before the next heading |
| Missing entry, empty entry or wrong version | fails the check |

## Conformance suite

Two sides, both in the repository.

| Side | What it proves | Where |
|---|---|---|
| Emitters | Every registered type has a schema that accepts a minimal valid payload built from the schema alone, and rejects a payload that is not an object, lacks a required field, or has a float where an integer is required | `tests/test_schema_conformance.py` |
| Consumers | Unknown fields are tolerated and kept | `tests/test_schema_conformance.py` |
| Verifiers | Each ledger vector gives its expected verdict | `schemas/vectors/ledger/`, see [ledger-format.md](ledger-format.md#conformance-vectors) |
| Stewardship | Edits, removals, gaps, wrong `$id`, unchanged new versions and missing changelogs are caught | `tests/test_schema_stewardship.py` |

Payload schemas are open by default: unknown fields are kept. A closed schema must be listed on purpose in the test, with the reason. Today that is only `agentgovern.ledger.genesis.v1`.

## No floats

The canonical encoder refuses floats, so no schema may allow one. The registry fails any schema where a `type` of `number` appears, anywhere in the schema (`non_integer_numbers`). Use:

| Need | Use |
|---|---|
| Counts, milliseconds, micro-units | `integer` |
| Money, scores, anything with a fraction | a decimal string (a `Decimal` encodes as a normalized string) |

## Generated files

`make generate` rewrites `schemas/*.json` and `docs/reference/events.md` from the registry. A test fails when a committed file is stale. This page is hand-written, and the generated event list is not the place for it.
