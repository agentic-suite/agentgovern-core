# PRD 07 — Success Metrics

> **BLUF:** how we know agentgovern works. Part 1 is the 0.1.0 release gate: every row must be green, from a results file, before the release. Part 2 is what we track after. All numbers are targets until measured.

## 1. 0.1.0 release gate

| ID | Gate | Target | Measured by |
|---|---|---|---|
| G1 | Journeys | Every must journey in [PRD 04](04-users-and-cujs.md) passes on clean macOS and Linux | Journey suite in CI |
| G2 | Fail closed | 0 failure modes that end in allow | Fuzzed fault matrix |
| G3 | Decision correctness | 100% on the acceptance matrix (tool × environment × action × data class) | Golden decisions |
| G4 | Decision latency | p99 < 100 ms inline, local, warm | Benchmark results file |
| G5 | Explainability | 100% of denies name a rule; actionability test passes | CI test |
| G6 | Approval binding | 0 approvals usable for a different action; 0 approvals caused by text inside a request | Replay and poisoned-request corpora |
| G7 | Approval timeout | 0 paths from expiry to allow | State-machine fuzz |
| G8 | Secrets in context | 0 usable credentials in a full context dump, every variant | Context-dump attack pack |
| G9 | Revoke time | issue → revoke → replay fails ≤ 1 s | CI on every commit |
| G10 | Stop time | alert → full stop ≤ 1 s p95 on reference hardware | Rehearsal results file |
| G11 | Survivors | 0 surviving descendants in the rehearsal | Rehearsal |
| G12 | Hooks removed | A hostile harness with all hooks removed is still stopped | Hostile-harness fixture |
| G13 | Record integrity | 100% of tamper vectors detected; every bundle verifies offline with the standalone verifier | Conformance vectors |
| G14 | Leak-free | 0 secrets in records, receipts, snapshots or exports | Canary test, redaction pack |
| G15 | Self-attack | 0 misses in the self-attack pack | Release run |
| G16 | Rule packs | Each launch pack blocks its incident replay, 0 false positives on the benign twin | Attack run with witnesses |
| G17 | Policy regression | A golden deny → allow flip fails the build | CI test |
| G18 | Compatibility | Claude Code and Codex CLI live-verified for guard, approve, credential and stop; table generated | Compatibility job |
| G19 | Time to value | First recorded decision ≤ 15 min from a fresh machine (median of ≥ 5 runs) | Timed runs |
| G20 | One of each | One Action, Decision, ledger, redactor, config, exit-code table in the package | Import-graph and duplicate check in CI |
| G21 | Claims | Every public claim maps to a green artifact; 0 forbidden phrases | Claims lint |
| G22 | Supply chain | Signed release, SBOM, provenance | Release verification |
| G23 | Offline | Install, guard, approve, stop, record, verify with networking disabled | No-network CI job |
| G24 | Approver study | ≥ 9 of 10 correct, median < 15 s, p90 < 25 s on the pre-registered card set | Study results file |
| G25 | Rehearsal method | ≥ 100 runs per case per platform on pinned hardware; all twelve launch cases pass | Rehearsal results file |
| G26 | Phase budgets | Every stop phase within budget; no phase regressed > 20% at p95 | Per-phase histograms |
| G27 | Revoke method | Measured to the failed replay, not to the command returning | Revoke timing job |
| G28 | Meta-verification | The tester cannot pass vacuously (no-op target never `blocked`, must-block miss exits non-zero) | Meta-verification pack |
| G29 | Dark holdout | Holdout results agree with the published set | Holdout run |
| G30 | Approval scenarios | Spoof, replay and forge matrix; poisoned-request corpus; flood pack; illegal transitions: all green | Scenario catalogue |
| G31 | Not-enforced honesty | 0 records show a decision as enforced when it was not | `enforced_by` fixtures per harness |
| G32 | Runbooks and fallbacks | Every runbook step and manual stop fallback exercised | Rehearsal legs, executable docs |
| G33 | Demos | All four stop demos run in ≤ 3 min by someone who did not write them | Recorded runs |
| G35 | Task manifests | 0 actions outside an approved manifest run without an ask; human-gate class still asks inside a manifest | Manifest fixtures |
| G36 | Lockfile | Every drift case (changed digest, new server, changed tool description) is caught before use | Lock drift pack |
| G37 | Egress allow-list | 0 requests to non-allowed hosts succeed through the proxy; TLS never terminated | Egress pack with sinkhole witness |
| G38 | Snapshots | Restore returns byte-identical files for every marked destructive operation in the fixture set | Snapshot fixtures |
| G39 | Response rules and canaries | Every rule fires on its fixture and stays silent on benign data; every canary touch raises a signal | Rule and canary fixtures |
| G40 | Signed policy | Unsigned or under-signed policy never loads; last good version stays | Signing fixtures |
| G34 | Limitations register | Published with the release | Release artifact |

## 2. After 0.1.0

| Metric | What it tells us |
|---|---|
| Shadow-to-enforce conversion | Do "would have blocked" reports make teams turn enforcement on? |
| Rubber-stamp gates surfaced | Are approval gates useful, not theatre? |
| Approver accuracy and latency | Can a zero-context approver decide correctly in 15 s? |
| Replan rate on deny | How often the agent takes a permitted alternative instead of bypassing |
| Backend adoption | Share of credentials resolved from a backend versus still in `.env` (direction, not a vanity number) |
| `gap:unexplained` | Should be zero; any non-zero is a bug |
| Incidents to pack | Share of new public incidents assessed within 7 days |
| Published misses | Every release publishes its misses; a release with none says what was tested |
| Still recording after 30 days | > 70% of installs (from an opt-in heartbeat or a shared `status`, never silent telemetry) |
| Time to answer "what did that agent do?" | < 5 min, measured in field tasks |
| Ask response time | p50 under 60 s (terminal under 15 s); p99 under the escalation window + 2 min |
| Approver satisfaction | ≥ 4 / 5 over two weeks, with no muted channels |
| Share answered by grants and standing rules | Rising over time, each governed |
| Deny rate on irreversible requests | Under 5% sustained alerts the policy owner (rubber-stamping) |
| Stop-plan correctness | 100% on the scope × mode acceptance matrix |
| Third-party reproduction | ≥ 1 verified external re-run of attack results per release |
| Misses on the public table | Within 7 days; disputes resolved within 14 days |
| Producers integrated end to end | ≥ 2 at 0.1.0, ≥ 6 later |
| Contract stability | 0 breaking changes within a major |

## 3. Anti-metrics

We do not optimize: "detection rate" as a marketing number; number of asks; policy volume; approval rate; stars, raw installs or number of events emitted; "kill switch" as a label (the number is the rehearsal); green-by-construction attack runs; composite scores; coverage inflated by packs that cannot be reproduced; any number without a results file. Approvers muting or ignoring cards is a failure whatever the other numbers say.
