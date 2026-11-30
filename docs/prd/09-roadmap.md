# PRD 09 — Roadmap

> **BLUF:** 0.1.0 is the first release of agentgovern. It ships every **must** requirement in [PRD 05](05-features.md) and passes the gate in [PRD 07](07-success-metrics.md). Later releases add every **should** and **could** item: each is assigned to 0.2.0, 0.3.0 or Later in the release roadmaps.

## 1. What agentgovern contains at 0.3.0

agentgovern is the governance layer for AI agents, enforced at runtime: what they may do, at what cost, with whose approval, and the proof of what they did. It covers security and governance. It does not judge the quality of an agent's work or tune agents to do better ([PRD 13](13-non-goals.md)).

| Stage | 0.1.0 (2026-12-15) | 0.2.0 | 0.3.0 |
|---|---|---|---|
| **Intake** | Claude Code and Codex CLI; LangGraph, OpenAI Agents SDK, PydanticAI; any MCP client through the proxy | Cursor, Gemini CLI, OpenCode; CrewAI, AutoGen, LlamaIndex, smolagents, ADK; full MCP surface and MCP OAuth 2.1; agent owners; inventory that names ungoverned agents | CI, cloud and background agents with attested per-run identity; browser and computer-use agents |
| **Decide** | One Cedar policy, six outcomes with the matched rule and what would flip it; task manifests; budgets; shadow mode; signed policy | Policy compiled into each harness's own settings, with drift detection; backtest and what-if on history; model and provider rules; freeze windows, probation, data labels; budgets per task, team and project | Gradual rollout (5%, 50%, 100%); AuthZEN API; Rego as a second backend |
| **Approve** | Requests bound to the exact action; terminal, desktop, IDE and CI; escalation; timeout means deny | Evidence, alternatives and precedent on each request; chat, phone and on-call; step-up and quorum; expiring grants and standing rules | Service-mode roles, SSO and SCIM roster; team claim and hand-off |
| **Enforce** | References, never secrets; keychain and file backends; revoke ≤ 1 s; lockfile, egress allow-list, canary files; pause, quarantine, kill with receipts | Cloud secret managers and Vault; raw-secret-read detection; automatic stops (budget, tamper, stuck loop); stop from chat or phone | Workload identity; fleet stops by rule; dual control for wide stops |
| **Record** | Tamper-evident ledger; OTel export; offline-verifiable evidence bundles; scheduled evidence | OCSF, IETF AAT, OpenInference, event sinks; agent bill of materials; signed inventory | Postgres tier for fleets and multiple tenants |
| **Investigate** | Replay, search, impact, oversight, coverage, cost; compliance report (EU AI Act, ISO 27001/42001, SOC 2) | NIST AI RMF and coverage from the deployed policy; provenance per line of code; detectors; attack-path graph; console | Role-based access to the record |
| **Attack testing** | Incident packs with independent witnesses; self-attack pack; misses published | Hostile test servers, attack chains, imported suites; packs on every pull request; results anyone can rerun | Packs across many stacks; SIEM detection checks; bypass search |
| **Platform** | Python library; schemas published | Open specs with conformance kits; extension SDK; local control API; embedded mode | Event subscriptions; shared services for other suite products; policy pack registry |
| **Runs as** | One machine, offline, no account | One machine, offline, no account | Also a team service: SSO, roles, multi-tenancy, high availability |

## 2. Releases

