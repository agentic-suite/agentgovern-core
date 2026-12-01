# PRD 02 — Architecture

> **BLUF:** agentgovern is one Python package with one core and one `agentgovern` command. Every agent action goes through one flow: **intake → decide → approve → enforce → record**. Investigation and reporting read the record. Attack testing drives attacks through the same flow and checks what the record says happened. Nothing in the product is a separate tool, and no capability carries its own copy of config, errors, storage, signing or redaction.

## 1. One flow

```
 agent / harness / framework / MCP client / CI job / operator
            │
            ▼
 ┌─────────────────────────────────────────────────────────────────────┐
 │ INTAKE    hooks · SDK · framework adapters · MCP proxy · ingest ·   │
 │           approval requests · stop triggers · enrollment (run, pid) │
 │           → one canonical Action, one RunContext, redacted at entry │
 ├─────────────────────────────────────────────────────────────────────┤
 │ DECIDE    stop state · policy (Cedar) · budgets · rate limits ·     │
 │           information flow · freeze windows · agent probation       │
 │           → one Decision: allow · deny · ask · rate_limit ·         │
 │             redact · stop                                           │
 ├─────────────────────────────────────────────────────────────────────┤
 │ APPROVE   ask → approval request bound to the exact action →        │
 │           channels → escalation → first valid answer wins →         │
 │           timeout means deny                                        │
 ├─────────────────────────────────────────────────────────────────────┤
 │ ENFORCE   block or allow at the hook / proxy · scoped short-lived   │
 │           credentials added at egress · scrub output ·              │
 │           pause / quarantine / kill the whole process tree          │
 ├─────────────────────────────────────────────────────────────────────┤
 │ RECORD    one hash-chained ledger · one event vocabulary ·          │
 │           signed checkpoints · retention, holds, erasure ·          │
 │           OTel spans · exports · evidence bundles                   │
 └─────────────────────────────────────────────────────────────────────┘
            │
            ▼
 INVESTIGATE & REPORT  replay · search · impact · cost · oversight · coverage ·
                       provenance · compliance reports · results files
 ATTACK TESTING        attack packs run through the same flow; verdicts come from the record
```

Each stage is a set of modules in one package, not a component with its own boundary. One stage reaches another by a function call in the same process, never over a wire protocol of its own.

## 2. One package

```
agentgovern/
  context.py       RunContext, W3C traceparent, run and session ids
  action.py        canonical Action (principal, action, resource, context) and the normalizer
  redact.py        the one redactor: rules, canary, receipts
  clock.py         Clock and TimeGuard (a clock jump never extends a deadline)
  errors.py        reason-code registry, exit-code table, JSON error envelope
  config.py        layered strict TOML config, config digest
  registry.py      the one agent registry and session model
  lock.py          agentgovern.lock: supply-chain pins and drift checks
  intake/          harness hooks, SDK, framework adapters, MCP proxy, ingest, enrollment
  decide/          Cedar evaluation, task manifests, signed policy, safe variants, policy compiler, budgets, pricing table, rate limits, information flow, stop state
  approve/         approval requests, claims, channels, escalation, flood control, grants
  enforce/         output scrubbing; egress proxy; response rules; file snapshots; canaries; credentials/ (the credential service: references, backends, issuance,
                   egress drivers, revoke epochs); stop/ (the supervisor: lineage, mode ladder, executors, receipts)
  record/          ledger, sinks, signing, segments, retention, exports, telemetry
  investigate/     queries, views, reports, results files, claims checks
  attack/          attack packs, drivers, targets, witnesses, oracles and judges, scoring, findings, attestations
  service/         local daemon, loopback HTTP, MCP server, AuthZEN endpoint
  cli.py           the `agentgovern` command
  testing/         fakes and the conformance kit
```

Install: `pip install agentgovern-core`. Extras only add heavy dependencies (`[postgres]`, `[http]`, `[ui]`). Without an extra, the feature that needs it fails with a clear "install `agentgovern-core[x]`" error, never silently.

## 3. Rules

