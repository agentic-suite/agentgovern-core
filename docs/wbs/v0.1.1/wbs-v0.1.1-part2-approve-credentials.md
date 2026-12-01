# WBS 0.1.1 — Part 2: Approve & Credentials (0.1.1-M2–0.1.1-M3)

**BLUF:** **0.1.1-M2** — Approve: webhook, CI checkpoint & operations. **0.1.1-M3** — Enforce: credentials.

> **Standard exit criteria + closure apply to every milestone** — see the [index](wbs-v0.1.1-index.md): **design docs first (`.D0`)**, then implement one ticket at a time (test first), then close with **`.T` tests · `.C` coverage ≥ 95% · `.L` lint + `mypy --strict` · `.CR` review · `.D` docs · `.CI` commit + push to `feat-v0.1.0` · `.W` WBS checkpoint**.

---

## Milestone 0.1.1-M2 — Approve: webhook, CI checkpoint & operations

**Goal:** People answer where they work and the approval stage can be operated: the answerable signed webhook and pushed events, the CI checkpoint, export, decision stories, local reports, reload, deployment modes, service install, backup and restore, explicit ownership, local alerts, `approvers init` and outbound writeback.

**Journeys:** J3, J15, J21, J34 · **PRDs:** [05](../../prd/05-features.md) §3, §9 · [23](../../prd/23-approver-identity-and-authority.md)

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 2.D0 | **Design docs first** | Webhook event and callback contract (signing, replay window, ids, redaction), CI checkpoint, deployment modes and service install | `docs/design/webhook-channel.md` · `docs/design/approval-operations.md` | reviewed before implementation starts | #603 | — | — |
| 2.1 | Answerable webhook + events | Signed outbound `approval.requested`, `approval.resolved`, `decision.denied`, `budget.exhausted`, `stop.completed` with a replay window, at least once with stable ids, redacted; an answerable signed callback that goes through the same answer pipeline as the terminal; a delivery failure never delays or changes a decision; egress opt-in behind the redaction self-test; `agentgovern webhook test` | webhook channel + CLI | an answer posted back releases or denies that exact action; unsigned, reused-claim and wrong-action callbacks are rejected and recorded; endpoint down → timeouts still deny; a planted secret never appears in an event | #333 | J3, J34 | BX-13, AP-40 |
| 2.2 | CI checkpoint | `agentgovern checkpoint --ask <id> --wait --timeout <s>`: exit 0 approved, 3 denied or expired, 4 service unreachable, 5 still pending; a retry reuses the request; a cancelled job cancels it | CLI | every exit code reached by a fixture; unreachable service is never 0 | #335 | J15 | AP-45, AP-40 |
| 2.3 | Export | `agentgovern export --session \| --request [--format jsonl\|csv]`: transitions with principal, channel, tier, reason, deliveries, escalations, floods and rejected answers, with the chain; the export is itself a ledger event | CLI | JSONL canonical and deterministic; CSV for auditors | #346 | J10 | AP-70 |
| 2.4 | Decision story | For any resolved request: request, evidence present or missing, the rule that asked, who answered or why it expired, alternatives, constraints, outcome; built only from the record | story renderer | deterministic text from the record only | #347 | J3 | AP-71 |
| 2.5 | Local approval reports | `agentgovern report approvals --json`: response-time percentiles, expiries, escalations, floods, rejected-answer causes, deny rate by class; nothing leaves the machine | report | every figure recomputes from the record | #348 | — | AP-72 |
| 2.6 | Approval config reload | Approval config reviewed like code; `agentgovern reload` or SIGHUP applies; invalid config keeps the last good one; `config-changed` with digest and setting names | reload | an invalid change never applies; every applied change is recorded | #185 | J21 | AP-73 |
| 2.7 | Deployment modes | Inline CLI with no daemon (a daemon started later adopts pending requests), local daemon (`agentgovern serve`), CI sidecar | modes | pending requests survive a mode change | #350 | J15 | AP-74 |
| 2.8 | Service install | `agentgovern serve --install` writes user-scoped launchd or systemd units, no root; SIGTERM drains cleanly and in-flight `checkpoint` clients get exit 4 | units | install and uninstall are reversible; drain behaviour tested | #351 | — | AP-75 |
| 2.9 | Backup + restore | `agentgovern doctor --backup out.tar` uses the store's online backup plus config with references only; restore runs `doctor`; a chain that does not verify aborts the restore | backup | restore into a fresh home verifies; a broken chain aborts | #352 | — | AP-76 |
| 2.10 | Ownership of approval rules | Deadlines (platform owner), rosters (team lead, checked at answer time), escalation tiers (on-call owner), flood thresholds; `doctor --explain` shows effective routing per class | config + doctor | `doctor --explain` shows who is asked, how and by when per class | #353 | J21 | AP-77 |
| 2.11 | Local alert hooks | `on-event` hook for flood, chain verification failure, reload failure, external channel unreachable with irreversible requests pending, clock skew beyond the signature window | hooks | each condition fires its hook once | #354 | — | AP-78 |
| 2.12 | `agentgovern approvers init` | Walk through action classes, deadlines, rosters, channels, escalation and flood limits; write the commented config; run a test request end to end | CLI | a team lead sets up three classes in under 15 minutes; a class with no channel is a config error | #356 | J21 | AP-82 |
| 2.13 | Outbound writeback | Writeback to checks, tickets and hooks after the decision, best-effort, idempotent by `event_id + target`; a failure is a `*-failed` event and delays nothing | writeback | a failing target never delays a decision | #357 | — | AP-96 |
| 2.T | Tests | Tests for every new path, each naming its requirement id | tests | all new paths covered | #604 | — | — |
| 2.C | Coverage gate | Coverage ≥ 95% on this milestone's modules | report | ≥ 95% | #605 | — | — |
| 2.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #606 | — | — |
| 2.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #607 | — | — |
| 2.D | Docs | Design and reference docs updated; traceability rows in [PRD 11](../../prd/11-traceability.md) | docs | docs updated + linked here | #608 | — | — |
| 2.CI | Commit & push | On `feat-v0.1.0`; `git show --stat` checked before push | git | pushed | — | — | — |
| 2.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] A webhook answer releases or denies exactly the bound action; G6, G7 and G30 stay green with the webhook and CI channels added
- [ ] CI checkpoint exit codes tested; `approvers init` sets up three classes in under 15 minutes

