# PRD 18 — Standards & Claims

> **BLUF:** agentgovern says only what it can prove. Every public number comes from a results file; every capability sentence maps to a claim with a green artifact; some phrases are forbidden outright. Standards are aligned with, never claimed as certification.

## 1. Claims rules

| Rule | Detail |
|---|---|
| C1 Numbers come from results files | `agentgovern report` recomputes counts and confidence intervals from `agentgovern.results.v1` files at read time; prose is written by people and never rewritten by tools |
| C2 Every result says what it does not prove | `does_not_prove` is required and non-empty |
| C3 Stale-audit | Every number in prose is traced to a results file and diffed; a mismatch fails CI |
| C4 Claims ledger | `claims.toml` lists each allowed claim, its exact wording, the artifact that proves it, owner and last-verified date; a claim with no live artifact fails CI; a claim without an artifact for two releases is removed |
| C5 Forbidden phrases | Fail the claims lint (literal and close variants) |
| C6 Misses are published | Every release publishes attack-pack misses and the self-attack result |
| C7 A field miss is Sev-1 | A miss against an allowed claim pulls the claim from public material the same day, with the evidence trail |
| C8 Evidence labels | `documented`, `conformance-tested`, `fixture-verified`, `live-verified`, `independently verified` (a third-party re-run); nothing is "supported" without one, and no text uses a stronger label than its evidence |
| C9 Standards verbs | **Conforms to** (a normative spec whose automated conformance tests pass), **Maps to** (tags plus published coverage and gaps), **Interoperates with** (round-trip tested), **Aligned with** (informative, no coverage claim) |
| C10 Regulatory wording | "Produces evidence relevant to <article>", never "satisfies" |
| C11 Claim scope | An attack result claims only what a specific deployed configuration did against a specific documented attack at a pinned version, plus how long revocation took, misses included |

## 2. Allowed claims (each needs its artifact)

- Decides every guarded action deterministically in under 100 ms p99 (benchmark results file).
- Approvals are bound to the exact action and expire to deny (state-machine fuzz, replay corpus).
- A full context dump finds zero usable credentials (context-dump pack).
- Revokes an agent's credentials in 1 second or less (revoke timing job).
- Stops an agent and its whole process tree in 1 second or less, verified in the rehearsal with zero survivors (rehearsal results file with hardware note).
- Stops agents whose hooks were removed (hostile-harness fixture).
- Records every decision, approval, credential and stop in a tamper-evident ledger that verifies offline (conformance vectors).
- Fails closed (fault matrix).
- Blocks the named incident pattern (incident replay with witnesses).
- Aligned with the named framework (compliance mapping, regenerated per release).
- Spoof, replay and forward attempts on approvals are rejected and logged (spoof, replay and forge matrix).
- An unanswered approval never becomes an allow (expiry fixtures plus a runtime counter of expiries resolving to allow, which must be 0).
- The agent holds only a reference; tokens are bound to one audience, one tool and one session (binding and replay pack).
- No credential is passed through to an upstream server (stdio and header packs).
- Every decision says which layer enforced it, or that none did (`enforced_by` fixtures).
- Attack results are witnessed, efficacy-checked against an unguarded twin, and published with their misses (attack-run attestation).

- Pins the agent supply chain by digest and catches drift before use (lock drift pack).
- Keeps an agent to its allowed hosts without breaking TLS (egress pack).
- Restores local files changed by a marked destructive operation (snapshot fixtures); never claims to undo remote effects.

Each allowed claim is a row in the evidence register shipped with the release: claim, method, artifact, date.

## 3. Forbidden claims

"Blocks all prompt injection"; "detects malicious / rogue agents"; "stops any agent anywhere"; "undoes / rolls back"; "guarantees zero survivors" (allowed: "verified in the rehearsal"); "tamper-proof" or "unhackable" (allowed: "tamper-evident"); "court-admissible"; "compliant with" or "certified" for any regulation or standard without an audit letter; "sub-second" without hardware and method; "AuthZEN-conformant" without a conformance report; "secure"; "covers all of"; "unforgeable approvals" (allowed: "spoof, replay and forward attempts are rejected and logged"); "prevents prompt injection"; "safe" for an extension (allowed: "no behaviour observed within N runs under conditions X"); a valid attestation described as "secure".

## 4. Standards alignment

| Standard | Alignment |
|---|---|
| OTel GenAI semantic conventions | Pinned version; spans and attributes; proposals upstream tracked as "submitted", never "adopted" |
| OCSF 1.5.0, CloudEvents | Export mappings, versioned and tested |
| IETF Agent Audit Trail, Agent Trace | Export and ingest at a pinned revision |
| Cedar, AuthZEN 1.0 | Policy language; decision API |
| MCP authorization, OAuth 2.1, RFC 8707 / 9728 / 8693 | Connection and credential behaviour |
| OWASP Agentic 2026 (ASI01–ASI10), OWASP LLM 2025, MITRE ATLAS | Tags on rule packs, attack packs and compliance rows; coverage matrix regenerated per release |
| NIST AI RMF, ISO/IEC 42001, ISO/IEC 27001, SOC 2, NIST SP 800-92 | Compliance report templates |
| EU AI Act Art. 9, 12, 14, 19, 26 | Logging, human oversight (approval and stop), evidence for authorities; alignment only |
| UK NCSC agentic-AI guidance, proposed US kill-switch legislation | Stop capability mapped; tracked, no claim until the text is final |

Regulatory facts are dated and re-verified before publication.
