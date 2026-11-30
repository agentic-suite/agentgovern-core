# WBS 0.1.0 — Part 3: Decision Controls & Supply Chain (M4–M5)

**BLUF:** **M4** adds the controls that make decisions usable: explanations a reader can act on, shadow mode, task manifests approved once, signed policy, safe-variant rewriting, fleet budgets and the reference demo agent. **M5** controls what the agent connects to and loads: the local MCP proxy that evaluates every `tools/call`, tool-description scanning and surface snapshots, the `agentgovern.lock` supply-chain lockfile with drift as a decision input, and harness integrity at enrollment.

> **Standard exit criteria + closure apply to every milestone** — see the [index](wbs-v0.1.0-index.md): **`.D0`** first, then implement one ticket at a time (test first), then **`.T` · `.C` ≥ 95% · `.L` · `.CR` · `.D` · `.CI` (push to `main`) · `.W`**.

---

## Milestone M4 — Decide: manifests, explanations, rollout & controls

**Goal:** every deny is explainable and actionable; teams can run in shadow before enforcing; a human approves a task plan once instead of every step, without widening policy; policy, rosters and stop config load only when signed; destructive commands are offered in their safe form first; one budget can cap a whole team; and a reference demo agent exercises every outcome.

**Journeys:** J2, J13, J29 · **PRDs:** [05](../../prd/05-features.md) §2.5–2.7, [10](../../prd/10-decisions.md), [14](../../prd/14-data-model.md) §9b · **Decisions:** D-26, D-30, D-31

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 4.D0 | **Design docs first** | Explanation templates and factor model, shadow semantics, manifest lifecycle and matching, manifest-as-grant binding, policy signing format and verification order, safe-variant catalogue, fleet counter storage | `docs/design/decision-controls.md` | reviewed before code | #281 | — | DE-50 |
| 4.1 | `agentgovern explain` | Full breakdown: outcome, reason code, criticality, one templated sentence, factors, matched rule, `suggested_change`, policy version and hash | CLI | every deny names a rule; a deny with no matched rule is a test failure | #282 | J2 | DE-50 |
| 4.2 | Actionability test | CI test: given only the explanation and the action, a reader (fixture oracle) names the one change that flips the outcome | test | 100% of deny fixtures pass (G5) | #283 | J2 | DE-50 |
| 4.3 | Shadow mode | Decision recorded, caller sees `allow`; `agentgovern audit query --shadow`; calibration report of false-block and miss rates | `decide/shadow` | shadow-to-enforce delta is one filter; no agent code change to flip | #284 | J13 | DE-52 |
| 4.4 | Reference demo agent | Demo agent with fs, shell, http, db and git tools that exercises all six outcomes; used in quickstart, docs and tests | `examples/demo-agent` | each outcome reproducible on a clean machine | #285 | J1 | DE-65 |
| 4.5 | Task manifest model | `agentgovern.manifest.v1` (goal, tools, paths, hosts, data classes, budget, expiry); `agentgovern manifest submit \| show \| revoke` | `decide/manifest` | schema round-trip; invalid manifest rejected naming the field | #286 | J29 | DE-80 |
| 4.6 | Manifest approval | Submission raises one approval request through the approval stage (M6); approval yields a scoped, expiring grant bound to the run | `decide/manifest` | unapproved manifest grants nothing | #287 | J29 | DE-80 |
| 4.7 | Manifest matching | Actions inside the manifest allowed without asks, except the human-gate class; actions outside ask naming the manifest line | `decide/manifest` | out-of-manifest fixture asks with the right line; gate class still asks (G35) | #288 | J29 | DE-81 |
| 4.8 | Narrow-only + expiry | Manifest intersects policy, never widens it; expires with run or duration; revocable at once | `decide/manifest` | widening fixture has no effect; revoke takes effect on the next decision | #289 | J29 | DE-82 |
| 4.9 | Manifest usage report | `authorization.source=manifest` and manifest id per action; `agentgovern report manifests` shows declared versus used scope | report | over-broad manifest visible in the report | #290 | J29 | DE-83 |
| 4.10 | Manifest templates | Templates per task type ("fix a failing test", "upgrade a dependency") shipped with presets | templates | each template validates and passes its golden set | #291 | J29 | DE-84 |
| 4.11 | Signed policy | Policy files, rosters, stop and trigger config load only with the required distinct reviewer signatures (default 2 for production postures); `agentgovern policy sign \| verify`; last good version stays on failure | `decide/signing` | unsigned or under-signed change never loads (G40) | #292 | — | DE-85 |
| 4.12 | Safe-variant rewriting | Catalogue of destructive commands and their safe forms (`terraform plan`, `--dry-run`, staging targets); offered as default alternative on `ask` or applied as a recorded rewrite the agent is told about | `decide/safe` | rewrite recorded with both forms; agent receives the notice | #293 | — | DE-86 |
| 4.13 | Fleet budgets | One cap on spend, requests or calls across a team's agents per day or month; counters fail closed | `decide/budget` | fleet counter outage denies, never allows | #294 | J14 | DE-87 |
| 4.14 | Permitted alternatives | `permitted_alternatives[]` each evaluated true before return; agent-facing text is a curated template | `decide/` | every returned alternative re-evaluates to allow | #295 | — | DE-3 |
| 4.T | Tests | Explain, actionability, shadow, demo agent, manifests (model, approval, matching, narrowing, expiry, report, templates), signing, safe variants, fleet budgets, alternatives | tests | all new paths covered | #296 | — | — |
| 4.C | Coverage gate | Coverage ≥ 95% on M4 modules | report | ≥ 95% | #297 | — | — |
| 4.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #298 | — | — |
| 4.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #299 | — | — |
| 4.D | Docs | Explain reference, shadow guide, manifest guide and templates, policy signing, safe variants, fleet budgets; traceability rows | docs | docs updated + linked here | #300 | — | — |
| 4.CI | Commit & push | On `main` | git | pushed | — | — | — |
| 4.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] Actionability test passes for every deny (G5); shadow mode flips to enforce with no code change
- [ ] Manifests never widen policy and the human-gate class still asks inside them (G35)
- [ ] Unsigned policy never loads (G40)