---

## Milestone 0.1.1-M3 — Enforce: credentials

**Goal:** Agents hold references, never secrets: the credential service and references, the issuance pipeline, audience-bound short-lived credentials, egress drivers and injector rules, step-up, session isolation, keychain, file and container backends, rotation without restart, credential leases for in-process tools, the honest stdio limit, recipes, and revoke in one second.

**Journeys:** J8, J9, J24, J34 · **PRDs:** [05](../../prd/05-features.md) §4.2–4.3, §9 · [06](../../prd/06-security-baseline.md) · [13](../../prd/13-non-goals.md) · [20](../../prd/20-keys-and-trust.md)

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 3.D0 | **Design docs first** | Credential service and socket, issuance pipeline, egress drivers, revoke epoch, lease and `httpx` transport design. Follows PRD 10 D-75 (leases are not TLS interception), D-77 (environment source is a lower assurance tier) and D-79 (database credentials are a stated gap) | `docs/design/credentials.md` · `docs/design/leases.md` | reviewed before implementation starts | #365 | — | — |
| 3.1 | Credential service + references | A long-lived local process on an owner-only socket; agents and configs carry only `ref:<backend>/<path>` or backend-native handles; no `get_secret()`, no inspectable cache; the SDK is an out-of-process client | `agentgovern.credentials` | agent code has no path to read a secret behind a reference | #366 | J8 | EN-10, EN-11, EN-67, IN-9 |
| 3.2 | Issuance pipeline | Caller authenticated → session live and bound → reference valid → `(reference, audience, tool)` allowed → class and step-up → mint → inject → record; stops at the first failure | pipeline | each step's failure is a distinct, recorded refusal | #369 | J8 | EN-12, RE-4, RE-32 |
| 3.3 | Binding + TTL classes | Short-lived, one audience, one tool, one session, single-use per call; per-class TTL within a floor and ceiling; out-of-bounds TTL is a config error | binding | a credential replayed against another tool, audience or session fails | #370 | J8 | EN-13 |
| 3.4 | Egress drivers | Env virtualization (`agentgovern credential run`), HTTP header overwrite, RFC 8693 token exchange, behind one interface | drivers | each driver passes its conformance cases | #371 | J8 | EN-14 |
| 3.5 | Injector rules | Never widen audience or scope; never pass a client token upstream; enforce audience at the injector and record when the target does not | injector | widening attempts refused and recorded | #372 | J8 | EN-15 |
| 3.6 | Idempotency + exactly once | A retry of the same binding inside its window returns the same issuance; at most one live issuance per binding per window | issuance store | concurrent retries yield one issuance | #373 | — | EN-16 |
| 3.7 | Step-up | A higher-class credential needs a decision; `ask` → approval → a tighter-TTL credential; no approval, timeout or error → no credential | step-up | the result is never broader than requested | #374 | J8 | EN-17 |
| 3.8 | Session isolation + delegation | One session binds one agent; agents never share authority; delegation narrows; revoking a parent revokes its children | sessions | revoking a parent session revokes every child session | #375 | J9 | EN-18, IN-9a |
| 3.9 | Keychain + file backends | macOS Keychain and Linux Secret Service; a credential file with a loud `doctor` warning; never log, resolve at use, fail closed on ambiguity, pass the conformance suite | backends | each backend passes the conformance suite or is refused at load | #368 | J8 | EN-19, X-3 |
| 3.10 | Container backends | Mounted secret file (path unreadable by the agent) and environment source (read by the credential service, removed from what the agent sees); fail closed when missing; `doctor` warns when the agent can read a secret | backends | the refunds container runs with its key as a mounted file the agent cannot read; a removed file fails closed and never falls back to env | #609 | J8, J34 | BX-10, EN-19 |
| 3.11 | Rotation without restart | A rotated secret is used on the next resolution; earlier tokens die on TTL or revoke | rotation | rotation mid-run causes no restart and no failed governed call | #376 | J24 | EN-20 |
| 3.12 | Credential leases + `httpx` transport | `lease_credential(ref, audience, tool)` returns a handle tied to the governed call, session and audience; a ready-made `httpx` transport forwards through the credential service; token-exchange leases labelled; every lease recorded and linked to its decision; revoke ends live leases ≤ 1 s; docs state what a lease does and does not protect | `agentgovern.lease` + transport | a memory and context dump during a leased call holds no long-lived secret (GB5); a lease from another tool or after revoke fails; one changed line converts an `httpx` tool | #610 | J8, J34 | BX-9 |
| 3.13 | Co-located stdio limit | A stdio server sharing a readable runtime with agent code is not fully protected; require a process boundary and say so where it cannot be established | doctor + docs | the limit is reported wherever it applies | #380 | — | EN-25 |
| 3.14 | Recipes | Configuration-only recipes for harnesses and generic targets (stdio MCP, HTTP APIs, token exchange, plain CLIs), each with launch wiring, egress wiring, reference form, attack case and pinned version | `docs/recipes/` | a recipe counts as compatible only when its case passes in CI | #381 | — | EN-63, EN-64, EN-65, EN-66 |
| 3.15 | Revoke by epoch | `agentgovern credential revoke <agent\|session\|all>`; one compare-and-set on `revoke_epoch`; never gated on policy or approval; `credential.revoked` with operator, scope and effective time | CLI + store | concurrent revokes never lose | #382 | J9 | EN-30, EN-31, EN-34 |
| 3.16 | Revoke semantics | Scoped revokes never over-kill; `all` is explicit; an injected call completes its hop and the next fails; works with the credential service down | revoke | revoke works with the service stopped | #383 | J9 | EN-33 |
| 3.17 | Kill-time benchmark | Issue → revoke → replay fails in ≤ 1 s, measured from before dispatch to the refused replay, in CI on every commit | benchmark + results file | ≤ 1 s on every commit (G9), measured to the failed replay (G27) | #384 | J9 | EN-32, EN-35, X-6 |
| 3.T | Tests | Tests for every new path, each naming its requirement id | tests | all new paths covered | #387 | — | — |
| 3.C | Coverage gate | Coverage ≥ 95% on this milestone's modules | report | ≥ 95% | #388 | — | — |
| 3.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #389 | — | — |
| 3.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #390 | — | — |
| 3.D | Docs | Design and reference docs updated; traceability rows in [PRD 11](../../prd/11-traceability.md) | docs | docs updated + linked here | #391 | — | — |
| 3.CI | Commit & push | On `feat-v0.1.0`; `git show --stat` checked before push | git | pushed | — | — | — |
| 3.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] 0 usable credentials in a full context dump (G8); no long-lived secret in process during a lease (GB5)
- [ ] Issue → revoke → replay fails ≤ 1 s, measured to the failed replay (G9, G27)
