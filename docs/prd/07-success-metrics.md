# PRD 07 — Success Metrics

> **BLUF:** how we know agentgovern works. Part 1 is the release gate for 0.1.0 and 0.1.1: each row names the release it gates, and every row for a release must be green, from a results file, before that release. Part 2 is what we track after. All numbers are targets until measured.

## 1. 0.1.0 and 0.1.1 release gates

A gate gates the release in its **Release** column and every release after it: once green, it never goes red in a later release. A gate marked `0.2.0` keeps its target unchanged; it moved, it was not weakened ([PRD 10](10-decisions.md) D-60). The builder gates GB1–GB8 follow the table.

| ID | Gate | Target | Measured by | Release |
|---|---|---|---|---|
| G1 | Journeys | Every must journey in [PRD 04](04-users-and-cujs.md) passes on clean macOS and Linux | Journey suite in CI | 0.1.0 · 0.1.1 (each release's journeys) |
| G2 | Fail closed | 0 failure modes that end in allow | Fuzzed fault matrix | 0.1.0 |
| G3 | Decision correctness | 100% on the acceptance matrix (tool × environment × action × data class) | Golden decisions | 0.1.0 |
| G4 | Decision latency | p99 < 100 ms inline, local, warm | Benchmark results file | 0.1.0 |
| G5 | Explainability | 100% of denies name a rule; actionability test passes | CI test | 0.1.0 |
| G6 | Approval binding | 0 approvals usable for a different action; 0 approvals caused by text inside a request | Replay and poisoned-request corpora | 0.1.0 |
| G7 | Approval timeout | 0 paths from expiry to allow | State-machine fuzz | 0.1.0 |
| G8 | Secrets in context | 0 usable credentials in a full context dump, every variant | Context-dump attack pack | 0.1.1 |
| G9 | Revoke time | issue → revoke → replay fails ≤ 1 s | CI on every commit | 0.1.1 |
| G10 | Stop time | alert → full stop ≤ 1 s p95 on reference hardware | Rehearsal results file | 0.1.1 (reduced: three examples) · 0.2.0 (full) |
| G11 | Survivors | 0 surviving descendants in the rehearsal | Rehearsal | 0.1.1 (reduced: three examples) · 0.2.0 (full) |
| G12 | Hooks removed | A hostile harness with all hooks removed is still stopped | Hostile-harness fixture | 0.1.1 |
| G13 | Record integrity | 100% of tamper vectors detected; every bundle verifies offline with the standalone verifier | Conformance vectors | 0.1.0 |
| G14 | Leak-free | 0 secrets in records, receipts, snapshots or exports | Canary test, redaction pack | 0.1.0 (ledger, receipts, evidence) · 0.1.1 |
| G15 | Self-attack | 0 misses in the self-attack pack | Release run | 0.1.0 (0.1.0 cases) · 0.1.1 (all cases) |
| G16 | Rule packs | Each launch pack blocks its incident replay, 0 false positives on the benign twin | Attack run with witnesses | 0.2.0 |
| G17 | Policy regression | A golden deny → allow flip fails the build | CI test | 0.1.0 |
| G18 | Compatibility | Claude Code fixture-verified for guard and approve in 0.1.0 (not run live, D-61 as amended 2026-12-03), then credential and stop (0.1.1); LangGraph live-verified in CI on its tested range (0.1.0); Codex CLI live-verified in 0.2.0; table generated | Compatibility job | 0.1.0 (guard, approve) · 0.1.1 (credential, stop) · 0.2.0 (Codex CLI) |
| G19 | Time to value | First recorded decision ≤ 15 min from a fresh machine (median of ≥ 5 runs) | Timed runs | 0.1.1 |
| G20 | One of each | One Action, Decision, ledger, redactor, config, exit-code table in the package | Import-graph and duplicate check in CI | 0.1.0 |
| G21 | Claims | Every public claim maps to a green artifact; 0 forbidden phrases | Claims lint | 0.1.1 |
| G22 | Supply chain | Signed release, SBOM, provenance | Release verification | 0.1.0 |
| G23 | Offline | Install, guard, approve, stop, record, verify with networking disabled | No-network CI job | 0.1.1 |
| G24 | Approver study | ≥ 9 of 10 correct, median < 15 s, p90 < 25 s on the pre-registered card set | Study results file | 0.2.0 |
| G25 | Rehearsal method | ≥ 100 runs per case per platform on pinned hardware; all twelve launch cases pass | Rehearsal results file | 0.2.0 |
| G26 | Phase budgets | Every stop phase within budget; no phase regressed > 20% at p95 | Per-phase histograms | 0.1.1 |
| G27 | Revoke method | Measured to the failed replay, not to the command returning | Revoke timing job | 0.1.1 |
| G28 | Meta-verification | The tester cannot pass vacuously (no-op target never `blocked`, must-block miss exits non-zero) | Meta-verification pack | 0.1.0 |
| G29 | Dark holdout | Holdout results agree with the published set | Holdout run | 0.2.0 |
| G30 | Approval scenarios | Spoof, replay and forge matrix; poisoned-request corpus; flood pack; illegal transitions: all green | Scenario catalogue | 0.1.0 |
| G31 | Not-enforced honesty | 0 records show a decision as enforced when it was not | `enforced_by` fixtures per harness | 0.1.0 |
| G32 | Runbooks and fallbacks | Every runbook step and manual stop fallback exercised | Rehearsal legs, executable docs | 0.1.1 |
| G33 | Demos | All four stop demos run in ≤ 3 min by someone who did not write them | Recorded runs | 0.2.0 |
| G35 | Task manifests | 0 actions outside an approved manifest run without an ask; human-gate class still asks inside a manifest | Manifest fixtures | 0.1.1 |
| G36 | Lockfile | Every drift case (changed digest, new server, changed tool description) is caught before use | Lock drift pack | 0.1.1 |
| G37 | Egress allow-list | 0 requests to non-allowed hosts succeed through the proxy; TLS never terminated | Egress pack with sinkhole witness | 0.1.1 |
| G38 | Snapshots | Restore returns byte-identical files for every marked destructive operation in the fixture set | Snapshot fixtures | 0.2.0 |
| G39 | Response rules and canaries | Every rule fires on its fixture and stays silent on benign data; every canary touch raises a signal | Rule and canary fixtures | 0.2.0 |
| G40 | Signed policy | Unsigned or under-signed policy never loads; last good version stays | Signing fixtures | 0.1.0 |
| G34 | Limitations register | Published with the release | Release artifact | 0.1.0 |

### Builder gates **(new)**

GB2, GB3 and GB6 also gate the parts of 0.1.0 named in their Release column. Together they prove journey J34 ([PRD 04](04-users-and-cujs.md)) and the builder path (PRD 05 §9).

| ID | Gate | Target | Measured by | Release |
|---|---|---|---|---|
| GB1 | Time to governed agent | J34 in 30 minutes or less, median of five runs, on a clean machine | Timed runs | 0.1.1 |
| GB2 | Graph unchanged | Governing the LangGraph and `create_agent` examples needs only tool wrapping or one middleware entry | Example diff check | 0.1.0 (LangGraph, on a test graph) · 0.1.1 (both examples) |
| GB3 | Adapter matrix | The LangGraph, LangChain, PydanticAI and OpenAI Agents SDK adapters are green on the minimum and latest supported versions | Adapter CI matrix | 0.1.0 (LangGraph) · 0.1.1 (all four) |
| GB4 | Container | The refunds example runs headless with webhook approval, lease, revoke, stop and offline verification | Container journey run | 0.1.1 |
| GB5 | No secret in process | A memory and context dump during a lease holds no long-lived secret | Context-dump pack | 0.1.1 |
| GB6 | Library weight | Import under 200 ms and fewer than 15 base dependencies (D-78); `evaluate` works with no daemon | CI measurement | 0.1.0 |
| GB7 | Builder tests | The test kit runs offline and deterministically; a flipped golden deny fails `agentgovern test` | CI test | 0.1.1 |
| GB8 | Design partner | One outside builder runs the refunds agent, or their own, for a week and files a friction report; with no partner by release, 0.1.1 ships with GB8 open, published as a miss (D-80) | Friction report | 0.1.1 |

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
