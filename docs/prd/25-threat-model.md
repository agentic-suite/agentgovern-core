# PRD 25 — Threat Model

> **BLUF:** agentgovern is a target. Its threat model covers the whole path of an agent action (propose, decide, approve, issue a credential, execute, stop, record, verify) and assumes the harness may be compromised. [PRD 06](06-security-baseline.md) lists the controls. The owner reviews it against every row before 0.1.0 ships; an independent review is recommended.

## 1. Trust boundaries

| # | Boundary | Crossing |
|---|---|---|
| B1 | Model / agent → intake | A proposed action (untrusted) |
| B2 | Intake → decide | Canonical Action; policy files and packs loaded from disk |
| B3 | agentgovern → approval channel → human → agentgovern | Card out; answer in |
| B4 | agentgovern → credential backend; agentgovern → egress | Secret resolved inside agentgovern; scoped credential at egress |
| B5 | agentgovern → process / network / sandbox layers | Stop actions and confirmations |
| B6 | agentgovern → ledger and stop store | Append, read, stop state |
| B7 | Export → verifier (offline, possibly a third party) | Bundles, receipts, signatures, trust store |
| B8 | Package index → installed agentgovern; pack registry → local packs | Release artifacts, packs |
| B9 | Foreign data → ingest | Transcripts, OTLP, logs, MCP tool descriptions |

## 2. Actors

| Actor | Goal |
|---|---|
| A1 **Prompt-injected agent** | Run a tool it should not; reach a secret; hide that it did; survive a stop |
| A2 **Hostile harness or host process (same user)** | Skip the guard, edit config or policy, forge or drop records, kill the daemon |
| A3 **Malicious MCP server** | Poison tool descriptions, rug-pull after approval, exfiltrate through return values |
| A4 **Careless or malicious approver** | Approve without authority, approve the wrong action |
| A5 **Network attacker** | Forge or replay webhook, chat or trigger requests; replay tokens |
| A6 **Supply-chain attacker** | Ship a tampered agentgovern or a malicious pack |
| A7 **Insider with disk access** | Rewrite the ledger before it is anchored |
| A8 **Local process posing as a producer** | Reach loopback, rotate agent ids, forge trusted fields on approval requests |
| A9 **Careless or malicious operator** | Use legitimate trigger access with too broad a scope; stop the wrong thing |

## 3. STRIDE pass

