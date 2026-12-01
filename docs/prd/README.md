# agentgovern — Product Requirements (0.1.0)

Requirements for **agentgovern**, one product that guards, approves, stops and proves what AI agents do. One package, one core, one `agentgovern` command. Every agent action goes through one flow: **intake → decide → approve → enforce → record**; investigation and attack testing read and exercise that same flow ([PRD 02](02-architecture.md)).

> **Status:** draft (2026-11-30). 0.1.0 is the first release; 0.1.1 is an intermediate release that completes the builder MVP. Priorities are must (for the release each row names: 0.1.0, 0.1.1, or 0.2.0 for musts moved out), should (next) and could (direction). Numbers are targets until a results file measures them. Items marked **(new)** were added while writing these PRDs; open questions are listed in PRD 10.

## Documents

| # | Document | Covers |
|---|---|---|
| 00 | [Overview and FAQ](00-overview.md) | What agentgovern is, in one page, and the questions users ask |
| 01 | [Why](01-why.md) | The problems, and why they need one product |
| 02 | [Architecture](02-architecture.md) | One flow, one package, the rules, one guarded call end to end |
| 03 | [Landscape](03-landscape.md) | Standards it aligns with; designs it learns from |
| 04 | [Users and Journeys](04-users-and-cujs.md) | Ten users; thirty-three critical journeys with success lines |
| 05 | [Features](05-features.md) | **The requirements**, by flow stage: intake, decide, approve, enforce, record, investigate, attack testing, cross-cutting |
| 06 | [Security Baseline](06-security-baseline.md) | Controls required before release |
| 07 | [Success Metrics](07-success-metrics.md) | The 0.1.0 and 0.1.1 release gates; what we track after |
| 08 | [Risks](08-risks.md) | Risk register with tripwires |
| 09 | [Roadmap](09-roadmap.md) | 0.1.0 and 0.1.1 scope and build order; later releases; companion repos |
| 10 | [Decisions](10-decisions.md) | What is decided; what is open |
| 11 | [Traceability](11-traceability.md) | Journey → requirements → gate → test |
| 12 | [Non-Functional Requirements](12-non-functional-requirements.md) | Dependencies, platforms, performance, determinism, reliability |
| 13 | [Non-Goals](13-non-goals.md) | What agentgovern will not do |
| 14 | [Data Model](14-data-model.md) | RunContext, Action, Decision, approval, credentials, stop, budget, ledger, attack results |
| 15 | [Interface Contracts](15-interface-contracts.md) | Library, local service, extension protocols, conformance kit |
| 16 | [Versioning & Compatibility](16-versioning-and-compatibility.md) | What changes additively, and how stored data stays readable; framework adapter rules; frameworks and runtimes by release |
| 17 | [Test Strategy](17-test-strategy.md) | Test layers and rules |
| 18 | [Standards & Claims](18-standards-and-claims.md) | Claims rules, allowed and forbidden claims, standards alignment |
| 19 | [CLI, Exit Codes, Errors & Config](19-cli-exit-codes-errors-config.md) | Command map, the exit-code table, reason codes, config, `doctor` |
| 20 | [Keys & Trust](20-keys-and-trust.md) | Signing keys, trust store, verification results |
| 21 | [Retention, Legal Hold & Erasure](21-retention-holds-erasure.md) | Defaults and rules |
| 22 | [Evidence Completeness](22-evidence-completeness.md) | Intact, complete, leak-free |
| 23 | [Approver Identity & Authority](23-approver-identity-and-authority.md) | Who may answer, how they are authenticated, under which authority |
| 24 | [Schemas, Release & Supply Chain](24-schemas-release-supply-chain.md) | Published schemas; what each release ships |
| 25 | [Threat Model](25-threat-model.md) | Boundaries, actors, STRIDE, residual risks |
| 26 | [Ownership](26-ownership.md) | Roles; every must ships in the release it names |

## Review order

1. 02 Architecture · 13 Non-Goals · 01 Why: the shape and the boundary.
2. 05 Features: the requirements, stage by stage.
3. 14 Data Model · 15 Interface Contracts · 19 CLI: the surface.
4. 06 Security · 25 Threat Model · 20 Keys: the trust story.
5. 04 Users · 07 Metrics · 11 Traceability · 17 Tests: how it is proven.
6. 00 · 03 · 08 · 09 · 10 · 12 · 16 · 18 · 21–24 · 26.