1. **One of each.** One Action model, one Decision model, one ledger, one event registry, one redactor, one config file, one exit-code table, one error envelope, one signing facility, one `doctor`. A second copy of any of these is a defect.
2. **Deterministic trust path.** Normalizing, deciding, redacting, hashing, verifying and computing facts use rules and hashes only. No model takes part. A model may write an explanation that is labelled as AI-generated and cites record ids; it never changes an outcome.
3. **Fail closed.** Any error in intake, decide, approve or enforce ends in deny or stop, never allow. A recording failure never changes a decision; it raises a visible gap.
4. **Honest unknown.** A fact the product could not observe is recorded as `unknown` with a reason. Nothing is inferred to look complete.
5. **Local first.** Every capability works on one machine with no account and no network. Every egress path is opt-in and gated on the redaction self-test.
6. **The model gets no vote.** Policy, stop state and approval state live outside anything the agent can read or write.
7. **No global state.** State travels in a `RunContext` or an explicit argument.
8. **Confirmations, not requests.** An enforcement step is reported as `confirmed`, `requested`, `unsupported` or `failed`. Nothing is shown as done on a request alone.

## 4. One guarded tool call, end to end

```
agent proposes a tool call
  → intake: hook builds Action; arguments redacted; args_digest over the unredacted canonical form
  → decide: stop state first; then Cedar policy, budgets, rate limits → Decision
      ask    → approval request bound to action_digest → channels → answer, or timeout = deny
      redact → allow; output scrubbed before the model sees it
      stop   → the run's scope is blocked; pause / quarantine / kill fans out
  → enforce: allow → credential added at egress for this call only; deny → structured refusal the agent can replan around
  → record: ledger append (decision, approval, enforcement, outcome) + span linked to the ledger seq
  → tool result → scrubbed → recorded
```

Every record on that path carries the same `RunContext`, so `agentgovern verify --run <id>` shows one timeline.

## 5. Where it runs

| Mode | What runs | Use |
|---|---|---|
| Library | `import agentgovern` in the agent process | Embedders, frameworks, tests |
| Hooks + daemon | Harness hooks talk to a local daemon over an owner-only socket | Coding agents on a developer machine |
| Supervisor | `agentgovern run -- <cmd>` owns the agent's process group or cgroup | Stop and containment; agents with no hooks |
| Local service | Loopback HTTP, MCP server, AuthZEN endpoint | Non-Python callers, CI |
| CI | `agentgovern` commands with exit codes | Policy checks, approval checkpoints, attack runs |

All modes share one store: `.agentgovern/` in a project, or `$AGENTGOVERN_HOME` for the user.

### Processes on one machine **(new)**

| Process | Holds | Why separate |
|---|---|---|
| `agentgovern` daemon (one per user) | Decide, approve, record, the local service | One place for policy, approvals and the ledger; owner-only socket |
| Credential service (one per user) | Backend access, issuance, revoke epochs | Separation of duties: what holds secrets is not what decides or records; a compromise of one is not a compromise of all |
| Supervisor (one per enrolled run) | The run's process group or cgroup, lineage, stop executors | Must survive and act even if the daemon and every hook are gone |

All three ship in the one package and start from the one command; the daemon starts the credential service on demand. A library caller in a single process (tests, embedders) runs decide, approve and record in-process; credential resolution still goes to the credential service, never in the agent's process.

## 6. Platform independence

| Layer | Depends on a platform? |
|---|---|
| Action, Decision, approval, ledger, budgets, evidence | No. Plain versioned data with published JSON Schemas |
| Model providers | No. The trust path never calls a model; judges in attack testing are pluggable |
| Intake adapters | Yes, by design. One thin adapter per harness or framework; removing one changes nothing else |
| Stop executors | Yes. macOS process groups, Linux cgroups; Windows not supported in 0.1.0 |
| Wire formats | No. MCP `tools/call` maps 1:1 to Action; exports use OTel GenAI, OCSF, CloudEvents, IETF AAT |

**Limit:** what the product can see depends on the harness. A harness with hooks is guarded inline. A harness with no hook surface is covered from below (process, network and credential layers), and the compatibility table says so.
