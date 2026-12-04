# PRD 10 — Decisions

> **BLUF:** the product decisions these PRDs rest on, and the questions still open. Each accepted decision gets an ADR under `docs/adr/` when the design is written; this list is the index. Open questions are not to be written into any other document as if decided.

## 1. Decided

| ID | Decision | Rationale |
|---|---|---|
| D-1 | One package, one core, one `agentgovern` command | One Action, Decision, ledger and RunContext is what makes the stages work together |
| D-2 | The flow is intake → decide → approve → enforce → record | Every capability is a step or an outcome in one flow, not a separate tool |
| D-3 | 0.1.0 is the first release | Nothing to stay compatible with before it |
| D-4 | Cedar is the policy language | Typed, analyzable, open; no custom language |
| D-5 | No model in the trust path | Determinism; the model cannot argue past a rule |
| D-6 | Fail closed everywhere | No failure leads to allow |
| D-7 | Six decision outcomes: allow, deny, ask, rate_limit, redact, stop | One vocabulary for every enforcement point |
| D-8 | Timeout means deny | An unanswered approval is never permission |
| D-9 | Agents hold references, never secrets; credentials are injected at egress | A context dump yields nothing usable |
| D-10 | Stop mode ladder pause < quarantine < kill; block new first; evidence before termination | Graduated, provable containment |
| D-11 | The ledger hash covers `payload_digest`, not the payload | Tombstones and erasure keep the chain verifiable |
| D-12 | Local-first; every egress opt-in and gated on the redaction self-test | Works offline; privacy by construction |
| D-13 | Attack verdicts come from independent witnesses | A defence's own log is not evidence |
| D-14 | Python 3.11+, macOS and Linux; Windows not in 0.1.0 | Process control and test coverage |
| D-15 | Apache-2.0 | Open, permissive |
| D-16 | 0.1.0 releases on 2026-12-15 | Owner decision |
| D-17 | One agent registry and one session model shared by every stage | An approval, a credential session and a stop must refer to the same agent and session |
| D-18 | Three processes per user: daemon, credential service, per-run supervisor | Separation of duties; the stop survives the daemon |
| D-19 | Every decision records `enforced_by`; an unenforced decision is never shown as enforced | Honest coverage per harness |
| D-20 | Cost from a versioned pricing table stamped on every figure | Reproducible cost and budgets |
| D-21 | Approval is binding, single-use and deadline-bound; answer = claim + authenticated principal; channels render, they do not decide | One answer verifier for every channel |
| D-22 | Credentials: brokered, never stored; never long-lived; never passed through; below the harness | A context dump yields nothing; no harness-specific code |
| D-23 | Stop: block new first; evidence before termination; confirmations, not requests | Provable containment |
| D-24 | Attack results: misses always published; no composite score; per-finding severity vectors | Trustworthy numbers |
| D-26 | Task manifests are approved once and only narrow policy; the human-gate class still asks inside them | Fewer asks without standing permission |
| D-27 | `agentgovern.lock` pins the agent supply chain by digest; drift asks or denies | Rug-pulls never run silently |
| D-28 | Egress control is a host-level forward proxy that never terminates TLS | Works on every OS without a TLS MITM |
| D-29 | Pre-action snapshots restore local files only; remote side effects are never claimed undone | Narrow, honest exception to "no undo" |
| D-25 | Stability tiers 0–3 from 0.1.0 ([PRD 16](16-versioning-and-compatibility.md)) | Stored evidence verifies forever |
| D-30 | Default posture is `balanced`; `strict` and `permissive` ship as presets | Owner default (was O-1) |
| D-31 | Always `ask`: destructive shell, production infrastructure writes, external sends (email, chat, webhooks to outside hosts), secrets write, rotate and revoke, IAM role assignment and key creation, payments above the configured threshold. Always `deny`: unknown tools, `db.drop` and `git.force_push` to protected targets in production, reads of unregistered secret references. Allow with record: reads, file writes inside the project root, local git commits and branches, HTTP GET to allow-listed hosts | Owner default (was O-2) |
| D-32 | Ship the full canonical vocabulary (14 domains incl. `tool`, 60+ verbs; `tool` added 2026-12-03, intake design Q15); organizations can disable domains | Owner default (was O-3) |
| D-33 | Budgets are per session and reset with a new session; a subagent draws on its parent's remaining budget. `balanced` defaults per session: 50 files modified, 100 external requests, $10 spent, 500 tool calls; the hard ceiling is twice the soft limit | Owner default (was O-4) |
| D-34 | Freeze windows can be declared at runtime or in the repo; both are recorded the same way | Owner default (was O-5) |
| D-35 | An unclassified agent stays in probation; after 7 days it is reported as a finding | Owner default (was O-6) |
| D-36 | Rego is not in 0.1.0; Cedar is the only backend. `rego_backend_unavailable` stays reserved for later | Owner default (was O-7) |
| D-37 | Run ids are ULIDs | Owner default (was O-8) |
| D-38 | Activity records 30 days or 1024 MB; stop journals and evidence 90 days hot, then archived; all configurable per class | Owner default (was O-9) |
| D-39 | Stop-evidence trace windows are encrypted at rest by default; receipts are not | Owner default (was O-10) |
| D-40 | `quarantine` freezes new issuance and revokes `prod`-class grants; lower-class grants live until `kill` or their TTL, and the readout lists them | Owner default (was O-11) |
| D-41 | `resume` is allowed without a re-check but needs `--reason` and prints the readout as a warning | Owner default (was O-12) |
| D-42 | Escalate on act covers network attempts and tamper events only | Owner default (was O-13) |
| D-43 | Dual control for `tenant` and `global` stops needs 2 distinct principals in service mode; in the 0.1.0 single-principal shape, `global` stops need the local CLI, the store's OS principal and a typed confirmation | Owner default (was O-14) |
| D-44 | The trust store is per repo (committed), with an optional user-level overlay | Owner default (was O-15) |
| D-45 | Waivers are signed in-product by roster principals in 0.1.0; signatures from an external IdP come with service mode | Owner default (was O-16) |
| D-46 | Discovery-time hiding hides only tools the policy denies in every context; tools that could be asked are never hidden | Owner default (was O-17) |
| D-47 | ~~Claude Code and Codex CLI are the live-verified harnesses for 0.1.0~~ Superseded by D-61; others ship as fixture-verified or documented | Owner default (was O-18) |
| D-48 | Attack CI runs k = 5 on pull requests and k = 25 nightly | Owner default (was O-19) |
| D-49 | T3 adaptive search is not in 0.1.0; when it lands it is local only and never published | Owner default (was O-20) |
| D-50 | `brittle` is a label, not a severity | Owner default (was O-21) |
| D-51 | An approval needs any one roster member by default; `critical`-tier classes need 2 distinct approvers | Owner default (was O-22) |
| D-52 | Pause-the-session at approval expiry is not offered in 0.1.0; expiry is always deny | Owner default (was O-23) |
| D-53 | Public attack tables do not carry waivers; misses show as misses | Owner default (was O-24) |
| D-54 | Judge and attacker models are re-pinned at each minor release or when a pinned model is retired, with a manifest note and re-published numbers | Owner default (was O-25) |
| D-55 | Third-party defence adapters are listed in a generated `docs/reference/adapters.md`, built from conformance results | Owner default (was O-26) |
| D-56 | For agents hosted by a third party, the egress sinkhole is the primary witness and cloud audit logs the secondary | Owner default (was O-27) |
| D-57 | The minimum trace for backtests is OTel GenAI spans carrying tool name, arguments digest and session id; anything less is reported as unreplayable | Owner default (was O-28) |
| D-58 | Attack findings and waivers are kept for their lifetime plus 1 year; run artifacts for 90 days; both configurable | Owner default (was O-29) |
| D-59 | When nothing names an agent, its id is `<harness>:` plus the first 16 hex of sha256 over the canonical JSON array `[harness, project realpath, executable realpath]` (encoding fixed 2026-11-30, [design/base.md](../design/base.md) §5.1); an explicit name in config or the SDK always wins | Owner default (was O-30) |
| D-60 | 0.1.x is split in two. 0.1.0 (2026-12-15) governs a LangGraph agent and Claude Code locally; the intermediate release 0.1.1 completes the builder MVP (ship a governed agent in one container). Every PRD 05 must names its release; musts and gates moved to 0.2.0 keep their ids and targets | Owner decision, 2026-11-30. No milestone had started, with 307 musts planned for 2026-12-15; the split keeps the date with a release that stands on its own |
| D-61 | Claude Code is the one coding agent verified in 0.1.x: guard and approve at 0.1.0, credential and stop at 0.1.1. It is not run live in 0.1.0, so its table cells are at best `fixture-verified` (amended 2026-12-03, design/intake.md Q24). Codex CLI moves to 0.2.0. Supersedes D-47 | Owner decision, 2026-11-30. Claude Code is the owner's daily harness. Amended by the owner on 2026-12-03: no live run, no API key in CI |
| D-62 | Within 0.1.x, a patch release may add features and additive schema fields ([PRD 16 §1](16-versioning-and-compatibility.md)) | Owner decision, 2026-11-30, so 0.1.1 can carry the builder MVP |
| D-63 | The builder path (PRD 05 §9, BX-1 to BX-19), journey J34 and gates GB1–GB8 are added; GB1–GB8 gate 0.1.1 | Owner decision, 2026-11-30, with the release split |
| D-64 | The signed webhook becomes answerable in 0.1.1 through a signed callback (AP-27, AP-40, BX-13); container credential backends join the keychain and file backends in 0.1.1 (EN-19, BX-10); desktop notification and the IDE panel move to 0.2.0 | Owner decision, 2026-11-30, with the release split |
| D-65 | In 0.1.0, the session mapping of the action and context builders (BX-2) is checked from the ledger; `sessions` and `replay` (IV-1) stay in 0.1.1. The LangGraph adapter and library weight are gated in 0.1.0 (GB2, GB3 and GB6 in part) | Owner decision, 2026-11-30, to keep 0.1.0 small while every 0.1.0 feature has a gate |
| D-66 | Event subscriptions (filters, delivery guarantees, the full event vocabulary) move from 0.3.0 to 0.2.0; the 0.1.1 webhook events (BX-13) are the minimal set | Owner decision, 2026-11-30 |
| D-67 | The 0.2.0 framework adapters are CrewAI, Microsoft Agent Framework, Google ADK, LlamaIndex, smolagents and Strands Agents (IN-33); Microsoft Agent Framework replaces AutoGen/AG2 | Owner decision, 2026-11-30 |
| D-68 | Browser and computer-use agents (IN-95) move from 0.3.0 to Later, with Windows | Owner decision, 2026-11-30 |
| D-69 | The 0.2.0, 0.3.0 and later features from the feature notes that had no requirement in PRD 09 are added as `new` roadmap rows: taint from untrusted input, end-user principal, memory and retrieval rules, delegation across services, your app as the approver, sidecar mode (0.2.0); durable workflows, cloud agent identity, hosted-runtime stops, data residency and tenant retention (0.3.0); 1.0 contract stability and LTS, commercial readiness, payment mandates, real-time agents, earned autonomy (Later). They get requirement ids when their release is planned | Owner decision, 2026-11-30 |
| D-70 | The † releases in PRD 05 stand. The 0.1.0 † rows were reviewed on 2026-11-30: eight also have 0.1.1 parts and now name both releases (IN-9, IN-9a, RE-4, RE-32, AT-4, X-3, X-6, X-7); the 0.2.0 † rows (attack runs against a deployed stack) are accepted as they are | Owner decision, 2026-11-30 (was O-1) |
| D-71 | Cut order if 0.1.1 cannot ship all of its musts, easiest to defer first: operational metrics (BX-14); PydanticAI and OpenAI Agents SDK adapters (IN-32); task manifests (DE-80–DE-84); MCP proxy and lockfile (IN-40–IN-43, IN-90–IN-92). Each cut is still recorded as its own decision ([PRD 26](26-ownership.md)) | Owner decision, 2026-11-30 (was O-2) |
| D-72 | G14 (leak-free) and G22 (signed release) gate 0.1.0: G14 over the ledger, receipts and evidence bundles that 0.1.0 writes; G22 through PyPI trusted publishing with signatures, SBOM and provenance | Owner decision, 2026-11-30 (was O-3) |
| D-73 | The lead user is the builder (U6). Claude Code is the harness the team uses itself (dogfood); U1 follows | Owner decision, 2026-11-30 (was O-4) |
| D-74 | Production postures keep two signers (DE-85). A solo builder may use a `single-signer` posture; it is labelled in every record and evidence bundle and is never a production posture | Owner decision, 2026-11-30 (was O-5) |
| D-75 | Credential leases are consistent with the non-goal: the credential service makes its own outbound call and never intercepts or terminates the agent's TLS. The non-goal in [PRD 13](13-non-goals.md) now says exactly that | Owner decision, 2026-11-30 (was O-6) |
| D-76 | In a headless container the approver roster is a signed roster file mounted into the container; each approver is identified by the identity their channel verifies (for example the sender of a signed webhook callback), never by an OS user ([PRD 23](23-approver-identity-and-authority.md)) | Owner decision, 2026-11-30 (was O-7) |
| D-77 | The environment-source backend (BX-10) ships, labelled a lower assurance tier in `doctor`, in every issuance record and in the evidence | Owner decision, 2026-11-30 (was O-8) |
| D-78 | Library weight caps for BX-11 and GB6: import under 200 ms and fewer than 15 base dependencies, measured on the first build and adjusted once, by decision | Owner decision, 2026-11-30 (was O-9) |
| D-79 | Database credentials for in-process drivers are not leased in 0.1.1. The gap is stated in the 0.1.1 limitations register and closes in 0.2.0 | Owner decision, 2026-11-30 (was O-10) |
| D-80 | Recruit the GB8 design partner now. If none has run an agent for a week by release, 0.1.1 ships with GB8 open, published as a miss | Owner decision, 2026-11-30 (was O-11) |
| D-81 | The 0.1.1 date is set at the 0.1.0 release | Owner decision, 2026-11-30 (was O-12) |
| D-82 | Framework adapters ship as extras inside agentgovern-core (one Action model, one release); revisit at 0.3.0 if framework churn forces too many core patch releases | Owner decision, 2026-11-30 (was O-14) |
| D-83 | Reference examples are documentation and test fixtures, never maintained as agents for users to run; this keeps the charter rule "libraries, not agents" | Owner decision, 2026-11-30 (was O-15) |
| D-84 | A tool declaration that lowers risk (for example marking a delete tool `read`) needs a signed policy change, as lowering the human-gate default does (DE-14). Affects BX-1 | Owner decision, 2026-11-30 (was O-16) |
| D-85 | Hook names are checked against each framework's current release before its work starts. Checked on 2026-11-30 for 0.1.0: Claude Code hooks (`PreToolUse`, `PostToolUse`, `PostToolUseFailure`, `PermissionRequest`, `PermissionDenied`, `UserPromptSubmit`, `SessionStart`, `SessionEnd`, `SubagentStart`, `SubagentStop`, `PreCompact`, `PostCompact`, `Notification`, `Stop`) are in the current hooks reference; LangGraph 1.2.24 with `langgraph-prebuilt` 1.1.3 has `interrupt()`, `Command(resume=…)` and `ToolNode(wrap_tool_call=…, awrap_tool_call=…)`. LangChain middleware, PydanticAI deferred tools and the OpenAI Agents SDK tool-approval hook are checked before 0.1.1 work. Checked again on 2026-12-03 before 0.1.0-M2 work: all 14 Claude Code hooks are still documented, and the reference now lists more events that 0.1.0 does not use (the adapter declares them as known gaps); LangGraph is at 1.2.25 with `langgraph-prebuilt` 1.1.3, and `interrupt()`, `Command(resume=…)` and `ToolNode(wrap_tool_call=…, awrap_tool_call=…)` are unchanged | Owner decision, 2026-11-30 (was O-17) |

