# agentgovern-core

[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-green)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org/)
[![Status: planned 0.1.0](https://img.shields.io/badge/status-planned%200.1.0-orange)](docs/prd/README.md)

**Governance for AI agents, enforced at runtime, with proof.**

AI agents now push code, change infrastructure, hold credentials and spend money, often faster than anyone can watch. agentgovern is the governance layer for them: it runs at the speed of the agents, on every action, not as paperwork after the fact. Every action an agent takes is:

- **allowed on purpose,** by a policy you can read;
- **within budget,** for money, requests, calls and files;
- **approved by the right person** when it can't be undone;
- **stoppable at once,** with everything the agent started;
- **provable afterwards,** to anyone, offline.

It works the same for one developer on a laptop and for a company's fleet of agents. One open-source package (`agentgovern-core`), one core, one `agentgovern` command, and no model in the trust path.

agentgovern is also the core of agentic-suite: open specs, an extension SDK and a control API make it the layer that other products, vendors and teams build on.

> **Status: 0.1.0 in planning, release target 2026-12-15.** There is no code yet. This README describes agentgovern as planned through 0.3.0, about a year out. The capability table marks the release each part arrives in. Plans: [PRD set](docs/prd/README.md) and [roadmap](docs/prd/09-roadmap.md).

## How it works

Every action an agent proposes, whether a tool call, MCP request, shell command, model call or click, goes through one flow:

```
intake → decide → approve → enforce → record
```

On top of the record, you can investigate what happened and test whether the defences hold.

## Capabilities

The full list of what agentgovern is planned to do, and the release each part arrives in.

| Capability | What it does | 0.1.0 | 0.2.0 | 0.3.0 | Beyond |
|---|---|:-:|:-:|:-:|:-:|
| **Know every agent** | | | | | |
| Agent registry | One id per agent across every path that sees it | ● |  |  |  |
| Supply-chain lockfile | `agentgovern.lock` pins MCP servers, skills, plugins, hooks and instruction files by digest; drift is flagged | ● |  |  |  |
| Harness integrity | The agent and harness binaries are hashed at enrolment; an unknown or modified one is flagged | ● |  |  |  |
| Agent owners | Every agent has a named owner; ownerless agents are flagged |  | ● |  |  |
| Inventory | Every agent, tool, server and plugin on the machine, including ones nothing governs (`uncovered`) |  | ● |  |  |
| **Decide every action** | | | | | |
| Policy decisions | One Cedar policy: `allow`, `deny`, `ask`, `rate_limit`, `redact`, `stop`, with the matched rule and the one change that would flip it | ● |  |  |  |
| Task manifests | A person approves a plan once; the agent acts inside it | ● |  |  |  |
| Signed policy | Policy is signed; an unsigned or changed policy is refused | ● |  |  |  |
| Safe variants | Destructive commands get their safe form first (`plan` before `apply`, dry runs) | ● |  |  |  |
| Shadow mode | Decisions recorded while the agent sees `allow`, with would-have-blocked reports | ● |  |  |  |
| Policy in harness settings | Policy written into each harness's own permission settings, with drift detection |  | ● |  |  |
| Backtest and what-if | Replay real history against a candidate policy before it goes live |  | ● |  |  |
| Model and provider rules | Which providers and models each agent may use; every model call recorded with its cost |  | ● |  |  |
| Time, trust and data rules | Freeze windows, probation for new agents, data labels that keep secrets from external sinks |  | ● |  |  |
| Gradual rollout | Enforce a policy on 5%, 50%, then 100% of sessions |  |  | ● |  |
| Standard decision API | AuthZEN endpoint; Rego as a second backend |  |  | ● |  |
| **Keep people in charge** | | | | | |
| Bound approvals | An `ask` becomes a request bound to the exact action, with what, why and blast radius; timeout means deny | ● |  |  |  |
| Terminal, desktop, IDE and CI | Answer where you work; escalation and flood control | ● |  |  |  |
| Richer requests and answers | Evidence, alternatives and precedent; request changes; narrow the action; stale approvals fail |  | ● |  |  |
| Chat, phone and on-call | Matrix, Slack, Teams, mobile push; routed to whoever is on call |  | ● |  |  |
| Step-up and quorum | Fresh sign-in or several approvers for the riskiest actions |  | ● |  |  |
| Grants that expire | Session grants, approval windows and standing rules, all expiring |  | ● |  |  |
| Team approvals | SSO, SCIM roster, roles, claim and hand-off |  |  | ● |  |
| **Keep secrets out of agents** | | | | | |
| References, not secrets | Credentials added at egress for one server, one tool, one session | ● |  |  |  |
| Revoke in ≤ 1 s | Every credential an agent holds, in one command | ● |  |  |  |
| Credential scan and import | Find the secrets agents can read and move them behind references | ● |  |  |  |
| More backends | Vault, 1Password, Kubernetes and the AWS, GCP and Azure secret managers |  | ● |  |  |
| Raw secret reads | An agent reading a secret directly is flagged, denied or quarantined |  | ● |  |  |
| Workload identity | SPIFFE/WIMSE identities for CI and cloud agents |  |  | ● |  |
| Sender-constrained tokens | Tokens bound to the caller (DPoP) |  |  |  | ● |
| **Contain and stop** | | | | | |
| Egress allow-list | A local proxy keeps each run to its allowed hosts; never terminates TLS | ● |  |  |  |
| Canary files | Honey files and fake keys; any touch is an alert | ● |  |  |  |
| File snapshots | Files snapshotted before a marked destructive operation | ● |  |  |  |
| Pause, quarantine, kill | One command for an agent and everything it spawned, with a receipt of what stopped and what didn't | ● |  |  |  |
| Response rules | Events trigger actions: alert, ask, pause, quarantine | ● |  |  |  |
| Automatic stops | On budget, tamper or a stuck loop; escalate when an agent keeps acting |  | ● |  |  |
| Stop from anywhere | Chat or phone, with the same anti-spoofing as approvals |  | ● |  |  |
| Fleet stops | Stop every agent matching a rule, with dual control for wide stops |  |  | ● |  |
| **Control cost** | | | | | |
| Budgets | Caps on money, requests, calls and files changed; warn, downgrade or hard stop | ● |  |  |  |
| Fleet budgets | One cap across a team's agents | ● |  |  |  |
| Budget scopes | Per task, day, project and session; a child agent draws on its parent |  | ● |  |  |
| **Prove what happened** | | | | | |
| Tamper-evident ledger | Every decision, approval, credential and stop, hash-chained | ● |  |  |  |
| Evidence bundles | Verified offline by a third party; scheduled evidence | ● |  |  |  |
| OpenTelemetry export | Pinned GenAI conventions | ● |  |  |  |
| Compliance report | EU AI Act, ISO 27001/42001, SOC 2, OWASP, with what is not evidenced | ● |  |  |  |
| More exports | OCSF, IETF AAT, OpenInference, Langfuse, SIEM sinks |  | ● |  |  |
| Bill of materials and inventory | CycloneDX agent BOM; signed inventory per period; NIST AI RMF |  | ● |  |  |
| Fleet store | Postgres tier for many machines and tenants |  |  | ● |  |
| Browser verifier | Verify evidence in a browser, offline |  |  |  | ● |
| **Investigate and respond** | | | | | |
| Investigation commands | Replay, search, impact, oversight, coverage, cost | ● |  |  |  |
| Forensics | Session diff, subagent tree, provenance per line of code |  | ● |  |  |
| Detectors | Loops, denied clusters, write storms, with published precision and recall |  | ● |  |  |
| Attack paths | Reachable-harm graph from the inventory |  | ● |  |  |
| Console | Local read-only view of sessions, approvals, stops and evidence |  | ● |  |  |
| Role-based access | Each role sees only its data; cross-role reads recorded |  |  | ● |  |
| **Prove the defences work** | | | | | |
| Attack packs | Real incidents replayed against your setup, judged by independent witnesses, misses published | ● |  |  |  |
| Self-attack | agentgovern attacks itself every release | ● |  |  |  |
| Deeper testing | Hostile test servers, attack chains, imported suites, packs on every pull request |  | ● |  |  |
| Rerunnable results | Anyone reruns the published results in one command |  | ● |  |  |
| Across stacks | One pack across many stacks; SIEM detection checks; bypass search |  |  | ● |  |
| **Every agent, every scale** | | | | | |
| Claude Code and Codex CLI | Live-verified | ● |  |  |  |
| Frameworks and MCP | LangGraph, OpenAI Agents SDK, PydanticAI; any MCP client through the proxy | ● |  |  |  |
| More coding agents | Cursor, Gemini CLI, OpenCode |  | ● |  |  |
| More frameworks | CrewAI, AutoGen, LlamaIndex, smolagents, ADK |  | ● |  |  |
| Full MCP and MCP auth | Resources, prompts, elicitation, tasks; OAuth 2.1 |  | ● |  |  |
| CI, cloud and background agents | Attested per-run segments |  |  | ● |  |
| Browser and computer-use agents | Clicks and form fills under the same policy |  |  | ● |  |
| Team service | SSO, roles, multi-tenancy, high availability |  |  | ● |  |
| Windows, TypeScript SDK, A2A | Windows support, a TypeScript SDK, an A2A proxy |  |  |  | ● |
| macOS and Linux, offline | One machine, no account, every egress opt-in | ● |  |  |  |
| **Build on agentgovern** | | | | | |
| Python library and schemas | `agentgovern.evaluate`, `ask` and `stop`; published JSON Schemas | ● | | | |
| Open specs | Action, Decision, Approval, Stop receipt, Evidence and events as versioned specs with conformance kits | | ● | | |
| Extension SDK | Plugin contracts for adapters, backends, channels, executors, detectors, exporters and packs | | ● | | |
| Local control API | Everything the CLI does, over a local HTTP and gRPC API | | ● | | |
| Embedded mode | Frameworks and vendors embed decide, approve and record in their own product | | ● | | |
| Event subscriptions | Other tools react to decisions, approvals and stops as they happen | | | ● | |
| Shared suite services | Registry, identity, ledger, budgets and approvals for other agentic-suite products | | | ● | |
| Policy pack registry | Signed community policy packs | | | ● | |
| Run attestations | A signed statement an agent carries, checked by outside services before they accept its requests | | | | ● |

**Not in scope:** agentgovern does not judge how good an agent's work is, tune agents, detect prompt injection, store secrets or certify compliance ([PRD 13](docs/prd/13-non-goals.md)). Release detail is in the [roadmap](docs/prd/09-roadmap.md).

## Principles

- **No model in the trust path.** Deciding, approving, redacting, hashing and verifying are deterministic.
- **Fail closed.** Any error is a deny or a stop, never an allow.
- **Honest unknown.** What agentgovern could not observe is recorded as `unknown`, never guessed.
- **Local first.** Works offline on one machine with no account; every egress is opt-in.
- **The model gets no vote.** Policy, approvals and stop state live outside the agent's reach.
- **Evidence over claims.** Every published number comes from a results file.

## Planned usage (0.1.0)

Illustrative; it does not run yet.

```sh
pip install agentgovern-core
agentgovern init --posture balanced          # prints what it will write, then asks
agentgovern sessions                         # what your agents did, with decisions
agentgovern explain <decision-id>            # why, and what would change it
agentgovern pending                          # approval requests waiting for you
agentgovern credential scan                  # secrets your agents can read (masked)
agentgovern stop --agent <id> --reason "..." # stop it and everything it spawned
agentgovern evidence <session> --out bundle.zip
```

```python
import agentgovern

decision = agentgovern.evaluate(action, ctx)
if decision.outcome == "ask":
    resolution = await agentgovern.ask(action, ctx).wait()   # timeout = deny
```

## Works with (0.1.0)

Claude Code and Codex CLI (live-verified), LangGraph, the OpenAI Agents SDK, PydanticAI and MCP clients, on macOS and Linux. The generated compatibility table ships with each release.

## Documentation

| | |
|---|---|
| [docs/](docs/README.md) | Index and conventions |
| [docs/prd/](docs/prd/README.md) | Product requirements, with a review order |
| [docs/prd/09-roadmap.md](docs/prd/09-roadmap.md) | Roadmap: what each release contains, with 0.2.0 and 0.3.0 in detail |
| [docs/wbs/v0.1.0/](docs/wbs/v0.1.0/wbs-v0.1.0-index.md) | Work breakdown for 0.1.0: M0–M17, field tests and release last |
| [docs/adr/](docs/adr/README.md) | Architecture decisions (planned) |
| [docs/design/](docs/design/README.md) | Design docs (planned) |
| [docs/articles/](docs/articles/README.md) | Article seedlings and a learnings log |

## Security

Report vulnerabilities privately; see [SECURITY.md](SECURITY.md).

## License

Apache-2.0. See [LICENSE](LICENSE).
