# PRD 12 — Non-Functional Requirements

> **BLUF:** small in dependencies, fast enough that guarding a call is not noticed, deterministic under fakes, portable across macOS and Linux, and reliable under crashes. Every number is a **target** until a benchmark in the repo writes a results file ([PRD 18](18-standards-and-claims.md)).

## 1. Dependencies

| Kind | Allowed |
|---|---|
| Base install | Python standard library, `pydantic` v2, `opentelemetry-api`, `cryptography` (Ed25519), a Cedar evaluator binding |
| `[postgres]` | One Postgres driver |
| `[http]` | `httpx`, for HTTP drivers and token exchange |
| `[ui]` | What the loopback console needs |
| Never in the base install | `opentelemetry-sdk` (the user's choice), web frameworks, CLI frameworks beyond `argparse`, YAML parsers outside pack loading, model SDKs |

SQLite uses the standard library; signing may call the system `ssh-keygen`.

## 2. Platforms

| Item | Requirement |
|---|---|
| Python | 3.11, 3.12, 3.13 in a CI matrix |
| OS | macOS and Linux, both in CI; Windows not supported in 0.1.0 and install says so |
| Typing | `mypy --strict` clean; `py.typed` shipped |
| Packaging | One wheel and sdist; SBOM and signatures per release |

## 3. Performance targets

| Operation | Target | Notes |
|---|---|---|
| Decision (local, warm) | p99 < 100 ms; p50 and p95 published | Excludes nothing: normalize, evaluate, budgets, explain |
| Hook overhead per tool call | Published per OS and harness, with a CI regression gate | Stated in user terms: "adds < X ms per call at p99" |
| SDK step overhead | ≤ 5 ms per step | In-process |
| Credential injection | < 10 ms p99 (env, header); < 50 ms p99 (token exchange) | Excludes the downstream call |
| Revoke | ≤ 1 s issue → revoke → replay fails | CI on every commit |
| Stop | ≤ 1 s alert → full stop, p95, reference hardware | Choke phase within it; snapshot first segment ≤ 150 ms |
| Stop-state read | Local, cache of seconds | Never minutes |
| Ledger append (JSON Lines, no fsync) | ≤ 0.5 ms p95 | fsync-per-record cost measured separately |
| Verify | ≥ 50,000 records/s | Linear in records |
| Redaction (default rules, 4 KB) | ≤ 0.5 ms | |
| Oversight cross-tab | 100k records offline < 5 s | |
| Live view | p99 hook → view ≤ 1 s | |
| Enumeration of a 10k-member subtree | Completes or reports `incomplete` within the stop deadline | Never hangs |
| Approval intake | p50 < 50 ms, p99 < 250 ms local | |
| Approval card in the terminal | < 100 ms from intake | |
| Approval delivery | Desktop notification p99 < 1 s; chat channels p50 < 2 s, p99 < 5 s; spool pickup ≤ 1 s | |
| Approval resolve | p99 < 100 ms local; long-poll waits bounded (default 25 s) | |
| Credential backend resolve | OS keychain < 5 ms p99; credential file < 1 ms p99 | |
| Credential service | Cold start < 200 ms p99; restart to serving < 1 s; ≥ 100 issuances/s sustained; credential ledger append < 2 ms p99 | |
| Idle memory | < 100 MB for the local daemon | |
| Egress proxy | < 5 ms added per connection p99 | Excludes the remote host |
| Lock check | < 200 ms at session start for 100 pinned items | |
| Snapshot | < 50 ms for files under 1 MB; size-capped | |
| Stop phases | See [PRD 05](05-features.md) EN-71; a 20% p95 regression in any phase fails CI | |
| Time to first value | First recorded decision ≤ 15 min; first recorded approval ≤ 5 min (terminal only); first brokered call ≤ 15 min; first stop rehearsal ≤ 5 min | Median of ≥ 5 fresh runs |

## 4. Determinism

- With `FakeClock` and fixed seeds, two runs produce byte-identical ledgers, decisions, stop plans and results files.
- Canonical encoding is fixed: sorted keys, UTF-8, no insignificant whitespace, defined number format.
- No wall-clock reads outside `Clock`; durations use monotonic time.
- Attack runs: the same manifest and seed give the same case-level outcome at least 99% of the time for T1 and T2; macOS and Linux agree on at least 99.5% of deterministic outcomes.
- The decision cache never changes an outcome: a cached decision equals a fresh one for the same action digest, policy hash and session state.

## 5. Reliability

- Crash-safe append: after a kill mid-write, the ledger verifies to the last complete record.
- Atomic issue: a kill mid-issue commits all or nothing; no orphan credential.
- Exactly-once timers: every deadline, warning, escalation and pause expiry fires once after restart, sleep or clock change.
- All public operations have bounded time; approval waits and pauses always carry an expiry.
- SLOs: stop-store availability 99.9% while armed (30 days rolling); 100% of stops produce a verifiable receipt; stop time p95 ≤ 1 s and zero survivors per rehearsal. A weekly rehearsal that breaches either freezes the next release to fixes until green, and the breach is published in the release notes.
- No approval request is lost across a crash or restart; no resolved decision is ever changed; delivery failures never block intake.
- Store schema upgrades are tested both ways: an older store opens under a newer binary; a downgrade refuses loudly.
- Runs as both `python -m agentgovern` and the `agentgovern` console script.

## 6. Accessibility

- Terminal flows are keyboard-operable, ASCII-safe and honour `NO_COLOR`; colour is never the only signal.
- The console targets WCAG 2.2 AA with a keyboard path through every must journey.

## 7. Maintainability

- One of each shared piece; a duplicate fails CI.
- Every requirement has a test that names it.
- No module over about 800 lines without a recorded reason.

## 8. Needed

- A benchmark harness that writes results files.
- A reference machine definition (CPU, disk, OS, Python version).
- A CI matrix covering Python × OS × extras.
