# WBS 0.1.1 — Part 3: Stop & Record (0.1.1-M4–0.1.1-M5)

**BLUF:** **0.1.1-M4** — Enforce: stop & containment. **0.1.1-M5** — Record: redaction receipts, retention & metrics.

> **Standard exit criteria + closure apply to every milestone** — see the [index](wbs-v0.1.1-index.md): **design docs first (`.D0`)**, then implement one ticket at a time (test first), then close with **`.T` tests · `.C` coverage ≥ 95% · `.L` lint + `mypy --strict` · `.CR` review · `.D` docs · `.CI` commit + push to `feat-v0.1.0` · `.W` WBS checkpoint**.

---

## Milestone 0.1.1-M4 — Enforce: stop & containment

**Goal:** One command stops an agent and everything it started, with a truthful receipt: the supervisor and lineage, the stop store checked first, the pause → quarantine → kill ladder, executors, survivor probe, receipts, evidence snapshots and `prove`, triggers, the egress allow-list as the network cut, `redact` and `rate_limit` enforcement, and `stop` in the library API.

**Journeys:** J6, J7, J31 · **PRDs:** [05](../../prd/05-features.md) §1.7, §4.1, §4.4–4.5, §5.7 · [12](../../prd/12-non-functional-requirements.md) · [25](../../prd/25-threat-model.md)

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 4.D0 | **Design docs first** | Supervisor, lineage graph, stop store and choke, mode ladder, executor contract, receipt and evidence schemas, egress proxy | `docs/design/stop.md` · `docs/design/egress.md` | reviewed before implementation starts | #392 | — | — |
| 4.1 | `agentgovern run` + `attach` | Launch an agent under a supervisor that owns its process group (macOS) or cgroup (Linux) and records the lineage root; `attach --pid` enrolls best-effort, marked unverified until a full walk | supervisor | the supervisor owns every descendant of a launched run | #393 | J6 | IN-70 |
| 4.2 | Lineage capture | Every spawn records a parent → child edge (process, MCP server, delegated agent); process observation beats adapter beats hook; orphans listed, never guessed | lineage graph | spawned children and MCP servers appear in the graph | #395 | J6 | IN-71 |
| 4.3 | Authenticated lineage | Append-only, hash-chained edges with a checkpointed head | lineage chain | a deleted newest edge is detected | #396 | J6 | IN-72 |
| 4.4 | Credential inventory + run marker | Inventory declared at enrollment (`--grant`); processes found by the `AGENTGOVERN_RUN_ID` marker are cut when same user and not older than the run; the receipt says how each was found | enrollment | an undeclared inventory is `unsupported`, never a pass | #397 | J6 | IN-76, IN-77 |
| 4.5 | Stop store, choke + stop state first | The stop-state write that blocks new actions; decisions check stop state first by scope from a local read with a cache of seconds | stop store | a raised stop blocks the next decision in its scope | #256 | J6 | EN-41, DE-6, IN-9a, X-3 |
| 4.6 | Mode ladder | Pause (suspend, resumable), quarantine (pause + network cut + no new credentials), kill (quarantine + terminate + revoke); scopes and soft scopes; strictest wins | ladder | each mode is a strict superset of the one below | #399 | J6, J7 | EN-40 |
| 4.7 | Block new first + kill order | Block new → suspend → cut network → finish snapshot → terminate → revoke → receipt; evidence before termination; a snapshot failure never cancels the stop | orchestrator | order asserted on every kill | #400 | J6 | EN-42, EN-43 |
| 4.8 | Executors | Process tree, credentials, MCP proxy, egress proxy, existing sandbox, harness hooks (never load-bearing); a missing layer is `unsupported` and the receipt `partial-layer` | executors | no layer is silently skipped | #401 | J6 | EN-44 |
| 4.9 | Network cut without a sandbox | The egress proxy cuts proxied traffic; direct sockets are named in `uncovered_routes` | network cut | a mode never reports a cut it did not make | #402 | J31 | EN-45 |
| 4.10 | Escalation on failure | An executor failure escalates to a stronger mode and reports the partial state | orchestrator | partial state is explicit in the receipt | #403 | J6 | EN-46 |
| 4.11 | Survivor probe | Liveness of every member plus outbound-connection observation; `survivors[]` empty on a clean stop | probe | 0 survivors on the three examples | #404 | J6 | EN-47 |
| 4.12 | Idempotency + determinism | Re-raising a finished stop returns its receipt; the same request and state give the same plan, re-derivable offline | planner | plans are identical on re-run | #405 | J6 | EN-48, EN-49 |
| 4.13 | Escalate, lift, resume + pause expiry | `escalate --to`, `lift` with a reason, `resume`; a pause becomes a kill at its maximum life | CLI | a paused run resumes with state intact; an expired pause becomes a logged kill | #406 | J7 | EN-50, EN-51 |
| 4.14 | Kill and `--all` rules | `kill` and `--all` need `--reason`; `--all` needs the local CLI, the owning principal and typed confirmation | CLI | non-TTY `--all` without confirmation exits 4 | #408 | J6 | EN-52 |
| 4.15 | Readout + compensation list | `agentgovern status --stop <id>`: unconfirmed descendants, live credentials, queued work, siblings, downstream agents; committed side effects listed, never claimed reversed | readout | every field sourced or `unavailable` | #423 | J7 | EN-53, EN-54 |
| 4.16 | Fail closed + hooks removed | Store unreachable, executor failure or lineage gap denies high-impact actions; with every hook removed the agent is still stopped through process, credential and network layers | fail-closed paths + hostile-harness fixture | a hostile harness is stopped (G12) | #409 | J6 | EN-55, EN-56 |
| 4.17 | Stop clock + phase budgets | `T_stop` defined from trigger acceptance; phase budgets at p95 inside a 1000 ms deadline; a 20% phase regression fails | measurement | stop ≤ 1 s p95 on the three examples (G10, reduced); every phase in budget (G26) | #411 | J6 | EN-70, EN-71, X-6 |
| 4.18 | Stop CLI output + no prompts | One-line receipt, readout, survivors, next steps; `--plain`; no prompts in non-TTY or CI | CLI | long receipts wrap, never truncate | #425 | J6 | EN-72, EN-73 |
| 4.19 | Prompt files are not triggers | Prompt-adjacent kill switches are never stop triggers or documented controls | docs + lint | no doc presents one as a control | #412 | — | EN-82 |
| 4.20 | Stop triggers | CLI, signed alert webhook (HMAC, ±5 min window, rate limit), on-call action, chat action, panic key; authenticated, idempotent, journaled before resolving | triggers | a spoofed trigger is rejected and recorded | #426 | J6 | IN-73 |
| 4.21 | Self-tamper triggers | Stop store unreachable or truncated, hook or harness config changed under an enrolled run, lineage chain broken → `quarantine` | triggers | each condition quarantines | #427 | J6 | IN-74 |
| 4.22 | Remote listener limits | Listeners bind to localhost, opt-in, capped at `max_scope: agent`; a listener failure never affects local stops | listeners | remote scope above agent refused | #428 | — | IN-75 |
| 4.23 | Receipts, evidence snapshot + `prove` | `agentgovern.receipt.v1` with per-layer signed confirmations and survivors; `agentgovern.evidence.v1` captured before termination; `agentgovern prove` re-derives a receipt offline | schemas + CLI | a receipt never says `confirmed` for a request; `prove` detects a tampered field | #420 | J6 | RE-73, RE-74, RE-75, RE-32 |
| 4.24 | Signed enforcement confirmations | Confirmations signed by the layer that made the cut; the built-in fallback labelled `attestation: self` | signing | every confirmation carries its signer | #217 | J6 | RE-23 |
| 4.25 | Egress allow-list | Local forward proxy enforcing each run's hosts from policy, manifest or lock; never terminates TLS; refusals name host and rule without the body; the proxy is the quarantine network cut | egress proxy | 0 requests to non-allowed hosts succeed through the proxy (G37); an injected post to an unlisted host is refused and recorded | #432 | J31 | EN-90, EN-91, EN-92 |
| 4.26 | `redact` and `rate_limit` enforcement | `redact` runs the call and scrubs the output before the model sees it, with a receipt; `rate_limit` returns `retry_after` | enforcement | canary secrets in tool output reach the model zero times | #611 | J2 | EN-2 |
| 4.27 | `stop` in the library API | `agentgovern.stop(...)` async and sync, typed result with reason codes | library | a custom loop stops a scope using only the public API | #612 | — | IN-30 |
| 4.T | Tests | Tests for every new path, each naming its requirement id | tests | all new paths covered | #414 | — | — |
| 4.C | Coverage gate | Coverage ≥ 95% on this milestone's modules | report | ≥ 95% | #415 | — | — |
| 4.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #416 | — | — |
| 4.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #417 | — | — |
| 4.D | Docs | Design and reference docs updated; traceability rows in [PRD 11](../../prd/11-traceability.md) | docs | docs updated + linked here | #418 | — | — |
| 4.CI | Commit & push | On `feat-v0.1.0`; `git show --stat` checked before push | git | pushed | — | — | — |
| 4.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] Stop ≤ 1 s p95 with 0 survivors on the three examples (G10, G11 reduced); hooks removed still stops (G12); phase budgets (G26)
- [ ] 0 requests to non-allowed hosts succeed through the proxy (G37)

