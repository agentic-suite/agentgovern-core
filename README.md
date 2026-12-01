# agentgovern-core

[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-green)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org/)
[![Status: planned 0.1.0](https://img.shields.io/badge/status-planned%200.1.0-orange)](docs/prd/README.md)

**Governance for AI agents, enforced at runtime, with proof.**

AI agents now push code, change infrastructure, hold credentials and spend money, often faster than anyone can watch. agentgovern is the governance layer for them: it runs at the speed of the agents, on every action, not as paperwork after the fact. Every action an agent takes is:

- **allowed on purpose,** by a policy you can read;
- **within budget,** for money, tokens, requests and calls;
- **approved by the right person** when it can't be undone;
- **stoppable at once,** with everything the agent started;
- **provable afterwards,** to anyone, offline.

It is a library your agent depends on, not a framework. Keep LangGraph, LangChain, PydanticAI, the OpenAI Agents SDK or your own loop: agentgovern maps onto their interrupts, middleware and thread ids and adds only what they lack. One open-source package (`agentgovern-core`), one `agentgovern` command, framework adapters as extras (`agentgovern-core[langgraph]`), and no model in the trust path.

agentgovern is also the core of agentic-suite: open specs, an extension SDK and a control API make it the layer that other products, vendors and teams build on.

> **Status: planned, no code yet.** **0.1.0** (target 2026-12-15) governs a LangGraph agent and Claude Code locally. **0.1.1** is the builder MVP: write a Python agent, govern it from its first line, test it and ship it as one container. 0.2.0 takes it to production for one team; 0.3.0 to agent products with many customers. The table below marks the release each part arrives in. Plans: [PRD set](docs/prd/README.md) and [roadmap](docs/prd/09-roadmap.md).

## How it works

Every action an agent proposes, whether a tool call, MCP request, shell command or model call, goes through one flow:

```
intake → decide → approve → enforce → record
```

On top of the record, you can investigate what happened and test whether the defences hold.

## Capabilities

The full list of what agentgovern is planned to do, and the release each part arrives in.

| Capability | What it does | 0.1.0 | 0.1.1 | 0.2.0 | 0.3.0 | Later |
|---|---|:-:|:-:|:-:|:-:|:-:|
| **Build with it** | | | | | | |
| Tool declarations | Declare each tool's risk where you define it: action class, data class, credential, human gate; undeclared tools never allow | ● |  |  |  |  |
| Policy from tools | `agentgovern policy init --from-tools` writes a starting Cedar policy in shadow mode | ● |  |  |  |  |
| Refusals the model can use | A deny reaches the agent as a tool error with a reason and a safer alternative | ● |  |  |  |  |
| Library mode | `import agentgovern` decides and records with no daemon; small and lazy | ● |  |  |  |  |
| Builder test kit | A pytest plugin: run tool calls under a policy, script the approver, assert the outcome; offline | golden decisions | ● |  |  |  |
| `agentgovern test` | Policy tests, golden decisions and policy packs in one CI step | | ● |  |  |  |
| Reference examples | Refunds agent on LangGraph, pull-request agent on LangChain, minimal PydanticAI agent | | ● |  |  |  |
| **Know every agent** | | | | | | |
| Agent registry | One id per agent across every path that sees it | ● |  |  |  |  |
| Supply-chain lockfile | `agentgovern.lock` pins MCP servers, skills, plugins, hooks and instruction files by digest; drift is flagged |  | ● |  |  |  |
| Harness integrity | The agent and harness binaries are hashed at enrolment; an unknown or modified one is flagged |  |  | ● |  |  |
| Agent owners and inventory | Every agent has a named owner; every agent, tool, server and plugin on the machine, including ones nothing governs |  |  | ● |  |  |
| **Decide every action** | | | | | | |
| Policy decisions | One Cedar policy: `allow`, `deny`, `ask`, `rate_limit`, `redact`, `stop`, with the matched rule and the one change that would flip it | ● |  |  |  |  |
| Shadow mode | Decisions recorded while the agent sees `allow`, with would-have-blocked reports | ● |  |  |  |  |
| Signed policy | Policy is signed; an unsigned or changed policy is refused | ● |  |  |  |  |
| Task manifests | A person approves a plan once; the agent acts inside it |  | ● |  |  |  |
| Data and customer rules | Taint labels for untrusted input, memory and retrieval rules, the customer an agent serves as a policy input |  |  | ● |  |  |
| Model and provider rules | Which providers and models each agent may use |  |  | ● |  |  |
| Policy in harness settings | Policy written into each coding agent's own permission settings, with drift detection |  |  | ● |  |  |
| Backtest and what-if | Replay real history against a candidate policy before it goes live |  |  | ● |  |  |
| Safe variants | Destructive commands get their safe form first (`plan` before `apply`, dry runs) |  |  | ● |  |  |
| Gradual rollout | Enforce a policy on 5%, 50%, then 100% of sessions |  |  |  | ● |  |
| Standard decision API | AuthZEN endpoint; Rego as a second backend |  |  |  | ● |  |
| **Keep people in charge** | | | | | | |
| Bound approvals | An `ask` becomes a request bound to the exact action, with what, why and blast radius; timeout means deny; escalation and flood control | ● |  |  |  |  |
| Terminal | Answer pending requests in the terminal | ● |  |  |  |  |
| Webhook and CI | Signed events and an answerable callback, so approvals reach Slack, an admin tool or your own UI; CI checkpoints |  | ● |  |  |  |
| Chat, phone, IDE and desktop | Matrix, Slack, Teams, mobile push, VS Code and JetBrains, desktop notifications |  |  | ● |  |  |
| Your app as the approver | The person the agent serves approves inside your product |  |  | ● |  |  |
| Step-up, quorum and grants | Fresh sign-in or several approvers for the riskiest actions; expiring grants and standing rules |  |  | ● |  |  |
| Team approvals | SSO, SCIM roster, roles, claim and hand-off |  |  |  | ● |  |
| Earned autonomy | Standing rules proposed from approval history, always reviewed and expiring |  |  |  |  | ● |
| **Keep secrets out of agents** | | | | | | |
| References and leases | Agents hold references; in-process tools get a lease handle, never the long-lived secret |  | ● |  |  |  |
| Revoke in ≤ 1 s | Every credential an agent holds, in one command |  | ● |  |  |  |
| Container backends | Mounted secret files and environment sources, plus keychain and file on laptops |  | ● |  |  |  |
| Cloud backends and raw reads | Vault, 1Password, Kubernetes and the AWS, GCP and Azure secret managers; direct secret reads flagged |  |  | ● |  |  |
| Credential scan and import | Find the secrets agents can read and move them behind references |  |  | ● |  |  |
| Workload and cloud agent identity | SPIFFE/WIMSE, Entra Agent ID, AgentCore Identity and Vertex identities as principals |  |  |  | ● |  |
| **Contain and stop** | | | | | | |
| Pause, quarantine, kill | One command for an agent and everything it spawned, with a receipt of what stopped and what didn't |  | ● |  |  |  |
| Egress allow-list | A local proxy keeps each run to its allowed hosts; never terminates TLS |  | ● |  |  |  |
| Automatic stops and response rules | On budget, tamper or a stuck loop; events trigger alert, ask, pause or quarantine |  |  | ● |  |  |
| Laptop protections | Canary files, file snapshots before destructive operations |  |  | ● |  |  |
| Stop from anywhere | Chat or phone, with the same anti-spoofing as approvals |  |  | ● |  |  |
| Hosted-runtime and fleet stops | AgentCore, Foundry, Vertex and serverless, with honest receipts; stop every agent matching a rule, with dual control |  |  |  | ● |  |
| **Control cost** | | | | | | |
| Model-call cost | Every model call recorded with tokens and cost |  | ● |  |  |  |
| Budgets | Caps on money, tokens, steps and calls per thread, task, session and agent; a typed `budget_exhausted` result |  | ● |  |  |  |
| Fleet and scoped budgets | One cap across a team's agents; per day and project; a child agent draws on its parent |  |  | ● |  |  |
| **Prove what happened** | | | | | | |
| Tamper-evident ledger | Every decision, approval, credential and stop, hash-chained | ● |  |  |  |  |
| Evidence bundles | Verified offline by a third party with a standalone verifier | ● |  |  |  |  |
| OpenTelemetry | Spans with pinned GenAI conventions; metrics in 0.1.1 | ● | ● |  |  |  |
| Compliance and exports | Compliance reports with what is not evidenced, scheduled evidence, OCSF, OpenInference, SIEM sinks, agent BOM |  |  | ● |  |  |
| Event subscriptions | Other tools react to decisions, approvals and stops as they happen |  |  | ● |  |  |
| Fleet store and data residency | Postgres tier for many tenants; records stay in each tenant's region |  |  |  | ● |  |
| **Investigate and respond** | | | | | | |
| Explain | Which rule decided, and what one change would flip it | ● |  |  |  |  |
| Investigation commands | Sessions, replay, search, cost |  | ● |  |  |  |
| Deeper investigation | Impact, oversight, coverage, forensics, detectors, attack paths, console |  |  | ● |  |  |
| Role-based access | Each role sees only its data; cross-role reads recorded |  |  |  | ● |  |
| **Prove the defences work** | | | | | | |
| Self-attack | agentgovern attacks itself every release, misses published | ● | ● |  |  |  |
| Attack packs | Real incidents replayed against your deployed stack, judged by independent witnesses; rerunnable results |  |  | ● |  |  |
| Across stacks | One pack across many stacks; SIEM detection checks; bypass search |  |  |  | ● |  |
| **Every agent, every scale** | | | | | | |
| LangGraph and Claude Code | LangGraph governed by swapping one node; Claude Code guarded and approved, live-verified | ● |  |  |  |  |
| LangChain, PydanticAI, OpenAI Agents SDK, MCP | One middleware entry for `create_agent`; any MCP client through the proxy; Claude Code credential and stop |  | ● |  |  |  |
| One container | Headless mode with health checks, one replica per store |  | ● |  |  |  |
| More frameworks and coding agents | CrewAI, Microsoft Agent Framework, Google ADK, LlamaIndex, smolagents, Strands; Codex CLI, Cursor, Gemini CLI, OpenCode |  |  | ● |  |  |
| TypeScript | LangGraph.js and the Vercel AI SDK through a typed client (agentgovern-js) |  |  | ● |  |  |
| Kubernetes | Sidecar mode |  |  | ● |  |  |
| Hosted runtimes, durable workflows, any language | AgentCore, Foundry, Vertex, serverless; Temporal; gateways for agents without an SDK |  |  |  | ● |  |
| Team service | SSO, roles, multi-tenancy, high availability |  |  |  | ● |  |
| Windows, browser and computer-use, A2A | Windows support; UI actions governed like tool calls; agents dealing with other companies' agents |  |  |  |  | ● |
| macOS and Linux, offline | One machine, no account, every egress opt-in | ● |  |  |  |  |
| **Build on agentgovern** | | | | | | |
| Python library and schemas | `evaluate`, `ask` and `trace_agent` (`lease` and `stop` in 0.1.1); published JSON Schemas | ● | ● |  |  |  |
| Open specs, extension SDK, control API | Versioned specs with conformance kits; plugin contracts; everything the CLI does over a local API; embedded mode |  |  | ● |  |  |
| Shared suite services and pack registry | Registry, identity, ledger, budgets and approvals for other products; signed community policy packs |  |  |  | ● |  |
| Contract stability, attestations, payments, real-time | 1.0 and LTS; signed run attestations; payment mandates; pre-approved envelopes for voice and live chat |  |  |  |  | ● |

**Not in scope:** agentgovern is not an agent framework: it never plans, orchestrates, runs or builds agents, and never rebuilds what a framework already has (state, memory, model routing, evals). It does not judge how good an agent's work is, detect prompt injection, store secrets or certify compliance ([PRD 13](docs/prd/13-non-goals.md)). Release detail is in the [roadmap](docs/prd/09-roadmap.md).

## Principles

- **No model in the trust path.** Deciding, approving, redacting, hashing and verifying are deterministic.
- **Fail closed.** Any error is a deny or a stop, never an allow. An adapter on an untested framework version refuses guarded calls.
- **Honest unknown.** What agentgovern could not observe is recorded as `unknown`, never guessed.
- **Local first.** Works offline on one machine with no account; every egress is opt-in.
- **The model gets no vote.** Policy, approvals and stop state live outside the agent's reach.
- **Integrate, never rebuild.** The framework owns orchestration, state, models and memory; agentgovern adds decisions, approvals, credentials, stops, budgets and evidence.
- **Evidence over claims.** Every published number comes from a results file.

## Planned usage (0.1.0)

Illustrative; it does not run yet.

```sh
pip install "agentgovern-core[langgraph]"
agentgovern policy init --from-tools myagent.tools:TOOLS   # starting policy, in shadow mode
agentgovern explain <decision-id>                          # why, and what would change it
agentgovern pending                                        # approval requests waiting for you
agentgovern evidence <session> --out bundle.zip            # verify it offline anywhere
agentgovern init                                           # Claude Code: prints what it will write, then asks
```

```python
import agentgovern

@agentgovern.tool(action_class="money", data_class="customer", human_gate="required")
def issue_refund(order_id: str, amount: str) -> str:
    ...

tools = agentgovern.govern_tools([lookup_order, issue_refund])   # or wrap an existing tool list
```

In a LangGraph graph, the governed tool node replaces the stock one; an `ask` pauses the graph with LangGraph's own `interrupt()`, and timeout means deny.

## Works with (0.1.0)

LangGraph and Claude Code (guard and approve, live-verified), on macOS and Linux. 0.1.1 adds LangChain `create_agent`, PydanticAI, the OpenAI Agents SDK and any MCP client; Codex CLI and more frameworks arrive in 0.2.0. The generated compatibility table ships with each release.

## Documentation

| | |
|---|---|
| [docs/](docs/README.md) | Index and conventions |
| [docs/prd/](docs/prd/README.md) | Product requirements, with a review order; PRD 05 names the release of every requirement |
| [docs/prd/09-roadmap.md](docs/prd/09-roadmap.md) | Roadmap: what each release contains, and the companion repos |
| [docs/wbs/v0.1.0/](docs/wbs/v0.1.0/wbs-v0.1.0-index.md) | Work breakdown for 0.1.0: milestones `0.1.0-M0` to `0.1.0-M17`, field tests and release last |
| [docs/wbs/v0.1.1/](docs/wbs/v0.1.1/wbs-v0.1.1-index.md) | Work breakdown for 0.1.1: milestones `0.1.1-M0` to `0.1.1-M10` |
| [docs/adr/](docs/adr/README.md) | Architecture decisions (planned) |
| [docs/design/](docs/design/README.md) | Design docs (planned) |
| [docs/articles/](docs/articles/README.md) | Article seedlings and a learnings log |

## Security

Report vulnerabilities privately; see [SECURITY.md](SECURITY.md).

## License

Apache-2.0. See [LICENSE](LICENSE).
