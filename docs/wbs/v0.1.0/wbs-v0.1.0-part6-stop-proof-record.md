# WBS 0.1.0 — Part 6: Stop Proof, Egress & Record (M10–M11)

**BLUF:** **M10** proves every stop and widens the controls around it: signed receipts and evidence snapshots verified offline by `agentgovern prove`, the readout and compensation list, authenticated stop triggers including the panic key and self-tamper triggers, the egress allow-list proxy, deterministic response rules, pre-action file snapshots, canary files and the four stop demos. **M11** completes the record: privacy modes and the redaction self-test gate, retention, holds and erasure, OTel export and the health endpoint, evidence bundles with the standalone verifier, decision evidence and recorder attestation.

> **Standard exit criteria + closure apply to every milestone** — see the [index](wbs-v0.1.0-index.md): **`.D0`** first, then implement one ticket at a time (test first), then **`.T` · `.C` ≥ 95% · `.L` · `.CR` · `.D` · `.CI` (push to `main`) · `.W`**.

---

## Milestone M10 — Stop proof, triggers, egress & response

**Goal:** a stop is believable to a third party: its receipt is built from signed confirmations, its evidence is captured before termination, and both verify offline. Stops can be raised safely from the CLI, an alert, an on-call tool, chat or a panic key, and agentgovern raises them itself on tamper. Around the stop, the egress proxy keeps a run to its hosts, response rules act on signals in seconds, destructive local file changes can be restored, and canary files reveal an attacker in context.

