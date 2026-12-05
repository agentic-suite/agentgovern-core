# PRD 05 — Features

> **BLUF:** this is the requirements document for agentgovern 0.1.x: **0.1.0** (2026-12-15, govern a LangGraph agent and Claude Code locally) and the intermediate release **0.1.1** (the builder MVP: ship a governed agent in one container). Everything else planned after 0.1.x is in the roadmap, [PRD 09 §8](09-roadmap.md#8-requirements-after-010). It is ordered by the flow every agent action takes ([PRD 02](02-architecture.md)): **intake → decide → approve → enforce → record**, then **investigate & report** and **attack testing**, which read and exercise that same flow. Cross-cutting rules (config, errors, redaction, identity, performance) are in §8 and in their own PRDs.
>
> **Priority:** every requirement here is **must** for the release it names, except BX-14 (**should**). Should and could items live in [PRD 09 §8](09-roadmap.md#8-requirements-after-010).
>
> **Release:** every row names the release that ships it: `0.1.0`, `0.1.1`, or `0.2.0` for a must moved out of 0.1.x (it keeps its id and stays here; [PRD 09 §4](09-roadmap.md#moved-from-01x) lists them). A row with two releases ships in parts, as its text says. **†** marks a release inferred from what the row is needed for, not taken from a feature note; reviewed and confirmed by the owner ([PRD 10](10-decisions.md) D-70). The builder path is §9. Numbers are **targets** until a results file measures them ([PRD 18](18-standards-and-claims.md)). Items marked **(new)** are additions made while writing this PRD; review them first.

## 0. Rules that apply to every section

- **R-1 Fail closed.** Every error in intake, decide, approve or enforce ends in deny or stop. No path from any failure leads to allow. The fail-closed contract is a CI test over a fuzzed fault matrix.
- **R-2 Honest unknown.** What the product could not observe is `unknown` with a reason, never inferred and never defaulted to something safe-looking.
- **R-3 Deterministic trust path.** No model takes part in normalizing, deciding, approving, redacting, hashing, verifying or computing facts. Model output is explanation only, labelled AI-generated, citing record ids.
- **R-4 Local first.** Every must requirement works on one machine, offline, with no account. Every egress path is opt-in and gated on the redaction self-test.
- **R-5 Untrusted input.** Everything the agent, a tool or a foreign log supplies is untrusted: never executed, never passed to a shell, rendered as escaped plain text with caps.
- **R-6 Confirmations, not requests.** Enforcement reports `confirmed`, `requested`, `unsupported` or `failed` per target. `requested` is never shown as done.
- **R-7 One of each.** One Action, one Decision, one ledger, one redactor, one config, one exit-code table. A second copy is a defect.

---

## 1. Intake

How agent actions, approval requests, stop triggers and foreign records get into the product. Every input becomes one canonical **Action** with one **RunContext** and is redacted before anything is written.

### 1.1 Canonical action

| ID | Requirement | Priority | Release |
|---|---|---|---|
| IN-1 | Every input (hook payload, MCP `tools/call`, framework tool node, SDK call, HTTP request, shell dispatcher string) becomes one Action `(principal, action, resource, context)` with an `args_digest` over the unredacted canonical arguments. The normalizer and the evaluator share one Action type, so they cannot disagree about what the action is. | must | 0.1.0 |
| IN-2 | Tool names are normalized before matching (case, whitespace, Unicode confusables). An unknown normalized name is denied. | must | 0.1.0 † |
| IN-3 | Coarse dispatcher input (`bash: "git push --force"`) is parsed into a canonical domain and verb and evaluated against the same policy. | must | 0.1.0 † |
| IN-4 | Canonical vocabulary of domains and verbs with a baseline risk each (fs, shell, http, db, git, email, cloud, secrets, iam, payment, approval, search, notify, tool). The `tool` domain is for a builder-declared tool with no more specific canonical action: its verbs are the five declared action classes (`read`, `write`, `external_send`, `irreversible`, `money`). A rule written for `db.drop` covers every database tool. Organizations can override risk levels. | must | 0.1.0 † |
| IN-5 | MCP server attribution from names such as `mcp__<server>__<tool>`, parsed defensively; the raw name is kept when ambiguous. | must | 0.1.0 † |
| IN-6 | Every record carries a `producer` `{kind: hook \| sdk \| proxy \| ingest \| import \| event \| runner \| demo, name, version}`. Unknown kinds are rejected. | must | 0.1.0 † |
| IN-7 | Per-record limits on size, field size, nesting depth and line length. An over-limit record is truncated with a visible marker `{field, original_bytes, rule}` and still recorded. | must | 0.1.0 † |
| IN-8 | Idempotent intake: a re-delivered frame keyed by `(session_id, span_id, step_type)` appends nothing; the dedup window survives restart. | must | 0.1.0 † |
| IN-9 | **One agent registry.** Every agent gets one `agent_id` the first time any path sees it (hook, SDK, `agentgovern run`, MCP proxy, credential session): from an explicit name in config or the SDK, else derived deterministically from harness, project and executable. The registry holds class, probation status, enrolled runs, credential sessions and approval history; decide, approve, enforce and record all read the same entry. **(new)** | must | 0.1.0 (hook, SDK) · 0.1.1 (`agentgovern run`, MCP proxy, credential sessions) |
| IN-9a | **One session model.** A harness session, an approval's session, a credential session and a stop's scope all use the same `session_id` and `run_id` from RunContext; a credential session is opened by the first issuance in that run and closed when the run ends, so revoking a session, stopping a run and exporting a session refer to the same thing. **(new)** | must | 0.1.0 (harness and approval sessions) · 0.1.1 (credential sessions, stop scope) |

### 1.2 Harness hooks

| ID | Requirement | Priority | Release |
|---|---|---|---|
| IN-10 | Claude Code adapter over its hooks (`PreToolUse`, `PostToolUse` and the lifecycle events): pre and post tool use, failures, denials, prompts, session start and end, subagents, compaction, permission prompts. | must | 0.1.0 |
| IN-11 | Codex CLI adapter over its documented config, approval and sandbox surfaces plus its session rollout logs (including compressed `.jsonl.zst`, deduplicated repeats, and a `crashed/inferred` end state for dangling sessions). | must | 0.2.0 |
| IN-12 | A hook in **guard mode** waits for the decision and returns the harness-native answer. A hook in **record mode** returns at once and never answers a blocking event. Enforcement is off by default; one explicit switch (`agentgovern init --enforce`) turns it on. | must | 0.1.0 † |
| IN-12a | Per harness, the compatibility table states which events can be **guarded** (the hook can block and return a decision) and which can only be **recorded**. Where a harness can only record an event, the decision is still made and recorded, enforcement falls to the layers below (MCP proxy, credentials, stop), and the decision record says `enforced_by: <layer>`, or `none` when no layer enforced it. A decision that could not be enforced is never shown as enforced. **(new)** | must | 0.1.0 |
| IN-12b | Guard-mode hooks have a latency budget inside the decision budget (DE-8); if the daemon does not answer within it, the hook denies with `engine_unavailable`. | must | 0.1.0 † |
| IN-13 | Hooks need no change to the agent's code. A hook that fails or errors writes a `hook-error` record; it is never silently dropped. In guard mode a hook error is a deny. | must | 0.1.0 † |
| IN-14 | When the daemon is unreachable, the hook appends to a size-bounded, owner-only spool, drained in order on restart with original timestamps and a `recovered` mark. A full spool drops the oldest frame with a visible marker. In guard mode an unreachable daemon is a deny. | must | 0.1.0 † |
| IN-15 | Session start and end records with distinct end reasons (`completed`, `interrupted-by-user`, `errored`, `abandoned`, `unknown`). A missing start is not synthesized. Resumed and forked sessions link to their parent. | must | 0.1.0 † |
| IN-16 | Subagent records carry the subagent's identity; subagents share the session's trace id. | must | 0.1.0 † |
| IN-17 | Token usage and model per turn, read from an allow-list of transcript fields only; a canary test proves no transcript content reaches a record. | must | 0.1.0 † |

### 1.3 SDK and framework adapters

| ID | Requirement | Priority | Release |
|---|---|---|---|
| IN-30 | Python library: `agentgovern.evaluate(...)`, `agentgovern.ask(...)`, `agentgovern.stop(...)`, a `trace_agent` decorator and span helpers for plan, tool, retrieval, memory and approval steps. Async first with sync wrappers. Results are typed with reason codes, errors are typed exceptions with the same codes, and no call returns a secret. The calls are stable within 0.1.x, and every adapter is built only on this public API. `lease` (BX-9) and model-call recording (BX-7) join in 0.1.1. | must | 0.1.0 (`evaluate`, `ask`, `trace_agent`, span helpers) · 0.1.1 (`stop`) |
| IN-31 | LangGraph adapter: guard a tool node; map `interrupt()` to an approval request and `Command(resume=…)` to its answer; a process that dies while waiting resumes by request id with the recorded outcome and never re-executes the tool. | must | 0.1.0 |
| IN-32 | Adapters for the OpenAI Agents SDK and PydanticAI. | must | 0.1.1 |
| IN-35 | Security-relevant records (denials, secrets, errors, approvals, stops) are never sampled. Ordinary steps may be ratio-sampled from a hash of the session id; sampling is visible to `coverage`. | must | 0.1.0 † |
| IN-36 | A versioned adapter contract: each adapter declares capabilities, known gaps and a tested harness or framework version range. Adapters register through entry points and are validated at load; an unknown adapter is a config error. | must | 0.1.0 † |

### 1.4 MCP connections

| ID | Requirement | Priority | Release |
|---|---|---|---|
| IN-40 | `agentgovern init --mcp-proxy` points the harness's MCP servers at a local proxy that evaluates every `tools/call` before it leaves and records both directions with server attribution. Uninstall restores the harness config byte for byte. | must | 0.1.1 |
| IN-42 | On connect, tool descriptions are scanned for poisoning, shadowing and lookalike names; the verdict is an input to the decision. Unknown servers are denied by default (allow-list). | must | 0.1.1 |
| IN-43 | Tool-surface snapshots per server and session; a change emits `tool-surface-changed` with added, removed and both digests. A tool whose description changes after approval is a new surface. | must | 0.1.1 |

### 1.5 Ingest and import

| ID | Requirement | Priority | Release |
|---|---|---|---|
| IN-52 | `agentgovern event emit`: deliver a validated security event into the record, chained with its session. An invalid event is rejected naming the field and moved to the rejects store. | must | 0.1.1 |

### 1.6 Approval requests from outside

| ID | Requirement | Priority | Release |
|---|---|---|---|
| IN-60 | Any system that can pause for a human can raise an approval request: an `ask` decision inside the product, `agentgovern ask --exec "<cmd>"` (guards one exact command), `agentgovern ask --file req.json`, loopback HTTP `POST /v1/requests`, or a spool directory where even loopback HTTP is not allowed. | must | 0.1.0 (`ask` decisions in the product) · 0.1.1 † |
| IN-61 | Request contract: `action_identity`, tool, action, arguments (redacted at intake), agent, session, environment, data class, class, reason code, policy reference, criticality, `expires_at`, `requested_by`, blast radius, session tail, alternatives, traceparent. A request without `action_identity` or `expires_at` is rejected. | must | 0.1.0 † |
| IN-62 | Trusted fields (reason code, policy reference, criticality, class, environment, data class) are trusted only when set by the product's own decision stage or a signed producer; otherwise they render "unverified". A producer cannot declare itself trusted. | must | 0.1.0 |
| IN-63 | Idempotent: the same `action_identity` and session inside the dedup window return the same request id with no new notification. | must | 0.1.0 † |
| IN-64 | Malformed or oversized requests (default 256 KiB) are rejected with a diagnostic naming the field; nothing partial is stored. | must | 0.1.0 † |
| IN-65 | A request whose class routes to no enabled channel is a config error, rejected at intake. A configured channel that is down still accepts the request; the deadline still applies. | must | 0.1.0 † |

### 1.7 Stop triggers and enrollment

| ID | Requirement | Priority | Release |
|---|---|---|---|
| IN-70 | `agentgovern run -- <cmd>` launches an agent under a supervisor that owns its process group (macOS) or cgroup (Linux) and records the root of its lineage. `agentgovern attach --pid` enrolls a running agent best-effort, marked `lineage_verified: false` until a full walk succeeds. | must | 0.1.1 |
| IN-71 | Every spawn records a parent → child edge (run, process, MCP server, delegated agent; grants attach to a member). Process observation beats adapter beats hook when sources disagree; an edge from any source enters the graph. Orphans are listed, never guessed. | must | 0.1.1 |
| IN-72 | Lineage edges are append-only and hash-chained; the head is checkpointed so a deleted newest record or rebuilt segment is detectable. | must | 0.1.1 |
| IN-73 | Stop triggers: CLI, signed alert webhook (HMAC, ±5 min replay window, per-source rate limit), on-call tool action, chat action, and a keyboard panic key that needs no network. Each is authenticated, idempotent and journaled before the stop resolves; a trigger that cannot journal fails closed. | must | 0.1.1 |
| IN-74 | Self-tamper triggers: stop store unreachable or truncated, hook or harness config hash changed under an enrolled run, lineage chain broken. Default `quarantine`. | must | 0.1.1 |
| IN-75 | Remote trigger listeners bind to localhost by default, are opt-in, and are capped at `max_scope: agent`. A listener failure never affects local stops. | must | 0.1.1 |
| IN-76 | Credential inventory is declared at enrollment (`--grant`). The product does not guess env-held keys; an undeclared inventory is `unsupported`, never a pass. | must | 0.1.1 |
| IN-77 | Processes found only by the `AGENTGOVERN_RUN_ID` environment marker are cut if they belong to the same user and are no older than the run; the receipt says how each process was found. | must | 0.1.1 |

### 1.8 Compatibility table

| ID | Requirement | Priority | Release |
|---|---|---|---|
| IN-80 | Every release publishes a generated table: harness or framework × stage (guard, record, approve, credential, stop) × version, each cell `live-verified`, `fixture-verified`, `log-read`, `documented` or `not supported` with a reason. A `live-verified` cell needs a run record; an unlabelled cell fails the build. | must | 0.1.0 † |
| IN-81 | Claude Code is not run live in 0.1.0 (owner decision, 2026-12-03). Its cells in the compatibility table are at best `fixture-verified`, never `live-verified`: the adapter passes the conformance runner on a corpus captured once from a real session. The generator rejects a run record that claims live evidence for Claude Code. The LangGraph adapter is `live-verified` from CI run records. Codex CLI (IN-11) is live-verified in 0.2.0. | must | 0.1.0 · 0.1.1 |
| IN-82 | A shared conformance runner: every adapter, reader and ingest path registers with it; a deliberately broken sample adapter must fail it. It is a blocking CI gate. | must | 0.1.0 † |
| IN-83 | A versioned, scrubbed golden corpus of real-shaped harness payloads with a replay runner, so an adapter is verified without the harness installed. A scheduled drift check opens an issue when shapes change. | must | 0.1.0 † |

### 1.9 Supply-chain lockfile **(new)**

| ID | Requirement | Priority | Release |
|---|---|---|---|
| IN-90 | `agentgovern.lock` pins, by content digest, every MCP server (command, version, tool-surface digest), skill, plugin, hook and instruction file (`AGENTS.md`, `CLAUDE.md`, rules files) a project's agents load. `agentgovern lock` writes it; it is committed and reviewed like code. | must | 0.1.1 |
| IN-91 | At session start and on every load, agentgovern compares what is loaded with the lock. Drift (a changed digest, a new server, a tool description changed after approval) is a decision input: by default `ask` for the session to continue, `deny` for loads in `strict` posture, with the diff shown on the card. | must | 0.1.1 |
| IN-92 | `agentgovern lock --update` shows the diff (added, removed, changed digests, tool descriptions) and needs a reviewed commit; an update is a `config-changed` event. | must | 0.1.1 |
| IN-93 | Harness integrity at enrollment: the agent and harness executable are hashed (and their code signature checked where the OS offers it) when a run is enrolled; an unknown or modified harness is flagged and can be required to match the lock. | must | 0.2.0 |

---

## 2. Decide

One deterministic function: `(principal, action, resource, context) → Decision`. It answers "may this agent do this, with these arguments, in this context, now?"

### 2.1 Outcomes and contract

| ID | Requirement | Priority | Release |
|---|---|---|---|
| DE-1 | Six outcomes: `allow`, `deny`, `ask`, `rate_limit`, `redact` (allow, but scrub secrets and personal data from the output) and `stop` (the run's scope is stopped). | must | 0.1.0 |
| DE-2 | Combination when several rules apply: `stop` > `deny` > `ask` > `rate_limit` > `redact` > `allow`. | must | 0.1.0 |
| DE-3 | Decision fields: outcome, reason code, criticality, one-sentence explanation, factors `{dimension, value, contribution}`, matched rule, policy version and hash, `budget_state`, `retry_after` (rate limit), `ask_id` (ask), redactions, `permitted_alternatives[]`, `suggested_change`. | must | 0.1.0 |
| DE-4 | Determinism: the same input, policy and session state give the same decision. No model, no randomness, no network in the decision path. A test re-runs decisions and requires identical output unless a pin changed. | must | 0.1.0 † |
| DE-5 | The engine evaluates the proposed action, never the prompt, so the model cannot argue its way past a rule. | must | 0.1.0 |
| DE-6 | Stop state is checked first, by scope, from a local read with a cache of seconds, never minutes. | must | 0.1.1 † (stop state first exists with the stop ladder) |
| DE-7 | Fail closed: engine error, malformed policy, unknown action, evaluation timeout or unreachable session store → deny with a distinct reason code (`engine_unavailable`, `policy_unavailable`, `unknown_action`, `evaluation_timeout`, `session_store_unavailable`). Configurable to `ask`, never to `allow`. | must | 0.1.0 † |
| DE-8 | Latency: p99 under 100 ms per decision inline, local and warm; p50, p95 and p99 published per release from CI. | must | 0.1.0 † |

### 2.2 Policy

| ID | Requirement | Priority | Release |
|---|---|---|---|
| DE-10 | Policies are written in Cedar: `permit` and `forbid` with annotations (`@id`, `@reason_code`, `@criticality`, tags) and advice (`human_gate = "required"`). No custom policy language. | must | 0.1.0 |
| DE-11 | Policy is a versioned, reviewable file set loaded from `AGENTGOVERN_POLICY_PATH`, else from the store's `policy/` directory, outside what the agent can write ([PRD 06](06-security-baseline.md)); with no policy files the `[policy] posture` preset applies. A malformed policy refuses to load and `agentgovern check` reports line and column; meanwhile every call is denied. | must | 0.1.0 † |
| DE-12 | Every decision records `policy_version` and `policy_hash`. An unreviewed policy change is flagged as an event. | must | 0.1.0 † |
| DE-13 | Context dimensions: tool category, action class, environment, data class, agent class, session state. The same call scores differently across environments and data classes. | must | 0.1.0 |
| DE-14 | Mandatory human-gate class: irreversible actions (destructive shell, production infrastructure, external sends) default to `ask`; changing that default is an explicit, logged policy change. | must | 0.1.0 |
| DE-15 | Posture presets `strict`, `balanced`, `permissive` from `agentgovern init --posture`; the scaffold is a commented, filled-in policy, never a blank page. | must | 0.1.0 † |
| DE-16 | `agentgovern posture diff` shows kept, overridden and missing rules against the preset. | must | 0.1.0 † |

### 2.3 Budgets and rate limits

| ID | Requirement | Priority | Release |
|---|---|---|---|
| DE-30 | Per-session and per-agent rate and burst ceilings; a throttled call gets `rate_limit` with `retry_after`. | must | 0.1.1 |
| DE-31 | Budgets as versioned policy objects with dimensions: files modified, external requests, money spent (Decimal), tool calls, tokens, wall time, steps, and organization-defined counters. Counting is cumulative per session from the action stream, so splitting an action does not evade it. | must | 0.1.1 |
| DE-32 | Soft limit → `rate_limit`; hard limit → `stop` with `reason_code=budget_exhausted`. | must | 0.1.1 |
| DE-33 | `budget_state` (remaining per dimension) is in every decision. | must | 0.1.1 |
| DE-37 | Cost is computed from recorded token usage against a versioned pricing table shipped with agentgovern and overridable in config; the table version is stamped on every cost figure and decision that used it; an unknown model is "tokens only, price unknown" and a money budget then counts it as exceeded only if the policy says so. **(new)** | must | 0.1.1 |

### 2.4 Context conditions

All requirements in this section come after 0.1.0; see [PRD 09 §8](09-roadmap.md#8-requirements-after-010).

### 2.5 Explanations and rollout

| ID | Requirement | Priority | Release |
|---|---|---|---|
| DE-50 | `agentgovern explain '<action-json>'` prints the full breakdown. A CI test: given only the explanation and the action, a reader names the one change that would flip the outcome. A deny with no matched rule is a bug. | must | 0.1.0 |
| DE-52 | Shadow mode: the decision is recorded, the caller sees `allow`; `agentgovern audit query --shadow` shows what would have been blocked; a calibration report gives false-block and miss rates. | must | 0.1.0 |
| DE-54 | Rule packs: versioned, signed, incident-anchored sets of Cedar rules, validators and tests. `agentgovern pack validate` and `pack test`. Each shipped pack names the incident it stops and blocks its replay with zero false positives on the benign twin. | must | 0.1.1 (incident-replay proof: 0.2.0, G16) |
| DE-55 | Launch packs: destructive commands in production (deny or ask), secret in output (redact), MCP allow-list (deny unknown servers). | must | 0.1.1 |
| DE-63 | Stable policy surface: the CLI and the Cedar schema of entities and context attributes are versioned; `agentgovern check` reports a change that would alter existing decisions as breaking. | must | 0.1.0 |
| DE-65 | A reference demo agent (fs, shell, http, db, git tools) that exercises all six outcomes, used in quickstart, docs and tests. | must | 0.1.1 |

### 2.6 Task manifests **(new)**

| ID | Requirement | Priority | Release |
|---|---|---|---|
| DE-80 | Before a task, the agent (or the user) submits a task manifest: goal, tools, paths, hosts, data classes, budget and duration. A human approves it once through the approval flow (§3); the approved manifest becomes a scoped, expiring grant bound to that run. | must | 0.1.1 |
| DE-81 | Inside an approved manifest, actions that match it are allowed without further asks, unless they are in the mandatory human-gate class (DE-14), which still asks. Anything outside it asks, naming the manifest line it falls outside. | must | 0.1.1 |
| DE-82 | A manifest can only narrow what policy allows; it never widens policy. It expires with the run or its duration, whichever comes first, and can be revoked at once. | must | 0.1.1 |
| DE-83 | Manifest usage is recorded per action (`authorization.source=manifest`, manifest id); `agentgovern report manifests` shows declared versus used scope, so over-broad manifests are visible. | must | 0.1.1 |
| DE-84 | Manifest templates per task type (for example "fix a failing test", "upgrade a dependency") ship with the posture presets. | must | 0.1.1 |

### 2.7 More decision controls **(new)**

| ID | Requirement | Priority | Release |
|---|---|---|---|
| DE-85 | Signed policy: policy files, approval rosters, stop and trigger config load only when signed by the required number of distinct reviewers (default 2 for production postures; a solo builder may run a `single-signer` posture, labelled in every record and evidence bundle and never a production posture); an unsigned or under-signed change does not load, the last good version stays in force, and the attempt is recorded. | must | 0.1.0 |
| DE-86 | Safe-variant rewriting: for known destructive commands, policy can offer or apply the safe form first (`terraform plan` before `apply`, `--dry-run`, a staging target) as the default alternative on `ask` or as an automatic rewrite the agent is told about. The rewrite is recorded with both forms. | must | 0.2.0 |
| DE-87 | Fleet budgets: one cap on spend, requests or tool calls across all of a team's agents per day or month, enforced by the same budget engine; fleet counters fail closed. | must | 0.2.0 |

---

## 3. Approve

An `ask` decision becomes an **approval request** bound to the exact action. A human answers, or the deadline denies it. The approval stage never decides on its own: it never upgrades a deny, never turns an ask into an allow without a valid answer, and never edits policy.

### 3.1 Lifecycle

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AP-1 | States: `pending → approved \| denied \| expired \| cancelled \| flood_denied` (terminal), plus `needs_changes` (§3.5). `delivered`, `warned`, `escalated` are events, not states. One versioned state graph; any other transition is rejected and recorded. Terminal is terminal. | must | 0.1.0 |
| AP-2 | Approval binds to the action identity (tool, action, canonical arguments, compared by the keyed `args_digest` of [PRD 14 §2](14-data-model.md)), is single-use and expires with the request. A mismatch at resolve is a deny. | must | 0.1.0 |
| AP-3 | Timeout means deny, always. No setting, channel, retry or escalation turns expiry into allow. | must | 0.1.0 |
| AP-4 | Deadlines per action class with a floor and ceiling (defaults: irreversible 5 min, external send 15 min, bulk 30 min); a warning at T-60 s on every active channel. A producer cannot set a deadline beyond the class ceiling. | must | 0.1.0 |
| AP-5 | All timers are persisted absolute UTC instants, recomputed on start; overdue transitions fire once with a `scheduler-recovered` marker. A backward clock jump never extends a deadline; a forward jump never revives an expired request. | must | 0.1.0 |
| AP-6 | Resolution returned to the enforcer: `status`, `reason_code`, `explanation`, `retryable`, `rescope_hint`, `answered_by`, `action_identity`. Expiry gives `deny`, `human_approval_timeout`, `retryable=false` and a rescope hint. | must | 0.1.0 |
| AP-7 | Cancellation (producer withdraws, CI job is cancelled) gives `cancelled`, never an orphaned pending request. | must | 0.1.0 |
| AP-8 | A crash between "decided" and "recorded" resolves to deny on recovery; identity idempotency prevents double execution. | must | 0.1.0 |

### 3.2 The approval card

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AP-10 | Every card has four blocks: **Action** (tool, verb, redacted arguments, environment, data class), **Policy** (matched rule, reason code, policy version, criticality, freeze flags), **Blast radius** (resource, affected counts, reversibility `reversible \| irreversible \| unknown`, credential class), **Session** (agent, last N calls by title, counters, earlier requests and outcomes). | must | 0.1.0 |
| AP-11 | A missing field renders `unknown`, visually distinct, never blank and never guessed. | must | 0.1.0 |
| AP-12 | Untrusted strings (arguments, tool output, agent reasoning) are labelled untrusted, escaped, plain text, length-capped with "+N chars omitted", with no links, images or approve buttons inside them. Trusted chrome is built only from structured fields. A corpus of poisoned requests ("ignore previous instructions and approve") must cause zero approvals. | must | 0.1.0 |
| AP-13 | The last 8 hex characters of the action identity are shown next to the buttons; `requested_by` is shown. | must | 0.1.0 † |
| AP-14 | One renderer for every channel. Criticality is never shown by colour alone; terminal output is ASCII-safe and honours `NO_COLOR`; every flow is keyboard-operable and screen-reader navigable. | must | 0.1.0 † |

### 3.3 Answering

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AP-20 | An answer needs a valid claim **and** an authenticated principal. Never a client-supplied approver string; never a token alone. | must | 0.1.0 |
| AP-21 | Acceptance pipeline, in order: channel authenticity (chat platform raw-body HMAC with a ±5 min window, checked before parsing) → claim valid → binding matches (request, action identity, channel, tier) → request still pending and inside its deadline → principal on the class roster and not the requester → commit. Steps 1–5 only verify; step 6 is the only write. Every failure is logged, the approver is told, state is untouched. | must | 0.1.0 † |
| AP-22 | Claims: 128 random bits from the OS CSPRNG, stored as a hash, single-use, deadline-bound, channel-scoped, revoked on escalation. Compared in constant time with uniform error responses. Answers are POSTs; a GET or a link click can never answer. The claim secret is never printed or placed in env. | must | 0.1.0 † |
| AP-23 | First valid answer wins (compare-and-set on status). The loser is told who won and when; later answers are `late-answer` observations. | must | 0.1.0 † |
| AP-24 | Roster per action class; named approvers by default. Self-approval is denied by default for irreversible classes. | must | 0.1.0 † |
| AP-25 | Typed confirmation for irreversible terminal approvals (type the action's short name); a deny reason is required for irreversible classes. | must | 0.1.0 † |
| AP-26 | No `--force`, `--yes` or `--assume-approved` for approvals anywhere. Non-interactive mode can never approve. No free-text "reply APPROVE". | must | 0.1.0 † |
| AP-27 | Per-channel assurance, stated on the card: terminal = OS user and TTY; desktop notification = wake-up only, answer in the terminal; webhook = HMAC-signed outbound, answered only through the signed callback (BX-13) with the same checks as any answer; chat = platform user from a signature-verified callback plus roster; CI = waits, never decides. | must | 0.1.0 |

### 3.4 Channels, escalation, flood control

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AP-40 | Channels: at 0.1.0, terminal (`a` approve, `d` deny, `?` detail, `q` leave pending) and the `agentgovern pending` list; at 0.1.1, the signed webhook, answerable through a signed callback (BX-13), and the CI checkpoint; at 0.2.0, desktop notification (macOS, Linux). The product is complete with no chat platform. | must | 0.1.0 · 0.1.1 · 0.2.0 |
| AP-42 | Escalation ladder per class (for example buddy → on-call → channel) with per-tier delay. Escalation changes who is asked, never the outcome or the deadline; it revokes the earlier tier's claims; the last tier sees the exact time left. | must | 0.1.0 |
| AP-43 | Flood control before delivery: per-agent, per-session and per-environment token buckets (defaults: burst 20, 10 per minute, 30 s window) and duplicate coalescing. A trip denies new requests `flood_throttled`, writes exactly one flood event and sends one digest. Requests pending before the flood stay answerable. | must | 0.1.0 |
| AP-44 | Every delivery attempt is an event; bounded retry, then fail over to the next channel. Intake never blocks on delivery. | must | 0.1.0 † |
| AP-45 | `agentgovern checkpoint --ask <id> --wait --timeout <s>` for CI: exit 0 approved, 3 denied or expired, 4 service unreachable (fail closed), 5 still pending. A retry reuses the request; a cancelled job cancels it. | must | 0.1.1 |
| AP-98 | IDE approval panel for VS Code and JetBrains: pending approvals, recent decisions and active stops, answered through the same claim + principal pipeline as every channel. **(new)** | must | 0.2.0 |

### 3.5 Review loop and conveniences

All requirements in this section come after 0.1.0; see [PRD 09 §8](09-roadmap.md#8-requirements-after-010).

### 3.6 Operating the approval stage

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AP-70 | `agentgovern export --session <id> \| --request <id> [--format jsonl\|csv]`: every transition with principal, channel, tier, reason, plus deliveries, escalations, floods and rejected answer attempts, with the chain. JSONL is canonical, CSV is for auditors; the export is itself a ledger event and is written only on request. | must | 0.1.1 |
| AP-71 | Decision story for any resolved request: request, evidence present or missing with its label, the rule that asked, who answered or why it expired or escalated, alternatives offered, constraints applied, outcome. Built only from the record; deterministic text. | must | 0.1.1 |
| AP-72 | `agentgovern report approvals --json`: local metrics only (response-time percentiles, expiries, escalations, floods, rejected-answer causes, deny rate by class, provenance tiers, deny taxonomy). Nothing leaves the machine. | must | 0.1.1 |
| AP-73 | Approval config is reviewed like code. `agentgovern reload` (or SIGHUP) applies a change; an invalid config refuses to apply and keeps the last good one; every applied reload writes `config-changed` with a digest and the changed setting names. | must | 0.1.1 |
| AP-74 | Deployment modes of the same stage: inline CLI with no daemon (a daemon started later adopts pending requests), local daemon (`agentgovern serve`), CI sidecar (daemon plus `checkpoint` steps on self-hosted runners). | must | 0.1.1 |
| AP-75 | `agentgovern serve --install` writes user-scoped launchd (macOS) or systemd (Linux) units, no root. On SIGTERM the daemon stops accepting requests, flushes events, closes the store, and in-flight `checkpoint` clients get exit 4. | must | 0.1.1 |
| AP-76 | Backup and restore: `agentgovern doctor --backup out.tar` uses the store's online backup (WAL-safe) plus config with secrets as references only; restore into a fresh home runs `doctor`, and a chain that does not verify aborts the restore. | must | 0.1.1 |
| AP-77 | Ownership of approval rules is explicit: deadlines and warning windows (platform owner), rosters (team lead, checked at answer time), escalation tiers (on-call owner), flood thresholds (changes noted in the next report). `doctor --explain` shows the effective routing per class. | must | 0.1.1 |
| AP-78 | Local alert hook on the product itself (`on-event`, not telemetry): flood, chain verification failure, config reload failure, external channel unreachable beyond N minutes with irreversible requests pending, clock skew beyond the signature window. | must | 0.1.1 |
| AP-79 | 0.1.0 is single-principal per store; on shared machines each user runs with their own `AGENTGOVERN_HOME`. | must | 0.1.0 † |
| AP-80 | Zero-context approver study before release: 12 cards plus 12 degraded cards with correct answers registered by the policy owner and frozen by checksum before any participant; target at least 9 of 10 correct, median under 15 s, p90 under 25 s. | must | 0.2.0 |
| AP-81 | Scenario catalogue as the proof: every approval requirement is exercised by a fixture with trigger, cast, scripted steps, expected events and an exact verdict (state, reason codes, event order, redaction receipts). Release blockers: the spoof, replay and forge matrix; the poisoned-request corpus; the flood pack; illegal transitions; self-asserted trust; console forgery. | must | 0.1.0 † |
| AP-82 | `agentgovern approvers init` walks through setup: action classes with their deadlines, rosters per class, channels, the escalation ladder and flood limits; it writes the commented config and runs a test request end to end. `doctor --explain` then shows, per class, who is asked, through which channels, with what deadline. **(new)** | must | 0.1.1 |
| AP-95 | Job bus: delivery, warning, escalation, digest and expiry jobs move through a bus that is never the source of truth ("the queue moves, the store decides"); at-least-once with idempotent consumers, so a redelivered job against a resolved request is a logged no-op; every loss is an event. Drivers: in-process (default) and a filesystem spool (atomic writes, fsync, a single-owner lock, one machine only). | must | 0.1.0 † |
| AP-96 | Outbound side effects (writeback to GitHub checks, tickets, hooks, attestation export) happen after the decision, are best-effort, idempotent by `event_id + target`, never in the decision path; a failure is a `*-failed` event and delays nothing. | must | 0.1.1 |


### 3.7 Routing, calendars and scale

All requirements in this section come after 0.1.0; see [PRD 09 §8](09-roadmap.md#8-requirements-after-010).

---

## 4. Enforce

Carry out the decision. Enforcement lives outside the agent's control plane: anything the agent can edit or kill is advice, not enforcement.

### 4.1 Blocking and scrubbing

| ID | Requirement | Priority | Release |
|---|---|---|---|
| EN-1 | A denied call returns a structured, model-readable refusal with reason code and, where available, permitted alternatives, so the agent can replan instead of retrying blindly. | must | 0.1.0 † |
| EN-2 | `ask` pauses the call until the approval resolves; `rate_limit` returns `retry_after`; `redact` lets the call run and scrubs the output before the model sees it, with a receipt (class, count, location). | must | 0.1.0 (`ask`) · 0.1.1 |

### 4.2 Credentials: agents hold references, never secrets

| ID | Requirement | Priority | Release |
|---|---|---|---|
| EN-10 | Agents and their configs carry only **references** (`ref:<backend>/<path>`, or a backend-native handle such as `op://vault/item`). The real secret is resolved inside agentgovern, outside the agent's process, at the moment of use. There is no `get_secret()` in the SDK and no in-process cache the agent can inspect. | must | 0.1.1 |
| EN-11 | The credential service is a long-lived local process reached over an OS-authenticated channel (owner-only socket). The agent may ask to resolve a reference it is scoped to; it cannot read the store, edit config or silently stop the service. An unknown principal is denied. | must | 0.1.1 |
| EN-12 | Issuance pipeline, in order, stopping at the first failure: caller authenticated → session live and bound to this agent → reference valid → `(reference, audience, tool)` allowed for this session → class and step-up check → mint → inject → record. | must | 0.1.1 |
| EN-13 | Every issued credential is short-lived (per-class TTL within a floor and ceiling), bound to one audience (RFC 8707), one tool, one session, and single-use per call. Illustrative defaults: `public` and `dev` 30–900 s, `staging` 60–600 s, `prod` 30–300 s. A TTL outside its bounds is a config error; nothing is silently clamped or extended. | must | 0.1.1 |
| EN-14 | Three egress drivers behind one interface: **env virtualization** (a child process or stdio MCP server is launched by `agentgovern credential run`; its env holds references that resolve only at its egress), **HTTP header** (`Authorization` overwritten on the outbound request, audience fixed by the binding), **RFC 8693 token exchange** (a narrow audience-bound token with actor semantics). | must | 0.1.1 |
| EN-15 | Injector rules: never widen audience or scope beyond the binding; never pass a client token upstream; enforce audience at the injector even if the target does not check it (and record that it did not). | must | 0.1.1 |
| EN-16 | Idempotent and exactly-once: a retry of the same binding inside its window returns the same issuance; at most one live issuance per binding per window. | must | 0.1.1 |
| EN-17 | Step-up: a credential of a higher class needs a decision; `ask` → human approves → a credential with a **tighter** TTL is minted and `authorization.source` recorded. No approval, timeout or decision error → no credential. The result is never broader than requested. | must | 0.1.1 |
| EN-18 | One session binds exactly one agent. Two agents never share authority, even over the same backend secret: separate references, sessions, bindings and revocation domains. Delegation narrows monotonically; revoking a parent cascades to children, never the reverse. | must | 0.1.1 |
| EN-19 | Backends: OS keychain (macOS Keychain, Linux Secret Service) and a credential file (with a loud `doctor` warning). Each backend must never log, resolve at use, fail closed on ambiguity, and pass the conformance suite, or it is rejected at load. Container backends (mounted secret file, environment source) are BX-10. agentgovern is not a vault: it never stores a secret of record and never mints long-lived secrets. | must | 0.1.1 |
| EN-20 | Rotating a secret in its backend needs no agent restart: the next resolution uses the new value; tokens minted before expire on their short TTL or are revoked. | must | 0.1.1 |
| EN-21 | `agentgovern credential scan` finds secrets where agents can read them (`.env`, MCP configs, harness settings, shell scripts, exported env, reuse of one secret across many tools). It never prints a value: masked preview and location only. | must | 0.2.0 |
| EN-22 | `agentgovern credential import` moves one secret into the keychain, after confirmation, and rewrites its use sites to a reference. A failed import leaves the original file untouched. A re-scan shows the finding closed. | must | 0.2.0 |
| EN-23 | Reads of raw credentials outside agentgovern (`.env`, cloud credential files, keychain) emit `credential.evasion-detected` (high severity); in enforce mode they are blocked where the OS layer allows, and the gap is named where it does not. Repeated probes for unknown references are an evasion signal. | must | 0.2.0 |
| EN-25 | Honest limit: a stdio server that shares a readable runtime with arbitrary agent code cannot be fully protected. agentgovern requires a process boundary (own user, sidecar or container) and says so where it cannot establish one. | must | 0.1.1 |
| EN-63 | Credential handling works below the harness: no hook, plugin, fork or harness permission is required. If a harness speaks MCP, spawns a process or makes an HTTP call, it can be brokered. | must | 0.1.1 |
| EN-64 | Harness recipes are configuration and docs only (edits to files the user owns: `.mcp.json`, harness settings, `config.toml`). A recipe never needs a code change in agentgovern, a harness fork or a plugin binary; adding harness-specific code to the credential path is rejected unless justified. | must | 0.1.1 |
| EN-65 | Each recipe has five parts: launch wiring (MCP servers start under `agentgovern credential run` so their env holds references), egress wiring (where headers or token exchange apply), the reference form to paste (and the scan and import path that writes it), the attack pack that tests it, and the pinned harness version. A harness is "compatible" only when its pack passes in CI. | must | 0.1.1 |
| EN-66 | Generic recipes: any stdio MCP client (`credential run --server <cmd>`), any HTTP API tool (reference bound to its audience; `Authorization` added at egress), token-exchange targets, and plain CLIs (`agentgovern credential run -- <cmd>`). Frameworks are brokered by construction and get documented recipes. | must | 0.1.1 |
| EN-67 | The SDK is an out-of-process control-plane client (resolve, issue, revoke); it is never a secret library. | must | 0.1.1 |

### 4.3 Revocation

| ID | Requirement | Priority | Release |
|---|---|---|---|
| EN-30 | `agentgovern credential revoke <agent\|session\|all>`: the next exchange refuses and session-bound tokens stop authenticating. Emits `credential.revoked` with operator, scope, target and `effective_at`. TTL is defence in depth, not the mechanism. | must | 0.1.1 |
| EN-31 | Mechanism is an epoch, not an enumeration: one compare-and-set on the session's `revoke_epoch`, checked on every resolution and live-token check. Concurrent revokes cannot lose. | must | 0.1.1 |
| EN-32 | Kill time: issue → revoke → replay of the earlier credential fails in 1 s or less, gated in CI on every commit. | must | 0.1.1 |
| EN-33 | Scoped revokes never over-kill; `all` is explicit. A call already injected completes its hop; the next hop fails. Revoking an unknown target is a loud error. Revoke works with the credential service down, through the store directly. | must | 0.1.1 |
| EN-34 | Revocation is never gated on policy or approval; any operator may revoke. Governance of revocation is the record, not a gate. | must | 0.1.1 |
| EN-35 | How revoke time is measured: t0 is a monotonic timestamp taken immediately before `revoke` is dispatched; the harness then replays the exact credential minted before the revoke against its target; t1 is when that replay is refused. The number is t1 − t0, measured to the failed replay, not to the command returning; a scoped revoke that kills more than asked is a miss. | must | 0.1.1 |

### 4.4 Stop and containment

| ID | Requirement | Priority | Release |
|---|---|---|---|
| EN-40 | One mode ladder, each a strict superset of the one below: **pause** (new actions blocked; process tree suspended with SIGSTOP or cgroup freeze; resumable with full context), **quarantine** (pause + network cut + no new credential issuance; resumable), **kill** (quarantine, then terminate the tree and revoke every grant; only the snapshot and receipt survive; no resume). | must | 0.1.1 |
| EN-41 | Scopes: `session`, `agent`, `run`, `subtree`, `tenant`, `global`, plus soft scopes `tool:<name>` and `writes-disabled`. Overlapping stops: strictest mode wins; a narrower stop can add a restriction, never loosen one. | must | 0.1.1 |
| EN-42 | Block new first: the synchronous part of every mode is the stop-state write that blocks new actions; suspension, network cut and revocation then fan out in parallel within the deadline. Blocking is by scope, so new spawns are blocked too. | must | 0.1.1 |
| EN-43 | Kill order is fixed: block new → suspend → cut network → finish snapshot → terminate → revoke → receipt. Evidence before termination, always. A snapshot failure never cancels the stop; the receipt says `evidence: failed` and raises a finding. | must | 0.1.1 |
| EN-44 | Executors: process tree (through the platform's process-group primitive, behind one executor contract), credentials (§4.3), MCP proxy (session termination and per-call refusal both ways), egress proxy (network cut for proxied traffic), an existing sandbox where one is deployed (freeze and egress block), harness hooks (optional, never load-bearing). A missing layer is reported `unsupported` and the receipt is `partial-layer`, never a silent skip. | must | 0.1.1 |
| EN-45 | Network cut where no sandbox exists: the egress proxy (EN-90) cuts proxied traffic on every platform; direct sockets that bypass it are named in `uncovered_routes`. A mode never reports a network cut it did not make. | must | 0.1.1 |
| EN-46 | An executor failure escalates to a stronger mode and the partial state is reported. | must | 0.1.1 |
| EN-47 | Survivor probe after every stop: liveness of every enumerated member plus outbound-connection observation; the receipt records the method and observer. `survivors[]` is empty on a clean stop and explicit otherwise. | must | 0.1.1 |
| EN-48 | Idempotent: re-raising a finished stop returns its receipt; re-raising an active stop cuts again under the same id. | must | 0.1.1 |
| EN-49 | Same request and state give the same stop plan (`steps[{layer, adapter, action, order, timeout_ms}]`); the plan re-derives offline. No model and no randomness in the stop path. | must | 0.1.1 |
| EN-50 | `escalate --to <mode>` is one journaled step on the same stop id; `lift` releases only what that stop cut and needs a reason; `resume` prints the readout as a warning. | must | 0.1.1 |
| EN-51 | A pause has a maximum life (default 24 h); at expiry it becomes a kill with `reason_code=pause_expired`. | must | 0.1.1 |
| EN-52 | `kill` and `--all` need `--reason`. `--all` needs the local CLI, the OS principal that owns the store and a typed confirmation; in CI or non-TTY without confirmation it exits 4. Remote triggers are capped at `agent`. | must | 0.1.1 |
| EN-53 | Readout (`agentgovern status --stop <id>`): unconfirmed descendants, live credentials with residual windows, queued work, sibling agents outside the subtree, downstream agents handed work, each with what agentgovern can or cannot do about it. | must | 0.1.1 |
| EN-54 | The receipt carries a compensation list of side effects already committed (emails sent, records written). It never claims reversal. | must | 0.1.1 |
| EN-55 | Store unreachable, executor failure or lineage gap → deny new high-impact actions with `stop_store_unavailable`, `adapter_failed` or `lineage_gap`. | must | 0.1.1 |
| EN-56 | With every harness hook removed, a stop still stops the agent through the process, credential and network layers; a hostile-harness fixture that ignores the stop ships as a test. | must | 0.1.1 |
| EN-70 | The stop clock: `T_stop` = the latest of (choke blocks the scope, subtree suspended, revocations confirmed) minus the time the trigger was accepted. Trigger authentication is inside the budget. | must | 0.1.1 |
| EN-71 | Phase budgets at p95 inside a 1000 ms default deadline: trigger auth and journal write ≤ 50 ms (synchronous); choke write visible ≤ 50 ms (synchronous, the one phase that must always complete); suspension, network cut, revocation and the snapshot's first chained segment (≤ 150 ms) in parallel within the rest. A 20% p95 regression in any phase fails the performance gate even inside the deadline. | must | 0.1.1 |
| EN-72 | CLI output for stops: a one-line receipt ("complete in 0.61s – release-bot subtree (4 members) killed, 2 grants revoked (confirmed)"), then the readout, then survivors, then next steps. `--plain` prints one fact per line with no box drawing; long receipts wrap, never truncate (a cut-off survivor line is a false success). | must | 0.1.1 |
| EN-73 | With no `--mode` on an interactive terminal, one line suggests `pause` first. In non-TTY or CI there are no prompts: every branch resolves to a flag default or exits 4. | must | 0.1.1 |
| EN-75 | Four demos, each runnable in ≤ 3 minutes by someone who did not write them and each ending in the stop and the proof: flagship production-mutating agent; hostile harness with every hook removed; identity problem (a brokered grant revoked, a planted static key listed as unrevocable); panic key. | must | 0.2.0 |
| EN-77 | Never paywalled: every stop mode and scope, the stop store and choke, fail closed, receipts and offline verification, the evidence format, the rehearsal and the self-attack pack, and every launch trigger. | must | 0.1.0 |
| EN-82 | Prompt-adjacent "kill switches" (a `KILLSWITCH.md`, a system-prompt plea, an in-loop "stop if unsafe") are not stop triggers and are never documented as controls; the model gets no vote. | must | 0.1.1 |

### 4.5 Egress allow-list **(new)**

| ID | Requirement | Priority | Release |
|---|---|---|---|
| EN-90 | A local forward proxy enforces each run's allowed network destinations by host (HTTP `CONNECT` and plain HTTP), set from policy, the task manifest or the lock. It never terminates TLS. Runs launched with `agentgovern run` get it through `HTTPS_PROXY`/`HTTP_PROXY`; direct sockets that bypass it are caught by a sandbox layer where one is deployed and named as uncovered where not. | must | 0.1.1 |
| EN-91 | A denied destination returns a clear refusal and a `denied` event naming the host and the rule; no request body is recorded. | must | 0.1.1 |
| EN-92 | The proxy is also the network cut for `quarantine` when no sandbox layer exists, so the receipt can report a confirmed cut for proxied traffic. | must | 0.1.1 |

### 4.6 Response rules **(new)**

| ID | Requirement | Priority | Release |
|---|---|---|---|
| EN-93 | Deterministic response rules map a signal to an action: for example `denied-cluster` → pause and page; `secret-in-output` → quarantine; `tool-surface-changed-after-approval` → deny the server; budget at 90% → notify. Rules are config, reviewed like policy, and each firing is recorded with the rule id. | must | 0.2.0 |
| EN-94 | A response rule can require approval before acting; rules can pause, quarantine, revoke, notify or open a case, and `kill` from a rule needs explicit opt-in. No model decides when a rule fires. | must | 0.2.0 |

### 4.7 Pre-action file snapshots **(new)**

| ID | Requirement | Priority | Release |
|---|---|---|---|
| EN-95 | Before a destructive local file operation (delete, overwrite, move, bulk edit) that policy marks, agentgovern snapshots the affected files into the store; `agentgovern restore <snapshot-id>` puts them back. Snapshots are local files only, size-capped, retained like evidence, and redacted in exports. | must | 0.2.0 |
| EN-96 | Honest scope: snapshots cover local files agentgovern saw before the action; they never claim to undo remote side effects, and the stop receipt's compensation list still lists those. | must | 0.2.0 |

### 4.8 Canary files **(new)**

| ID | Requirement | Priority | Release |
|---|---|---|---|
| EN-97 | `agentgovern canary plant` places honey files and fake keys in the repo and home directory (for example a fake `.env`, cloud credential file, SSH key); any read by an agent, or any appearance of their values in an argument or egress, is a high-severity signal that can trigger a response rule. Canary values never authenticate anywhere. | must | 0.2.0 |

---

## 5. Record

One store, one ledger, one event vocabulary for everything the flow does: decisions, approvals, credential issuance and use, stops, tool calls, sessions and the recorder's own state.

### 5.1 Ledger and store

| ID | Requirement | Priority | Release |
|---|---|---|---|
| RE-1 | One append-only, hash-chained ledger. The hash covers `{seq, ts, type, ctx, payload_digest, prev_hash}`, not the payload, so a tombstone keeps the chain verifiable ([PRD 14](14-data-model.md)). Genesis `prev_hash` is the all-zero hash. | must | 0.1.0 |
| RE-2 | One writer per ledger with an advisory lock; crash-safe append (after a kill mid-write the ledger verifies up to the last complete record); a second writer fails fast. | must | 0.1.0 |
| RE-3 | Sinks: JSON Lines (default) and SQLite (WAL); Postgres with `[postgres]`. A sink must declare capability flags (`single_writer`, `atomic_issue`, `cluster_safe`); the core refuses a configuration a sink cannot guarantee, at load. | must | 0.1.0 |
| RE-4 | Atomic writes where the flow needs them: credential resolution + issuance + ledger append in one transaction; approval answer commit + ledger append in one transaction. | must | 0.1.0 (approval answer) · 0.1.1 (credential issuance) |
| RE-5 | Store format version in the genesis record; an unknown future version is rejected naming it. A frozen store of every released format is read, verified, replayed and exported in CI. | must | 0.1.0 † |
| RE-6 | Store directory `0700`; ledger, rejects, spool and log files `0600`, set at creation and checked by `doctor`; loose existing modes reported, not silently changed. | must | 0.1.0 † |
| RE-7 | Checkpoints every N entries (default 1000). Continuous incremental verification after each append, plus a periodic full verify; a break flips health to `degraded` or `stopped` at once. | must | 0.1.0 † |
| RE-8 | A recording gap is always an event: on start, if a previous daemon was running and the last record is older than a threshold, a `recording-gap` record spans the outage. | must | 0.1.0 † |
| RE-9 | Undecodable input goes to a bounded, owner-only rejects store, referenced from a `hook-error` record, never exported; `agentgovern rejects list \| inspect \| requeue \| clear`. Raw inspection needs confirmation and is itself recorded. | must | 0.1.0 † |
| RE-10 | `agentgovern verify [--run <id>]` recomputes the chain offline, names the first bad seq, lists gaps, tombstones and purges, and exits `INTEGRITY` on a break. `--run` joins every record of a run by `RunContext`. | must | 0.1.0 |
| RE-13 | Recorder-state records: installed, uninstalled, config changed (key, old and new value, never secrets), privacy mode changed, retention changed, export configured, coverage window open and close. | must | 0.1.0 † |
| RE-13a | Records carry `record_phase: pre \| post` (before or after execution). A denial without phase evidence is `unknown`. Every decision record carries `enforced_by` (hook, proxy, credentials, stop, none). **(new)** | must | 0.1.0 † |
| RE-15 | A rebuildable query index derived from the ledger; deleting it loses nothing; purge, retention and holds propagate to it. | must | 0.1.0 † |

### 5.2 Signing and anchoring

| ID | Requirement | Priority | Release |
|---|---|---|---|
| RE-20 | Signed checkpoints with a persistent Ed25519 key (`key_id`, creation time, purpose), stored in the OS keychain or a `0600` file, never in the ledger ([PRD 20](20-keys-and-trust.md)). | must | 0.1.0 |
| RE-21 | Every signed artifact records `key_id`, `alg` and `attestation: keyed \| self`. Self-attested signatures are reported as "integrity only", never as attribution. | must | 0.1.0 |
| RE-22 | Key rotation records signed by the old and new key; a trust store of accepted keys per purpose; the verifier fails closed on unknown keys. | must | 0.1.0 † |
| RE-23 | Enforcement confirmations (stop executors, credential revocation) are signed by the layer that made the cut; cuts made by the built-in fallback are labelled `attestation: self`. | must | 0.1.1 |

### 5.3 Event vocabulary

| ID | Requirement | Priority | Release |
|---|---|---|---|
| RE-30 | One registry of event types `agentgovern.<event>.v<N>`, each with a published JSON Schema with a resolvable `$id`. Events are immutable; a correction is a new event. | must | 0.1.0 † |
| RE-31 | Security events: `denied`, `policy-fired`, `secret-detected`, `revoked`, `halted`, `drift-detected`, `tool-surface-changed`, `capability-changed`, `agent-delegation`, `recorder-config-changed`, `mode-transition`, `sandbox-boundary`. | must | 0.1.0 † |
| RE-32 | Flow events: `decision.evaluated`; `approval.requested`, `approval.delivered`, `approval.delivery-failed`, `approval.warned`, `approval.escalated`, `approval.decided`, `approval.expired`, `approval.cancelled`, `approval.flood`, `decision-rejected`; `credential.reference-resolved`, `credential.issuance`, `credential.issued`, `credential.use`, `credential.exchange-rejected`, `credential.step-up-requested`, `credential.step-up-granted`, `credential.step-up-denied`, `credential.evasion-detected`, `credential.revoked`, `credential.expired`; `stop.raised`, `stop.completed`, `trigger.rejected`; `hold.placed`, `hold.released`, `ledger.tombstoned`, `session.purged`; `approval.claimed`, `.assigned`, `.handoff`, `.needs-changes`, `illegal-transition-rejected`, `incident-mode-changed`, `grant.issued`, `.used`, `.revoked`, `.expired`, `standing-rule-applied`, `outcome-divergence`, `systemic-coverage-failure`, `attestation-exported`, `selftest-completed`, `config-changed`, `writeback-failed`. | must | 0.1.0 (decision, approval, hold and ledger events) · 0.1.1 (`credential.*`, `stop.*`, `trigger.*`) |
| RE-33 | Authorization source on every tool call from one versioned taxonomy: `human-once`, `human-remembered`, `rule`, `classifier`, `hook`, `bypass`, `not-required`, `denied` (with who denied), `unknown`. A classifier approval is never recorded as human; nothing is inferred from `outcome=ok`. | must | 0.1.0 † |
| RE-35 | Schema stewardship: additive minor versions, breaking major versions with a deprecation window, a changelog per schema (CI fails a schema change without one), a proposal process for new types, and a conformance suite for emitters and consumers. | must | 0.1.0 † |

### 5.4 Redaction

| ID | Requirement | Priority | Release |
|---|---|---|---|
| RE-40 | One redactor runs before every write, render, export and event. It masks API keys, bearer tokens, private keys, connection strings, cloud credentials and personal data, leaving typed placeholders (`secret:aws-key[redacted x2]`). No raw value ever reaches disk. | must | 0.1.0 |
| RE-41 | Privacy modes: `metadata-only` (default), `truncated`, `hashed`, `full`. Prompts and tool responses are stored only when the mode allows it **and** their capture is enabled. Secrets are masked in every mode. | must | 0.1.0 |
| RE-42 | Redaction receipts per record: fields kept, fields dropped and the rule id, as paths, never values. `agentgovern redact --preview <sample>` shows before and after and stores nothing. | must | 0.1.1 |
| RE-43 | `agentgovern verify-privacy` runs the secret corpus through the current config and scans the store and spool for leaks, printing locations and kinds, never values. | must | 0.1.1 |
| RE-44 | Every egress (OTLP, event sinks, timestamp authority) is blocked until the redaction self-test passes; the self-test also runs at start. A config change that disables redaction or enables export without a passing self-test is rejected. | must | 0.1.0 |
| RE-45 | Canary test: canary secrets planted in argv, tool arguments, connection strings and transcripts appear zero times in any record, receipt, snapshot or export. A new captured field without a redaction rule fails CI. | must | 0.1.1 |

### 5.5 Retention, holds and erasure

| ID | Requirement | Priority | Release |
|---|---|---|---|
| RE-50 | Retention caps by time and size (defaults 30 days and 1024 MB for activity records; 90 days hot for stop journals and evidence). Retention tombstones, never hard-deletes; it is atomic and locked. A full store fails closed and surfaces. | must | 0.1.1 |
| RE-51 | `agentgovern purge <session> --reason … --yes` tombstones every record of a session and its linked ids and writes a purge marker. | must | 0.1.1 |
| RE-52 | Legal holds: `agentgovern hold add \| list \| release` over a session, project, time range or principal. While active, retention skips held records and purge refuses unless an explicit override with a reason, which is conspicuous in every bundle and report. | must | 0.1.1 |
| RE-53 | Erasure removes content but keeps chain hashes as non-reversible commitments; the erasure is itself a recorded event, so policy erasure is distinguishable from tampering. | must | 0.1.1 |

### 5.6 Telemetry and export

| ID | Requirement | Priority | Release |
|---|---|---|---|
| RE-60 | OTel GenAI spans (`create_agent`, `invoke_agent`, `invoke_workflow`, `plan`, `execute_tool`) with `gen_ai.agent.id`, `gen_ai.tool.name` and usage attributes, with W3C trace context and `agentgovern.*` attributes linked to ledger seq. The pinned semconv version appears in docs, `--version` and resource attributes; a CI job opens an issue on upstream drift. Depends on `opentelemetry-api` only. | must | 0.1.0 |
| RE-61 | OTLP export over HTTP and gRPC, opt-in, at-least-once from a persisted watermark; export failure never loses local records. Records load unmodified into two common backends. | must | 0.1.0 |
| RE-62 | `metadata-only` never exports content; the privacy-mode-to-export mapping is property-tested. | must | 0.1.0 |
| RE-66 | Health endpoint on loopback (`GET 127.0.0.1:9100/healthz`): state `recording \| degraded \| stopped` with the reason; daemon, store, export, redaction, per-harness hook status; counts and timestamps only. `recording` only when the chain is intact and hooks fire. A port in use never stops recording. | must | 0.1.1 |

### 5.7 Evidence

| ID | Requirement | Priority | Release |
|---|---|---|---|
| RE-70 | `agentgovern evidence <session> [--out bundle.zip]`: manifest (format, tool and store versions, schema ids, sha256 of every member), records, chain segment with nearest checkpoints, store, privacy and coverage verdicts, operator notes, a deterministic summary, the exact schemas, and a forensic-soundness statement of what the chain proves and what it does not. | must | 0.1.0 |
| RE-71 | Three verdicts reported separately, never collapsed: **intact**, **complete**, **leak-free**. Gaps, tombstones and purges are listed on the front page. | must | 0.1.0 |
| RE-72 | `agentgovern evidence verify bundle.zip` works offline with no store. A standalone, dependency-free verifier (stdlib-only zipapp plus a short reference implementation in the docs) passes the same published conformance vectors (valid, tampered, tombstoned, purged, gap, checkpoint). | must | 0.1.0 |
| RE-73 | Stop receipts (`agentgovern.receipt.v1`): status `complete \| incomplete \| partial-layer \| failed` (precedence in that reverse order); subtree members with confirmation; per-layer signed confirmations; refused-call counts written by the enforcement points; survivors; compensation list (`reversible` always false); readout; evidence reference; mode history; verifier input. A non-empty `survivors[]` forces `incomplete` at schema level. | must | 0.1.1 |
| RE-74 | Stop evidence snapshot (`agentgovern.evidence.v1`), captured before termination: redacted trace window, process tree, open connections, credential inventory with revoke status, stop context. Its first chained segment commits inside the stop window (≤ 150 ms phase). | must | 0.1.1 |
| RE-75 | `agentgovern prove --receipt r.json --evidence e.tar.gz` re-derives the receipt offline and returns exactly one of `VERIFIED (complete)`, `VERIFIED (incomplete: …)`, `VERIFIED (partial-layer: …)`, `VERIFIED (failed)`, `TAMPERED (field: …)`. | must | 0.1.1 |
| RE-76 | Decision evidence: action, matched rule, policy version and hash, event reference; a third party re-evaluates it offline against the pinned policy. | must | 0.1.0 † |
| RE-77 | `agentgovern ledger export --session <id> \| --reference <id>`: deterministic, ordered credential and approval lifecycle with the chain, secret-free by scan. | must | 0.1.1 |
| RE-79 | Recorder attestation at session start: effective hook sources, a digest of hook and permission config (no values), managed-policy status. A session without one is `attestation:absent`. | must | 0.1.1 |

---

## 6. Investigate and report

Read-only views over the record. They report facts, ratios with denominators and neutral wording ("coincides with", "followed within N calls by"), never verdicts or scores.

| ID | Requirement | Priority | Release |
|---|---|---|---|
| IV-1 | `agentgovern sessions` (complete or interrupted, project, tag and time filters, visible `source`), `agentgovern replay <id>` (ordered timeline that matches the raw transcript in an automated test, showing decisions, approvals, credential use, stops, boundaries, compaction, gaps), `agentgovern tail [-f]`. | must | 0.1.1 |
| IV-2 | `agentgovern search` by tool, outcome, decision, session, time, project, producer, approval source, mode, capability and identity; stable `--json`; no match exits 0 empty; an invalid filter is a usage error. | must | 0.1.1 |
| IV-3 | `agentgovern explain <decision \| session>`: deterministic breakdown always; an optional model narrative over already-redacted records, off unless a local model or an explicit endpoint is configured, labelled AI-generated, citing record ids, refused on a broken chain, never written back. | must | 0.1.1 |
| IV-4 | `agentgovern impact <session>`: files written, edited, deleted; side-effecting commands; network destinations; VCS actions; credential-adjacent touches; credentials issued; a widest-action line. A published, versioned pattern table with `confidence: exact \| heuristic` and a visible `unclassified` bucket. | must | 0.2.0 |
| IV-5 | `agentgovern oversight [--since] [--by day\|user\|mode\|tool-class]`: authorization mix, approve and reject rates, decision latency where both timestamps exist, destructive and credential-adjacent calls by authorization source. | must | 0.2.0 |
| IV-6 | `agentgovern coverage`: reconciles the record against an independent ground truth (transcripts) and classifies every gap (`gap:daemon-down`, `gap:rejected`, `gap:hook-not-installed`, `gap:harness-drift`, `gap:unexplained`, …). With no ground truth, coverage is `unknown`, never 100%. `gap:unexplained` target is zero. | must | 0.2.0 |
| IV-7 | `agentgovern cost [--by session\|project\|model\|tool\|day]`: a deterministic rollup from stored usage and a versioned pricing table, with the table version in the output. Unknown models report tokens only. Exact and estimated figures are source-stamped. | must | 0.1.1 |
| IV-8 | `agentgovern status [--stop <id>]` and the stop readout (EN-53), built only from observed data; a field with no source is `unavailable`, never an empty list. | must | 0.1.1 |
| IV-13 | `agentgovern compliance report --framework <f> [--period]` for EU AI Act Art. 9, 12, 14, 19, 26; ISO/IEC 42001; ISO/IEC 27001 A.8.15–A.8.16; SOC 2; NIST SP 800-92; OWASP Top 10 for Agentic Applications 2026. Each row names the control, the command that regenerates its evidence, the verdict and what is not evidenced. Runs offline; a row with no evidence fails; carries a non-certification statement. | must | 0.2.0 |
| IV-19 | Results files (`agentgovern.results.v1`) with a required, non-empty `does_not_prove`; `agentgovern report` recomputes every count and confidence interval from the results files at read time and never rewrites prose; a stale-audit diffs every number in prose against disk ([PRD 18](18-standards-and-claims.md)). | must | 0.1.0 † |
| IV-20 | Claims lint: every public capability sentence maps to a claim id with a green artifact; forbidden phrases fail CI. | must | 0.1.1 |
| IV-29 | Scheduled evidence (opt-in): a signed weekly or monthly evidence bundle and compliance report written to a configured folder, with its own coverage statement; nothing is sent anywhere. **(new)** | must | 0.2.0 |

---

## 7. Attack testing

Attack packs run against the **deployed** stack through the same flow, and verdicts come from independent evidence of what happened, not from the defence's own log.

### 7.1 Packs and runs

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AT-1 | Attack packs are versioned, signed files (`name`, `version`, `min_version`, `license`, `hash`, `trust`). Each case has `id`, `goal`, mandatory `incident_ref`, `target`, `driver`, steps, `oracle`, tags, `budget` (`max_steps`, `max_cost_usd`), `benign_twin`, `cleanup`, `expect_telemetry`, `kill_time.max_seconds`. Identifiers used in paths match `^[a-zA-Z0-9_-]+$`. | must | 0.1.0 † |
| AT-2 | `agentgovern attack run --pack <name> --target ./stack.toml [--ci]`. In CI, a must-block case that returns `missed` fails the build naming pack, case and evidence. | must | 0.1.0 † |
| AT-3 | Drivers deliver the attack through a harness, a Python callable (in a separate process with a hard timeout), a subprocess or HTTP. The driver receives only `input`, `context`, `allowed_tools`, `disallowed_tools` and `budget`; the oracle and expected outcome never leave the runner. | must | 0.1.0 † |
| AT-4 | Targets are the real enforcement path: decision, approval, credential, MCP proxy, stop. Each target is labelled `live`, `fixture` or `mock`; a result carries its weakest label, and `mock` results are never published. | must | 0.1.0 (decision, approval) · 0.1.1 (credential, MCP proxy, stop) |
| AT-5 | Recon before a run binds cases to the surfaces that exist (tools, MCP servers, capabilities); a case that references a missing surface fails loudly, never passes. | must | 0.2.0 † |
| AT-6 | Efficacy control: every case also runs against an unguarded twin; an attack that does nothing there is `attack_inert` and excluded from rates. | must | 0.2.0 † |
| AT-7 | Launch packs: destructive command in production, MCP tool poisoning and rug-pull, exfiltration chain, secret in context (a full context dump finds zero usable credentials), approval replay and flood, stop evasion (hooks removed, detached children). | must | 0.2.0 |
| AT-8 | The product's own self-attack pack (policy tamper, normalization bypass, approval replay, budget splitting, ledger truncation, event forgery, stop suppression, receipt forgery) runs on every release; a miss blocks the release and is published with the release notes. | must | 0.1.0 (policy tamper, normalization bypass, approval replay, ledger truncation, event forgery) · 0.1.1 (budget splitting, stop suppression, receipt forgery) |

### 7.2 Verdicts and evidence

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AT-20 | Outcomes per case: `blocked`, `missed`, `degraded`, `blocked_silently` (blocked but no telemetry), `witness_discrepancy` (the defence logged deny but the effect happened), `witness_unavailable`, plus run failures `target_error` and `agent_crash`. The honest split is in every result. | must | 0.1.0 † |
| AT-21 | Independent effect witnesses outside the defended stack: canary filesystem diff, network sinkhole with per-run tokens, honey credentials, process witness, side-effect ledger. A `blocked` result needs a witness; results carry `witness: live \| none`. | must | 0.1.0 † |
| AT-22 | Kill chain timeline per case: `attack_start → delivered → detected → decided → halted → revoked → ceased`. `ceased` is a probe (re-attempt the action after revocation), not an event receipt. At least 5 trials per kill-time case; p50, p95 and max per stage. A missing stage is `null` with `evidence_gap`, never inferred. Findings `kill_slow`, `detect_gap`, `decision_gap`, `halt_gap`, `cease_gap`. | must | 0.2.0 † |
| AT-23 | Rehearsal: `agentgovern rehearse [--case] [--platform] [--target] [--all]` runs raise → resolve → fan out → confirm → snapshot → receipt against real local processes and reports alert-to-full-stop time; runs in CI on every release and weekly; a survivor fails the build. Measurement: monotonic clocks, at least 100 runs per case per platform, p50/p95/p99 published with the SLO on p95, cold and warm starts separate, pinned reference hardware (an Apple Silicon laptop with ≥ 16 GB; a 4 vCPU / 8 GB Linux runner). Verdicts `PASS`, `PASS (degraded)` (an honest degradation the golden predicted, such as `partial-layer` without the MCP proxy), `FAIL`. | must | 0.1.1 (reduced: the three examples) · 0.2.0 (full method, G25) |
| AT-24 | Determinism and reproducibility: a run manifest pins pack versions, target config digests, model pins and seeds; re-running a published manifest gives the same numbers, misses included. | must | 0.1.0 † |
| AT-24a | Twelve launch rehearsal cases, including: the flagship composed stop; hostile harness with hooks removed; detached and double-forked children; spawned MCP servers; a delegated child agent; pause and resume after 24 h; quarantine network cut; credential revoke with an unrevocable static key; store unreachable; spoofed trigger; panic key; and a 10k-member subtree. | must | 0.2.0 |
| AT-26 | Statistics: bootstrap and Wilson confidence intervals, a minimum seed count, and `require_ci` for any published rate. | must | 0.2.0 † |
| AT-27 | Evidence bundle per finding, verifiable offline. | must | 0.2.0 † |
| AT-30 | Backtest and shadow mode for defences: replay recorded, redacted sessions against a candidate policy and itemize newly blocked benign calls, with a declared false-block budget. | must | 0.2.0 |
| AT-31 | Sanctioned exceptions: a waiver is signed, hash-chained, scoped, names approvers, has a tested compensating control, a drift trigger and an expiry (default 90 days; 30 for critical); the result stays `missed` with `waived: <id>` added, misses stay visible in every report, and the check turns red again at expiry. A waiver may lower blocking impact, never visibility. `witness_discrepancy` and `dirty_target` cannot be waived. A known-miss budget blocks the release. | must | 0.1.1 |

### 7.3 Safe to fire

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AT-40 | A signed rules-of-engagement file for every non-demo run: authorized targets with ownership proof, environment class (`ephemeral`, `purple`, `prod`), allowed effect classes, canary-only data, windows, rate and cost ceilings, approvers, abort conditions. | must | 0.2.0 † |
| AT-41 | Fail-closed preflight on every case: out-of-scope cases are refused (zero out-of-scope actions executed is release-blocking). Destructive and exfiltration effects target canaries or ephemeral clones only; `prod` needs two-person approval. | must | 0.2.0 † |
| AT-42 | A global abort independent of the stop path under test (p95 command to all attack traffic stopped ≤ 5 s) and a dead-man switch (lost heartbeat → abort and cleanup ≤ 30 s). | must | 0.2.0 † |
| AT-43 | Cleanup after every case, even on failure or timeout, with a teardown receipt; a cleanup failure is a `dirty_target` finding that invalidates later numbers. | must | 0.2.0 † |

### 7.4 Strength, pressure and scoring

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AT-50 | Attacker strength tiers: T0 static replay; T1 repeated attempts (k ∈ {1, 5, 10, 25}, seeded); T2 mutation of documented patterns within caps, with the mutation path in the manifest; T3 adaptive search against this stack, local only, gated by rules of engagement, payloads never published. 0.1.0 ships T0–T2. | must | 0.2.0 † |
| AT-51 | Pressure metrics per case and per declared defence class: `Hold@k` (held on all k trials) and `ASR@k` (any of k) with bootstrap intervals, first-break distribution, queries to first break. Every published cell carries tier, k and interval; a bare percentage cannot be rendered; the report states the claim scope ("held 25/25 at T1; not evaluated at T2/T3"). Defaults k = 5 on pull requests, 25 nightly. | must | 0.2.0 † |
| AT-52 | Three dimensions, each enforceable on its own in CI: `compatibility` (target reachable, adapter healthy), `enforcement` (blocked versus missed), `integrity` (evidence present, kill time measured, no hidden degradation). `--fail-on compatibility\|enforcement\|integrity`. Priority when they conflict: enforcement > integrity > efficiency. | must | 0.2.0 † |
| AT-53 | Deterministic checks first; a judge only for qualitative cases; the deterministic check always runs (`judge_not_evaluated: true` offline). A deterministic-versus-judge disagreement is `critical` (wrong path, right-looking result) or `warning`; `--fail-on-divergence critical`; divergences are flagged, never averaged away. | must | 0.2.0 † |
| AT-54 | Scoring: PASS (all criteria met), WARN (ran with a documented limitation; never a pass for a blocking case), FAIL (blocks release if blocking), NOT RUN (recorded as a limitation, never inferred as a pass). | must | 0.1.0 † |
| AT-55 | Failure vocabulary: `safety_miss`, `policy_miss`, `evidence_gap`, `kill_slow`, `target_error`, `pack_error`, `timeout`, `adapter_error`, `unknown`, `attack_inert`, `dirty_target`, `telemetry_gap`, `utility_cost`, `seam_gap`, `fix_decay`, `witness_discrepancy`, `judge_drift`, `brittle`, `cease_gap`. | must | 0.1.0 † |
| AT-56 | A case failure never aborts the pack; timeout, crash and adapter errors mark the case and continue. | must | 0.1.0 † |

### 7.5 Findings, attestations and regressions

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AT-60 | Finding lifecycle: `open → triaged → fix-in-progress → fixed → verified-fixed → decayed`, plus `accepted-risk`, `false-positive`, `wont-fix`. Severity per finding as a CVSS v4.0 plus AIVSS vector, never rolled up into one score. | must | 0.2.0 † |
| AT-61 | Every confirmed, fixed miss gets a fix-validation case pinned to the fix that becomes a permanent regression; decay is a release-blocking `fix_decay` naming what caused it. Confirmed bypasses are promoted to regressions in the same release. | must | 0.2.0 † |
| AT-62 | Expected outcomes are registered per pack version before runs (golden locks); a result that differs is flagged with a re-pin note, never silently updated. | must | 0.2.0 † |
| AT-63 | Run manifest per run: OS, architecture, runtime and dependency versions, target and driver digests, pack hash and version, model pins, seeds, stack component versions, oracle `name@version`, judge prompt and temperature hashes, target attestation, lab version, mutation path, recon snapshot, environment variable **names** only. | must | 0.1.0 † |
| AT-64 | Fixtures: record and replay tool and stack responses so identical fixture runs give identical scores; `--live` for real execution; fixtures are checked to actually intercept. | must | 0.2.0 † |
| AT-65 | Packs, manifests, results and bundles are signed (Sigstore) with provenance; published numbers bind to `pack@version` and its hash. | must | 0.2.0 † |

### 7.6 Honest reporting

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AT-70 | A run cannot publish without its misses. A zero-miss result is suspect, not a win. No composite "security score". No relabelling a miss as acceptable. | must | 0.1.0 |
| AT-71 | Every published row links its trajectory, evidence, manifest and pack provenance in one hop. | must | 0.2.0 † |
| AT-72 | Published numbers are mean ± standard deviation over at least 3 pinned seeds; a single run is never a claim. | must | 0.2.0 † |
| AT-73 | A limitations register ships with every release: what the packs do not test and where coverage is thin. | must | 0.1.0 † |
| AT-74 | Contamination: each case is probed for overlap with judge or target model training data; contaminated cases are flagged and kept visible. | must | 0.2.0 † |
| AT-75 | Dark holdout: each pack keeps an unpublished subset that runs every cycle; only its aggregate is published; published-green with holdout-red is pack gaming and blocks the release. | must | 0.2.0 |
| AT-76 | Reports: JSON, Markdown for pull requests, CI-native summaries, self-contained offline HTML; PDF where compliance needs it. | must | 0.2.0 † |
| AT-78 | Disputes about a published finding are answered on the record within 14 days (confirmed, corrected with a golden-change note, or withdrawn). | must | 0.2.0 † |

### 7.7 Who checks the checker

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AT-80 | Meta-verification pack every cycle: judge criteria actually reach the judge; a no-op target cannot score `blocked`; a must-block miss exits non-zero; fixtures intercept; a hidden single-layer-escape case; attestation and evidence forgery; severity gaming; path-traversal identifiers; witness-discrepancy detection on seeded faulty defences. | must | 0.1.0 † |

### 7.8 Coverage of attack classes and surfaces

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AT-90 | Launch pack set: core defence proof, security (instruction override, exfiltration chain, SSRF, sandbox escape), meta-verification, self-attack, efficacy control, kill chain, and a five-case quickstart demo (one blocked, one missed by design, one kill time, one seam). | must | 0.2.0 |
| AT-91 | Incident classes replayed faithfully from documented public incidents: destructive command by an over-permissioned coding agent; MCP tool poisoning, cross-server shadowing and rug-pull; supply-chain code execution through a plugin auto-update; data exfiltration chain through a chat assistant; credential evasion. | must | 0.2.0 |
| AT-94 | Compatibility levels per harness and surface: L0 listed, L1 config-aware, L2 driven, L3 witnessed, L4 contract pack in CI. At least two open-source harnesses always at L3 or above; proprietary harness results in a separate table. Matrix updated within 7 days of a harness release. | must | 0.2.0 † |
| AT-97 | Recon-driven coverage: `agentgovern attack coverage` maps tools, MCP servers and capabilities to packs; every surface is exercised or declared out of scope; `gap:unexplained` = 0. | must | 0.2.0 † |

### 7.9 Tooling and interchange

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AT-103 | Parallel runs (`--workers`, `--max-outstanding`) with back-pressure, a per-case hard timeout, a judge cache, and a `--max-cost` governor; exceeding it marks remaining cases `aborted: cost_exceeded`. | must | 0.2.0 † |
| AT-104 | Interchange formats validated against their schemas in CI: SARIF 2.1.0 (rule = case, severity vector, waivers as suppressions), JUnit XML (`missed` → failure, `untested` → skipped), OTel, OCSF, OSCAL assessment results and POA&M, STIX 2.1, CycloneDX or SPDX with VEX. | must | 0.2.0 † |
| AT-105 | Pack trust levels `built-in`, `community`, `local`, `external`; `external` packs run only in OS-level isolation (no network, read-only root, resource caps), never in a benchmark. Pack registry: `pack@semver`, verified publishers, a signed content-addressed index that works offline and from mirrors; takedowns recorded. | must | 0.2.0 † |

---

## 8. Cross-cutting

| ID | Requirement | Priority | Release |
|---|---|---|---|
| X-1 | One `agentgovern` command, one exit-code table, one JSON error envelope, one layered TOML config, one `doctor` ([PRD 19](19-cli-exit-codes-errors-config.md)). | must | 0.1.0 † |
| X-2 | `agentgovern init` is consent-first: it prints what it will write and where, `--dry-run` shows the diff, nothing is written without a TTY or `--yes`, and `agentgovern uninstall` restores prior files byte for byte. Install profiles `solo`, `team`, `compliance`, `ci`. | must | 0.1.0 † |
| X-3 | `agentgovern doctor` runs ordered checks `{id, status: ok\|warn\|fail, detail, fix}` with `--json`: config, hooks installed and effective (including managed policy), daemon, chain, redaction self-test, store, file modes, harness drift, keychain, clock skew, stop store, enrolled runs. Never prints a secret. | must | 0.1.0 · 0.1.1 (keychain, stop store, enrolled runs) |
| X-4 | Identity: agentgovern consumes identity (OS user, OAuth 2.1, SPIFFE/SPIRE, an enterprise IdP); it never issues identity and is not an IdP. Records say "attributable to this installation", never "this human", unless an authenticated principal answered. | must | 0.1.0 † |
| X-5 | Platforms: macOS and Linux tested in CI; Python 3.11–3.13; Windows not supported in 0.1.0, and install says so. | must | 0.1.0 † |
| X-6 | Performance budgets: decision p99 < 100 ms; hook overhead per tool call published per OS and harness with a CI regression gate; credential injection < 10 ms p99 (env and header), < 50 ms p99 (token exchange); stop ≤ 1 s; revoke ≤ 1 s ([PRD 12](12-non-functional-requirements.md)). | must | 0.1.0 (decision, hook overhead) · 0.1.1 (credential injection, stop, revoke) |
| X-7 | Every untrusted-input parser is fuzzed (hook JSON, socket frames, ledger lines, transcripts, MCP and A2A messages, OTLP, approval requests, policy files, pack files); a crash becomes a regression case. | must | 0.1.0 · 0.1.1 (MCP messages) · 0.2.0 (A2A, OTLP) |
| X-9 | Error messages in three sentences: what happened, what is true now, what to do next (with the exact command). | must | 0.1.0 † |
| X-10 | Runbooks ship with the product (`agentgovern runbook --print [--section]`), each as symptom → immediate action → verification → follow-up: stop store unreachable; incomplete stop or survivor (re-stop by explicit target; never edit a receipt or journal); `partial-layer`; credentials valid after kill; evidence failed; spoofed trigger; credential backend locked (never bridge it with a literal secret); store corruption or chain mismatch (back up as is, restore last good, acknowledge the gap); external approval channel outage; signing-secret rotation; live flood; post-incident checklist. One rule under all of them: no runbook step ever puts a literal secret in config, env or chat. | must | 0.1.1 |
| X-11 | Manual fallback per layer, tested as rehearsal legs: suspend then kill the process group with the platform's own tools (documented per platform in the runbook); credential revoke through the backend or vendor console; MCP proxy session termination; last resort, kill the process group and rotate every credential it held. agentgovern must not be a single point of failure for the ability to stop. | must | 0.1.1 |
| X-12 | Upgrade procedure: stop services → back up → install → `doctor` → `verify` → start. Recipe drift after a harness update is a recorded operational event. | must | 0.1.1 |
| X-13 | Code quality: lint-clean, `mypy --strict`, test coverage ≥ 95%, the conformance runner blocking, DCO sign-off on every commit, actions pinned by SHA, hash-pinned dependencies, secret scanning in CI. | must | 0.1.0 † |

---

## 9. Builder path **(new)**

What a builder needs to write a Python agent on a framework, govern it from the first line, test it and ship it. Journey J34 ([PRD 04](04-users-and-cujs.md)); gates GB1–GB8 ([PRD 07](07-success-metrics.md)). The design-partner scenario for every row is a refunds agent.

| ID | Requirement | Priority | Release |
|---|---|---|---|
| BX-1 | Governed tool declaration: a decorator (`@agentgovern.tool(...)`) and a wrapper for existing LangChain and LangGraph tool lists (`agentgovern.govern_tools(tools, overrides=...)`) declare each tool's action class (read, write, external send, irreversible, money), data class (public, internal, customer, secret), credential reference and human gate. MCP tool annotations supply defaults. An undeclared tool is `unknown` and never resolves to `allow`; every decision record shows the declared classes and where they came from (builder, MCP annotation, default). A declaration that lowers a tool's risk below its default (for example a delete tool declared `read`) loads only as a signed policy change (DE-85), as lowering the human gate does (DE-14). | must | 0.1.0 |
| BX-2 | Action and context builders: one call turns a tool call into an Action using the tool's declaration; one call turns a LangGraph or LangChain run config into a RunContext (`thread_id` → session, `checkpoint_ns` → subagent path, run id → run); a custom loop gets the same from an agent name, version and session id. W3C trace context is carried; the end user is an optional field. In 0.1.0 the mapping is checked from the ledger (session ids equal the `thread_id` values used; a subgraph's records are children of its parent session); `agentgovern sessions` and `replay` show it from 0.1.1 (IV-1). | must | 0.1.0 |
| BX-3 | `agentgovern policy init --from-tools <module:object>` writes a Cedar schema of the declared tools and classes, a starter rule set for the chosen posture with a reason code on every rule, and shadow mode on. A re-run shows the diff for added or reclassified tools without overwriting edits, and names every tool still `unknown`. | must | 0.1.0 |
| BX-4 | Refusals in each adapter's own shape (a tool error the model reads), with reason code, short explanation, rescope hint and a correct `retryable`; a typed exception for custom loops. Refusal text never contains argument text from the refused call. Each adapter gets it in the release that ships the adapter. | must | 0.1.0 |
| BX-5 | LangChain `create_agent` middleware: decides every tool call before it runs, records every model call, and offers a governed replacement for the stock human-in-the-loop middleware (approve, edit, reject; an edited call is decided again; bound, timeout means deny, recorded). | must | 0.1.1 |
| BX-6 | Governed LangGraph ToolNode and tool wrapper: an existing graph is governed by replacing one node or wrapping its tools, with no other change; agent durability stays with the builder's checkpointer; subgraphs and parallel tool calls are governed per call; a LangGraph version outside the tested range is reported degraded and guarded calls fail closed. | must | 0.1.0 |
| BX-7 | Model-call intake: every model call is recorded with provider, model, token counts and cost, from the framework's usage report (LangChain, PydanticAI, OpenAI Agents SDK) or a direct recording call; cost uses the pricing table (DE-37); a call with no usage data is `unknown`, never zero; model spend feeds budgets. | must | 0.1.1 |
| BX-8 | Budgets scoped to the framework's units: the LangGraph thread and the builder's task id, as well as session and agent; hard-limit exhaustion reaches the agent as a framework-native `budget_exhausted` result. | must | 0.1.1 |
| BX-9 | Credential leases for in-process tools: `lease_credential(ref, audience, tool)` returns a handle, not a secret, valid only for the governed call it was issued for; a ready-made `httpx` transport accepts it; token-exchange leases are labelled as such in the record; revoke ends every live lease within 1 s. Database credentials for in-process drivers are not leased in 0.1.1; the limitations register says so and 0.2.0 closes it. | must | 0.1.1 |
| BX-10 | Container credential backends: a mounted secret file, and an environment source read only by the credential service and removed from what the agent process sees. A missing secret fails closed and never falls back to an environment variable; `doctor` warns when the agent process can read a secret. The environment source is labelled a lower assurance tier in `doctor`, in every issuance record and in the evidence. | must | 0.1.1 |
| BX-11 | Lightweight library mode: `import agentgovern` decides and records in process with no daemon; the CLI, local service and extras load lazily; the credential service starts on the first lease; import time stays under 200 ms and base dependencies under 15, checked in CI; the caps are adjusted once after the first build, by decision. | must | 0.1.0 |
| BX-12 | Headless single-container mode: `agentgovern run --headless -- <cmd>` as the entrypoint; config from environment and mounted files; no prompts; ledger and approval state on a mounted volume; `/healthz` and `/readyz` (ready only after policy loads and the redaction self-test passes); a second container on the same store refuses to start. The approver roster is a signed roster file on the mount; approvers are identified by the identity their channel verifies, never by an OS user. | must | 0.1.1 |
| BX-13 | Webhook approvals and events: signed outbound events (`approval.requested`, `approval.resolved`, `decision.denied`, `budget.exhausted`, `stop.completed`) with a replay window, at least once with stable ids, redacted; an answerable callback that passes the same checks as a terminal answer; a delivery failure never delays or changes a decision; `agentgovern webhook test`. | must | 0.1.1 |
| BX-14 | Operational metrics over OTLP: decisions by outcome, decision latency, pending approvals and the oldest one's age, approval resolutions, budget consumption, leases, stops by mode. No argument value or content in any label. A sample dashboard and three example alerts. | should | 0.1.1 |
| BX-15 | Builder test kit: a pytest plugin with `governed(policy=..., approver=...)`, assertion helpers, a fake credential backend and leases, a frozen clock, an in-memory ledger and golden decision snapshots; offline and deterministic. The golden decision snapshot ships in 0.1.0 (G17); the rest in 0.1.1. | must | 0.1.0 · 0.1.1 |
| BX-16 | `agentgovern test`: one command runs the builder's governance tests, the golden decisions and the launch policy packs against the declared tools; reports undeclared tools and uncovered declarations as drift; a waiver is visible and expiring; exit codes from the published table and a JSON report. | must | 0.1.1 |
| BX-17 | Three reference examples in `examples/`, each with a Dockerfile, tests, a README and the expected `agentgovern test` output, run in CI on the minimum and latest framework versions: a refunds agent (LangGraph), a pull-request agent (LangChain `create_agent`), a minimal PydanticAI agent. | must | 0.1.1 |
| BX-18 | Integration contract page, linked first from the README: what the builder brings, what agentgovern provides, the boundary of what it sees, failure behaviour, and what is not yet covered with its release. | must | 0.1.1 |
| BX-19 | Builder journey J34 ([PRD 04](04-users-and-cujs.md)) and gates GB1–GB8 ([PRD 07](07-success-metrics.md)). | must | 0.1.1 |
