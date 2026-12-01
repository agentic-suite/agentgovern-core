# PRD 13 — Non-Goals

> **BLUF:** what agentgovern will not do, so its scope stays honest. Some are permanent (they would break a principle); some are deferred (named in [PRD 09](09-roadmap.md)).

## 1. Permanent non-goals

| Not this | Why |
|---|---|
| An agent framework, orchestrator, runtime or agent builder | agentgovern is the library and SDK layer that agents are built with. It integrates LangGraph, LangChain, the OpenAI Agents SDK, PydanticAI and others through adapters, and never plans, orchestrates, runs or builds agents itself |
| Anything a framework already has: graphs, state, checkpointers, memory and vector stores, retrievers, model abstraction or routing, prompt templates, tool-calling formats, streaming, tracing UIs | Integrate, never rebuild. agentgovern maps onto the framework's own primitives (an ask is the framework's interrupt or approval, a refusal is its tool error, a session is its thread or run id) and adds only what frameworks lack: decisions, approvals, credentials kept out of the agent, stops, spend control and evidence. Where a framework lacks a hook, it is proposed upstream, not patched around |
| A model or classifier in any decision, approval, redaction, verification or scoring path | Determinism is a product requirement; a model can be argued with |
| "Detects prompt injection" or "detects malicious agents" as a claim | Detection is empirically weak; agentgovern makes the action deterministic and stoppable instead |
| A custom policy language | Cedar is typed, analyzable and open |
| An identity provider | agentgovern consumes identity (OS user, OAuth 2.1, SPIFFE, an enterprise IdP); it never issues it |
| A vault or the store of record for any secret | Backends store; agentgovern brokers at egress |
| Minting or rotating long-lived secrets | The organization's secret manager is the source of truth |
| A transparent TLS-terminating proxy or a general egress firewall: agentgovern never intercepts or terminates the agent's own TLS | Three narrow, contract-tested injection drivers, and a host-level forward proxy that never terminates TLS. A credential lease (BX-9) is not interception: the credential service makes its own outbound call (D-75) |
| Undo or rollback of an agent's remote side effects | A stop lists committed side effects; recovery is rescope and restart. The one exception is local files snapshotted before a marked destructive operation (EN-95) |
| "Approve all", force flags, or any path from timeout to allow | Each would make the approval decorative |
| A SIEM, data lake or long-term analytics store | agentgovern emits standard events and exports; storage beyond its own ledger lives in the user's stack |
| Compliance certification | agentgovern produces evidence mapped to frameworks and says what it does not evidence |
| A model leaderboard or general eval harness | Attack testing measures defences on the deployed stack |
| Capturing browser session credentials | Permanent refusal |
| Phoning home | No telemetry leaves the machine unless the operator configures it |
| A proprietary token or record format | Open standard shapes and a public reference grammar only |
| Auto-approving agents, model summaries of a request, chat-bot decision surfaces, free-text "approve" | An approval answered by automation is a configured, scoped, recorded grant or standing rule, never a model |
| Extending a deadline by escalation, retry, channel, clarification, quorum or incident mode | Every one of them would make "timeout means deny" negotiable |
| A composite "security score" for attack results; a ranking of defences or harnesses; an endorsement mark | Per-case results with intervals and misses only |
| Novel exploit development or unbounded attack generation | Attack testing replays documented patterns; adaptive search is local, bounded and unpublished |
| Paywalling any stop capability | Every stop mode, receipt, verification and rehearsal is free |

**Refused even when asked:** "inject the key into the agent for convenience"; "an endpoint that returns the plaintext secret"; "disable fail-closed for dev"; "trust this backend without conformance"; "route revocation through policy for an audit trail"; "forward my client token upstream"; "approve all"; "skip the deadline for this one".

## 2. Not in 0.1.0

| Deferred | Where it goes |
|---|---|
| Windows | Named-pipe daemon, service registration, process control; a dated plan in [PRD 09](09-roadmap.md) |
| Hosted or multi-tenant service mode, SSO, SCIM, high availability | After 0.1.0; every 0.1.0 guarantee is stated for the single-user local shape |
| Cloud secret-manager backends | After 0.1.0 under the same backend contract |
| Remote stop triggers beyond `agent` scope; dual control for fleet stops | After 0.1.0 |
| macOS network cut in the built-in fallback | After 0.1.0 (`unsupported` is reported until then) |
| A TypeScript SDK | After a decision spike; types generated from the schemas |
| Fleet policy sync across hosts | Git plus shared load is the documented path until then |
| A hosted web console | The loopback console is the only UI in 0.1.0 |
