# WBS 0.1.0 — Part 6: Record (0.1.0-M11)

**BLUF:** **0.1.0-M11** completes the record: privacy modes and the redaction self-test gate, OTel export, evidence bundles with the standalone verifier, and decision evidence.

> **Standard exit criteria + closure apply to every milestone** — see the [index](wbs-v0.1.0-index.md): **`.D0`** first, then implement one ticket at a time (test first), then **`.T` · `.C` ≥ 95% · `.L` · `.CR` · `.D` · `.CI` (push to `feat-v0.1.0`) · `.W`**.

---

## Milestone 0.1.0-M11 — Record: privacy, export & evidence

**Goal:** the record is private by construction, exported to standard backends without leaking content, and handed to a third party as a bundle that verifies offline with three separate verdicts.

**Journeys:** J20 (CLI verifier) · **PRDs:** [05](../../prd/05-features.md) §5.4–5.7, [21](../../prd/21-retention-holds-erasure.md), [22](../../prd/22-evidence-completeness.md), [24](../../prd/24-schemas-release-supply-chain.md) · **Decisions:** D-12, D-38, D-39

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 11.D0 | **Design docs first** | Privacy modes and double gates, self-test and egress gate, OTel mapping, bundle layout, standalone verifier, decision evidence | `docs/design/record.md` | reviewed before code | #444 | — | RE-41 |
| 11.1 | Privacy modes | `metadata-only` (default), `truncated`, `hashed`, `full`; prompts and responses stored only with mode and capture both enabled; secrets masked in every mode; adds `agentgovern redact --mode` | `redact.py` | mode matrix property-tested | #445 | — | RE-41 |
| 11.3 | Redaction self-test gate | Every egress blocked until the self-test passes; runs at start; a config change disabling redaction or enabling export without a pass is rejected | `redact.py` | export refused with failing self-test | #447 | — | RE-44 |
| 11.8 | OTel export | GenAI spans (`create_agent`, `invoke_agent`, `invoke_workflow`, `plan`, `execute_tool`) with `gen_ai.*` and `agentgovern.*` attributes linked to ledger seq; semconv pinned; drift job; `opentelemetry-api` only | `record/telemetry` | spans load into two reference backends unmodified | #452 | — | RE-60 |
| 11.9 | OTLP export | Opt-in HTTP and gRPC, at-least-once from a persisted watermark, failure never loses local records | `record/export` | endpoint-down fixture loses nothing and resumes | #453 | — | RE-61 |
| 11.10 | Content-safe export | `metadata-only` never exports content; mapping property-tested | `record/export` | property test across modes | #454 | — | RE-62 |
| 11.12 | Evidence bundle | `agentgovern evidence <session> [--out]`: manifest with hashes, records, chain segment, verdicts, notes, deterministic summary, schemas, forensic-soundness statement | CLI | bundle fixture verifies offline | #456 | J10 | RE-70 |
| 11.13 | Three verdicts | Intact, complete and leak-free reported separately; gaps, tombstones and purges on the front page | bundle | collapsed verdict is a test failure | #457 | J10 | RE-71 |
| 11.14 | `evidence verify` + standalone verifier | Offline verify with no store; stdlib-only zipapp and a short reference implementation; both pass the conformance vectors; unknown format rejected | verifier | third party verifies on another machine (J20) | #458 | J20 | RE-72 |
| 11.15 | Decision evidence | Action, matched rule, policy version and hash, event ref; re-evaluated offline against the pinned policy | CLI | re-evaluation gives the recorded outcome | #459 | — | RE-76 |
| 11.T | Tests | Privacy matrix, self-test gate, OTel, OTLP resume, content-safe export, bundles, verdicts, verifiers, decision evidence | tests | all new paths covered | #461 | — | — |
| 11.C | Coverage gate | Coverage ≥ 95% on 0.1.0-M11 modules | report | ≥ 95% | #462 | — | — |
| 11.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #463 | — | — |
| 11.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #464 | — | — |
| 11.D | Docs | Privacy guide, export, evidence bundle format, verifier guide; traceability rows | docs | docs updated + linked here | #465 | — | — |
| 11.CI | Commit & push | On `feat-v0.1.0` | git | pushed | — | — | — |
| 11.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] No egress happens without a passing self-test; secrets are masked in every privacy mode
- [ ] 0 canary secrets in the ledger, receipts and evidence bundles (G14, 0.1.0 part)
- [ ] Bundles verify offline with the standalone verifier; three verdicts never collapse (G13)

**Docs (11.D, planned):** `docs/design/record.md` · `docs/guides/privacy.md` · `docs/reference/export.md` · `docs/reference/evidence-bundle.md` · `docs/guides/verify-offline.md`

---

Part 6 green ⇒ the record is private, exportable and verifiable offline; proceed to [Part 7 (0.1.0-M12–0.1.0-M13)](wbs-v0.1.0-part7-investigate-attack.md).
