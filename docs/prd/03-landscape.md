# PRD 03 — Landscape

> **BLUF:** agentgovern aligns with open standards instead of inventing formats, and reuses proven designs where they exist. This PRD lists what it must align with, what it reuses, and where it deliberately differs.

## 1. Standards it aligns with

| Area | Standard | How agentgovern uses it |
|---|---|---|
| Policy | Cedar | The policy language (permit / forbid, typed, analyzable) |
| Authorization API | OpenID AuthZEN Authorization API 1.0 | Decision endpoint; a conformant caller can point at agentgovern |
| Access control model | NIST SP 800-162 (ABAC), XACML PDP/PEP pattern | `(principal, action, resource, context)`; advice and obligations without XML |
| Agent protocol | Model Context Protocol (authorization chapter) | `tools/call` maps 1:1 to Action; proxy and authorization at the connection |
| OAuth | OAuth 2.1, RFC 9700, RFC 8707, RFC 9728, RFC 8693, RFC 9449 (later) | Audience-bound, tool-scoped, exchanged tokens; no token passthrough |
| Workload identity | SPIFFE/SPIRE, IETF WIMSE | Actor identity for credential exchange |
| Telemetry | OpenTelemetry GenAI semantic conventions, W3C Trace Context | Spans and attributes, pinned version |
| Security events | OCSF 1.5.0, CloudEvents | Export mappings |
| Audit trail | IETF Agent Audit Trail (draft), Agent Trace | Export and ingest, pinned revision |
| Supply chain | Sigstore, SLSA, CycloneDX (incl. AI-BOM), SPDX, OpenSSF Scorecard | Release signing, provenance, SBOM, agent BOM |
| Timestamps | RFC 3161 | Optional checkpoint anchoring |
| Forensics vocabulary | NIST SP 800-86, ISO/IEC 27037 | Forensic-soundness statement in evidence bundles |
| Risk taxonomies | OWASP Top 10 for Agentic Applications 2026, OWASP LLM Top 10 2025, MITRE ATLAS | Tags on rule packs, attack packs and compliance rows |
| Governance | NIST AI RMF 1.0 + GenAI profile, ISO/IEC 42001, ISO/IEC 27001, SOC 2, EU AI Act (Art. 9, 12, 14, 19, 26) | Compliance report templates (alignment, never certification) |
| Findings interchange | SARIF 2.1.0, JUnit XML | Attack results in code scanning and CI |
| Assessment records | OSCAL (assessment results, POA&M) | Attack findings and waivers for assessors |
| Threat intel | STIX 2.1 / TAXII | Adversary cards and incident briefs |
| Severity | CVSS v4.0, OWASP AIVSS, SSVC | Per-finding vector, never rolled up |
| Attestation | in-toto, SLSA, Sigstore | Signed attack-run results (`agentgovern/attack-result/v1`), release provenance |
| Vulnerability exchange | CycloneDX / SPDX with VEX | SBOM and exploitability status |
| Eval interchange | LangChain `agentevals`, OpenAI Agents SDK traces, OpenInference, Langfuse | Trajectory converters and export mappings |
| Agent protocols | A2A 1.0, AGENTS.md / SKILL.md / rules files | Proxy and inventory; instruction-file precedence and content-swap cases |

## 2. Designs it learns from

| Prior art | What agentgovern takes | What it does differently |
|---|---|---|
| Harness hooks (Claude Code, Codex CLI, Cursor, Gemini CLI) | The inline intercept point for tool calls | Hooks are an accelerant; stop and credential control also work from below with no hooks |
| LangGraph `interrupt()` and checkpointer | Pause-and-resume for approvals | Approval is bound to the exact action, single-use and expiring |
| OpenAI Agents SDK guardrails and `needs_approval` | In-framework checks | One decision engine for every framework and harness |
| Approval flows in ITSM and CI environments | A durable approval record with transitions | Claim plus authenticated principal; timeout always denies |
| Secret managers and vaults | Backends of record | agentgovern is not a vault; it brokers at egress and never holds a secret of record |
| Process supervisors and cgroups | Process-tree control | A mode ladder (pause, quarantine, kill) composed across process, network and credential layers |
| Attack-test suites (promptfoo, garak, AgentDojo, PyRIT, Inspect) | Case formats worth importing | Verdicts from independent witnesses against the deployed stack, not a model leaderboard |
| Transparency logs and in-toto | Hash chains, signed checkpoints | Local-first; tombstones keep the chain verifiable |

## 3. Where the space is open

- Policy that is the same across harnesses, frameworks and MCP clients.
- Blast-radius budgets (files, requests, spend, calls) as part of the decision.
- A stop that composes every layer and proves itself with a receipt.
- Credentials an agent never sees, including for local stdio MCP servers.
- Evidence a third party verifies offline without installing anything.
- Published misses.

## 4. What it does not try to be

A SIEM, a data lake, an IdP, a vault, a sandbox runtime, an injection classifier or a model leaderboard ([PRD 13](13-non-goals.md)).