**Docs (4.D, planned):** `docs/design/decision-controls.md` · `docs/reference/explain.md` · `docs/guides/shadow-mode.md` · `docs/guides/task-manifests.md` · `docs/reference/policy-signing.md`

---

## Milestone M5 — MCP proxy, lockfile & harness integrity

**Goal:** agentgovern sits on the agent's MCP connections, evaluates every call before it leaves, scans tool descriptions on connect, and snapshots each server's surface. `agentgovern.lock` pins every MCP server, tool description, skill, plugin, hook and instruction file by digest, and drift becomes a decision input before the agent uses the changed thing. Harness and agent binaries are hashed and signature-checked at enrollment.

**Journeys:** J30 · **PRDs:** [05](../../prd/05-features.md) §1.4, §1.9, [25](../../prd/25-threat-model.md) · **Decisions:** D-27

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 5.D0 | **Design docs first** | Proxy architecture (stdio and Streamable HTTP), consent-first install and byte-for-byte restore, description scanner rules, surface snapshot format, lockfile format and drift semantics, harness hashing and signature checks per OS | `docs/design/mcp-and-lock.md` | reviewed before code | #301 | — | IN-40 |
| 5.1 | MCP proxy | `agentgovern init --mcp-proxy` re-points the harness's MCP servers at a local proxy; every `tools/call` evaluated before forwarding; both directions recorded with server attribution and the same redaction; OAuth flows untouched | `intake/mcp_proxy` | denied call never reaches the server; uninstall restores config byte for byte | #302 | — | IN-40 |
| 5.2 | Description scanning | On connect, scan tool descriptions for poisoning, shadowing and lookalike names; verdict is a decision input; unknown servers denied by default (allow-list pack, M3) | scanner | poisoned-description fixtures flagged; unknown server denied | #303 | — | IN-42 |
| 5.3 | Surface snapshots | One `mcp-surface` record per server and session with tool set and digest; change emits `tool-surface-changed` with added, removed and both digests; a description changed after approval is a new surface | `intake/mcp_proxy` | rug-pull fixture emits the event before the changed tool runs | #304 | J30 | IN-43 |
| 5.4 | `agentgovern lock` | Writes `agentgovern.lock` pinning MCP servers (command, version, surface digest), skills, plugins, hooks and instruction files (`AGENTS.md`, `CLAUDE.md`, rules) by content digest | `lock.py` | lock is deterministic for the same inputs | #305 | J30 | IN-90 |
| 5.5 | Drift at load | At session start and every load, compare with the lock; drift → `ask` (default) or `deny` (`strict`) with the diff on the card; `lock_drift` reason code | `lock.py` | every drift class caught before use (G36) | #306 | J30 | IN-91 |
| 5.6 | `agentgovern lock --update` + `lock verify` | Shows the diff, needs a reviewed commit, writes `config-changed`; `lock verify` exits 0 or 3 | CLI | unreviewed update refused; exit codes match PRD 19 | #307 | J30 | IN-92 |
| 5.7 | Harness integrity | Hash agent and harness executables at enrollment and check code signatures where the OS offers them; unknown or modified harness flagged; optionally required to match the lock | `lock.py` | modified-binary fixture flagged | #308 | — | IN-93 |
| 5.8 | Lock in `doctor` | `doctor` reports lock status, drift and unpinned items | `doctor` | drift fixture reported with the fix | #309 | — | X-3 |
| 5.T | Tests | Proxy deny and record, restore, scanner, snapshots, rug-pull, lock determinism, drift classes, update review, harness integrity | tests | all new paths covered | #310 | — | — |
| 5.C | Coverage gate | Coverage ≥ 95% on M5 modules | report | ≥ 95% | #311 | — | — |
| 5.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #312 | — | — |
| 5.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #313 | — | — |
| 5.D | Docs | MCP proxy guide, lockfile reference, drift handling, harness integrity; traceability rows | docs | docs updated + linked here | #314 | — | — |
| 5.CI | Commit & push | On `main` | git | pushed | — | — | — |
| 5.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] Every MCP call is evaluated before it leaves; uninstall restores config byte for byte
- [ ] A changed tool description never runs silently; every drift class is caught before use (G36)

**Docs (5.D, planned):** `docs/design/mcp-and-lock.md` · `docs/guides/mcp-proxy.md` · `docs/reference/lockfile.md` · `docs/reference/harness-integrity.md`

---

Part 3 green ⇒ decisions are explainable and controlled, and the supply chain is pinned; proceed to [Part 4 (M6–M7)](wbs-v0.1.0-part4-approve.md).
