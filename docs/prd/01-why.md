# PRD 01 — Why

> **BLUF:** an agent that can act needs five things to be safe to run: a decision before each action, a human for the irreversible ones, credentials it cannot leak, a way to stop it everywhere at once, and a record nobody can quietly edit. These only work when they are one system: the decision must know the stop state, the approval must bind to the exact action the credential is issued for, and the record must join all of it on one id. agentgovern is that one system.

## 1. The problems

| # | Problem | What goes wrong |
|---|---|---|
| W1 | **Allow-lists are not decisions.** The same tool is harmless in staging and dangerous in production; the same read is fine on public docs and risky on customer data. | Teams choose between "ask every time" (fatigue, auto-approval) and "allow everything" (incidents). |
| W2 | **Approval prompts are weak.** A prompt says "agent wants to run a command". It does not bind to the exact arguments, has no deadline, can be answered by a forwarded link, and trains people to click yes. | A destructive command is approved because the card hid what it would do. |
| W3 | **Agents hold real secrets.** Keys sit in `.env` files, MCP configs and environments the agent reads. A context dump or a poisoned tool exfiltrates them. | One leak means a quarter of rotation, and no one can say what the agent could reach. |
| W4 | **Nobody can stop an agent everywhere at once.** Killing the parent leaves child processes, spawned MCP servers, live credentials and open sessions. Each layer has its own switch and its own owner. | The incident keeps running while responders look for owners. |
| W5 | **The stop destroys the evidence.** Deleting the process or pod deletes its record. | The post-incident review has nothing to review. |
| W6 | **Nothing is provable afterwards.** Harnesses do not ship an exportable, vendor-neutral, tamper-evident trail of tool calls, decisions and approvals. | "Did a human approve that?" has no defensible answer. |
| W7 | **Defences are claimed, not proven.** A policy edit can silently un-block a known attack; red-team results go stale after the next config change; vendors publish catches, not misses. | Teams find out in production. |

## 2. Why one product

Each problem above has partial answers on its own. They fail at the seams:

- A **decision** that cannot see the **stop state** allows the next call of an agent that is being stopped.
- An **approval** that is not bound to the **credential issuance** lets an approved action run with a broader credential than was approved.
- A **stop** that cannot reach the **credentials** leaves the agent's keys live after its processes die.
- A **record** written separately by each piece cannot answer "who approved the call that used this credential just before the stop", because the pieces disagree on ids, clocks and formats.
- An **attack test** that grades a defence by the defence's own log measures the log, not the defence.

So agentgovern has one Action model, one Decision model, one RunContext, one ledger and one event vocabulary ([PRD 02](02-architecture.md)). Every stage reads and writes the same things.

## 3. What success changes

| Before | With agentgovern |
|---|---|
| "Is this allowed?" depends on a prompt and a person's patience | A deterministic decision with a named rule, in under 100 ms |
| An approval is a click on a vague prompt | A request bound to the exact action, answerable in 15 s, denied on timeout |
| Agents read real keys | Agents hold references; a context dump finds zero usable credentials |
| Stopping an agent is a hunt across layers | One command, ≤ 1 s, with a receipt listing what survived |
| Evidence is whatever logs happened to exist | One hash-chained ledger and an offline-verifiable bundle |
| "Our defences work" | Attack packs with independent witnesses, misses published |

## 4. Principles

1. **Deterministic trust path.** No model decides, approves, redacts or verifies.
2. **Fail closed.** No failure leads to allow.
3. **Honest unknown.** Missing facts are `unknown`, never guessed.
4. **Local first.** Works offline on one machine; egress is opt-in.
5. **Evidence over claims.** Every public number comes from a results file; misses are published.
6. **The model gets no vote.** Policy, approvals and stop state live outside the agent's reach.
