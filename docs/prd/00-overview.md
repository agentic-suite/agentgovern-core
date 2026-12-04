# PRD 00 — Overview and FAQ

> **BLUF:** what agentgovern 0.1.0 is, in one page, and the questions a user will ask. Every number is a **target** until its results file ships with the release ([PRD 18](18-standards-and-claims.md)).

## Announcement

**agentgovern 0.1.0 — run AI agents like you mean it**

Your agents can now push code, change infrastructure and spend money. agentgovern lets you say yes to that without crossing your fingers.

Every action gets a decision you can read. Irreversible ones wait for a person who can see exactly what will happen, and if nobody answers, nothing happens. Agents never hold your keys: they get a credential for one call, to one server, for one session, and it dies in a second when you say so. When something goes wrong, one command freezes the agent and everything it started, keeps the evidence, and hands you a receipt that says what stopped and what didn't.

And because claims are cheap, agentgovern attacks itself: it replays real incidents against your own setup and shows you the misses, not just the wins.

One install. Works offline. Free and open source.

`pip install agentgovern-core && agentgovern init`

## What it is

agentgovern guards, approves, stops and proves what AI agents do, from one install. Open source (Apache-2.0), local-first, no account, no cloud, no model in the trust path.

Every action an agent proposes goes through one flow:

- **Decide.** A deterministic Cedar policy returns allow, deny, ask, rate-limit, redact or stop, with the rule and the one change that would flip it. Task manifests let a human approve a plan once.
- **Approve.** An `ask` becomes a request bound to the exact action. The approver sees what will happen, why it was asked and the blast radius, and answers from a terminal, an IDE or a second device. No answer means deny.
- **Enforce.** Agents hold references, never secrets: agentgovern adds a short-lived credential scoped to one server, one tool and one session at the moment of use. A lockfile pins the agent's tools; a local proxy keeps it to its hosts. One command pauses, quarantines or kills an agent and everything it spawned, and revokes every credential it holds.
- **Record.** Every decision, approval, credential and stop goes into one tamper-evident ledger that exports to OpenTelemetry and produces evidence a third party verifies offline.

Attack packs replay documented incidents against the deployed stack; results, misses included, come from independent witnesses, not the defence's own log.

Getting started: `pip install agentgovern-core && agentgovern init`.

## Where it is going

0.1.0 governs a LangGraph agent and Claude Code on one machine. 0.1.1 completes the builder MVP: more frameworks, credentials, stops and one headless container. 0.2.0 covers every major agent and framework, richer approvals and auditor-ready evidence. 0.3.0 adds teams and fleets. The table of what each release contains is in [PRD 09 §1](09-roadmap.md#1-what-agentgovern-contains-at-030). Across all of them, agentgovern stays the governance layer for AI agents, enforced at runtime. It does not judge the quality of an agent's work ([PRD 13](13-non-goals.md)).

## FAQ

**Q: What does it run on?**
macOS and Linux, Python 3.11 or later. It works with Claude Code (guard and approve at 0.1.0, fixture-verified: Claude Code is not run live in 0.1.0; credential and stop at 0.1.1) and LangGraph at 0.1.0 (live-verified in CI on its tested range); LangChain `create_agent`, the OpenAI Agents SDK, PydanticAI and any MCP client at 0.1.1; Codex CLI at 0.2.0. Windows is not supported in 0.1.0.

**Q: Does it need a network or an account?**
No. Everything works offline on one machine. Exports, webhooks and chat channels are opt-in and stay blocked until the redaction self-test passes.

**Q: Does it use a model to decide?**
No. Deciding, approving, redacting, hashing and verifying are deterministic. A model can write an explanation if you configure one; it is labelled and never changes an outcome.

**Q: Does it stop prompt injection?**
It does not claim to detect or solve prompt injection. It makes the *action* deterministic, reviewable and stoppable: the engine evaluates the proposed call, not the prompt, so the model cannot argue past a rule.

**Q: How fast is a stop?**
Target: alert to full stop in 1 second or less, credential revocation in 1 second or less, measured in CI on every release. The receipt lists every descendant and anything that survived.

**Q: What can't it stop?**
Processes hosted by a third party, static keys stored somewhere agentgovern never sees, and side effects that already happened. The receipt says so by name.

**Q: Is it compliant with the EU AI Act / SOC 2 / ISO 42001?**
agentgovern produces evidence mapped to those frameworks and says what it does not evidence. It never claims compliance or certification.

**Q: My coding agent has no hooks. Can agentgovern still help?**
Yes, from below: credentials are added at egress, MCP calls go through the local proxy, and a stop works on the process tree and network. Decisions are still made and recorded; each record says which layer enforced it, or that nothing could.

**Q: How do I know the defences actually work?**
Attack packs replay documented incidents against your deployed stack. An independent witness (a canary file, a network sinkhole, a honey credential) decides whether the attack's effect happened; the defence's own log does not. Results come with confidence intervals, and misses are always published.

**Q: What does it cost?**
agentgovern is Apache-2.0. Every stop capability, receipt, verification and rehearsal is free.

**Q: Will it bury approvers in prompts?**
`ask` is reserved for irreversible action classes; budgets and rate limits absorb the rest. Floods become one digest, and a report flags gates that are always approved so they can be removed or tightened.

**Q: What if agentgovern itself fails?**
It fails closed: an error anywhere in the flow is a deny or a stop, never an allow. A recording failure never changes a decision; it raises a visible gap.