**Journeys:** J6, J31, J32, J33 · **PRDs:** [05](../../prd/05-features.md) §1.7, §4.4–4.8, §5.7, [14](../../prd/14-data-model.md) §6, §9b, [22](../../prd/22-evidence-completeness.md), [25](../../prd/25-threat-model.md) · **Decisions:** D-23, D-28, D-29

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 10.D0 | **Design docs first** | Receipt schema `agentgovern.receipt.v1` and status precedence, evidence snapshot `agentgovern.evidence.v1`, `prove` algorithm, readout sources, trigger config and authentication, tamper triggers, egress proxy, response-rule language, snapshot store, canary design | `docs/design/stop-proof.md` | reviewed before code | #419 | — | RE-73 |
| 10.1 | Receipts | Status `complete \| incomplete \| partial-layer \| failed` with precedence; members, signed per-layer confirmations, refused-call counts written by enforcement points, survivors (non-empty forces `incomplete` at schema level), compensation, readout, evidence ref, mode history, verifier input | `stop/receipt` | four golden receipts (clean, missing layer, survivor, third-party host) | #420 | J6 | RE-73 |
| 10.2 | Evidence snapshot | Captured before termination: redacted trace window, process tree, open connections, credential inventory, stop context; first chained segment inside the stop window (≤ 150 ms); trace windows encrypted at rest (D-39) | `stop/evidence` | snapshot exists before any process dies | #421 | J6 | RE-74 |
| 10.3 | `agentgovern prove` | Re-derives the receipt offline, verifies signatures against published keys and the evidence chain; returns exactly one of the five verdicts | CLI + standalone script | transplanted receipt returns `TAMPERED` | #422 | J6 | RE-75 |
| 10.4 | Readout | `agentgovern status --stop <id> [--follow]`: unconfirmed descendants, live credentials with residual windows, queued work, siblings, downstream agents, uncovered routes; unavailable sources shown as `unavailable` | CLI | readout fixture for each source missing | #423 | J7 | EN-53, IV-8 |
| 10.5 | Compensation list | Committed side effects on every kill receipt; `reversible` always false; printed on every kill | `stop/receipt` | schema forbids `reversible: true` | #424 | J6 | EN-54 |
| 10.6 | Stop CLI output | One-line receipt, readout, survivors, next steps; `--plain`; no truncation; pause-first nudge on interactive TTY; no prompts in non-TTY | CLI | long receipts wrap; non-TTY branches resolve or exit 4 | #425 | J6 | EN-72, EN-73 |
| 10.7 | Stop triggers | CLI, signed alert webhook (HMAC, ±5 min window, per-source rate limit), on-call action, chat action, panic key (offline, interactive sessions only); authenticated, idempotent, journaled before the stop resolves; journal failure fails closed | `stop/triggers` | spoofed and replayed triggers rejected with `trigger.rejected` | #426 | J6 | IN-73 |
| 10.8 | Self-tamper triggers | Store unreachable or truncated, hook or harness-config hash changed, lineage chain broken → `quarantine` with `tamper_*` reason | `stop/triggers` | each tamper fixture raises the stop | #427 | J6 | IN-74 |
| 10.9 | Remote listener limits | Localhost by default, opt-in, authenticated, rate-limited, `max_scope: agent`; listener failure never affects local stops | `stop/triggers` | remote trigger cannot raise `--all` | #428 | — | IN-75 |
| 10.10 | Stop journal | Append-only, hash-chained journal of raise, execute, complete, lift, resume; journal-first ordering; `agentgovern journal show \| verify` | `stop/journal` | seeded journal edit detected | #429 | — | RE-73, RE-1 |
| 10.11 | Stop demos | Four demos in ≤ 3 min each by a non-author: production-mutating agent, hostile harness, identity problem (static key unrevocable), panic key | `examples/demos` | recorded runs (G33) | #430 | J6 | EN-75 |
| 10.12 | Never paywalled | Every stop mode, scope, receipt, verification, rehearsal and trigger in the open package; licence check in CI | CI check | no stop capability behind a flag or extra | #431 | — | EN-77 |
| 10.13 | Egress proxy | Local forward proxy filtering `CONNECT` and plain HTTP by host from policy, manifest or lock; never terminates TLS; injected via `HTTPS_PROXY`/`HTTP_PROXY` for `agentgovern run`; direct sockets caught by sandbox or firewall layers or named uncovered | `enforce/egress` | 0 requests to non-allowed hosts succeed through the proxy (G37) | #432 | J31 | EN-90 |
| 10.14 | Egress refusals | Denied host returns a clear refusal and a `denied` event naming host and rule; no bodies recorded | `enforce/egress` | event schema validated; no body bytes stored | #433 | J31 | EN-91 |
| 10.15 | Proxy as network cut | `quarantine` cuts proxied traffic when no sandbox exists, on every platform; receipt reports a confirmed cut for proxied traffic | `stop/executors` | quarantine fixture confirmed on macOS and Linux | #434 | J31 | EN-92 |
| 10.16 | Response rules | Deterministic signal → action rules (pause, quarantine, revoke, notify, open case; kill only with opt-in); reviewed like policy; firing recorded with rule id; optional approval before acting; `agentgovern rules list \| test` | `enforce/rules` | each rule fires on its fixture and stays silent on benign data (G39) | #435 | J33 | EN-93, EN-94 |
| 10.17 | Pre-action snapshots | Snapshot files before a policy-marked destructive local operation; `agentgovern snapshots list`, `agentgovern restore <id>`; size-capped, retained like evidence, redacted in exports | `enforce/snapshots` | restore byte-identical for every fixture (G38) | #436 | J32 | EN-95 |
| 10.18 | Snapshot honesty | Never claims to undo remote side effects; compensation list unchanged | docs + schema | claims lint rejects "undo" wording | #437 | J32 | EN-96 |
| 10.19 | Canary files | `agentgovern canary plant \| list \| remove`: fake `.env`, cloud credential file, SSH key; read or value appearance → high-severity signal; values never authenticate | `enforce/canary` | every canary touch raises a signal (G39) | #438 | J33 | EN-97 |
| 10.T | Tests | Receipts, snapshots, prove, readout, compensation, CLI output, triggers and tamper, listeners, journal, demos, paywall check, egress, rules, file snapshots, canaries | tests | all new paths covered | #439 | — | — |
| 10.C | Coverage gate | Coverage ≥ 95% on M10 modules | report | ≥ 95% | #440 | — | — |
| 10.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #441 | — | — |
| 10.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #442 | — | — |
| 10.D | Docs | Receipt and evidence formats, `prove`, triggers, egress, response rules, snapshots, canaries; traceability rows | docs | docs updated + linked here | #443 | — | — |
| 10.CI | Commit & push | On `main` | git | pushed | — | — | — |
| 10.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] Every receipt verifies offline with `prove`; a transplanted receipt is caught
- [ ] Egress, response rules, snapshots and canaries meet G37–G39; the four demos run (G33)

**Docs (10.D, planned):** `docs/design/stop-proof.md` · `docs/reference/receipt.md` · `docs/reference/evidence-snapshot.md` · `docs/reference/triggers.md` · `docs/guides/egress.md` · `docs/reference/response-rules.md`

---

## Milestone M11 — Record: redaction, retention, export & evidence

**Goal:** the record is private by construction, kept and erased honestly, exported to standard backends without leaking content, and handed to a third party as a bundle that verifies offline with three separate verdicts.

