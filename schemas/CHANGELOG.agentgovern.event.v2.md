# agentgovern.event.v2 changelog

## v2 - 0.1.0
- Supersedes agentgovern.event.v1. The `pattern` values are ECMA-262 (`^...$`, `[0-9]`), so standard JSON Schema validators accept valid records.
- Same record: fields, types, hash rule and stored bytes are unchanged, and a record's `type` is still its event type. Nothing is migrated.