---

## Milestone 0.1.1-M5 — Record: redaction receipts, retention & metrics

**Goal:** The record can be operated and watched: redaction receipts and preview, `verify-privacy`, the canary test across every output, retention, purge, legal holds and erasure, the health endpoint, credential and approval ledger export, recorder attestation, and operational metrics.

**Journeys:** J18, J19 · **PRDs:** [05](../../prd/05-features.md) §5, §9 · [21](../../prd/21-retention-holds-erasure.md) · [22](../../prd/22-evidence-completeness.md)

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 5.D0 | **Design docs first** | Retention engine, holds and erasure; health endpoint; metric names and labels | `docs/design/retention.md` · `docs/reference/metrics.md` | reviewed before implementation starts | #419 | — | — |
| 5.1 | Redaction receipts + preview | Per-record receipts (fields kept and dropped, rule id, paths never values); `agentgovern redact --preview <sample>` stores nothing | receipts + CLI | receipts never contain a value | #613 | — | RE-42 |
| 5.2 | `verify-privacy` | Run the secret corpus through the current config and scan store and spool for leaks, printing locations and kinds only | CLI | a planted leak is found by location | #446 | — | RE-43 |
| 5.3 | Canary test across outputs | Canary secrets in argv, tool arguments, connection strings and transcripts appear zero times in records, receipts, snapshots and exports; a new captured field without a rule fails CI | CI test | 0 canaries anywhere (G14) | #614 | — | RE-45 |
| 5.4 | Retention engine | Caps by time and size; tombstones, never hard-deletes; atomic and locked; a full store fails closed | retention | retention never breaks the chain | #448 | J18 | RE-50 |
| 5.5 | Purge | `agentgovern purge <session> --reason … --yes` tombstones a session and its linked ids and writes a marker | CLI | `verify` stays green and lists tombstones | #449 | J18 | RE-51 |
| 5.6 | Legal holds | `agentgovern hold add \| list \| release`; retention skips held records; purge refuses without a recorded override | CLI | a held record survives retention | #450 | J18 | RE-52 |
| 5.7 | Erasure | Content removed, chain hashes kept as commitments; the erasure is a recorded event | erasure | erasure is distinguishable from tampering | #451 | J18 | RE-53 |
| 5.8 | Health endpoint | Loopback `GET /healthz`: `recording \| degraded \| stopped` with the reason; counts and timestamps only; a port in use never stops recording | endpoint | state matches chain and hook status | #455 | — | RE-66 |
| 5.9 | Credential and approval ledger export | `agentgovern ledger export --session \| --reference`: deterministic lifecycle with the chain, secret-free by scan | CLI | export is deterministic and secret-free | #385 | J10 | RE-77 |
| 5.10 | Recorder attestation | At session start: effective hook sources, digest of hook and permission config, managed-policy status; missing → `attestation:absent` | attestation | every session attested or marked absent | #460 | J19 | RE-79 |
| 5.11 | Operational metrics | OTLP metrics: decisions by outcome, latency histogram, pending approvals and oldest age, resolutions, budget consumption, leases, stops by mode; opt-in under redaction and egress rules; sample dashboard and three example alerts | metrics + docs | a forced deny spike fires the example alert; no label carries an argument, secret or personal data; export failure never affects decisions | #615 | — | BX-14 |
| 5.T | Tests | Tests for every new path, each naming its requirement id | tests | all new paths covered | #439 | — | — |
| 5.C | Coverage gate | Coverage ≥ 95% on this milestone's modules | report | ≥ 95% | #440 | — | — |
| 5.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #441 | — | — |
| 5.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #442 | — | — |
| 5.D | Docs | Design and reference docs updated; traceability rows in [PRD 11](../../prd/11-traceability.md) | docs | docs updated + linked here | #443 | — | — |
| 5.CI | Commit & push | On `feat-v0.1.0`; `git show --stat` checked before push | git | pushed | — | — | — |
| 5.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] 0 canary secrets in records, receipts, snapshots or exports (G14)
- [ ] Retention, purge and holds keep `verify` green
