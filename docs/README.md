# agentgovern docs

Documentation for **agentgovern**: one product that guards, approves, stops and proves what AI agents do.

> **Status: 0.1.0 in planning, release target 2026-12-15.** The PRD set is drafted; no code exists yet.

## Sections

| Directory | Purpose | Status |
|---|---|---|
| [prd/](prd/README.md) | Product requirements: why, architecture, users and journeys, the requirements by flow stage, data model, contracts, CLI, security, threat model | **Draft** (2026-11-29) |
| [adr/](adr/README.md) | Architecture Decision Records for the load-bearing choices | Planned |
| [design/](design/README.md) | Design docs, one per area of the flow | Planned |
| [wbs/](wbs/v0.1.0/wbs-v0.1.0-index.md) | Work breakdown for 0.1.0: 18 milestones (M0–M17), every requirement traced to its work items | **Draft** |
| [reference/](reference/adapter-contract.md) | Reference: [adapter contract](reference/adapter-contract.md), [socket protocol](reference/socket-protocol.md), [tool declarations](reference/tool-declaration.md), [Cedar schema](reference/cedar-schema.md), [refusals](reference/refusals.md), [policy init](reference/policy-init.md), [explain](reference/explain.md), [policy signing](reference/policy-signing.md), [approval contract](reference/approval-contract.md), [approval states](reference/approval-states.md), [approval channels](reference/channels.md), [escalation and flood control](reference/escalation-and-flood.md), [compatibility table](reference/compatibility.md) (generated), plus the CLI, config, events, reason codes, ledger, keys and verify references | Built per milestone |
| [guides/](guides/langgraph.md) | Guides: [use as a library](guides/library.md), [govern a LangGraph agent](guides/langgraph.md), [LangGraph run records](guides/live-records.md), [write and check policy](guides/policy.md), [shadow mode](guides/shadow-mode.md), [development](guides/development.md) | Built per milestone |
| [articles/](articles/README.md) | Article seedlings and a learnings log filled in as the build happens | Seedlings |

These folders are created when the build first needs them, not before:

| Folder | Purpose |
|---|---|
| `runbooks/` | Operator runbooks, including the manual fallback for stopping an agent |
| `testing/` | Test plans and the conformance kit guide |
| `release/` | Release notes, claims ledger, security audit, by version |

## Start here

1. [PRD index](prd/README.md), then [Architecture](prd/02-architecture.md) and [Features](prd/05-features.md).
2. [Decisions](prd/10-decisions.md) for what is settled and what is open.

## Conventions

- **BLUF:** major documents start with the bottom line.
- **Honesty:** misses and limitations are documented, not hidden.
- **Generated numbers:** every headline number comes from a committed results file, never typed by hand.
- **Targets are labelled:** a number is a target until a results file measures it.
- **Versioned directories:** each documentation type is organized by version.
