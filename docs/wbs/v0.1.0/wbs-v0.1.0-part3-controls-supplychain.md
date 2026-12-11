# WBS 0.1.0 — Part 3: Decision Controls (0.1.0-M4)

**BLUF:** **0.1.0-M4** adds the controls that make decisions usable: explanations a reader can act on, shadow mode, signed policy, and permitted alternatives on every deny.

> **Standard exit criteria + closure apply to every milestone** — see the [index](wbs-v0.1.0-index.md): **`.D0`** first, then implement one ticket at a time (test first), then **`.T` · `.C` ≥ 95% · `.L` · `.CR` · `.D` · `.CI` (push to `feat-v0.1.0`) · `.W`**.

---

## Milestone 0.1.0-M4 — Decide: explanations, shadow mode & signed policy

**Goal:** every deny is explainable and actionable, with the one change that would flip it; builders run a new policy in shadow on real traffic before enforcing it with one switch; policy loads only when signed, and the last good version stays in force; every deny offers its permitted alternatives.

**Journeys:** J2, J13 · **PRDs:** [05](../../prd/05-features.md) §2.5, §2.7, [10](../../prd/10-decisions.md), [14](../../prd/14-data-model.md) §9b · **Decisions:** D-26, D-30, D-31

**Work items**

| # | Task | Description | Deliverable | Acceptance | Issue | Journey | Req |
|---|---|---|---|---|---|---|---|
| 4.D0 | **Design docs first** | Explanation templates and factor model, shadow semantics and the would-have-blocked report, policy signing format and verification order (labelled `single-signer` posture for a solo builder: PRD 10 D-74), permitted alternatives | `docs/design/decision-controls.md` | reviewed before code | #281 | — | DE-50 |
| 4.1 | `agentgovern explain` | Full breakdown: outcome, reason code, criticality, one templated sentence, factors, matched rule, `suggested_change`, policy version and hash | CLI | every deny names a rule; a deny with no matched rule is a test failure | #282 | J2 | DE-50 |
| 4.2 | Actionability test | CI test: given only the explanation and the action, a reader (fixture oracle) names the one change that flips the outcome | test | 100% of deny fixtures pass (G5) | #283 | J2 | DE-50 |
| 4.3 | Shadow mode | Decision recorded, caller sees `allow`; `agentgovern audit query --shadow`; calibration report of false-block and miss rates | `decide/shadow` | shadow-to-enforce delta is one filter; no agent code change to flip | #284 | J13 | DE-52 |
| 4.11 | Signed policy | Policy files, rosters, stop and trigger config load only with the required distinct reviewer signatures (default 2 for production postures); `agentgovern policy sign \| verify`; last good version stays on failure | `decide/signing` | unsigned or under-signed change never loads (G40) | #292 | — | DE-85 |
| 4.14 | Permitted alternatives | `permitted_alternatives[]` each evaluated true before return; agent-facing text is a curated template | `decide/` | every returned alternative re-evaluates to allow | #295 | — | DE-3 |
| 4.T | Tests | Explain, actionability, shadow and the switch to enforce, signing, alternatives | tests | all new paths covered | #296 | — | — |
| 4.C | Coverage gate | Coverage ≥ 95% on 0.1.0-M4 modules | report | ≥ 95% | #297 | — | — |
| 4.L | Lint & type gate | `ruff` zero; `mypy --strict` clean | CI | zero violations | #298 | — | — |
| 4.CR | Code review | Findings in [codereview-log.md](codereview-log.md), resolved | review log | no open findings | #299 | — | — |
| 4.D | Docs | Explain reference, shadow guide, policy signing; traceability rows | docs | docs updated + linked here | #300 | — | — |
| 4.CI | Commit & push | On `feat-v0.1.0` | git | pushed | — | — | — |
| 4.W | Update WBS | Checkpoint appended to the index Progress | WBS | checkpoint recorded | — | — | — |

**Exit criteria**

- [ ] Design docs first · all tests pass · coverage ≥ 95% · lint strict clean · docs updated · committed + pushed
- [ ] Actionability test passes for every deny (G5); shadow mode flips to enforce with no code change
- [ ] Every record made in shadow is marked as shadow; the would-have-blocked report lists every action that would have asked or been denied
- [ ] Unsigned policy never loads (G40)

**Docs (4.D):** [design/decision-controls.md](../../design/decision-controls.md) · [reference/explain.md](../../reference/explain.md) · [guides/shadow-mode.md](../../guides/shadow-mode.md) · [reference/policy-signing.md](../../reference/policy-signing.md) · [reference/refusals.md](../../reference/refusals.md#allowed-instead) · [reference/keys-and-trust.md](../../reference/keys-and-trust.md#policy-keys) · traceability rows in [PRD 11](../../prd/11-traceability.md#requirement-to-test-010-m4)


---

Part 3 green ⇒ every decision explains itself and policy can run in shadow; proceed to [Part 4 (0.1.0-M6–0.1.0-M7)](wbs-v0.1.0-part4-approve.md).
