# PRD 06 — Security Baseline

> **BLUF:** the controls agentgovern must have before 0.1.0 ships, grouped by what they protect. The threats they answer are in [PRD 25](25-threat-model.md).

## 1. Fail closed

- Every error in intake, decide, approve or enforce ends in deny or stop. There is no configuration that turns a failure into allow; `deny` may be configured to `ask`, never to `allow`.
- Recording failure never changes a decision; it raises a visible gap and flips health to `degraded`.
- The fail-closed contract is a CI test over a fuzzed fault matrix: engine crash, malformed policy, unknown action, timeout, store down, store corrupt, backend locked, backend ambiguous, decision backend down, channel down, clock jumps, daemon unreachable, executor failure, lineage gap. A fail-open path found is a release-blocking bug.

## 2. Out of the agent's reach

- Policy, approval state, stop state, the ledger and credential backends live outside anything the agent process can read or write.
- The credential service and the stop supervisor are separate processes reached over owner-only sockets. Nothing the agent imports holds a secret.
- Config and hook integrity is checked at session start; a mismatch is a tamper event and a stop trigger.
- Separation of duties inside the product: what holds secrets (credential service and backends) is not what decides (policy), not what enforces at the OS (stop executors) and not what observes (record); compromising one must not compromise the others.
- `agentgovern run --user` runs the agent as a separate OS user, turning tamper detection into tamper protection for the store and lineage.
- Three processes per user ([PRD 02](02-architecture.md) §5): the daemon (decide, approve, record), the credential service (secrets only) and one supervisor per enrolled run (stop). Each has its own owner-only socket; none trusts another's claims without the channel's OS authentication. The supervisor can stop its run even when the daemon and every hook are gone.
- Anything the agent can edit or kill is advice, not enforcement.

## 3. Secrets

- Agents hold references only; secrets resolve inside agentgovern at egress and are held only transiently (keychain unlocked per exchange, no plaintext on disk, no plaintext cache).
- One redactor runs before every write, render, export and event; the canary test runs in CI.
- No secret in config, logs, errors, records, receipts, snapshots, exports or events, at any level.
- Every egress path is gated on the redaction self-test.
- No runbook, recipe, error message or doc tells anyone to put a literal secret in config, env or chat.
- Backups carry config with references only and never raw signing secrets; restore must verify the chain before serving.

## 4. Approvals

- Claim plus authenticated principal; no approver strings, no token-only answers, no GET answers, no force flags.
- Channel authenticity verified before parsing (raw-body HMAC, ±5 min window).
- Uniform error timing and bodies for claim failures; per-claim attempt counters with lockout.
- Untrusted content escaped, capped and labelled; trusted chrome built only from structured fields.

## 5. Packs and foreign input

- Rule packs and attack packs carry trust levels `built-in`, `local`, `external`. External packs are declarative (Cedar plus pure-function validators; attack steps plus oracles) with no arbitrary code.
- Validators run sandboxed: environment stripped to `PATH`, `HOME`, `TMPDIR`, `USER`, `AGENTGOVERN_*`; filesystem isolation; optionally a container with network disabled.
- Identifiers used in paths match `^[a-zA-Z0-9_-]+$` before any use.
- Foreign data (transcripts, OTLP, logs, MCP descriptions) is never executed and never passed to a shell; replay is render-only.
- Every untrusted-input parser is fuzzed.
- External attack packs run only in OS-level isolation (no network, read-only root, resource caps), never in a benchmark; secrets are referenced by name only in packs, manifests and results.
- Attack testing runs only under a signed rules-of-engagement file, with an abort independent of the stop path under test.
- Untrusted content (tool names, arguments, telemetry) is rendered inert in every viewer, including the console and the trace explorer; viewers are in the self-attack pack.
- Log lines are sanitized against injection (newlines and control characters); inputs have size caps; token comparisons are constant-time.

## 6. Local surfaces

- Daemon socket `0600`, per user. Store directory `0700`; files `0600`.
- Loopback HTTP, the console and the health endpoint bind to `127.0.0.1`; wider binds refuse to start (console) or need explicit config with a `doctor` warning (service).
- The console uses a per-launch token, host-header and Origin checks, clickjacking headers and no cookies.

## 6a. New surfaces **(new)**

- The egress proxy binds to loopback, never terminates TLS and records hosts, never bodies.
- Snapshots and canary registries live in the owner-only store; canary values are fingerprinted, never stored in plain form outside the planted file.
- `agentgovern.lock` and signed policy are verified before anything they cover is loaded.

## 7. Subprocesses

Permitted subprocesses: harness and agent launches under the supervisor, `ssh-keygen` for signing, OS process-control tools used by stop executors, attack drivers in their sandbox, and `doctor`'s read-only version probe of a harness (`claude --version`: no shell, a 2 second timeout, output parsed only for a version number; if it fails the version is reported as `unknown`). Each is invoked with an argument list, never a shell string.

## 8. Disclosure

- A `SECURITY.md` and `security.txt` with private reporting, coordinated disclosure and response SLAs.
- The self-attack pack is the sanctioned way to attack agentgovern; bypass reports are credited.