## 2. Open

New questions are added here and settled by the owner before the work that depends on them starts.

| ID | Question | Options and notes |
|---|---|---|
| O-1 | ~~Are the PRD 05 releases marked † right? They were inferred from what each row is needed for, not taken from a feature note~~ | Settled by D-70 |
| O-2 | ~~Cut order if 0.1.1 cannot ship all of its musts ([PRD 26](26-ownership.md))~~ | Settled by D-71 |
| O-3 | ~~The 0.1.0 gate list in [PRD 07](07-success-metrics.md)~~ | Settled by D-72 |
| O-4 | ~~Lead persona~~ | Settled by D-73 |
| O-5 | ~~Production postures need two signers (DE-85); a solo builder has one~~ | Settled by D-74 |
| O-6 | ~~Credential leases (BX-9) forward through the credential service, which opens its own TLS upstream~~ | Settled by D-75 |
| O-7 | ~~Who is on the approver roster in a headless container, where there is no OS user (BX-12, AP-24, [PRD 23](23-approver-identity-and-authority.md))~~ | Settled by D-76 |
| O-8 | ~~Is the environment-source backend (BX-10) safe enough, given the container runtime still holds the value?~~ | Settled by D-77 |
| O-9 | ~~The import-time and dependency caps for BX-11 and GB6~~ | Settled by D-78 |
| O-10 | ~~Database credentials for in-process drivers~~ | Settled by D-79 |
| O-11 | ~~GB8 needs a design partner~~ | Settled by D-80 |
| O-12 | ~~The 0.1.1 date~~ | Settled by D-81 |
| O-13 | ~~The 0.2.0, 0.3.0 and later feature notes~~ | Settled by D-66 to D-69 |
| O-14 | ~~Framework adapters ship as extras inside agentgovern-core, or as separate repos~~ | Settled by D-82 |
| O-15 | ~~Reference examples (`examples/`, agentgovern-examples) under the charter rule "libraries, not agents"~~ | Settled by D-83 |
| O-16 | ~~Should a tool declaration that lowers risk (for example marking a delete tool `read`) need a signed policy change, as lowering the human-gate default does (DE-14)?~~ | Settled by D-84 |
| O-17 | ~~Framework hook names and hosted-runtime capabilities in the feature notes reflect mid-2026~~ | Settled by D-85 |
