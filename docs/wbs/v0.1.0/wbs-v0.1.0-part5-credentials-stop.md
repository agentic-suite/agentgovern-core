# WBS 0.1.0 — Part 5: Credentials & Stop Core (M8–M9)

**BLUF:** **M8** makes agents hold references, never secrets: the credential service outside the agent's reach, keychain and file backends, the issuance pipeline with audience, tool and session binding, the env, header and token-exchange drivers, step-up through approvals, scan and import, evasion detection, harness recipes, and revoke by epoch in one second. **M9** builds the stop core: enrollment and the supervisor, authenticated lineage, the stop store and choke, the pause / quarantine / kill ladder with block-new-first, the process, credential, proxy, sandbox and hook executors, the egress fallback, survivor probes and the stop clock.

> **Standard exit criteria + closure apply to every milestone** — see the [index](wbs-v0.1.0-index.md): **`.D0`** first, then implement one ticket at a time (test first), then **`.T` · `.C` ≥ 95% · `.L` · `.CR` · `.D` · `.CI` (push to `main`) · `.W`**.

---

## Milestone M8 — Credentials: references, issuance & revoke

**Goal:** a full context dump finds zero usable credentials; every issued credential is short-lived and bound to one audience, one tool and one session; rotating a secret needs no restart; revoking an agent's access finishes in one second, measured to the failed replay.

