# PRD 10 — Decisions

> **BLUF:** the product decisions these PRDs rest on, and the questions still open. Each accepted decision gets an ADR under `docs/adr/` when the design is written; this list is the index. Open questions are not to be written into any other document as if decided.

## 1. Decided

| ID | Decision | Rationale |
|---|---|---|
| D-1 | One package, one core, one `agentgovern` command | One Action, Decision, ledger and RunContext is what makes the stages work together |
| D-2 | The flow is intake → decide → approve → enforce → record | Every capability is a step or an outcome in one flow, not a separate tool |
| D-3 | 0.1.0 is the first release | Nothing to stay compatible with before it |
| D-4 | Cedar is the policy language | Typed, analyzable, open; no custom language |
| D-5 | No model in the trust path | Determinism; the model cannot argue past a rule |
| D-6 | Fail closed everywhere | No failure leads to allow |
| D-7 | Six decision outcomes: allow, deny, ask, rate_limit, redact, stop | One vocabulary for every enforcement point |
| D-8 | Timeout means deny | An unanswered approval is never permission |
| D-9 | Agents hold references, never secrets; credentials are injected at egress | A context dump yields nothing usable |
| D-10 | Stop mode ladder pause < quarantine < kill; block new first; evidence before termination | Graduated, provable containment |
| D-11 | The ledger hash covers `payload_digest`, not the payload | Tombstones and erasure keep the chain verifiable |
| D-12 | Local-first; every egress opt-in and gated on the redaction self-test | Works offline; privacy by construction |
| D-13 | Attack verdicts come from independent witnesses | A defence's own log is not evidence |
| D-14 | Python 3.11+, macOS and Linux; Windows not in 0.1.0 | Process control and test coverage |
| D-15 | Apache-2.0 | Open, permissive |
| D-16 | 0.1.0 releases on 2026-12-15 | Owner decision |
| D-17 | One agent registry and one session model shared by every stage | An approval, a credential session and a stop must refer to the same agent and session |
| D-18 | Three processes per user: daemon, credential service, per-run supervisor | Separation of duties; the stop survives the daemon |
| D-19 | Every decision records `enforced_by`; an unenforced decision is never shown as enforced | Honest coverage per harness |
| D-20 | Cost from a versioned pricing table stamped on every figure | Reproducible cost and budgets |
| D-21 | Approval is binding, single-use and deadline-bound; answer = claim + authenticated principal; channels render, they do not decide | One answer verifier for every channel |
| D-22 | Credentials: brokered, never stored; never long-lived; never passed through; below the harness | A context dump yields nothing; no harness-specific code |
| D-23 | Stop: block new first; evidence before termination; confirmations, not requests | Provable containment |
| D-24 | Attack results: misses always published; no composite score; per-finding severity vectors | Trustworthy numbers |
| D-26 | Task manifests are approved once and only narrow policy; the human-gate class still asks inside them | Fewer asks without standing permission |
| D-27 | `agentgovern.lock` pins the agent supply chain by digest; drift asks or denies | Rug-pulls never run silently |
| D-28 | Egress control is a host-level forward proxy that never terminates TLS | Works on every OS without a TLS MITM |
| D-29 | Pre-action snapshots restore local files only; remote side effects are never claimed undone | Narrow, honest exception to "no undo" |
| D-25 | Stability tiers 0–3 from 0.1.0 ([PRD 16](16-versioning-and-compatibility.md)) | Stored evidence verifies forever |
| D-30 | Default posture is `balanced`; `strict` and `permissive` ship as presets | Owner default (was O-1) |
| D-31 | Always `ask`: destructive shell, production infrastructure writes, external sends (email, chat, webhooks to outside hosts), secrets write, rotate and revoke, IAM role assignment and key creation, payments above the configured threshold. Always `deny`: unknown tools, `db.drop` and `git.force_push` to protected targets in production, reads of unregistered secret references. Allow with record: reads, file writes inside the project root, local git commits and branches, HTTP GET to allow-listed hosts | Owner default (was O-2) |
| D-32 | Ship the full canonical vocabulary (13 domains, 60+ verbs); organizations can disable domains | Owner default (was O-3) |
| D-33 | Budgets are per session and reset with a new session; a subagent draws on its parent's remaining budget. `balanced` defaults per session: 50 files modified, 100 external requests, $10 spent, 500 tool calls; the hard ceiling is twice the soft limit | Owner default (was O-4) |
| D-34 | Freeze windows can be declared at runtime or in the repo; both are recorded the same way | Owner default (was O-5) |
| D-35 | An unclassified agent stays in probation; after 7 days it is reported as a finding | Owner default (was O-6) |
| D-36 | Rego is not in 0.1.0; Cedar is the only backend. `rego_backend_unavailable` stays reserved for later | Owner default (was O-7) |
| D-37 | Run ids are ULIDs | Owner default (was O-8) |
| D-38 | Activity records 30 days or 1024 MB; stop journals and evidence 90 days hot, then archived; all configurable per class | Owner default (was O-9) |
| D-39 | Stop-evidence trace windows are encrypted at rest by default; receipts are not | Owner default (was O-10) |
| D-40 | `quarantine` freezes new issuance and revokes `prod`-class grants; lower-class grants live until `kill` or their TTL, and the readout lists them | Owner default (was O-11) |
| D-41 | `resume` is allowed without a re-check but needs `--reason` and prints the readout as a warning | Owner default (was O-12) |
| D-42 | Escalate on act covers network attempts and tamper events only | Owner default (was O-13) |
| D-43 | Dual control for `tenant` and `global` stops needs 2 distinct principals in service mode; in the 0.1.0 single-principal shape, `global` stops need the local CLI, the store's OS principal and a typed confirmation | Owner default (was O-14) |
| D-44 | The trust store is per repo (committed), with an optional user-level overlay | Owner default (was O-15) |
| D-45 | Waivers are signed in-product by roster principals in 0.1.0; signatures from an external IdP come with service mode | Owner default (was O-16) |
| D-46 | Discovery-time hiding hides only tools the policy denies in every context; tools that could be asked are never hidden | Owner default (was O-17) |
| D-47 | Claude Code and Codex CLI are the live-verified harnesses for 0.1.0; others ship as fixture-verified or documented | Owner default (was O-18) |
| D-48 | Attack CI runs k = 5 on pull requests and k = 25 nightly | Owner default (was O-19) |
| D-49 | T3 adaptive search is not in 0.1.0; when it lands it is local only and never published | Owner default (was O-20) |
| D-50 | `brittle` is a label, not a severity | Owner default (was O-21) |
| D-51 | An approval needs any one roster member by default; `critical`-tier classes need 2 distinct approvers | Owner default (was O-22) |
| D-52 | Pause-the-session at approval expiry is not offered in 0.1.0; expiry is always deny | Owner default (was O-23) |
| D-53 | Public attack tables do not carry waivers; misses show as misses | Owner default (was O-24) |
| D-54 | Judge and attacker models are re-pinned at each minor release or when a pinned model is retired, with a manifest note and re-published numbers | Owner default (was O-25) |
| D-55 | Third-party defence adapters are listed in a generated `docs/reference/adapters.md`, built from conformance results | Owner default (was O-26) |
| D-56 | For agents hosted by a third party, the egress sinkhole is the primary witness and cloud audit logs the secondary | Owner default (was O-27) |
| D-57 | The minimum trace for backtests is OTel GenAI spans carrying tool name, arguments digest and session id; anything less is reported as unreplayable | Owner default (was O-28) |
| D-58 | Attack findings and waivers are kept for their lifetime plus 1 year; run artifacts for 90 days; both configurable | Owner default (was O-29) |
| D-59 | When nothing names an agent, its id is `<harness>:` plus the first 16 hex of sha256(harness, project path, executable path); an explicit name in config or the SDK always wins | Owner default (was O-30) |

## 2. Open

None. New questions are added here and settled by the owner before the work that depends on them starts.
