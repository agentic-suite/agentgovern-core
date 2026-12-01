# PRD 17 — Test Strategy

> **BLUF:** tests are how agentgovern earns its claims. Every requirement has a test that names it; the release gate ([PRD 07](07-success-metrics.md)) is a set of CI jobs, not a checklist.

## 1. Layers

| Layer | What it proves | Runs |
|---|---|---|
| Unit and property | Chain invariants, canonical encoding, redaction under mutation, state-machine transitions, budget arithmetic, binding rules | Every commit |
| Contract (conformance kit) | Every adapter, channel, backend, driver, executor, sink and judge meets its protocol ([PRD 15](15-interface-contracts.md)) | Every commit |
| Golden decisions | The acceptance matrix; a deny → allow flip fails | Every commit |
| Fault matrix | Fail closed for every listed failure | Every commit |
| State-machine fuzz | Every illegal approval transition is rejected; no path from expiry to allow | Every commit |
| Parser fuzz | Hook JSON, socket frames, ledger lines, transcripts, MCP and A2A messages, OTLP, approval requests, policy and pack files | Nightly, committed corpus |
| Mutation | Trust path (chain, redaction, validation, approval acceptance, credential binding) under a surviving-mutant budget | Nightly |
| Journey | Every must journey end to end on clean macOS and Linux | Every merge to main |
| Golden harness corpus | Adapters replay real-shaped payloads without the harness installed | Every commit; drift check scheduled |
| Live harness | Claude Code end to end: guard and approve from 0.1.0, credential and stop from 0.1.1; Codex CLI from 0.2.0 | Nightly and release candidate |
| Rehearsal | Stop time and zero survivors; hostile harness | Every release candidate and weekly |
| Revoke timing | issue → revoke → replay fails ≤ 1 s | Every commit |
| Attack packs | Launch rule packs, context dump, self-attack pack, with witnesses | Every merge; release |
| Benchmarks | Latency and throughput targets, written as results files | Nightly; release |
| Soak | Sustained traffic with bounded memory, verify time and store size; 24 h pause | Nightly |
| No-network | Install, guard, approve, stop, record, verify with networking disabled | Every merge |
| Executable docs | Tutorials, cookbook and compliance rows run against a seed dataset | Every merge |
| Compatibility | Frozen stores, bundles and receipts from every release | Every commit |
| Scenario catalogue | Every approval requirement as a fixture with an exact verdict (state, reason codes, event order, receipts) | Every commit |
| Meta-verification | The attack tester cannot pass vacuously | Every merge; release |
| Dark holdout | Unpublished pack subsets agree with the published set | Every cycle |
| Judge canaries | No judge verdict flips without a pin change | Every cycle |
| Approver study | Zero-context correctness and speed on a frozen card set | Before release |
| Rehearsal method | ≥ 100 runs per case per platform, pinned hardware, per-phase histograms | Release candidate; weekly |
| Manual fallbacks | Every runbook stop fallback actually stops the demo agent | Release candidate |
| Context dump | Zero usable credentials in every variant, with a seeded secret the scanner must catch | Every merge |
| `enforced_by` fixtures | No decision shown as enforced when the harness could only record it | Every commit |
| Policy compiler round-trip | Compiled harness artifacts decide exactly like Cedar on the golden set | Every commit |
| Attestation verifier | Forged and modified attestations rejected; `mock` and `fixture` ones refused by default consumers | Every merge |
| Cross-OS agreement | Deterministic outcomes match between macOS and Linux | Nightly |
| Decision cache | Cached and fresh decisions are identical | Every commit |
| Manifests, lock, egress, snapshots, rules, canaries, signing | Gates G35–G40 | Every merge |

## 2. Rules

1. **Determinism.** Tests use `FakeClock`, fixed seeds and the fakes in the conformance kit; no test depends on the network or a hosted model.
2. **Every requirement is named.** Each test that covers a requirement carries its id; the traceability table ([PRD 11](11-traceability.md)) is generated from them.
3. **No vacuous passes.** Each detector and rule fires on a crafted fixture and stays silent on benign data; a mutation check proves it cannot pass trivially.
4. **Broken samples must fail.** The conformance runner ships a deliberately broken adapter, backend and executor that must fail it.
5. **Results files, not prose.** Benchmarks and rehearsals write `agentgovern.results.v1` files; published numbers are read from them.
6. **Live results are labelled.** A row is `live-verified` only with a recorded live run; fixtures are `fixture-verified`.
7. **Scoring.** PASS, WARN, FAIL, NOT RUN. WARN never counts as a pass for a blocking case; NOT RUN is a recorded limitation, never inferred as a pass.
8. **Scanner sensitivity.** Every leak-scanning test seeds one secret that must be caught; if it is not, the run is a harness failure, not a pass.
9. **Hand-written verdicts stay hand-written.** Human-entered verdict reports carry a `HAND-MAINTAINED` marker; no script or agent writes, regenerates or deletes them. Raw results live in a separate results directory.
10. **Flakiness is a bug.** A flaky gate is release-blocking, not retried until green.
11. **Test data is synthetic.** Fake credentials only; demo agents double as fixtures, with no demo-only code paths.