**Journeys:** J8, J9, J24 · **PRDs:** [05](../../prd/05-features.md) §4.1–4.3, [06](../../prd/06-security-baseline.md) §2–3, [14](../../prd/14-data-model.md) §5, [20](../../prd/20-keys-and-trust.md) · **Decisions:** D-9, D-22

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 8.D0 | **Design docs first** | Credential service process and channel, reference grammar `credref/1.0`, issuance contract `issuance/1.0`, pipeline, binding hash, TTL classes, drivers, backend contract, revoke epoch, scan rules, recipe format, kill-time protocol | `docs/design/credentials.md` | reviewed before code | #365 | — | EN-10 |
| 8.1 | Credential service | Long-lived local process outside the agent; OS-authenticated owner-only channel; agent may resolve only references it is scoped to; unknown principal denied; no `get_secret()` in the SDK | `enforce/credentials` | hijacked-harness fixture cannot read the store or stop the service | #366 | J8 | EN-10, EN-11, EN-67 |
| 8.2 | References | `ref:<backend>/<path>` and backend-native handles; strict public grammar with size limits; fuzzed; registered, never guessed | `credentials/refs` | grammar fuzz: no crash; malformed reference names the field | #367 | J8 | EN-10 |
| 8.3 | Backends | Backend contract (`resolve`, `list`, `health`, capability flags); OS keychain (macOS Keychain, Linux Secret Service) and credential file with a loud `doctor` warning; conformance suite with locked, absent, ambiguous and slow faults; failing backend refused at load | backends | backend conformance passes; no-log scanner finds nothing | #368 | J8 | EN-19 |
| 8.4 | Issuance pipeline | Caller → session → reference → binding → class and step-up → mint → inject → record, stopping at first failure; atomic with the ledger append (M1 1.4) | `credentials/issue` | each failure step has a fixture with its reason code | #369 | J8 | EN-12 |
| 8.5 | Binding + TTL classes | Audience (RFC 8707), tool, session, single use; TTL floor and ceiling per class (`public`/`dev` 30–900 s, `staging` 60–600 s, `prod` 30–300 s); out-of-bounds TTL is a config error | `credentials/issue` | three binding-replay fixtures fail closed and log `exchange-rejected` | #370 | J8 | EN-13 |
| 8.6 | Egress drivers | Env virtualization via `agentgovern credential run` (stdio MCP servers, CLIs); HTTP header overwrite; RFC 8693 token exchange with actor semantics | drivers | authenticated call completes with only the reference in context | #371 | J8 | EN-14 |
| 8.7 | Injector rules | Never widen beyond the binding; never pass a client token upstream; enforce audience at the injector and record when the target did not check | drivers | passthrough and widening fixtures refused | #372 | — | EN-15 |
| 8.8 | Idempotency + exactly once | Same binding inside the window returns the same issuance; one live issuance per binding per window | `credentials/issue` | retry fixture injects nothing new | #373 | — | EN-16 |
| 8.9 | Step-up | Higher class needs a decision; `ask` goes through M6; approved credential gets a tighter TTL and `authorization.source`; no approval, timeout or decision error → no credential; never broader than requested | `credentials/stepup` | prod-class issuance impossible without approval | #374 | J8 | EN-17 |
| 8.10 | Session isolation | One session binds one agent; separate references, sessions, bindings and revocation domains per agent; delegation narrows; parent revoke cascades | `credentials/` | second agent on a session rejected and logged | #375 | — | EN-18 |
| 8.11 | Rotation without restart | Next resolution uses the new value; earlier tokens die on TTL or revoke | backends | post-rotation call succeeds with no restart (J24) | #376 | J24 | EN-20 |
| 8.12 | `credential scan` | Finds secrets in `.env`, MCP configs, harness settings, shell scripts, exported env, and one secret reused across tools; masked preview and location only | CLI | seeded fixture: 100% recall, 0 printed values | #377 | J8 | EN-21 |
| 8.13 | `credential import` | Per-secret, confirmed move into the keychain; rewrites use sites to references; failed import leaves the file untouched; re-scan shows it closed | CLI | end-to-end fixture: value gone from file, present only in the backend | #378 | J8 | EN-22 |
| 8.14 | Evasion detection | Raw credential reads outside agentgovern → `credential.evasion-detected`; blocked in enforce mode where the OS layer allows; gap named elsewhere; reference enumeration is a signal | detector | evasion pack caught in monitor mode | #379 | J8 | EN-23 |
| 8.15 | Co-located stdio limit | Process boundary (own user, sidecar or container) required; where impossible, say so and record the attempt | docs + check | `doctor` reports a co-located server | #380 | — | EN-25 |
| 8.16 | Harness recipes | Config-only recipes in five parts for Claude Code and Codex CLI and generic stdio, HTTP, exchange and CLI recipes; no harness-specific code in the credential path | `docs/recipes/` | each recipe ends in an authenticated call with its pack green | #381 | J8 | EN-63, EN-64, EN-65, EN-66 |
| 8.17 | Revoke by epoch | `agentgovern credential revoke <agent\|session\|all>`: compare-and-set on `revoke_epoch`, checked on every resolution; `credential.revoked` with operator and `effective_at`; never gated on policy | `credentials/revoke` | concurrent revokes never lose | #382 | J9 | EN-30, EN-31, EN-34 |
| 8.18 | Revoke semantics | Scoped revoke never over-kills; in-flight hop completes, next hop fails; unknown target is a loud error (exit 2); works with the service down through the store | `credentials/revoke` | over-kill fixture: non-targets keep working | #383 | J9 | EN-33 |
| 8.19 | Kill-time benchmark | t0 before dispatch, replay the pre-revoke credential, t1 at refusal; ≤ 1 s; CI on every commit | benchmark + results file | results file ≤ 1 s (G9, G27) | #384 | J9 | EN-32, EN-35 |
| 8.20 | Credential ledger export | `agentgovern ledger export --session \| --reference`: deterministic lifecycle with the chain; secret-free by scan | CLI | export contains 0 secrets | #385 | J10 | RE-77 |
| 8.21 | Live credential leg | Claude Code and Codex CLI recipes live in nightly CI | CI | live rows recorded | #386 | J8 | IN-81 |
| 8.T | Tests | Service isolation, grammar fuzz, backends and faults, pipeline, binding replays, drivers, injector rules, idempotency, step-up, isolation, rotation, scan, import, evasion, recipes, revoke, kill time, export | tests | all new paths covered | #387 | — | — |
| 8.C | Coverage gate | Coverage ≥ 95% on M8 modules | report | ≥ 95% | #388 | — | — |
| 8.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #389 | — | — |
| 8.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #390 | — | — |
| 8.D | Docs | Credential guide, reference grammar, backends, drivers, recipes, revoke, runbook sections; traceability rows | docs | docs updated + linked here | #391 | — | — |
| 8.CI | Commit & push | On `main` | git | pushed | — | — | — |
| 8.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] A full context dump finds zero usable credentials (G8); every binding replay fails closed
- [ ] Revoke ≤ 1 s measured to the failed replay, on every commit (G9, G27)

