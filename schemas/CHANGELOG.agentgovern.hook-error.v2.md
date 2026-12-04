# agentgovern.hook-error.v2 changelog

## v2 - 0.1.0
- Supersedes agentgovern.hook-error.v1 for hook failures with no reject (daemon unreachable, timeout, spool failure): `reject_id` is optional; adds `harness`, `event`, `mode`, `stage`, `detail`. v1 stays the record of undecodable input saved to the rejects store.
