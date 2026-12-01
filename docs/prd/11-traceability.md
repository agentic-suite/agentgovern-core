# PRD 11 — Traceability

> **BLUF:** every critical journey ([PRD 04](04-users-and-cujs.md)) maps to the requirements that deliver it ([PRD 05](05-features.md)), the release gate that proves it ([PRD 07](07-success-metrics.md)) and the test layer that checks it ([PRD 17](17-test-strategy.md)). A must requirement that no journey or gate needs is a candidate to cut; a journey with no gate is not done.

| Journey | Requirements | Gate | Test layer |
|---|---|---|---|
| J1 First guarded call | IN-1, IN-10–IN-14, X-2, X-3, RE-1 | G19, G1 | Journey, timed runs |
| J2 Decision with a reason | DE-1–DE-8, DE-10–DE-16, DE-50 | G3, G4, G5 | Golden decisions, benchmark |
| J3 Approve the right action | IN-60–IN-65, AP-1–AP-14, AP-20–AP-27, AP-40 | G6, G7 | Contract, poisoned corpus, state fuzz |
| J4 Escalate then deny | AP-3–AP-5, AP-42 | G7 | Scheduler tests with fake clock |
| J5 Flood becomes one event | AP-43 | G6 | Load fixture |
| J6 Stop one agent and its tree | IN-70–IN-76, EN-40–EN-56, RE-73–RE-75 | G10, G11, G12 | Rehearsal, hostile harness |
| J7 Pause, look, decide | EN-40, EN-50, EN-51, EN-53, IV-8 | G1 | 24 h pause test (nightly) |
| J8 Agent never holds a secret | EN-10–EN-25 | G8, G14 | Context-dump pack, canary |
| J9 Revoke in one second | EN-30–EN-34 | G9 | CI on every commit |
| J10 Investigate and hand over evidence | IV-1–IV-6, RE-70–RE-72 | G13 | Conformance vectors |
| J11 Human in the loop? | RE-33, RE-34, IV-5 | G1 | Derivation fixtures |
| J12 Policy change cannot un-block an attack | DE-54, DE-55, DE-57, AT-2, AT-30, AT-31 | G16, G17 | Golden and incident replays |
| J13 Shadow first | DE-52, DE-53, IV-9 | G1 | Journey |
| J14 Budget the blast radius | DE-30–DE-33, EN-60 | G3 | Golden decisions |
| J15 CI waits for a human | AP-45 | G1 | Journey with exit codes |
| J16 Attack my own stack | AT-1–AT-8, AT-20–AT-27, AT-40–AT-43 | G15, G16 | Attack runs with witnesses |
| J17 Compliance offline | IV-13 | G23 | Executable docs |
| J18 Erase and prove it | RE-50–RE-53 | G13 | Conformance vectors |
| J19 Fleet rollout | IN-12, RE-79, X-3 | G18 | Managed-policy fixtures |
| J20 Verify with nothing installed | RE-72, RE-78 | G13 | Standalone verifier in CI |
| J21 Set up who approves what | AP-73, AP-77, AP-82 | G1 | Journey |
| J29 Approve the plan once | DE-80–DE-84 | G35 | Manifest fixtures |
| J30 Catch a changed tool | IN-90–IN-93 | G36 | Lock drift pack |
| J31 Keep an agent to its hosts | EN-90–EN-92 | G37 | Egress pack |
| J32 Get the files back | EN-95, EN-96 | G38 | Snapshot fixtures |
| J33 Respond without a human in the loop | EN-93, EN-94, EN-97 | G39 | Rule and canary fixtures |
| J22 Why an action was not enforced | IN-12a, RE-13a, IV-6 | G18 | Compatibility job |
| J23 One policy, every harness | DE-64, DE-10, DE-11 | G3 | Compiler round-trip on the golden set |
| J24 Rotate without restart | EN-20, EN-13 | G8 | Lifecycle pack |
| J25 Admit only stacks with fresh proof | AT-66, AT-67 | G15 | Attestation verifier |
| J26 Backtest a policy change | DE-57, AT-30 | G17 | Backtest fixtures |
| J27 Package an incident | IV-16, RE-70–RE-72 | G13 | Conformance vectors |
| J28 Pick between defences honestly | AT-77, AT-51, AT-57 | G21 | Head-to-head fixtures |
| J34 Govern my LangGraph agent from line 1 | BX-1–BX-19, IN-31, DE-52, AP-1–AP-8, EN-10–EN-20, EN-30–EN-35, EN-40–EN-56, RE-70–RE-72 | GB1–GB8 | Timed journey runs, container run, adapter CI matrix |