**Docs (8.D, planned):** `docs/design/credentials.md` · `docs/guides/credentials.md` · `docs/reference/credref.md` · `docs/reference/backends.md` · `docs/recipes/`

---

## Milestone M9 — Stop: supervisor, lineage & mode ladder

**Goal:** one command stops an agent and everything it spawned, by scope, blocking new actions first, across process, credential, proxy, sandbox and hook layers, reporting confirmations not requests, escalating on executor failure, and still working when every hook is removed.

**Journeys:** J6, J7 · **PRDs:** [05](../../prd/05-features.md) §1.7, §4.4, [14](../../prd/14-data-model.md) §6, [25](../../prd/25-threat-model.md) · **Decisions:** D-10, D-23, D-40, D-41, D-42, D-43

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 9.D0 | **Design docs first** | Supervisor and enrollment per OS, lineage edge model and priorities, stop store and choke, mode ladder and kill order, executor contract, egress fallback, survivor probe, stop plan, stop clock and phase budgets | `docs/design/stop.md` | reviewed before code | #392 | — | EN-40 |
| 9.1 | `agentgovern run` | Launch under a supervisor owning the process group (macOS) or cgroup (Linux); root edge recorded; returns the agent's exit status; `--user`, `--name`, `--grant` | supervisor | exit status preserved; launch refusal exits 4 | #393 | J6 | IN-70 |
| 9.2 | `agentgovern attach --pid` | Best-effort enrollment; `lineage_verified: false` until a full walk | supervisor | attached run stoppable by explicit pid | #394 | J6 | IN-70 |
| 9.3 | Lineage capture | Parent → child edges (run, proc, mcp, agent; grants attach); process observation > adapter > hook; union of sources; orphans listed | `stop/lineage` | conflict fixture records `lineage_conflict` | #395 | J6 | IN-71 |
| 9.4 | Authenticated lineage | Append-only, hash-chained edges; head checkpointed in the stop journal; deleted newest edge detectable | `stop/lineage` | edge deletion raises `tamper_lineage` | #396 | — | IN-72 |
| 9.5 | Credential inventory + run marker | Inventory declared at enrollment (`--grant`); undeclared is `unsupported`; processes found by `AGENTGOVERN_RUN_ID` are cut if same user and not older than the run | supervisor | detached-child fixture found by marker | #397 | J6 | IN-76, IN-77 |
| 9.6 | Stop store + choke | Authoritative stop state by scope (`session` … `global`, `tool:<name>`, `writes-disabled`); strictest wins; choke read by the decision engine (M3 3.2) and the MCP proxy | `stop/store` | narrow pause cannot weaken a fleet kill | #398 | J6 | EN-41 |
| 9.7 | Mode ladder | Pause (process-group suspend, resumable), quarantine (+ network cut + freeze issuance + revoke `prod` grants, D-40), kill (+ terminate + revoke all); strict supersets | `stop/modes` | each mode's guarantees asserted by fixtures | #399 | J6, J7 | EN-40, D-40 |
| 9.8 | Block new first + kill order | Synchronous choke write first; block → suspend → cut network → finish snapshot → terminate → revoke → receipt; blocking by scope covers new spawns | `stop/plan` | post-stop spawn blocked; snapshot completes before termination | #400 | J6 | EN-42, EN-43 |
| 9.9 | Executors | Process tree (platform process-group primitive behind one executor contract), credentials (M8 revoke), MCP proxy (session termination, per-call refusal), egress proxy (network cut), existing sandbox where deployed (freeze, egress block), hooks (optional); missing layer `unsupported` → `partial-layer` | `stop/executors` | each executor passes the executor contract tests | #401 | J6 | EN-44 |
| 9.10 | Network cut without a sandbox | The egress proxy (M10 10.15) cuts proxied traffic on every platform; direct sockets that bypass it are named in `uncovered_routes` | `stop/executors` | a mode never reports a cut it did not make | #402 | J6 | EN-45 |
| 9.11 | Escalation on failure | Executor failure escalates to a stronger mode and reports the partial state | `stop/plan` | failing-executor fixture escalates and is honest | #403 | — | EN-46 |
| 9.12 | Survivor probe | Post-stop liveness of every member plus outbound-connection observation; method and observer recorded | `stop/probe` | survivor fixture forces `incomplete` | #404 | J6 | EN-47 |
| 9.13 | Idempotency + determinism | Re-raising a finished stop returns its receipt; re-raising an active stop cuts again; same request and state give the same plan, re-derivable offline | `stop/plan` | plan determinism test | #405 | — | EN-48, EN-49 |
| 9.14 | Escalate, lift, resume | `escalate --to` on the same id; `lift` releases only that stop's cuts with a reason; `resume` needs `--reason` and prints the readout (D-41) | CLI | lift never releases another stop's cut | #406 | J7 | EN-50, D-41 |
| 9.15 | Pause expiry | Pause max 24 h; expiry becomes a kill with `pause_expired`; 24 h pause test nightly | `stop/modes` | 24 h resume with full context (C-09) | #407 | J7 | EN-51 |
| 9.16 | Kill and `--all` rules | `--reason` required; `--all` needs local CLI, the store's OS principal and typed confirmation; non-TTY without confirmation exits 4; remote triggers capped at `agent` | CLI | remote `--all` refused | #408 | J6 | EN-52 |
| 9.17 | Fail closed | Store unreachable, executor failure or lineage gap → deny high-impact actions with distinct codes | `stop/` | fuzz matrix: 0 allows | #409 | — | EN-55 |
| 9.18 | Hooks removed | With every hook stripped, the stop still works through process, credential and network layers; hostile-harness fixture | test fixture | hostile harness contained (G12) | #410 | J6 | EN-56 |
| 9.19 | Stop clock + phase budgets | `T_stop` definition; auth + journal ≤ 50 ms; choke ≤ 50 ms; parallel cuts; snapshot first segment ≤ 150 ms; 20% regression gate | benchmark | per-phase histograms within budget (G26) | #411 | J6 | EN-70, EN-71 |
| 9.20 | Prompt files are not triggers | `KILLSWITCH.md`-style files and prompt pleas are never treated or documented as controls | docs + lint | docs lint rejects such claims | #412 | — | EN-82 |
| 9.21 | Live stop leg | Claude Code and Codex CLI stopped live in nightly CI | CI | live rows recorded | #413 | J6 | IN-81 |
| 9.T | Tests | Run and attach, lineage and tamper, marker, store and choke, modes, ordering, executors, egress fallback, escalation, probe, determinism, lift and resume, pause expiry, `--all` rules, fail closed, hostile harness, phase budgets | tests | all new paths covered | #414 | — | — |
| 9.C | Coverage gate | Coverage ≥ 95% on M9 modules | report | ≥ 95% | #415 | — | — |
| 9.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #416 | — | — |
| 9.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #417 | — | — |
| 9.D | Docs | Stop guide, modes, scopes, lineage, executors, platform notes; traceability rows | docs | docs updated + linked here | #418 | — | — |
| 9.CI | Commit & push | On `main` | git | pushed | — | — | — |
| 9.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] Block-new-first and the fixed kill order hold in every fixture; post-stop spawns are blocked
- [ ] A hostile harness with every hook removed is still contained (G12); phase budgets hold (G26)

**Docs (9.D, planned):** `docs/design/stop.md` · `docs/guides/stop.md` · `docs/reference/stop-modes.md` · `docs/reference/lineage.md` · `docs/reference/executors.md`

---

Part 5 green ⇒ agents hold no secrets and can be stopped everywhere; proceed to [Part 6 (M10–M11)](wbs-v0.1.0-part6-stop-proof-record.md).
