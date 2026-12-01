# PRD 16 — Versioning & Compatibility

> **BLUF:** agentgovern starts at 0.1.0. From then on, everything other people depend on (schemas, events, reason codes, exit codes, CLI, config, contracts, store formats) changes additively within a major version, and anything stored by a released version stays readable and verifiable forever.

## 1. Package versions

- SemVer. During 0.x, a minor release may break the library API with a written note; it may **not** break stored data, exported evidence, exit codes or reason codes.
- One package, one version: there is no version skew between stages.
- **0.1.x exception** ([PRD 10](10-decisions.md) D-62): 0.1.1 is a patch release that adds features. Within 0.1.x, a patch release may add features, CLI commands, config keys, and additive schema fields and event types (a minor `schema_version` bump may ship in a 0.1.x patch). It never breaks stored data, exported evidence, exit codes, reason codes or the tier 0 and tier 1 surfaces (§3). From 0.2.0 on, features arrive in minor releases only.

## 2. What is versioned, and how

| Surface | Rule |
|---|---|
| JSON Schemas (Action, Decision, approval, credential contracts, receipt, evidence, results, events) | `schema_version` / `event_version` in SemVer; additive = minor; breaking = major with a deprecation window and dual-write; unknown fields tolerated and preserved |
| Event types | `agentgovern.<event>.v<N>`; a new version is a new type; old types stay readable |
| Reason codes | Additive only; never repurposed |
| Exit codes | Additive only; never renumbered ([PRD 19](19-cli-exit-codes-errors-config.md)) |
| CLI | Commands and flags are additive within a major; removal needs a deprecation release |
| Config | Additive; an unknown key is an error, so new keys arrive with the version that reads them |
| Extension contracts | Additive; a breaking change needs a major version |
| Store and ledger format | A format version in the genesis record; newer binaries read older stores or refuse loudly; downgrade refuses loudly; nothing is silently rewritten |
| Receipts and evidence bundles | A bundle from any released version verifies forever with any later verifier |

## 3. Stability tiers

| Tier | What | Rule |
|---|---|---|
| 0 Immutable | Receipt and evidence schemas and their semantics, ledger chain semantics, exit codes, reason codes, event shapes | Additive only; a breaking change needs a new schema id and a new reader, and old artifacts verify forever |
| 1 Stable | Library API (`evaluate`, `ask`, `stop`, `prove`), CLI commands and flags, extension contracts, trigger and approval config formats, pack formats | SemVer; removal only through deprecation |
| 2 Compatible | Config file layout, metric names and labels, log fields | Additive within a major |
| 3 Internal | Store internals, segment layout, scheduler internals | May change; shipped with tested state upgrades |

Tiers 0 and 1 are treated as stable from 0.1.0, even before 1.0.

## 4. Deprecation and support

- **Deprecation:** announce in release notes, a `doctor` warning and the docs, with the replacement and a date → support both for at least two minor releases → remove with a major-version note. Nothing is removed silently.
- **Never deprecated:** reading and verifying any receipt, bundle or ledger ever produced; the manual stop fallback.
- **Support windows:** latest minor fully supported; earlier minors get security fixes until the next major plus three months.
- **Platforms:** macOS current and the two before it; Linux distributions with cgroup v2.

## 4a. Framework adapters

Adapters ship inside agentgovern-core as extras (`agentgovern-core[langgraph]`, `[langchain]`, `[pydantic-ai]`, `[openai-agents]`, later more), so there is one Action model and one release ([PRD 10](10-decisions.md) O-14). Every adapter, from its first release:

1. **Declares the framework versions it was tested on** (a range, not an exact pin) (IN-36).
2. **Runs in CI daily on the minimum, latest and nightly framework versions.** A failure on latest blocks the next core release; a failure on nightly opens an issue (GB3 covers minimum and latest).
3. **Fails closed when degraded.** An unknown framework version or a broken hook reports the adapter as degraded, guarded calls are refused, and `doctor` names the version. An agent never runs silently unguarded.
4. **Publishes its coverage** per release: which events are guarded, recorded only, or not covered (IN-12a, IN-80).
5. **Adds no parallel concepts.** If the framework has a human-in-the-loop primitive, the ask uses it; if it has a session id, that is the session.
6. **Returns refusals the model can read**, in the framework's own tool-error shape, with a reason code and a rescope hint (BX-4).
7. **Never executes twice.** A process that dies while an ask is pending resumes by request id and never re-runs the tool (IN-31).

Third-party adapters live in their owners' repos, built from the plugin template, and are listed by name once they pass conformance. Framework hook names and hosted-runtime capabilities are checked against the current release before each adapter's work starts ([PRD 10](10-decisions.md) D-85; LangGraph and Claude Code checked on 2026-11-30).