## Gates without a single journey

| Gate | Requirements | Test layer |
|---|---|---|
| G20 One of each | IN-1, IN-9, IN-9a, X-1 | Duplicate check in CI |
| G24 Approver study | AP-80 | Study protocol |
| G25–G26 Rehearsal method and phase budgets | AT-23, AT-24a, EN-70, EN-71 | Rehearsal |
| G27 Revoke method | EN-35 | Revoke timing job |
| G28 Meta-verification | AT-80 | Meta-verification pack |
| G29 Dark holdout | AT-75 | Holdout run |
| G30 Approval scenarios | AP-81 | Scenario catalogue |
| G32 Runbooks and fallbacks | X-10, X-11 | Rehearsal legs |
| G33 Demos | EN-75, DE-65 | Recorded runs |
| G34 Limitations register | AT-73 | Release artifact |
| G40 Signed policy | DE-85 | Signing fixtures |
| G31 Not-enforced honesty | IN-12a, RE-13a | `enforced_by` fixtures |

## Requirement to test, 0.1.0-M0

Built from the `pytest.mark.req(...)` markers in `tests/`. "M0 part" means the requirement is only partly delivered in M0; the rest arrives in the milestone named in the [0.1.0 WBS](../wbs/v0.1.0/wbs-v0.1.0-index.md#requirements--work-items-all-145-rows-marked-010-in-prd-05).

| Requirement | Test files | Scope in M0 |
|---|---|---|
| X-1 | `test_cli_registry.py`, `test_config.py`, `test_exit_codes.py`, `test_reason_codes.py`, `test_service_sockets.py` | M0 part: command registry, exit codes, reason codes, layered config; commands are built in later milestones |
| X-2 | `test_cli_init.py`, `test_install.py` | M0 part: consent, plan, backup, byte-for-byte uninstall; harness hook install is M2 |
| X-3 | `test_doctor.py` | M0 part: the nine M0 checks; hooks, daemon, chain and redaction self-test come later |
| X-5 | `test_scaffold.py` | M0 part: version, entry points, typed package |
| X-6 | `test_clock.py` | M0 part: the clock and time guard only; performance budgets and the CI gate come later |
| X-9 | `test_cli_init.py`, `test_cli_registry.py`, `test_log.py`, `test_reason_codes.py` | M0 part: three-sentence errors for the M0 reason codes, structured log |
| X-13 | `test_one_of_each.py`, `test_scaffold.py` | M0 part: duplicate-piece check and scaffold; the conformance runner comes later |
| IN-1 | `test_canonical.py`, `test_models.py` | M0 part: Action model and canonical digest; intake paths come later |
| IN-2 | `test_vocabulary.py` | M0 part: normalization data and vocabulary |
| IN-4 | `test_vocabulary.py` | M0 part: canonical vocabulary with baseline risk |
| IN-6 | `test_models.py` | M0 part: producer on the Action model |
| IN-7 | `test_models.py` | M0 part: limits on the model |
| IN-9 | `test_registry.py` | M0 part: agent registry |
| IN-9a | `test_registry.py` | M0 part: session model |
| RE-6 | `test_layout.py` | M0 part: modes at creation and loose-mode reporting; ledger, rejects and spool files come with their milestones |
| RE-40 | `test_redact.py` | M0 part: the redactor core |
| AP-5 | `test_clock.py` | M0 part: clock and deadline primitives; the persisted approval timers come with approvals |

The work items that deliver each requirement are listed in the WBS of its release: [0.1.0](../wbs/v0.1.0/wbs-v0.1.0-index.md#requirements--work-items-all-145-rows-marked-010-in-prd-05), [0.1.1](../wbs/v0.1.1/wbs-v0.1.1-index.md).

Which release each journey passes in is in [PRD 04 §2](04-users-and-cujs.md#journeys-by-release); which release each requirement and gate ships in is the Release column of [PRD 05](05-features.md) and [PRD 07](07-success-metrics.md).

Every test that covers a requirement names its requirement id, so this table can be generated from the test suite and diffed in CI.