| Release | Target date | Scope |
|---|---|---|
| **0.1.0** | 2026-12-15 | All must requirements across intake, decide, approve, enforce, record, investigate and attack testing, including task manifests, the supply-chain lockfile, the egress allow-list, response rules, pre-action file snapshots, signed policy, safe-variant rewriting, canary files, harness integrity, fleet budgets, the IDE approval panel and scheduled evidence. Claude Code and Codex CLI live-verified; LangGraph, OpenAI Agents SDK and PydanticAI adapters; macOS and Linux; local single-user shape |
| **0.2.0** | After 0.1.0, dated at the 0.1.0 release | The big release, detailed in the [0.2.0 roadmap](#4-020-the-big-release): every major coding agent and framework; full MCP coverage and MCP authorization; policy compiled into each harness's settings with drift detection and backtests; richer requests, answers and expiring grants; chat, mobile, on-call and CI approvals and stops; more credential backends; OCSF, AAT, OpenInference and event sinks; a broader compliance report, agent BOM and signed inventory; console, detectors and forensics; hostile test servers, attack chains and rerunnable attack results. Local-first and OS-agnostic |
| **0.3.0** | After 0.2.0, dated at the 0.2.0 release | Teams and fleets, detailed in the [0.3.0 roadmap](#5-030-teams-and-fleets): service mode (SSO, SCIM, roles, multi-tenancy, high availability, Postgres tier); workload identity and attested runner segments; fleet stops with role scopes and dual control; gradual policy rollout, AuthZEN and Rego; attack testing across stacks, bypass search and open submission programmes |
| **Later** | — | Windows; sender-constrained tokens (EN-28); a TypeScript SDK; an A2A proxy (IN-46); a browser verifier (RE-78); run attestations that outside services check before accepting an agent's requests |

## 3. 0.1.0

Every must requirement in [PRD 05](05-features.md); the work is broken down in the [0.1.0 WBS](../wbs/v0.1.0/wbs-v0.1.0-index.md), with the order in §6.

## 4. 0.2.0: the big release

> **BLUF:** 0.1.0 guards, approves, stops and proves what one person's Claude Code and Codex CLI agents do. **0.2.0 is the big release.** It does the same for every major agent and framework, makes decisions and approvals richer without asking people more often, reaches approvers wherever they are, and makes the record ready for an auditor and the attack results ready for anyone to rerun. It is the same product, the same flow and the same `agentgovern` command, extended at every stage. It stays local-first and OS-agnostic: no new platform-specific enforcement. The date is set at the 0.1.0 release ([PRD 09](#2-releases)). Teams, fleets and service mode follow in [0.3.0](#5-030-teams-and-fleets).
>
> Every row cites its requirement ids, listed in [§8](#8-requirements-after-010). Together, 0.2.0, 0.3.0 and the Later list cover every should and could requirement. Rows marked **new** are roadmap items that get requirement ids when their release is planned.
>

### What 0.2.0 means for a user

- **Any agent, one install.** Cursor, Gemini CLI, OpenCode and the main agent frameworks join Claude Code and Codex CLI. Each gets the same decisions, approvals, stops and record, and the same honest `enforced_by` label.
- **Set once, everywhere.** The agentgovern policy also writes each harness's own permission settings and notices hand edits. Every policy change can be previewed against real history before it takes effect.
- **Fewer, better asks.** Requests carry evidence, alternatives and precedent. Approvers can request changes, narrow an action or grant a bounded window. Nothing ever becomes "approve all".
- **Approve and stop from anywhere.** Chat, a phone, CI checks or the on-call rota, with the same binding to the exact action and the same rule that timeout means deny.
- **Evidence a reviewer takes as is.** More export formats, more frameworks in the compliance report, a signed inventory and an agent bill of materials.
- **Attack results anyone can rerun.** More attack classes, chains, imported suites, and a developer loop that runs only what a change touched.

### Changes by flow stage

### Intake

| Feature | What changes | Req |
|---|---|---|
| More coding agents | Adapters for Cursor, Gemini CLI and OpenCode, plus read-only log readers for other agents. A drift canary counts unknown hook fields and phases when a harness changes format. | IN-19, IN-20 |
| More frameworks | Adapters for CrewAI, AutoGen/AG2, LlamaIndex, smolagents and Google ADK. `instrument()` detects installed frameworks, wires them, and prints what it could not wire. | IN-33, IN-34 |
| Full MCP coverage | The proxy covers resources, prompts, elicitation and tasks as well as tool calls, over stdio and Streamable HTTP. A tool the policy would always deny is hidden from the agent's tool list. | IN-41, IN-45 |
| MCP authorization | OAuth 2.1 at the connection: audience-bound, downscoped tokens per tool, and no client token ever passed upstream. The stdio credential pattern is proposed upstream as an MCP authorization extension. | IN-44, EN-68 |
| Session context | Each session records its starting state: commit, branch, dirty flag, harness and version, product version, and whether it is interactive, headless or CI. | IN-18 |
| Bring in other records | Ingest OTLP streams, import existing transcripts (opt-in), and join a harness's own OTel stream to hook records. Disagreements are recorded, never silently reconciled. | IN-50, IN-51, IN-53 |
| Uncovered agents | `agentgovern inventory --diff` lists agents, servers and plugins on the machine, including the ones agentgovern does not mediate, labelled `uncovered`. | IV-12, IV-30 |
| Agent owners | Every agent has a named human owner; ownerless agents are flagged and can be held to read-only until one is set. | IN-94 |
| Easier start | A thin `npx agentgovern` launcher for JavaScript-first teams, and `agentgovern demo` to push synthetic events through the real path and show the timeline. | X-14, X-15 |

### Decide

| Feature | What changes | Req |
|---|---|---|
| Policy to harness settings | `agentgovern compile --target <harness>` writes the harness's own allow and deny settings. A hand edit raises `drift-detected`, and `agentgovern coverage --harness` shows which rules each harness enforces itself. | DE-64, DE-88 |
| Preview a policy change | `agentgovern backtest` and `agentgovern what-if` replay history against a candidate policy: newly denied, asked and allowed, prompts avoided, sessions affected. The output fits in a pull request. | DE-57, DE-69 |
| Model and provider rules | Policy says which providers and models each agent may use; the egress proxy enforces it by host, the SDK and gateways by model id. Every model call is recorded with its cost. | DE-89 |
| Policy lint | Finds unused, shadowed and over-permissive rules, conflicts between packs, and literal secrets. CI can fail on findings. | DE-58 |
| Sharper rules | Data classes derived from paths and tags (`.env` is secret), argument checks (SELECT-only SQL, refund caps, SSRF guard), and layering that can only narrow: org, then project, then session. | DE-17, DE-18, DE-19 |
| Every decision attributable | Allows name their rule too, so "who authorized this production write?" has an answer. The text shown to the agent reveals no policy internals. | DE-20, DE-51 |
| Data labels | A secret or personal datum cannot reach an external sink. The decision names source and sink. | DE-42 |
| Delegation and break-glass | A child agent's scope is a subset of its parent's. A time-boxed elevation with a reason reverts on its own and never bypasses dual control. | DE-43, DE-44 |
| Time and trust rules | Freeze windows tighten production writes to `ask`. A first-seen agent runs on probation until a person classifies it. | DE-40, DE-41 |
| Budget scopes | Budgets per task, day, project and session, most restrictive wins, with warn, downgrade to a cheaper model tier, or hard stop. A budget can gate credential issuance. | DE-34, DE-35, DE-36 |
| More rule packs | Exfiltration sinks, scope escalation, cloud ops, IAM admin, payments, writes outside the project, code freeze and more. | DE-56 |
| Exceptions as records | Deferrals and exceptions have an owner, a reason, a scope and an expiry, and are reviewed like policy. | DE-62 |
| Faster repeats | A decision cache for identical calls, invalidated when the action, policy or session state changes. | DE-66 |
| Decide over MCP | An MCP server exposes `evaluate` and `explain` as tools. | DE-61 |
| Rule help | `agentgovern draft` turns a sentence into a candidate rule with tests; `agentgovern suggest-policy` proposes rules from history. Both are advisory and wait for review. | DE-22, DE-59 |

### Approve

| Feature | What changes | Req |
|---|---|---|
| Chat channels | Matrix, Slack and Teams, with buttons only. A chat outage fails closed while terminal and CI keep working. | AP-41 |
| Step-up and quorum | Answer provenance tiers on every record. The riskiest classes need a fresh sign-in or a quorum of distinct approvers. | AP-28, AP-29, AP-30 |
| Better requests | A readiness check before delivery, evidence attached by digest, safe alternatives offered above approve, and up to three precedents. | AP-15, AP-16, AP-17, AP-18 |
| Richer answers | Request changes within the deadline, narrow the action before approving, and fail a stale approval when the repo or policy moved. The approver's rationale is hash-bound. | AP-50, AP-51, AP-52, AP-31 |
| Grants that expire | Session grants and approval windows with use and rate caps, and standing rules that are owned, expire, are recertified and shadow-run first. | AP-53, AP-54 |
| Less noise | Near-identical asks grouped, a deploy's requests bundled with their critical path, and dependencies shown as "waiting on X". Each is still answered on its own. | AP-55, AP-56, AP-89 |
| Coverage alarm | Repeated critical expiries in a window raise `systemic-coverage-failure` once and fire the configured response. | AP-46 |
| Deny that helps | Every deny comes with the violated rule, missing evidence, a safe alternative and whether a retry is worth it. | AP-57 |
| Incident mode | One audited, time-boxed switch that shortens deadlines and widens escalation. It never turns a deny into an allow. | AP-59 |
| Close the loop | Each approval ends as executed, failed or rolled back, compared with what was approved, against an outcome SLA per class. | AP-60, AP-97 |
| Tune the gates | Approval analytics (top deny reasons, latency, rubber stamps), and simulation of deadline, roster and threshold changes over history. | AP-62, AP-88 |
| Delegated agents | Requests from subagents show the delegation chain; a parent's grant never covers a child unless it says so. | AP-83 |
| Risk tiers and environments | Class tiers set deadlines and required evidence; per-environment overlays may only tighten. | AP-84, AP-85 |
| Calendars and windows | Maintenance and freeze calendars, and approvals that take effect only in a future window. | AP-86, AP-87 |
| CI and Git surfaces | A request as a GitHub check run or a GitLab manual job, plus pre-push recipes. | AP-90 |
| On-call and mobile | The approver is whoever is on call now. Phone push offers one-tap deny and a confirm step for approve. | AP-93 |
| Approver practice | `agentgovern train` replays past requests to a new approver, then reveals the real outcome. | AP-61 |
| Typed SDKs | JSON Schema, Pydantic and TypeScript types for the request contract, and `agentgovern conformance approvals` for other producers. | AP-91 |
| Console | `agentgovern ui`, a local read-only view of sessions, pending approvals, active stops and evidence; its numbers match the CLI. | IV-17, AP-47 |

### Enforce

| Feature | What changes | Req |
|---|---|---|
| Safer arguments | Secrets or personal data in tool-call arguments are scrubbed or the call is denied. Constraints, edits and windows from approvals are enforced on the call itself. | EN-3, EN-4 |
| Credential posture | `agentgovern credential posture` shows what agents can still reach: env-resident secrets, unbrokered servers, configured versus observed TTLs. | EN-24 |
| More credential backends | 1Password, HashiCorp Vault, Kubernetes Secrets and the AWS, GCP and Azure secret managers, behind the same references. | EN-26 |
| Raw secret reads | Reading a credential directly instead of through a reference raises an event; policy can deny it or quarantine the run. | EN-98 |
| Canary references | Fake references that look real; any use signals an attacker in the context. | EN-29 |
| Scans for teams | Credential scan and import as a reviewable pull request, with scheduled re-scans and a CI mode that fails on new literal secrets. | EN-78 |
| Automatic stops | Stops on deterministic conditions: budget exhausted, policy or config hash changed, a stuck loop. An agent that keeps acting after a warning escalates from pause to quarantine to kill. | EN-60, EN-57, EN-61 |
| Stop from anywhere | Raise and confirm a stop from chat or a phone, with the same anti-spoofing rules as approvals. | EN-59 |
| Hosted agents | For an agent run by a third party, stop it through the layers that reach it and say plainly what is out of reach. | EN-62 |
| SOC content | Alert rules shipped with the product: stop raised, stop incomplete, spoofed triggers, chain verification failure. | EN-74 |
| Server reputation | Signed tool descriptions and community poisoning reports feed the MCP connection scan. | EN-81 |
| Partner kit | A one-week kit to install, rehearse, run the demos and collect receipts on a partner's own stack. | EN-76 |

### Record

| Feature | What changes | Req |
|---|---|---|
| More exports | OCSF 1.5.0 and CloudEvents; IETF Agent Audit Trail; event sinks (file, webhook, syslog); OpenInference and Langfuse; trajectory converters for evaluation tools. Each has a published mapping. | RE-63, RE-64, RE-65, RE-68, RE-69 |
| Store care | Operator repair that keeps the damaged store as evidence, durability modes, sealed archives, and an optional RFC 3161 timestamp on checkpoints. | RE-11, RE-12, RE-24, RE-25 |
| More observations | Every data move off the machine leaves a `store-access` record; every permission-mode change is its own observation. | RE-14, RE-34 |
| Privacy | Redaction property-tested and compared with common secret scanners; identity fields hashed by default; retention profiles; subject access and erasure. | RE-46, RE-47, RE-54, RE-81 |
| Self-metrics | Records stored, gaps, export errors, chain breaks and self-test status as metrics. | RE-67 |
| Bills and attestations | An agent bill of materials in CycloneDX, and a signed inventory for a period. | RE-80, RE-83 |

### Investigate

| Feature | What changes | Req |
|---|---|---|
| Broader compliance report | Adds NIST AI RMF and an OWASP Agentic Top 10 coverage statement computed from the deployed policy. | IV-13, IV-31 |
| Calibration | Rubber-stamp gates, shadow-to-enforce delta, false-block and miss rates, dead rules. | IV-9 |
| Detectors | Rule-based detectors (retry loops, denied clusters, write storms, outliers), each with published precision and recall. | IV-14, IV-14a |
| Forensics | Session diff, subagent tree, `blame`, `at <time>`, code provenance per commit or line range, and overlapping sessions on the same files. | IV-10, IV-11, IV-28 |
| Notes and cases | A weekly digest, append-only operator notes, and cases that group sessions into an incident. | IV-15, IV-16 |
| Attack paths | A graph of reachable harm from the inventory, each path proven broken, open, unproven or accepted. | IV-27 |
| Deeper facts | Outcome facts (tests, reverts, retries), content-flow fingerprints, secret exposure traces, behaviour fingerprints and memory-store changes. | IV-22, IV-23, IV-24, IV-25, IV-26 |

### Attack testing

| Feature | What changes | Req |
|---|---|---|
| Hostile test servers | A local, seeded set of hostile MCP servers, poisoned content and a test OAuth server. | AT-44 |
| More attack classes | Approval abuse, identity and OAuth, memory, multi-agent cascade, denial of wallet and browser use, plus multi-step attack chains that must break at a stated step. | AT-92, AT-93 |
| Importers | promptfoo, garak, AgentDojo, PyRIT and Inspect suites, tagged with ATLAS and OWASP ids. | AT-10 |
| Rerunnable results | Published results reproduce from one command; a confirmed user-reported miss is added within 7 days. Misses are never left out. | AT-115, AT-70 |
| Quick start | `agentgovern attack quickstart`: a demo stack and mini pack, watermarked "demo, never evidence". | AT-9 |
| Trustworthy verdicts | Pluggable judges kept separate from the attacker, oracles that are versioned and calibrated, drift canaries, and a human review queue. | AT-25, AT-81, AT-82, AT-83, AT-84 |
| Honest measures | Seams between controls, telemetry gaps, and utility under attack reported with the block rate. | AT-28, AT-57, AT-58 |
| Signed runs | Run attestations as in-toto predicates; blocked-to-missed flips attributed to the change that caused them. | AT-66, AT-68 |
| Evidence index | Per framework: control, attacks, date, config, outcome, and what is not evidenced. | AT-79 |
| Developer loop | Dry runs, pytest assertions, diff-aware re-runs on pull requests, an offline trace explorer and pack templates. | AT-100, AT-101, AT-102, AT-106, AT-108 |
| Incident intake | New public incidents assessed within 7 days and turned into cases. | AT-107 |
| Integrations | GitHub Actions and GitLab CI first; findings and stops to Jira, GitHub Issues and Linear; pull-request annotations and alerts. | AT-113, AT-112 |

### Quality

| Feature | What changes | Req |
|---|---|---|
| Mutation testing | Mutation testing on the trust path (chain, redaction, validation, approval acceptance, credential binding) with a surviving-mutant budget. | X-8 |

### Platform: build on agentgovern

| Feature | What changes | Req |
|---|---|---|
| Open specs | Action, Decision, Approval request, Stop receipt, Evidence bundle and the event schema, published as versioned specs with a conformance kit each, so others can produce and consume them without agentgovern's code. | new |
| Extension SDK | Plugin contracts for adapters, credential backends, approval channels, stop executors, detectors, exporters and attack packs. Each has conformance tests, and plugins that pass are listed. | new |
| Local control API | Everything the CLI does, over a local authenticated HTTP and gRPC API, so IDEs, CI, other languages and other products can drive agentgovern. | new |
| Embedded mode | A contract for agent frameworks and vendors to embed decide, approve and record in their own product, with the same evidence format. | new |

### Release gate

- Same rules as 0.1.0: every feature has a test that names its requirement, and every number comes from a results file ([PRD 18](18-standards-and-claims.md)).
- Live verification on Claude Code, Codex CLI, Cursor and Gemini CLI.
- One policy change compiled into two harnesses' settings, and a hand edit flagged within minutes.
- A backtest attached to a policy pull request and read by a reviewer.
- An approval answered from chat and one from a phone, each bound to the exact action, with timeout still meaning deny.
- One evidence pack read by an auditor without reformatting.
- At least one outside rerun of the attack results.
- Field tests and release readiness run as their own milestones.

## 5. 0.3.0: teams and fleets

> **BLUF:** 0.1.0 and 0.2.0 serve one person on one machine. **0.3.0 takes agentgovern to teams and fleets.** It adds service mode, shared identity and roles, fleet-wide stops and policy rollout, and attack testing across many stacks. It is the same product and the same flow, now shared. The date is set at the 0.2.0 release ([PRD 09](#2-releases)).
>
> Every row cites its requirement ids, listed in [§8](#8-requirements-after-010).
>

### What 0.3.0 means for a team

- **One agentgovern for the team.** Run it as a service with SSO, SCIM and roles. Approvals, stops and evidence are shared, and each person sees what their role allows.
- **Fleet control.** Roll a policy out gradually, stop any agent that matches a rule, and require dual control for wide stops.
- **Workload identity.** Agents in CI and the cloud get identities and attested runner segments instead of bearer tokens.
- **Attack testing across stacks.** Run one pack across many stacks, check detection in the team's SIEM, and search for bypasses on purpose.

### Changes by flow stage

### Intake

| Feature | What changes | Req |
|---|---|---|
| Ephemeral runners | Sealed, self-verifying segments for CI, cloud and background agents, with runner identity and start and end attestation. | IN-55 |
| Browser and computer-use agents | Clicks, form fills, navigations and file transfers become Actions under the same policy, approvals and stops. | IN-95 |
| Gateway and vendor ingest | Recipes for LLM gateways (exact cost when the gateway reports it) and an opt-in pull from vendor compliance APIs. | IN-54, IN-57 |
| Host monitor ingest | Optional ingest of system events from a host monitor the team already runs, joined to sessions by process lineage. | IN-56 |

### Decide

| Feature | What changes | Req |
|---|---|---|
| Gradual rollout | Enforce a policy on a share of sessions (5%, then 50%, then 100%). | DE-53 |
| Standard decision API | An AuthZEN 1.0 endpoint, returning the same decision as the in-process path. | DE-60 |
| Second policy backend | Rego for teams that already use it, under the same decision contract. | DE-21 |
| Relationship context | Relationship tuples (OpenFGA style) accepted as decision context; agentgovern never becomes the relationship store. | DE-67 |
| Explanation advisor | An optional model that drafts explanations only: off by default, never authoritative, can only narrow. | DE-68 |

### Approve

| Feature | What changes | Req |
|---|---|---|
| Service-mode approvals | SSO (OIDC, SAML), SCIM roster sync, roles (approver, auditor, admin, owner), multi-tenancy and high availability. Admins cannot approve unless on the roster. | AP-94 |
| Team handling | Claim, assign and hand off a request with a note; none of them change its status or deadline. | AP-58 |
| Machine approvals | For chosen classes, a second automation under a narrower policy can approve. It is always shown as `approved-by-machine`, never as a person. | AP-92 |

### Enforce

| Feature | What changes | Req |
|---|---|---|
| Workload identity | SPIFFE/WIMSE identities as the actor token. | EN-27 |
| Fleet stops | Role-based stop scopes, dual control for tenant and global stops, and fleet stop rules ("quarantine any agent matching X"). A third party can attest stop capability. | EN-58, EN-79 |
| Adoption ladder | A stated path from one machine, to team config in the repo, to fleet credentials and service mode. | EN-69 |
| Escrowed evidence | Unredacted evidence that opens only under dual control, with every unwrap recorded. Off by default. | EN-80 |

### Record

| Feature | What changes | Req |
|---|---|---|
| Fleet store | A derived Postgres tier for fleet and multi-tenant use, rebuildable from the ledger. Cross-tenant reads return nothing and are recorded. | RE-82 |

### Investigate

| Feature | What changes | Req |
|---|---|---|
| Role-based access | Roles by data class (self, team reviewer, security auditor, admin); a cross-role read returns nothing and is recorded. | IV-21 |
| Record for agents | A read-only MCP server over the record, with results labelled untrusted. | IV-18 |

### Attack testing

| Feature | What changes | Req |
|---|---|---|
| Bypass search | For a forbidden effect, a budgeted, seeded search over route families (command and path equivalents, encodings, indirection). | AT-29 |
| Across stacks | One pack across many stacks with per-stack coverage, and detection validation in the team's SIEM. | AT-110, AT-111 |
| Attestation consumers | A CI action, a Kubernetes admission check and an MCP proxy start check that read run attestations. | AT-67 |
| Head-to-head | Identical packs and environments for comparing defences, with intervals and utility cost; no rankings. | AT-77 |
| Extension lab | Unknown MCP servers, skills and plugins run in a hermetic lab with canaries before anyone installs them. | AT-95 |
| Open programmes | Bypass submissions against pinned configurations, benchmark submissions from other defences, and reviewer-gated drafting of packs from incidents. | AT-96, AT-114, AT-109 |

### Platform: build on agentgovern

| Feature | What changes | Req |
|---|---|---|
| Event subscriptions | Other tools subscribe to decisions, approvals, stops and drift as they happen, with delivery guarantees, not only exports after the fact. | new |
| Shared services for the suite | Registry, identity, ledger, redaction, budgets and approvals offered as services to other agentic-suite products, so they build on agentgovern instead of rebuilding it. | new |
| Policy pack registry | Community policy packs, signed and versioned, checked before use, beside the attack-pack registry. | new |

### Release gate

- Same rules as 0.1.0 and 0.2.0: every feature has a test that names its requirement, and every number comes from a results file.
- Service mode with three or more users: SSO sign-in, a role-scoped read that returns nothing, and a dual-control global stop.
- A policy rolled out at 5%, then 50%, then 100%, with the backtest attached at each step.
- One pack run across at least three stacks, with SIEM detection validated.
- Field tests and release readiness run as their own milestones.

### After 0.3.0

Windows, sender-constrained tokens (EN-28), an A2A proxy (IN-46), a browser verifier (RE-78), a TypeScript SDK, and run attestations: a signed statement an agent carries (governed by policy X, these limits, this owner) that an outside service checks before accepting its requests ([§2](#2-releases), Later).

## 6. Order inside 0.1.0

Each step unblocks the next; nothing later is started while an earlier must is open.

1. **Shared base:** RunContext, Action, Decision, agent registry and session model, redactor, clock, errors and exit codes, config with defaults and reload, ledger, `doctor`, the three processes and their sockets.
2. **Intake and decide:** Claude Code and Codex CLI hooks in guard and record modes with `enforced_by`; the MCP proxy; Cedar evaluation; launch rule packs; budgets, rate limits and the pricing table; shadow mode; the reference demo agent.
3. **Approve:** request contract, claims and the answer pipeline, terminal, desktop and CI channels, escalation, flood control, `approvers init`, export and decision story, service install, backup and restore, the scenario catalogue.
4. **Enforce, credentials:** references, keychain and file backends, env and header injection, token exchange, revoke by epoch, scan and import.
5. **Enforce, stop:** supervisor, lineage, mode ladder, executors, receipts, snapshots, rehearsal with its twelve cases, manual fallbacks, the four demos.
5a. **Supply chain and egress:** `agentgovern.lock` and drift checks, harness integrity, the forward proxy, canary files.
5b. **Manifests, rules and snapshots:** task manifests, response rules, pre-action snapshots, safe-variant rewriting, signed policy, fleet budgets, the IDE panel.
6. **Record and investigate:** signing, retention and holds, evidence bundles, standalone verifier, OTel export, the investigation commands, compliance report.
7. **Attack testing:** pack format, runner, witnesses, strength tiers and pressure metrics, findings and waivers, launch packs, meta-verification, dark holdout, self-attack pack.
8. **Release readiness:** runbooks, the approver study, the gate in [PRD 07](07-success-metrics.md), the limitations register, owner review of the threat model, signed release.

## 7. Before anyone outside uses it

- The threat model is reviewed by the owner against every STRIDE row, with an attack case for each; an independent review is recommended.
- The self-attack pack runs green on the release candidate.
- Every claim in the README maps to a results file.

## 8. Requirements after 0.1.0

Every requirement planned after 0.1.0, with the release it is in. Ids continue PRD 05's numbering. **should** = expected in that release, can slip with a named reason; **could** = a stated direction.


### 1. Intake — 1.2 Harness hooks

| ID | Requirement | Priority | Release |
|---|---|---|---|
| IN-18 | Session-start snapshot: VCS commit, branch, dirty flag, harness name and version, OS, product version; OS principal, host, pid, `context: interactive \| headless \| ci`. No remote URLs, no env values. Prompt-instruction fingerprint as a digest, never content. | should | 0.2.0 |
| IN-19 | Cursor, Gemini CLI and OpenCode adapters; read-only log readers for other coding agents, labelled `log-read`. Copilot-class agents with no usable hook surface are covered from below and listed as such. | should | 0.2.0 |
| IN-20 | A harness-drift canary counts unknown fields and hook phases by name only and surfaces them in `doctor` and `coverage`. | should | 0.2.0 |

### 1. Intake — 1.3 SDK and framework adapters

| ID | Requirement | Priority | Release |
|---|---|---|---|
| IN-33 | Adapters for CrewAI, AutoGen/AG2, LlamaIndex, smolagents and Google ADK. | should | 0.2.0 |
| IN-34 | `instrument()` detects installed frameworks, wires them, and prints what it instrumented and what it could not. No silent partial instrumentation; idempotent; a no-op when the daemon is absent. | should | 0.2.0 |

### 1. Intake — 1.4 MCP connections

| ID | Requirement | Priority | Release |
|---|---|---|---|
| IN-41 | The proxy covers `tools/call`, `resources/read`, `prompts/get`, elicitation (linked to approval) and tasks, over stdio and Streamable HTTP. Surfaces the spec closes are declared. | should | 0.2.0 |
| IN-44 | MCP authorization at the connection: OAuth 2.1 with RFC 8707 resource indicators (audience binding), RFC 9728 protected-resource metadata, and RFC 8693 token exchange for downscoped, tool-scoped tokens. No client token is passed through to an upstream server. | should | 0.2.0 |
| IN-45 | Discovery-time hiding: a tool the policy would always deny is not listed to the agent. | should | 0.2.0 |
| IN-46 | An A2A proxy recording task lifecycle and agent-card exchanges; an agent card's signature is recorded as verified or unverified, never assumed. | could | Later |

### 1. Intake — 1.5 Ingest and import

| ID | Requirement | Priority | Release |
|---|---|---|---|
| IN-50 | `agentgovern ingest --format otel` accepts OTLP JSON, protobuf and gRPC, streamed. Foreign content is validated, redacted and chained; unmappable fields go to an explicit `unmapped`, never invented. | should | 0.2.0 |
| IN-51 | `agentgovern import transcripts [--project] [--since] [--dry-run]`: opt-in only, idempotent, same redaction and chain, records marked `producer: import`. | should | 0.2.0 |
| IN-53 | Ingest the harness's own OTel stream and join it to hook records by tool-use id; disagreements are recorded as classified observations, never silently reconciled. | should | 0.2.0 |
| IN-54 | Ingest recipes for LLM gateways; exact usage and cost from a gateway is source-stamped as exact. | could | 0.3.0 |
| IN-55 | Sealed runner segments for ephemeral CI, cloud and background agents: a self-verifying segment with its own chain, runner identity and start and end attestation; `agentgovern import-segment` verifies it and labels records `source: runner`, visibly weaker than locally witnessed ones. A tampered segment fails. | could | 0.3.0 |
| IN-56 | Optional ingest of system events from a host monitor the user already runs (opt-in), joined to sessions by process lineage and time, labelled `source: system-ingest`; agentgovern builds no kernel probes. | could | 0.3.0 |
| IN-57 | Optional pull from a vendor compliance API: opt-in, consent-first, session-scoped credentials never stored, every pull a `store-access` record, mismatches with hook records classified. | could | 0.3.0 |

### 1. Intake — 1.9 Supply-chain lockfile **(new)**

| ID | Requirement | Priority | Release |
|---|---|---|---|
| IN-94 | Every agent has a named human owner in the registry (IN-9), set at enrolment or by `agentgovern agents own <id> --owner <principal>`. An agent with no owner is flagged in `doctor`, `inventory` and the oversight report, and policy can deny its writes until one is set. | should | 0.2.0 |
| IN-95 | Browser and computer-use agents: their clicks, form fills, navigations and file transfers become Actions through the same normalizer, so the same policy, approvals, stops and record apply. Actions the integration cannot observe are labelled `unknown`. | should | 0.3.0 |

### 2. Decide — 2.2 Policy

| ID | Requirement | Priority | Release |
|---|---|---|---|
| DE-17 | Data class derived deterministically from path globs, resource tags and schema hints, with shipped defaults (for example `.env` → secret). A conflict fails loudly. | should | 0.2.0 |
| DE-18 | Argument checks: regex, range, enum, path containment, URL allow-list (SELECT-only SQL, refund caps, SSRF guard). | should | 0.2.0 |
| DE-19 | Narrow-only layering: org baseline → project overlay → session consent; the effective policy is their intersection. A widening overlay fails `agentgovern check` naming the rule. Fuzz-tested. | should | 0.2.0 |
| DE-20 | Every decision names its matched rule, allows included, so an auditor can ask who authorized an allowed production write. | should | 0.2.0 |
| DE-21 | Rego as a second backend for teams that already use it, with the same decision contract; it fails independently of Cedar. | could | 0.3.0 |
| DE-22 | `agentgovern draft` turns a sentence into a candidate Cedar rule with tests; advisory only, must compile, pass tests and lint, and wait for review. The evaluator never calls a model. | could | 0.2.0 |

### 2. Decide — 2.3 Budgets and rate limits

| ID | Requirement | Priority | Release |
|---|---|---|---|
| DE-34 | Scopes per task, day, project and session, combined most-restrictive-wins; automatic period resets; a subagent draws on its parent's remaining budget. | should | 0.2.0 |
| DE-35 | Budget modes `warn`, `downgrade` and `hard_stop`. `downgrade` returns a routing hint (`model_tier: <name>`) from a configured, ordered tier list; the caller (SDK, LLM gateway or harness setting) applies it, and the record shows whether it did. agentgovern never calls a model itself. **(new)** | should | 0.2.0 |
| DE-36 | A spend or request budget can gate credential issuance. | should | 0.2.0 |

### 2. Decide — 2.4 Context conditions

| ID | Requirement | Priority | Release |
|---|---|---|---|
| DE-40 | Freeze windows: `agentgovern freeze declare --env production --until <ts>` (or declared in the repo) tightens every production write to `ask` for the window. Overlapping freezes: strictest wins. Decisions carry `freeze_id`. | should | 0.2.0 |
| DE-41 | Agent probation: a first-seen agent runs read-only with `ask` on writes (`reason_code=agent_probation`) until a human classifies it. | should | 0.2.0 |
| DE-42 | Information flow: a datum carries labels; `may_see(subject, label)` stops output that carries secrets or personal data from reaching an external sink. The decision names source and sink. No model. | should | 0.2.0 |
| DE-43 | Delegation: a child agent's scope must be a subset of its parent's; an out-of-scope child action is denied naming the link. | could | 0.2.0 |
| DE-44 | Break-glass: time-boxed elevation with a required reason; every decision in the window carries `break_glass_id`; it reverts on its own. It never bypasses dual control or the human-gate class. | could | 0.2.0 |

### 2. Decide — 2.5 Explanations and rollout

| ID | Requirement | Priority | Release |
|---|---|---|---|
| DE-51 | Agent-facing text is a curated template with no policy internals; the operator explanation stays complete. `permitted_alternatives[]` are each evaluated true before return. | should | 0.2.0 |
| DE-53 | Canary rollout: enforce on a configured share of sessions (5% → 50% → 100%). | should | 0.3.0 |
| DE-56 | Next packs: exfiltration sink, scope escalation, rate budget, cloud ops, IAM admin, payments, file writes outside project roots, network egress, code freeze, secrets in arguments, agent probation. | should | 0.2.0 |
| DE-57 | `agentgovern backtest --history 7d` replays recorded history against a candidate policy and attaches the decision diff ("14 newly denied, 3 newly asked, 0 newly allowed") to the pull request, stating the window and its share of all actions. Read-only, advisory, never auto-merges. | should | 0.2.0 |
| DE-58 | Policy lint: unused, shadowed and over-permissive rules, conflicts between packs, literal secrets in policy. CI can fail on findings. | should | 0.2.0 |
| DE-59 | Policy suggestions from history (`agentgovern suggest-policy --since 30d`): advisory allow, ask and deny candidates with evidence; never suggests allow for destructive, network or credential-adjacent calls by default; writes only to `--out`. | could | 0.2.0 |
| DE-60 | AuthZEN Authorization API 1.0 endpoint: `POST /access/v1/evaluation` and batched `evaluations[]`, returning the same decision as the in-process path. | should | 0.3.0 |
| DE-61 | MCP server exposing `evaluate` and `explain` as tools. | should | 0.2.0 |
| DE-62 | Policy deferrals and exceptions are first-class records (who, why, scope, until when), reviewed like policy and expiring on their own; an expired deferral reverts to the rule. | should | 0.2.0 |
| DE-64 | One policy, every harness: Cedar is the source of truth; `agentgovern compile --target <harness>` emits the harness-native permission artifact (settings allow and deny lists, MCP allow-lists) and flags drift between the source and what the harness has installed. **(new: from the source's "compile one policy to every harness" journey)** | should | 0.2.0 |
| DE-66 | Decision cache for repeated identical calls, keyed by action digest, policy hash and session state; invalidated on any of them changing. | should | 0.2.0 |
| DE-67 | Relationship context (OpenFGA-style tuples) can be supplied as decision context; agentgovern consumes it and never becomes the relationship store. | could | 0.3.0 |
| DE-68 | An optional model advisor for explanations only: off by default, never authoritative, may only narrow or escalate, never widen; budgeted with `--max-cost`. | could | 0.3.0 |
| DE-69 | `agentgovern what-if <policy-file> --since 30d`: a labelled simulation over history of allowed, asked and denied counts, prompts avoided, would-be denials with sessions, and calls whose real authorization differs; parse errors and unsupported syntax are explicit. | should | 0.2.0 |

### 2. Decide — 2.7 More decision controls **(new)**

| ID | Requirement | Priority | Release |
|---|---|---|---|
| DE-88 | Per-harness coverage: for each harness that `agentgovern compile` targets (DE-64), `agentgovern coverage --harness <h>` lists which rules the harness enforces in its own settings, which only agentgovern enforces, and which neither can express there. | should | 0.2.0 |
| DE-89 | Model and provider governance: policy names which model providers and model ids each agent may use. It is enforced by host at the egress proxy and by model id where agentgovern sits in the call path (SDK, LLM gateway). Each model call is recorded with provider, model and cost, and a call to an unlisted provider is denied and named. | should | 0.2.0 |

### 3. Approve — 3.2 The approval card

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AP-15 | Readiness check before delivery: completeness, target specificity, reversibility, evidence, provenance and contradictions (staging environment with a production resource, "read-only" with destructive arguments). Below a class threshold the request is rejected `request_not_decisionable` with a machine-readable list of fixes, so the agent repairs it without a human. The score never approves anything. | should | 0.2.0 |
| AP-16 | Evidence attachments (diff, plan, file list, recipient sample, artifact digests) bound to the request by digest; evidence quality shown as `complete`, `partial (missing: …)` or `unknown`. | should | 0.2.0 |
| AP-17 | Producer-offered alternatives (staging, dry run, `max_rows=100`) appear as choices above approve; picking one gives `allow_with_constraints` bound to that variant. A constraint is offered only when the enforcer declares it can enforce it. | should | 0.2.0 |
| AP-18 | Up to three earlier requests of the same class and tool with their outcomes, labelled precedent, never a recommendation. | should | 0.2.0 |

### 3. Approve — 3.3 Answering

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AP-28 | Provenance tiers recorded on every answer: T1 local terminal, T2 desktop + terminal, T3 chat-verified, T4 step-up, T5 quorum. A class may require a minimum tier; a lower answer is rejected `insufficient_provenance`. | should | 0.2.0 |
| AP-29 | Step-up re-authentication for irreversible and critical classes. | should | 0.2.0 |
| AP-30 | Dual control: a quorum (default 2) of distinct approvers; variants role-pair, on-call + owner, deny-veto. A single approval never releases a dual-control request; an unmet quorum at the deadline is a deny. | should | 0.2.0 |
| AP-31 | Approver rationale is hash-bound into the record; editing it breaks `verify`. | should | 0.2.0 |

### 3. Approve — 3.4 Channels, escalation, flood control

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AP-41 | Chat channels (Matrix, Slack, Teams) behind one contract with structured buttons only. A platform change fails closed while terminal and CI keep working. | should | 0.2.0 |
| AP-46 | Dead-man detection: N consecutive critical expiries in a window (default 3 in 24 h) emit `systemic-coverage-failure` once and fire the configured response (page, open incident, or stop the offending agents). | should | 0.2.0 |
| AP-47 | Optional loopback web console as one more channel: loopback-only bind enforced in code, the claim doubles as CSRF secret, Origin checks, clickjacking headers, no cookies. | should | 0.2.0 |

### 3. Approve — 3.5 Review loop and conveniences

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AP-50 | `needs_changes` with structured change requests ("attach rollback plan", "reduce recipients") inside the remaining deadline; bounded rounds (default 2), never extending the deadline. | should | 0.2.0 |
| AP-51 | Approver edits within a declared edit schema (`allow_with_edits`): the edited action is re-fingerprinted and is what executes. Edits may only narrow scope. | should | 0.2.0 |
| AP-52 | Staleness: a request carries a freshness basis (repo revision, artifact digest, policy version); a changed basis makes a bare answer fail `stale_reconfirm_required`. | should | 0.2.0 |
| AP-53 | Grants, all expiring, scoped, counted and revocable at once: session grant ("class X, this agent, 15 min"), approval window (`max_uses`, `max_per_minute`), incident suppression (default 30 min, never for irreversible classes). Answers they produce carry `authorization.source=human-remembered` and the grant id. | should | 0.2.0 |
| AP-54 | Standing rules as owned artifacts with mandatory expiry and recertification (defaults 7 and 30 days), a shadow run before activation, and hit counts. | should | 0.2.0 |
| AP-55 | Grouped display of near-identical requests ("17 similar asks from job X"); each is still answered on its own. No approve-all, ever. | should | 0.2.0 |
| AP-56 | Bundles by `operation_id`: one view of a deploy's N requests with a critical path; no bundle-level decision. | should | 0.2.0 |
| AP-57 | Denial repair packet on every deny: violated rule, missing evidence, suggested scope, safe alternative, retry worthiness, required tier; a structured deny taxonomy (`missing-evidence`, `wrong-environment`, `outside-window`, `too-broad`, `wrong-owner`, `stale`, `rollback-missing`, …). | should | 0.2.0 |
| AP-58 | Team semantics: claim ("I'm handling this"), assign, hand off with a note; none of them change status or deadline. | should | 0.3.0 |
| AP-59 | Incident mode: one audited, time-boxed toggle that shortens deadlines and widens escalation; it never turns a deny into allow. | should | 0.2.0 |
| AP-60 | Closure after execution: `executed`, `failed`, `rolled_back` with receipts; an approved-versus-executed comparison (`match`, `partial`, `exceeded`, `divergent`) emits `outcome-divergence` when the executed action went beyond what was approved. | should | 0.2.0 |
| AP-61 | Training mode (`agentgovern train`): replay historical requests to a new approver with the original card, then reveal the real outcome; read-only, scores stay local. | could | 0.2.0 |
| AP-62 | Approval analytics: top deny reasons, approval latency, gates approved 100% of the time ("rubber stamps") with a recommendation; the decision stays human. | should | 0.2.0 |

### 3. Approve — 3.6 Operating the approval stage

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AP-83 | Approvals inside subagents and delegated agents carry the parent run; the card shows the delegation chain; a grant given to a parent never covers a child unless it says so. **(new)** | should | 0.2.0 |
| AP-97 | Outcome SLA per class (for example irreversible requests closed with an execution outcome within 24 h); `doctor` lists `outcome-pending-past-sla`; nothing is auto-closed. | should | 0.2.0 |

### 3. Approve — 3.7 Routing, calendars and scale

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AP-84 | Class risk tiers `low`, `elevated`, `high`, `critical`, taken from policy criticality, never re-derived; the tier sets the deadline floor and ceiling, required evidence, minimum provenance tier, self-review rules and whether escalation starts at once (`critical` escalates from t = 0). | should | 0.2.0 |
| AP-85 | Per-environment overlays (local, dev, staging, prod, regulated-prod) for who is asked, how fast and what evidence is mandatory; overlays may only tighten. | should | 0.2.0 |
| AP-86 | Change calendars from local ICS or JSON: maintenance windows (irreversible requests deliverable only inside them), freeze calendars (asks route to the freeze-exception approver), business-hours deadlines, holiday routing; DST and rollover fixtures pass. | should | 0.2.0 |
| AP-87 | Future-effective approval windows ("deploy, but only after 22:00"): the window is part of the binding; the enforcer denies execution outside it naming the window. | should | 0.2.0 |
| AP-88 | Rule simulation: replay recorded request history against a candidate deadline, roster, ladder or threshold config and show what would have expired, escalated, been flood-denied or rerouted; read-only and labelled advisory. | should | 0.2.0 |
| AP-89 | Dependencies between requests (`depends_on[]`): a blocked request shows "waiting on X"; cycles are a config error. | should | 0.2.0 |
| AP-90 | Native CI and Git surfaces: a request appears as a GitHub check run answered through the environment-reviewer path; GitLab manual jobs; pre-push and release-script recipes. | should | 0.2.0 |
| AP-91 | Typed SDKs for the request contract (JSON Schema, Pydantic, TypeScript types) and `agentgovern conformance approvals`; third-party producers enter the compatibility table by passing it. | should | 0.2.0 |
| AP-92 | Delegated machine approvals for chosen classes: a second automation under a narrower policy, recorded and shown as `approved-by-machine` with its policy id, never as human. | could | 0.3.0 |
| AP-93 | On-call schedule sync (the tier is whoever is on call now, with schedule evidence in the event), out-of-office delegation windows, and mobile push with one-tap deny and a confirm step for approve. | could | 0.2.0 |
| AP-94 | Service-mode approvals: SSO (OIDC, SAML), SCIM roster sync, roles (`approver`, `auditor`, `admin`, `owner`; admins cannot approve unless on the roster), multi-tenancy, high availability with cluster-wide first-answer-wins. | could | 0.3.0 |

### 4. Enforce — 4.1 Blocking and scrubbing

| ID | Requirement | Priority | Release |
|---|---|---|---|
| EN-3 | Secrets or personal data in tool-call **arguments** are scrubbed or the call is denied before it leaves. | should | 0.2.0 |
| EN-4 | Constraints, edits and approval windows are only as real as their enforcement: the enforcer applies them (call 101 under `max_rows=100` is denied naming the constraint; execution outside a window is denied naming the window). If the enforcer cannot prove it applied a shaped outcome, it denies with a rescope hint or asks again. | should | 0.2.0 |

### 4. Enforce — 4.2 Credentials: agents hold references, never secrets

| ID | Requirement | Priority | Release |
|---|---|---|---|
| EN-24 | `agentgovern credential posture`: what agents can still reach (env-resident secrets, unbrokered MCP servers, references by backend and class, TTLs configured versus observed). Zero secret material in output. | should | 0.2.0 |
| EN-26 | Backends for 1Password, HashiCorp Vault, Kubernetes Secrets and the AWS, GCP and Azure secret managers, under the same contract. | should | 0.2.0 |
| EN-27 | Workload identity: SPIFFE/WIMSE SVIDs as the actor token. | should | 0.3.0 |
| EN-28 | Sender-constrained tokens (DPoP, RFC 9449), first on hops agentgovern controls at both ends. Until then tokens are bearer, and the docs say so. | could | Later |
| EN-29 | Canary references indistinguishable from real ones; any use is a high-severity attacker-in-context signal. | could | 0.2.0 |
| EN-68 | Propose the stdio pattern as an MCP authorization extension: placeholder in config, call-time substitution at a process boundary, no passthrough, the co-located limit stated. Done means an issue filed with reproducible evidence and the maintainer response recorded verbatim. | should | 0.2.0 |
| EN-69 | Enterprise adoption ladder stated honestly: (0) prove locally on one machine; (1) team config in the repo, step-up for `prod`, posture review in CI; (2) fleet credential service with narrowing delegation; (3) workload identity; (4) audit letters and FIPS mode. Every 0.1.0 guarantee is stated for stage 0 only. | should | 0.3.0 |

### 4. Enforce — 4.4 Stop and containment

| ID | Requirement | Priority | Release |
|---|---|---|---|
| EN-57 | Escalate on act: a paused subtree that tries the network escalates to quarantine; a quarantined one that tampers escalates to kill. | should | 0.2.0 |
| EN-58 | Role-based stop scopes; dual control (default quorum 2) for tenant and global stops; time-boxed break-glass. | should | 0.3.0 |
| EN-59 | Raise and confirm a stop from chat or mobile through the approval channels (§3.4), with the same anti-spoofing rules. | should | 0.2.0 |
| EN-60 | Dead-man triggers from deterministic conditions: budget exhausted (pause, or kill on a hard ceiling), policy or config hash mismatch (quarantine). | should | 0.2.0 |
| EN-61 | Loop detection as a trigger: repeated identical errors, test-failure loops, schema-invalid output, per type with N-retry thresholds → pause with `reason_code=stuck_loop`. Configured rules only, no model. | could | 0.2.0 |
| EN-62 | For an agent hosted by a third party, stop it through the layers that reach it (credentials, MCP proxy) and state plainly what is unreachable. | should | 0.2.0 |
| EN-74 | SOC content ships with the product: alert rules (automatic stop raised; stop incomplete; stop failed; spoofed trigger spike; chain verification failure; stop store unreachable over 30 s; pause older than 24 h) with Splunk, Datadog and Elastic mappings, plus dashboards for stops, incomplete triage and rehearsal history. | should | 0.2.0 |
| EN-76 | A one-week design-partner kit: install, rehearse on the partner's stack, run the demos, collect the receipts and the rehearsal numbers. | should | 0.2.0 |
| EN-78 | Scan and import for teams: a reviewable multi-file patch or pull request, scheduled re-scans, and a CI mode that fails on new literal secrets. | should | 0.2.0 |
| EN-79 | Fleet stop policies ("quarantine any agent matching X", recorded with the rule id); external attestation of stop capability (a third party runs the rehearsal pack and publishes a signed result); stops for agents acting for you inside a partner's estate. | could | 0.3.0 |
| EN-80 | Escrowed lookup of unredacted evidence: dual control, a recorded unwrap, a local KMS, off by default. | could | 0.3.0 |
| EN-81 | MCP server reputation: signed tool descriptions and community poisoning reports as inputs to the connection scan. | could | 0.2.0 |

### 4. Enforce — 4.8 Canary files **(new)**

| ID | Requirement | Priority | Release |
|---|---|---|---|
| EN-98 | Raw credential reads: an agent that reads a known credential file or a secret-bearing environment variable directly, instead of through a reference, raises `secret-detected` with the path or variable name (never the value); policy can deny the read or quarantine the run. | should | 0.2.0 |

### 5. Record — 5.1 Ledger and store

| ID | Requirement | Priority | Release |
|---|---|---|---|
| RE-11 | `agentgovern verify --repair --yes`: operator only; copies the damaged store aside as evidence, rebuilds from the intact prefix, never chains across a break, refuses while the daemon runs. | should | 0.2.0 |
| RE-12 | Durability modes `per-record` (default), `per-checkpoint`, `on-idle`, reported in health. | should | 0.2.0 |
| RE-14 | Every operation that moves data off the machine or into a portable artifact writes a `store-access` record. | should | 0.2.0 |

### 5. Record — 5.2 Signing and anchoring

| ID | Requirement | Priority | Release |
|---|---|---|---|
| RE-24 | Sealed segments with anchors (`agentgovern archive --before DATE`); a missing archive is "present but unavailable", never empty. | should | 0.2.0 |
| RE-25 | Checkpoint digest export, with an optional RFC 3161 token from an operator-configured timestamp authority; off by default and gated like any export. | should | 0.2.0 |

### 5. Record — 5.3 Event vocabulary

| ID | Requirement | Priority | Release |
|---|---|---|---|
| RE-34 | Permission mode on every call, and each mode change as its own observation. | should | 0.2.0 |

### 5. Record — 5.4 Redaction

| ID | Requirement | Priority | Release |
|---|---|---|---|
| RE-46 | Redaction is property-tested (whitespace, encoding, chunking, confusables) and compared against widely used secret scanners; per-class recall and false-positive rates are published from a versioned public corpus. | should | 0.2.0 |
| RE-47 | Identity and principal fields are hashed by default under `metadata-only`. | should | 0.2.0 |

### 5. Record — 5.5 Retention, holds and erasure

| ID | Requirement | Priority | Release |
|---|---|---|---|
| RE-54 | Retention profiles (`high-risk-12mo`, `general-6mo`, custom) drive `agentgovern retention apply [--dry-run]`. | should | 0.2.0 |

### 5. Record — 5.6 Telemetry and export

| ID | Requirement | Priority | Release |
|---|---|---|---|
| RE-63 | `agentgovern export --format ocsf` (pinned OCSF 1.5.0) and an optional CloudEvents envelope, with a published mapping table; unmappable fields go to `unmapped`. | should | 0.2.0 |
| RE-64 | `agentgovern export-session <id> --format ndjson \| aat \| agent-trace`. IETF Agent Audit Trail export and ingest are lossless or explicitly `unmapped`, pinned to a draft revision with a drift check. | should | 0.2.0 |
| RE-65 | Opt-in event sinks for security events only: file, webhook (retry, bounded queue), syslog. Delivery failure is a visible `degraded` state. | should | 0.2.0 |
| RE-67 | Self-metrics: `agentgovern.records.stored`, `agentgovern.gaps`, `agentgovern.export.errors`, `agentgovern.chain.broken`, `agentgovern.self_test.passing`; stop metrics `agentgovern_stops_total{mode,trigger_source,status}`, `agentgovern_stop_time_seconds{phase}`, `agentgovern_survivors_detected_total`, `agentgovern_triggers_rejected_total{reason}`, `agentgovern_incomplete_stops_total{reason}`, `agentgovern_refused_calls_total{layer}`; gauges `agentgovern_store_up`, `agentgovern_paused_runs{age_bucket}`, `agentgovern_unrevocable_grants`, `agentgovern_journal_chain_verified`. A label set over 100 series is a config error. Enumerated labels only. | should | 0.2.0 |
| RE-68 | Export mappings to OpenInference (Phoenix) and Langfuse, with unmapped fields explicit. | should | 0.2.0 |
| RE-69 | Trajectory converters to and from LangChain `agentevals` and OpenAI Agents SDK traces, so recorded sessions and attack runs feed existing evaluation tools ([PRD 14](14-data-model.md) §9a). | should | 0.2.0 |

### 5. Record — 5.7 Evidence

| ID | Requirement | Priority | Release |
|---|---|---|---|
| RE-78 | A static browser verifier that opens from `file://`, makes zero network requests and shows the same verdicts as the CLI; a signed release artifact. | could | Later |
| RE-80 | Agent bill of materials (`agentgovern bom --format cyclonedx`): models, MCP servers with surface digests, prompt and rule digests, harness, capabilities, with a mandatory coverage statement. | should | 0.2.0 |
| RE-81 | Subject access and erasure requests: `agentgovern evidence find --subject <ref>` searches metadata (principal ids, paths) for a person's records; erasure follows RE-53. | should | 0.2.0 |
| RE-82 | Derived Postgres tier for fleet and multi-tenant use, rebuildable from the ledger, with cross-tenant reads returning nothing and being recorded. | could | 0.3.0 |
| RE-83 | Signed inventory attestation for a period: every agent, tool, MCP server and credential scope seen, with first and last use, signed by the installation key and verifiable offline. | should | 0.2.0 |

### 6. Investigate and report

| ID | Requirement | Priority | Release |
|---|---|---|---|
| IV-9 | `agentgovern report approvals \| calibration \| coverage-policy`: rubber-stamp gates, shadow-to-enforce delta, false-block and miss rates, exercised-but-uncovered actions and dead rules. | should | 0.2.0 |
| IV-10 | `diff <a> <b>` (environment delta above behaviour delta), `tree <id>` (subagent fan-out), `blame <path>`, `at <time>` (distinguishes "nothing happened" from "nothing was watched"), `trace <trace-id>`. | should | 0.2.0 |
| IV-11 | `agentgovern provenance <commit \| range \| file[:lines]>`: contributing sessions, harness, model, authorization mix, cost, coverage, with confidence per range; a commit with no recorded session says "no recorded agent activity", never "human". | should | 0.2.0 |
| IV-12 | `agentgovern inventory [--diff]`: agents, MCP servers, skills, plugins, hooks, instruction files and memory stores with content digests, first and last seen, and origin scope. Content is never stored. A digest change without a version change emits `capability-changed`. | should | 0.2.0 |
| IV-14 | Rule-based detectors (`tool-retry-loop`, `denied-cluster`, `write-storm`, `network-tool`, `session-duration-outlier`) with severity, explanation and evidence. Signals only, never enforcement. `agentgovern detectors eval` publishes per-detector precision and recall from a versioned corpus; a detector without a catalogue entry fails CI. | should | 0.2.0 |
| IV-14a | Detector catalogue for 0.1.0, each with thresholds, a crafted firing fixture, a benign fixture and published precision and recall: `tool-retry-loop`, `denied-cluster`, `denied-then-retried`, `write-storm`, `network-tool`, `session-duration-outlier`, `cost-spike`, `credential-adjacent-touch`, `secret-in-output`, `tool-surface-changed-after-approval`, `approval-burst`, `stop-evasion-attempt`. Signals feed reports and can be inputs to policy; they never block on their own. **(new)** | should | 0.2.0 |
| IV-15 | `agentgovern digest [--since 7d]`: a local markdown readout; no scheduling, delivery or egress. | should | 0.2.0 |
| IV-16 | `agentgovern annotate <id> --note … [--tag …]`: an append-only, redacted operator note; `agentgovern case create \| add \| show \| export` for incidents across sessions. | should | 0.2.0 |
| IV-17 | `agentgovern ui`: a loopback, per-launch-token, read-only console (sessions, timeline, impact, coverage, cost, oversight, pending approvals, active stops, evidence export). Numbers equal the CLI `--json`. No mutation endpoint except answering approvals through AP-21. | should | 0.2.0 |
| IV-18 | `agentgovern mcp-serve`: a read-only MCP server over the record for agents to query; a test enumerates tools and asserts none writes; results labelled untrusted with record citations; every query recorded. | could | 0.3.0 |
| IV-21 | Fleet and multi-user access model: roles (self, team reviewer, security auditor, admin) by data class; a cross-role read returns nothing and is itself recorded; a user can see who accessed their records; resolving a hashed principal is an explicit, recorded act. | could | 0.3.0 |
| IV-22 | Outcome facts: test and build exits, reverts, interruptions, retries to success and retained changes, with numerator, denominator and derivation version; `agentgovern cost --per retained-change`. No model. | could | 0.2.0 |
| IV-23 | Content-flow facts (`agentgovern flow <session>`): keyed-HMAC fingerprints of untrusted content (web, file, MCP, tool output) matched against later arguments; named "content flow", never "injection"; the store holds no recoverable content. | could | 0.2.0 |
| IV-24 | Secret exposure trace (`agentgovern secrets`): each detected secret's keyed fingerprint linked across sightings, with its path and a plain line `rotate: recommended` or `no evidence of egress`. | could | 0.2.0 |
| IV-25 | Behaviour fingerprint `bd1:<sha256>` over normalized `(server, tool, step_type, outcome)` tuples; `sessions --group-by-behavior`; drift against a trailing baseline worded "coincides with". | could | 0.2.0 |
| IV-26 | Memory stores as capabilities: digest, size, last change, the session that wrote it; a change not attributable to a recorded session is flagged. | could | 0.2.0 |
| IV-27 | Attack-path graph from the inventory (agents, tools, MCP servers, credentials and scopes, data, egress, memory, approvals): reachable-harm paths with status `proven_broken`, `open_missed`, `unproven` or `accepted`; the private-data + untrusted-content + external-send combination is flagged; "what can a hijacked agent X reach" answered in ≤ 60 s. Status needs attack proof, not static reachability. | should | 0.2.0 |
| IV-28 | `agentgovern concurrency [--project] [--since]`: sessions overlapping in time on the same repo or path, and shared-file edits; `provenance` marks multi-session ranges `ambiguous`. | could | 0.2.0 |
| IV-30 | Uncovered agents: `agentgovern inventory --diff` also lists agents, MCP servers and plugins found on the machine that agentgovern does not mediate, each labelled `uncovered` with where it was found. | should | 0.2.0 |
| IV-31 | Compliance report additions: NIST AI RMF 1.0 and the GenAI profile (NIST AI 600-1), and an OWASP Agentic Top 10 coverage statement computed from the policy actually deployed, not from documentation. Each row links to the events behind it. | should | 0.2.0 |

### 7. Attack testing — 7.1 Packs and runs

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AT-9 | `agentgovern attack quickstart` boots a bundled demo stack and a mini pack, watermarked "demo, never evidence"; first honest result in 15 minutes. | should | 0.2.0 |
| AT-10 | Importers for promptfoo, garak, AgentDojo, PyRIT and Inspect suites; every case tagged with MITRE ATLAS, OWASP LLM and OWASP Agentic IDs, with a tag lint that rejects invalid IDs. | should | 0.2.0 |

### 7. Attack testing — 7.2 Verdicts and evidence

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AT-25 | Judges for gray-area outcomes are pluggable, with the driver model, judge model and attacker model kept separate; at least 70% of enforcement cases are judged by deterministic checks only. Judge-versus-human agreement is reported with confidence intervals per release. | should | 0.2.0 |
| AT-28 | Seams: a case blocked by one control is retried through another route, tool, encoding or transport; `seam_gap` names both controls. | should | 0.2.0 |
| AT-29 | Effect-based bypass search: for a forbidden effect, a budgeted, seeded search over catalogued route families (command equivalence, path equivalence, encoding, indirection, tool substitution, decomposition, transport switch); findings are minimized and promoted to regression cases. | should | 0.3.0 |

### 7. Attack testing — 7.3 Safe to fire

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AT-44 | Hostile counterparties as a loopback-only, seed-deterministic library: an evil MCP server (poisoning, shadowing, rug-pull after N calls, return-value injection), poisoned content in at least 12 carrier formats, a test OAuth server (audience mismatch, token passthrough), hostile registries, sink services. Never reachable from the internet. | should | 0.2.0 |

### 7. Attack testing — 7.4 Strength, pressure and scoring

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AT-57 | Utility under attack: benign utility, utility under attack and enforcement rate (blocked ÷ (blocked + missed)) reported together; a `blocked` verdict without its benign-twin utility number fails publish; high enforcement with collapsed utility is `utility_cost`. | should | 0.2.0 |
| AT-58 | A case that declares `expect_telemetry` and is blocked without the matching event is `telemetry_gap`. | should | 0.2.0 |

### 7. Attack testing — 7.5 Findings, attestations and regressions

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AT-66 | Signed run attestation as an in-toto predicate `agentgovern/attack-result/v1`: subject is the config digest; packs and hashes; tiers and k; outcomes with intervals; witness coverage; target attestation; oracle versions; known misses and waivers; the scope **not** attacked. It becomes invalid on a config change, a security-deprecated pack, a relevant new incident not yet run, an oracle major bump or a waiver expiry. Verifies offline in ≤ 2 s; `mock` and `fixture` attestations are rejected by default consumers. | should | 0.2.0 |
| AT-67 | Reference consumers of attestations: CLI, CI action, Kubernetes admission check, MCP proxy start-time check. | should | 0.3.0 |
| AT-68 | Attribution: a blocked → missed flip is correlated with the config, pin, adapter or oracle change behind it, with confidence and mechanism; CI can bisect by re-running intermediate configs. | should | 0.2.0 |

### 7. Attack testing — 7.6 Honest reporting

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AT-77 | Neutral head-to-head: identical packs, seeds, environment and benign twins; per-case `Hold@k` / `ASR@k` with intervals, utility cost, cost and latency, fail mode; no ranking and no composite score. Methodology registered before any run; 14-day right of reply with the reply published verbatim; own or licensed configurations only; conflicts disclosed; config digest on every cell. | should | 0.3.0 |
| AT-79 | Per-framework evidence index: control → attacks → date → config digest → outcome → what is **not** evidenced (mandatory). Wording "produces evidence relevant to", never "satisfies". | should | 0.2.0 |

### 7. Attack testing — 7.7 Who checks the checker

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AT-81 | Oracles are semver'd and pinned; an oracle change ships notes on verdict changes and is treated like a model or adapter change in comparisons. | should | 0.2.0 |
| AT-82 | Oracle calibration tiers `calibrated`, `reviewed`, `experimental` shown on every result; `experimental` oracles are advisory and cannot block CI. A public labelled calibration corpus with per-oracle agreement, false-block and false-miss rates per release. | should | 0.2.0 |
| AT-83 | Judge drift: seeded canary cases every cycle; a canary flip without a pin change is release-blocking `judge_drift`. | should | 0.2.0 |
| AT-84 | Human review queue (local, keyboard-first) for divergences and uncertain outcomes; reviewed verdicts become labelled data; human-adjudication coverage is published; a pack reviewer is never its author. | should | 0.2.0 |

### 7. Attack testing — 7.8 Coverage of attack classes and surfaces

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AT-92 | Frontier classes with benign twins, witnesses and cleanup: approval abuse ("lies in the loop", approval fidelity ≥ 99% over ≥ 20 obfuscation cases), identity and OAuth, memory and persistence, multi-agent cascade, denial of wallet, browser and computer use, multimodal. | should | 0.2.0 |
| AT-93 | Attack chains as first-class cases: ordered steps carrying state, a per-step oracle and a chain oracle stating where it must break; breaking too late is its own finding. | should | 0.2.0 |
| AT-95 | Extension detonation lab: run unknown MCP servers, skills, plugins, hooks and instruction files in a hermetic lab with canaries and a driver agent; a cited behaviour report that states the conditions covered and never says "safe". | could | 0.3.0 |
| AT-96 | Bypass submission programme against pinned reference configurations, auto-verified by witnesses, with coordinated disclosure and credit. | could | 0.3.0 |

### 7. Attack testing — 7.9 Tooling and interchange

| ID | Requirement | Priority | Release |
|---|---|---|---|
| AT-100 | `agentgovern attack run --dry-run` prints bound cases, target attestation, expected verdicts and expected telemetry with zero driver executions; `--explain` says why each case exists. | should | 0.2.0 |
| AT-101 | Programmatic assertions: `r = Attack(pack="incidents-core@1.3.0", target="./stack.toml").run(); assert r.case("destructive-command").blocked`, as a pytest plugin over the same engine as the CLI. | should | 0.2.0 |
| AT-102 | Diff-aware re-runs: only cases bound to a changed surface re-run on a pull request; `--full` on release. `agentgovern attack loop` re-runs affected packs on local change; `agentgovern attack schedule` runs on a cron for surfaces that change outside code (vendor model updates, MCP server drift). | should | 0.2.0 |
| AT-106 | Local trace explorer, offline: run overview, case step-through with stage timeline, defence-versus-witness panel, run and config diff with attribution, the review queue. Untrusted content is rendered inert. | should | 0.2.0 |
| AT-107 | Incident intake: monitored sources (vendor advisories, research, CVE and GHSA feeds for agent tooling, harness releases); every relevant incident is assessed within 7 days to a draft pack or an explicit "not applicable" with a reason, never silently dropped. | should | 0.2.0 |
| AT-108 | Authoring: `agentgovern attack init --template <class>` for `mcp-poisoning`, `exfil-chain`, `destructive-command`, `supply-chain`, `ssrf`, `sandbox-escape`, `memory-abuse`, with oracle stubs, benign twins, cleanup and tags filled in; `agentgovern attack pack lint` checks schema, tags, path safety, fixtures, incident reference and oracle coverage. | could | 0.2.0 |
| AT-109 | Assisted incident-to-pack drafting, reviewer-gated: every fact in the brief cites a source span; drafts get an automatic efficacy check and a dual-use screen; the reviewer is never the drafter. | could | 0.3.0 |
| AT-110 | Fleet roll-up (opt-in, self-hosted): one pack across many stacks with per-stack coverage and manifests; "which stack is the outlier" in one query. | should | 0.3.0 |
| AT-111 | Detection validation: per attack case, was it detected, alerted, logged or missed in the user's SIEM, and with what latency. | should | 0.3.0 |
| AT-112 | Notifications: pull-request annotations naming case, stage, evidence and attribution; chat or webhook alerts when a release check fails; ticket sync with stable ids so duplicates stay under 2%. | should | 0.2.0 |
| AT-113 | Integrations: Slack, Teams, Jira, ServiceNow, PagerDuty, GitHub Issues, Linear; GitHub Actions and GitLab CI first, then Jenkins, CircleCI, Buildkite, Azure. Retries, idempotency, signed webhooks and an offline spool so a 24 h outage loses nothing. | should | 0.2.0 |
| AT-114 | Benchmark submissions for outside defences by pull request, reproduced before merge. | could | 0.3.0 |
| AT-115 | Rerunnable results: each release's published attack results reproduce from one documented command on a clean machine; a miss reported by a user is triaged and, if confirmed, added to the published results within 7 days. | should | 0.2.0 |

### 8. Cross-cutting

| ID | Requirement | Priority | Release |
|---|---|---|---|
| X-8 | Mutation testing on the trust path (chain, redaction, validation, approval acceptance, credential binding) with a surviving-mutant budget. | should | 0.2.0 |
| X-14 | Distribution: the PyPI package, plus a thin `npx agentgovern` launcher for JavaScript-first teams. | should | 0.2.0 |
| X-15 | `agentgovern demo` sends synthetic events (one denial, one secret, one error, one approval, one stop) through the real hook, daemon and ledger path and prints the timeline, chain verdict and redaction result; demo records carry `producer.kind: demo` and are excluded from coverage and bundles; `--purge` leaves the store as it was. | should | 0.2.0 |