### Frameworks by release

The integration point named for each framework is the one to verify first (D-85). The framework owns orchestration, state, models and memory; agentgovern adds decisions, approvals, credential leases, stops, budgets and evidence.

| Framework | Language | Integration point | Ask maps to | Release |
|---|---|---|---|---|
| LangGraph | Python | Governed tool node; tool wrapper | `interrupt()` and resume | 0.1.0 |
| Custom loop | Python | Library API (`evaluate`, `ask`, `trace_agent`; `lease`, `stop`, model-call recording in 0.1.1) | `ask(...).wait()` | 0.1.0 |
| LangChain v1 (`create_agent`) | Python | Agent middleware | Governed human-in-the-loop middleware | 0.1.1 |
| PydanticAI | Python | Wrapper toolset; deferred or approval-required tools | Deferred tool request, then approval | 0.1.1 |
| OpenAI Agents SDK | Python | Function tool wrapper; tracing processor | Tool approval hook, or wrapper wait | 0.1.1 |
| CrewAI, Microsoft Agent Framework, Google ADK, LlamaIndex, smolagents, Strands | Python | Each framework's tool hooks, middleware or callbacks | The framework's wait or event mechanism | 0.2.0 |
| LangGraph.js, Vercel AI SDK | TypeScript | Tool wrapper through the typed client (agentgovern-js) | `interrupt()` / tool approval | 0.2.0 |
| Mastra, OpenAI Agents SDK (JS), LangChain.js | TypeScript | Through the typed client (agentgovern-js) | The framework's own | 0.3.0 |
| Temporal and durable integrations | Python, TypeScript | Activity interceptor | Signal | 0.3.0 |
| Agents in any language | any | LLM gateway plugin, HTTP authorization, MCP proxy (agentgovern-gateway) | Pending response | 0.3.0 |

### Runtimes by release

Where agentgovern's supervisor owns the agent's process tree, a stop is **confirmed**. On hosted runtimes there is no such process: a stop works through credential revoke, egress or gateway deny, and the runtime's own stop control, and the receipt says `confirmed` only where the runtime confirms, otherwise `requested`. Where a platform already enforces something (identity, content safety, its own policy engine), agentgovern feeds it or reads from it instead of duplicating it.

| Runtime | How agentgovern runs | Stop path | Release |
|---|---|---|---|
| Developer machine | Hooks and daemon, or library | Supervisor, confirmed | 0.1.0 |
| Your container or VM | Headless single container, supervisor as entrypoint; one replica per store | Supervisor, confirmed | 0.1.1 |
| Kubernetes | Sidecar (daemon and credential service); Kubernetes Secrets; network policy | Supervisor in pod, revoke, egress; confirmed | 0.2.0 |
| AWS Bedrock AgentCore | Library in the runtime container; AgentCore Identity as a credential backend; policy compiled to AgentCore Policy for gateway-routed tools | Revoke, gateway deny, runtime stop-session; confirmed only if the runtime confirms | recipe 0.2.0, full 0.3.0 |
| Microsoft Foundry Agent Service | Library and the Microsoft Agent Framework adapter; Entra Agent ID as principal; Key Vault backend | Revoke and runtime control | 0.3.0 |
| Google Vertex AI Agent Engine | Library and the ADK adapter; Secret Manager backend | Revoke and runtime control | 0.3.0 |
| LangGraph Platform | Library inside the deployed graph; ledger to a remote sink | Revoke, egress; thread cancel where exposed | 0.3.0 |
| Serverless (Lambda, Cloud Run, Functions) | Library, stateless; ledger and approval state in a remote store | Revoke only, stated as such | 0.3.0 |
| Temporal workers | Library in workers | Workflow cancel and revoke | 0.3.0 |
| AWS Bedrock Agents (classic) | Return-of-control action groups as intake | Revoke; disable the action group | Later |
| Databricks and Snowflake agent services | Export and ingest only | Not covered | Later |

For each runtime at its release: the refunds example deploys and passes decide, ask, lease, stop and evidence checks; the coverage table states guarded, recorded only and not covered; no receipt claims `confirmed` without the runtime's confirmation.

## 5. Tests that hold this

- A frozen store, bundle and receipt from each release is read, verified, replayed and exported in CI.
- A schema change without a changelog entry and version bump fails CI.
- A golden set of `--json` outputs is diffed on every change.

## 6. Pinned external standards

OTel GenAI semconv, OCSF, IETF AAT, Agent Trace, MCP spec revision, AuthZEN and CycloneDX versions are pinned and stated in output; drift jobs open an issue when upstream moves. A claim cites the exact revision it was tested against.
