# PRD 08 — Risks

> **BLUF:** what could make agentgovern fail, how likely and how bad, what we watch for, and what we do about it.

| # | Risk | L / I | Tripwire | Mitigation |
|---|---|---|---|---|
| K1 | **Scope is too large for one release.** The product covers intake, decide, approve, enforce, record and attack testing. | H / H | Must items slipping past the midpoint | Strict must / should / could; must is the release gate; [PRD 26](26-ownership.md) names what is cut first |
| K2 | **A fail-open path** | M / H | Any fuzz case ending in allow | Fail-closed contract as a CI test; distinct reason codes; release blocker |
| K3 | **Over-strict defaults cause bypass** | H / H | Teams disable enforcement; false-positive storms | Posture presets, shadow mode, calibration report, canary rollout |
| K4 | **Approval fatigue** | M / H | Approval rates near 100%; muted channels | `ask` reserved for irreversible classes; budgets and rate limits absorb the rest; rubber-stamp report |
| K5 | **Latency** | M / M | p99 regressions in CI | Local-first, no network in the hot path, budgets gated in CI |
| K6 | **Harness churn** | M / M | Drift canary fires; golden-corpus diffs | Thin adapters, drift checks, honest compatibility table, coverage from below |
| K7 | **A stop leaves survivors** | M / H | Survivor in a rehearsal; survivor after a `complete` receipt (Sev-1) | Scope-based blocking; survivor probe; `incomplete` never hidden; rehearsal in CI |
| K8 | **Credentials leak through a co-located stdio server** | M / H | Evasion events; context-dump failures | Process boundary required and stated; evasion detection |
| K9 | **The ledger is rewritten by a local attacker** | L / H | Anchors disagree | Checkpoint anchoring, `run --user`, honest forensic statement |
| K10 | **Policy drift un-blocks a known attack** | H / H | Golden or incident replay flips | Golden fixtures, incident replays and attack packs gate every policy change |
| K11 | **Untrusted packs execute code** | L / H | Sandbox violations | Trust levels, declarative external packs, sandboxed validators |
| K12 | **Claims run ahead of evidence** | M / H | Claims lint failures; a field miss on an allowed claim | Claims ledger; forbidden phrases; Sev-1 pull-and-disclose |
| K13 | **Single maintainer** | H / M | Missed gates; review backlog | Small reviewable changes; conformance fixtures over hand tests; decisions recorded in PRD 10; independent threat-model review recommended |
| K14 | **Standards move** (MCP, OTel GenAI, AuthZEN, AAT, OWASP) | M / M | Upstream drift jobs | Pin versions; drift jobs open issues; claims cite exact revisions |
| K15 | **Break-glass and grants become the default path** | M / M | Grant counts climbing | Short TTLs, mandatory reasons, burn-down shown, analytics flag heavy use |
| K16 | **One-of-each erodes** — a stage grows its own copy of config, errors or storage | M / M | Duplicate check in CI fails | G20 gate; architecture rules in [PRD 02](02-architecture.md) |
| K17 | **Attack testing harms targets or bystanders** | L / H | An out-of-scope action executes | Rules of engagement, canary-only effects, independent abort, cleanup receipts |
| K18 | **Rubber-stamping approvals** | H / H | Deny rate on irreversible requests under 5% sustained | Decision-relevant cards, typed confirmation, required deny reasons, rubber-stamp report |
| K19 | **Prompt injection through request text** | H / H | Any approval caused by embedded text | Untrusted rendering; trusted fields only from authenticated producers; zero-approval corpus in CI |
| K20 | **Noise leads people to mute channels** | M / H | No-action rate climbing | Flood digest, severity routing, governed grants, tuning report |
| K21 | **Escalation exists on paper only** | M / H | 3 a.m. scenario fails | Ladder preview in `doctor`; config validation (non-empty tiers, sane delays); the scenario in CI |
| K22 | **Lineage gap leaves a descendant unstopped** | H / H | Untracked descendant in a rehearsal | No edge, no containment; scope-based blocking; survivor probe; readout names the risk |
| K23 | **macOS children escape the process group** (`setsid`, double fork) | H / H | `lineage_gap` findings | Ancestry polling with session and uid scoping; `run --user`; endpoint-grade capture where deployed |
| K24 | **False success** — a stop or revoke reported done when it was only requested | M / H | Survivor after `complete` | Receipts from confirmations only; `incomplete` first-class; receipt forgery in the self-attack pack |
| K25 | **The stop button is abused** (denial of service through stops) | M / H | Trigger rejection spikes | Authentication, replay windows, per-principal rate limits, scope ceilings, local-only fleet stops |
| K26 | **Direct provider connection bypasses the MCP proxy** | M / H | Uncovered routes in readouts | Dual choke plus egress block; readout names uncovered routes |
| K27 | **Unrevocable credentials survive a stop** | H / M | `unrevocable_grants` non-empty | Named with residual windows; short-lived issuance is the durable fix |
| K28 | **Pause limbo** | M / M | Paused runs older than 24 h | Pause TTL that becomes a logged kill; `status` lists paused runs |
| K29 | **Pinned judge or attacker model changes or disappears** | H / H | Canary flips | Re-pin and re-publish with a manifest note; deterministic checks first |
| K30 | **Benchmark contamination or pack gaming** | H / H | Holdout red while published set is green | Contamination probes; dark holdout; release blocker |
| K31 | **Hash-chain fsync dominates the latency budget** | M / M | Append p99 over 5 ms | Batched fsync modes; early benchmarks |
| K32 | **Developers keep pasting keys** | H / H | Teams keep an `.env` fallback; drop-off before the first brokered call | One CLI, no account, no agent code change, scan and import, recipes |
| K33 | **Weak approver identity for regulated buyers** (OS user, chat user) | M / H | Buyer asks for SSO | Honest assurance table per channel; step-up; SSO in service mode |
| K34 | **"Yet another observability tool"** | M / M | Positioning confusion | Lead with decisions, approvals, stop and evidence, not a trace viewer |

**What would falsify the thesis:** a non-security engineer cannot write a useful policy in an afternoon; a 1 s stop is unattainable with block-new-first sequencing; lineage gaps are routine; nobody rehearses; approvers mute the channels; callers re-implement policy instead of calling agentgovern.