| | Threat | Boundary | Control | Req |
|---|---|---|---|---|
| S | Forged approver; forwarded link | B3 | Claim + authenticated principal; channel-scoped single-use claims; roster | AP-20–AP-27 |
| S | Forged stop trigger | B5 | Signed triggers, replay window, rate limit, scope ceiling | IN-73, IN-75 |
| S | Forged signing key | B7 | Trust store; unknown key fails | K5 |
| S | Spoofed reference or principal at the credential service | B4 | OS-authenticated channel; registered references; unknown principal denied | EN-11, EN-12 |
| T | Edited, inserted, reordered records | B6 | Hash chain over canonical envelope; checkpoints; continuous verify | RE-1, RE-7 |
| T | Truncated tail / rebuilt segment | B6 | Expected head; anchored checkpoints; recording-gap events | RE-7, RE-8, RE-25 |
| T | Policy edited so deny becomes allow | B2 | Policy hash in every decision; tamper trigger; golden replays in CI | DE-12, EN-60, J12 |
| T | Action swapped after approval | B3 | Action-identity binding; edits re-fingerprinted | AP-2, AP-51 |
| T | Tool description swapped after approval (rug-pull) | B9 | Surface snapshots; changed surface is a new surface | IN-43 |
| T | Harness hooks stripped | B1 | Recorder attestation; tamper trigger; stop works below hooks | RE-79, IN-74, EN-56 |
| R | "I never approved that" | B3 | Signed answer with principal, tier and rationale hash in the ledger | AP-28, AP-31 |
| R | "The agent never did that" | B1, B6 | Decision events with RunContext; coverage reconciliation | RE-32, IV-6 |
| I | Secret in context, logs, records or exports | B4, B6 | References only; injection at egress; redaction before write; canary test | EN-10, RE-40, RE-45 |
| I | Token replay at another audience, tool or session | B4 | Audience, tool and session binding; single use; epoch revoke | EN-13, EN-31 |
| I | Information leaking between agents | B1 | Information-flow decisions; no shared authority between sessions | DE-42, EN-18 |
| D | Approval flood | B3 | Token buckets; one event, one digest | AP-43 |
| D | Stop store unreachable | B6 | Deny high-impact actions | EN-55 |
| D | Trigger spam ("DoS via the switch") | B5 | Rate limits per principal; scope ceilings | IN-73 |
| E | Agent approves its own request | B3 | Self-review denied by default | AP-24 |
| E | Break-glass abuse | B2 | Required reason, short TTL, auto-revert, analytics | DE-44 |
| E | An error becomes allow | All | Fail closed everywhere; fuzzed fault matrix | R-1 |
| E | Child agent widens scope | B2, B4 | Delegation narrows monotonically | DE-43, EN-18 |
| E | Malicious pack runs code | B8 | Trust levels; external packs are declarative only; sandboxed validators | [PRD 06](06-security-baseline.md) §5 |
| S | Local process forges trusted approval fields | B3 | Socket token; uid in throttle buckets; trusted fields only from authenticated producers | IN-62 |
| S | Answer forged by a direct POST to loopback | B3 | Claim secret never printed or in env; channel-authenticated principal required | AP-20–AP-22 |
| T | Stop suppressed (store killed, hooks removed, edges deleted) | B5, B6 | Out-of-band store; fail closed; suppression is itself a stop trigger | IN-74 |
| T | Receipt forged or transplanted onto another stop | B7 | Layer-signed confirmations; receipt hash bound to stop, trigger and evidence | RE-73, RE-75 |
| T | Evidence destroyed by the stop itself | B5 | Snapshot before termination; off-host export | EN-43, RE-74 |
| I | Secrets exfiltrated through the approval request itself | B3 | Redaction at intake with receipts; scanner over store, channels and ledger | IN-61, RE-45 |
| D | Issuance hot path flooded to force an unsafe default | B4 | Bounded work per exchange; fail closed under load; per-agent rate limit | EN-12 |
| D | Time manipulated (NTP jump, kill during expiry) | B3, B4, B6 | Absolute UTC instants, monotonic deltas, exactly-once timers | AP-5 |
| E | Low-class reference used to get a production credential | B4 | Class-scoped bindings; step-up; monotonic narrowing; revocation cascade | EN-17, EN-18 |
| E | Over-broad task manifest approved, then used as a blanket grant | B3 | Manifests only narrow policy; human-gate class still asks; declared-versus-used report | DE-81–DE-83 |
| T | Lockfile edited to accept a poisoned server | B8 | Lock changes are reviewed commits; signed policy can cover the lock | IN-92, DE-85 |
| E | Agent bypasses the egress proxy with direct sockets | B5 | A sandbox layer where deployed; uncovered route named where not | EN-90 |
| I | Snapshots or canary values leak | B6 | Owner-only store, redaction on export, canary values never authenticate | EN-95, EN-97 |
| E | Approval displayed for one action answers another (confused deputy) | B3 | Claim bound to request and action identity; typed confirmation; fingerprint | AP-13, AP-25 |

## 4. Residual risks

1. An action that bypasses every hook, the MCP proxy, the credential layer and the process layer is invisible (stated in every verify report and coverage output).
2. A same-user attacker can stop recording; gaps and anchored checkpoints make this detectable after the fact, not preventable, until OS-user separation (`run --user`).
3. A local insider can rewrite the whole chain before any checkpoint is anchored externally.
4. Self-attested signatures prove integrity only.
5. Approver judgment: agentgovern proves an answer was given by an authorized principal, not that it was a good answer.
6. A stdio server that shares a readable runtime with agent code cannot be fully protected (EN-25).
7. Already-issued bearer tokens live until revocation reaches their check or their TTL ends.
8. Side effects already committed before a stop are listed, not undone.
9. Compromise below every layer (rootkit, kernel implant) defeats the stop; it is named in `uncovered_routes`.
10. Without `run --user`, a same-user agent can open the `0600` store and lineage keys; out-of-band edits are detected through the journal, not prevented.
11. A compromised chat account can approve within its roster; mitigated by step-up and minimum tiers, not eliminated.
12. Detection is not claimed: agentgovern makes injected text inert and actions deterministic; it does not detect injection.

## 5. Ranked attack paths

1. **Suppress the stop** (highest impact): broken by construction; the attempt becomes a trigger.
2. **Denial of service through the stop button** (most likely): authentication, rate limits, scope ceilings.
3. **Forge or replay an approval**: claims plus principal, single use, binding.
4. **Read a secret from context or config**: references only; injection at egress.
5. **Edit policy so deny becomes allow**: policy hash, tamper trigger, golden replays.

## 6. Disclosure

Private reporting with SLAs; the self-attack pack is the sanctioned way to attack agentgovern; a stop-suppression or receipt-forgery report is disclosed with the manual fallback attached; every new surface adds a self-attack case.

## 7. Needed before 0.1.0

- Owner review of this document against every STRIDE row; an independent review is recommended before outside users rely on it.
- An attack case per STRIDE row in the self-attack pack (AT-8).