**Journeys:** J10, J18, J20 · **PRDs:** [05](../../prd/05-features.md) §5.4–5.7, [21](../../prd/21-retention-holds-erasure.md), [22](../../prd/22-evidence-completeness.md), [24](../../prd/24-schemas-release-supply-chain.md) · **Decisions:** D-12, D-38, D-39

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 11.D0 | **Design docs first** | Privacy modes and double gates, self-test and egress gate, retention engine, holds and erasure, OTel mapping, health snapshot, bundle layout, standalone verifier, attestation record | `docs/design/record.md` | reviewed before code | #444 | — | RE-41 |
| 11.1 | Privacy modes | `metadata-only` (default), `truncated`, `hashed`, `full`; prompts and responses stored only with mode and capture both enabled; secrets masked in every mode | `redact.py` | mode matrix property-tested | #445 | — | RE-41 |
| 11.2 | `verify-privacy` | Secret corpus through the current config; scan store and spool; kinds and locations, never values | CLI | seeded leak found and located | #446 | — | RE-43 |
| 11.3 | Redaction self-test gate | Every egress blocked until the self-test passes; runs at start; a config change disabling redaction or enabling export without a pass is rejected | `redact.py` | export refused with failing self-test | #447 | — | RE-44 |
| 11.4 | Retention engine | Time and size caps per class (D-38); tombstone, never delete; atomic and locked; full store fails closed | `record/retention` | concurrent-append fixture loses nothing | #448 | J18 | RE-50 |
| 11.5 | Purge | `agentgovern purge <session> --reason … --yes` tombstones the session and linked ids and writes a purge marker | CLI | `verify` stays green and lists tombstones | #449 | J18 | RE-51 |
| 11.6 | Legal holds | `agentgovern hold add \| list \| release`; held records skip retention; purge refuses unless overridden with a reason shown on every bundle front page | CLI | held record survives retention, purge and index rebuild | #450 | J18 | RE-52 |
| 11.7 | Erasure | Content removed, hashes kept as commitments; erasure recorded; distinguishable from tampering | `record/retention` | erasure fixture verifies; tamper fixture fails | #451 | J18 | RE-53 |
| 11.8 | OTel export | GenAI spans (`create_agent`, `invoke_agent`, `invoke_workflow`, `plan`, `execute_tool`) with `gen_ai.*` and `agentgovern.*` attributes linked to ledger seq; semconv pinned; drift job; `opentelemetry-api` only | `record/telemetry` | spans load into two reference backends unmodified | #452 | — | RE-60 |
| 11.9 | OTLP export | Opt-in HTTP and gRPC, at-least-once from a persisted watermark, failure never loses local records | `record/export` | endpoint-down fixture loses nothing and resumes | #453 | — | RE-61 |
| 11.10 | Content-safe export | `metadata-only` never exports content; mapping property-tested | `record/export` | property test across modes | #454 | — | RE-62 |
| 11.11 | Health endpoint | `GET 127.0.0.1:9100/healthz` with `recording \| degraded \| stopped` and reason; daemon, store, export, redaction, hook status; counts only; port conflict never stops recording | `service/health` | `recording` only with intact chain and firing hooks | #455 | — | RE-66 |
| 11.12 | Evidence bundle | `agentgovern evidence <session> [--out]`: manifest with hashes, records, chain segment, verdicts, notes, deterministic summary, schemas, forensic-soundness statement | CLI | bundle fixture verifies offline | #456 | J10 | RE-70 |
| 11.13 | Three verdicts | Intact, complete and leak-free reported separately; gaps, tombstones and purges on the front page | bundle | collapsed verdict is a test failure | #457 | J10 | RE-71 |
| 11.14 | `evidence verify` + standalone verifier | Offline verify with no store; stdlib-only zipapp and a short reference implementation; both pass the conformance vectors; unknown format rejected | verifier | third party verifies on another machine (J20) | #458 | J20 | RE-72 |
| 11.15 | Decision evidence | Action, matched rule, policy version and hash, event ref; re-evaluated offline against the pinned policy | CLI | re-evaluation gives the recorded outcome | #459 | — | RE-76 |
| 11.16 | Recorder attestation | Session-start attestation (effective hooks, config digests, managed-policy status); `attestation:absent` otherwise | `record/` | stripped-hooks fixture shows absent | #460 | J19 | RE-79 |
| 11.T | Tests | Privacy matrix, verify-privacy, self-test gate, retention, purge, holds, erasure, OTel, OTLP resume, content-safe export, health, bundles, verdicts, verifiers, decision evidence, attestation | tests | all new paths covered | #461 | — | — |
| 11.C | Coverage gate | Coverage ≥ 95% on M11 modules | report | ≥ 95% | #462 | — | — |
| 11.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #463 | — | — |
| 11.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #464 | — | — |
| 11.D | Docs | Privacy guide, retention and holds, export, health, evidence bundle format, verifier guide; traceability rows | docs | docs updated + linked here | #465 | — | — |
| 11.CI | Commit & push | On `main` | git | pushed | — | — | — |
| 11.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] No egress happens without a passing self-test; zero secrets in any export (G14)
- [ ] Bundles verify offline with the standalone verifier; three verdicts never collapse (G13)

**Docs (11.D, planned):** `docs/design/record.md` · `docs/guides/privacy.md` · `docs/reference/retention.md` · `docs/reference/export.md` · `docs/reference/evidence-bundle.md` · `docs/guides/verify-offline.md`

---

Part 6 green ⇒ every stop is provable and the record is private and verifiable; proceed to [Part 7 (M12–M13)](wbs-v0.1.0-part7-investigate-attack.md).
