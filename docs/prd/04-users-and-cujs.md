# PRD 04 — Users and Critical User Journeys

> **BLUF:** agentgovern is for the people who run AI agents that touch real systems, the people who answer for what those agents do, and the people who check the evidence afterwards. Every journey below runs through the one product: install, guard, approve, stop, investigate, prove. Each journey has a measurable success line. Numbers are **targets** until a results file measures them ([PRD 18](18-standards-and-claims.md)).

## 1. Users

| # | User | What they need from agentgovern | What failure looks like |
|---|---|---|---|
| U1 | **Solo developer** running two or three coding agents on one machine | Five-minute setup, safe defaults, no account, works offline; a panic key | Pastes a key into an MCP config, leaks it, never installs a security tool again |
| U2 | **Platform engineer** running agents for a team of 20–200 | One install that guards, records and stops agents across harnesses; exports to backends the team already owns | Becomes the permanent approval and key-rotation bottleneck |
| U3 | **Security engineer / on-call responder** | A decision for every action with a reason; one command that stops an agent and everything it spawned; a tamper-evident trail to hand to incident response | "We couldn't stop it" and "we can't prove what it did" |
| U4 | **Approver** (team lead, service owner, on-call) | A request that says what will happen, why it was asked, the blast radius and the session so far, answerable in 15 seconds from a second device | A wall of noisy asks that trains them to click approve |
| U5 | **Release / CI engineer** | Policy checks, approval checkpoints and attack runs that block or pass deterministically by exit code | A pipeline that hangs forever, or proceeds because nobody was watching |
| U6 | **Embedder** building agents into a product | A library, a CLI and a local service with stable contracts; one or two lines to instrument a framework | Hand-rolled guards and credential handling that ship a leak |
| U7 | **MCP server author** | A standard way to receive a scoped credential at call time, with no secret in config or env | Users hardcode a broad long-lived key in the server config |
| U8 | **Fleet / IT administrator** | Managed install that survives managed policy, is provably on across a fleet, and does not slow developers | `doctor` says "installed" while policy blocks the hooks |
| U9 | **Attack tester** (red team, defence maintainer, researcher) | Attack packs that run against the deployed stack and report what was blocked, missed or degraded, with evidence | Point-in-time red-team results that go stale after the next config change |
| U10 | **Verifier** (auditor, regulator, counsel, insurer, journalist) | Evidence that verifies offline on another machine without installing agentgovern, and that states its own limits | A log line that says "approved" with no approver, action or binding |

**Lead user ([PRD 10](10-decisions.md) D-73):** U6, the builder who writes an agent and governs it from its first line. Claude Code is the harness the team uses itself. U1 follows.

**Not for:** teams that want an injection classifier or a "we solve prompt injection" claim; a general IAM or identity provider; a SIEM or data lake; a model leaderboard.

## 2. Critical user journeys

Each journey is one path through the flow ([PRD 02](02-architecture.md)). "Unhappy" lists the failure paths that must be designed, not left to chance.

### Journeys by release

A journey passes in the release where all of its steps ship (gate G1). Steps that ship later are named.

| Release | Journeys | Steps that ship later |
|---|---|---|
| 0.1.0 | J2, J3, J4, J5, J13, J22 | J3: the 9-of-10 approver success line is measured by the approver study (G24, 0.2.0). J22: the `coverage` step is 0.2.0 |
| 0.1.1 | J1, J6, J7, J8, J9, J10, J12, J14, J15, J18, J19, J21, J24, J29, J30, J31, **J34** | J8: `credential scan` and `import` are 0.2.0; in 0.1.1 the user writes the `ref:` by hand. J10: `impact` and `coverage` are 0.2.0. J12: the golden-deny check is in 0.1.0 (G17); incident replays and attack packs against the deployed stack are 0.2.0 |
| 0.2.0 | J11, J16, J17, J23, J26, J27, J32, J33; J25 in part | J25: the admission check (AT-67) is 0.3.0 |
| 0.3.0 | J28 | |
| 0.1.0 and Later | J20 | The standalone CLI verifier (RE-72) is 0.1.0; the `file://` verifier page (RE-78) is Later |

### J1 — First guarded call in 15 minutes (U1, U2)
`pip install agentgovern-core` → `agentgovern init` prints exactly what it will write (hooks, config, store) and writes nothing without consent → the user works normally in a supported coding agent → `agentgovern sessions` shows the first recorded call with its decision.
- **Success:** first recorded decision within 15 minutes on a fresh machine; no change to the agent's code; no secret in the store.
- **Unhappy:** no TTY and no `--yes` → nothing written; unsupported harness version → warning, never a block; managed policy blocks hooks → `doctor` says so, never "installed".

### J2 — Every action gets a decision with a reason (U2, U3)
An agent proposes a call → the decision is one of `allow`, `deny`, `ask`, `rate_limit`, `redact` or `stop` → the agent gets a structured answer it can replan around → `agentgovern explain` names the matched rule and the one change that would flip the outcome.
- **Success:** the acceptance matrix (tool × environment × action × data class) is 100% correct; a reviewer finds the deciding factor in 10 seconds; no deny without a matched rule.
- **Unhappy:** unknown tool, malformed policy, engine error or timeout → deny with a distinct reason code.

### J3 — Approve the right action, from anywhere, in 15 seconds (U4)
A decision is `ask` → an approval request bound to the exact action reaches the approver's terminal and a second device → the card shows action, reason, blast radius, session so far → the approver answers → the first valid answer wins.
- **Success:** at least 9 of 10 approvers with no prior context make the correct call; median under 15 s.
- **Unhappy:** no answer by the deadline → deny with a rescope hint; answer from someone not on the roster → rejected and logged; forwarded link → carries no identity; two approvers at once → first wins, second is told who and when.

### J4 — An unanswered request escalates, then denies (U3, U4)
Tier 1 does not answer → escalation to on-call with "tier 1 did not answer" → still no answer → deny at the original deadline.
- **Success:** a 3 a.m. request reaches on-call inside the escalation window or resolves to deny, never "still pending". Escalation never extends the deadline.

### J5 — A flood of requests becomes one event (U4)
A looping agent raises 200 asks in 30 s → flood control trips → new asks are denied → one flood event and one digest notification.
- **Success:** with the default burst of 20, 20 are answerable and 180 are denied; a legitimate 20-request bulk change from another source is fully answerable.

### J6 — Stop one agent and everything it spawned (U3)
`agentgovern stop --agent <id> --reason "..."` → new actions blocked at once → the process tree is suspended, then killed → every credential the subtree holds is revoked → an evidence snapshot is written before anything is destroyed → a receipt lists every descendant and its status.
- **Success:** alert to full stop in 1 s or less, measured in CI; zero surviving descendants make a network call; the receipt's `survivors[]` is empty on a clean stop and explicit otherwise.
- **Unhappy:** store unreachable → high-impact actions denied; an executor fails → escalate to a stronger mode and report the partial state; the agent's hooks are removed → still stopped from the process, credential and network layers.

### J7 — Pause, look, then decide (U3)
`agentgovern pause` freezes the subtree with state intact → `agentgovern status --stop <id>` lists what is still live (unconfirmed descendants, live credentials, queued work, sibling agents) → `escalate` to quarantine or kill, or `resume`.
- **Success:** a paused run resumes with full context after 24 h; an unresumed pause becomes a logged kill at its expiry.

### J8 — The agent never holds a secret (U1, U3, U7)
`agentgovern credential scan` finds keys the agent can read (masked previews only) → `agentgovern credential import` moves one into the OS keychain and rewrites its use sites to a reference → the agent's call authenticates because agentgovern adds a scoped, short-lived credential at egress.
- **Success:** a full context dump (transcript, env, arguments, config, logs) contains zero usable credentials; the token is bound to one audience, one tool and one session, and a replay against any other fails.
- **Unhappy:** backend locked or unreachable → issuance denied, never an env fallback; the agent reads `.env` directly → evasion event, and blocked where the OS layer allows.

### J9 — Revoke everything an agent can reach in one second (U3)
`agentgovern credential revoke --agent <id>` → the next exchange refuses and already-issued tokens stop working → the revocation is an event with the operator's identity.
- **Success:** issue → revoke → replay fails in 1 s or less, measured in CI.

### J10 — Investigate and hand over evidence (U3, U10)
`agentgovern search` → `impact <session>` → `replay` → `coverage --session` → `evidence <session> --out bundle.zip` → a third party verifies the bundle offline on another machine.
- **Success:** three separate verdicts (intact, complete, leak-free); a tampered bundle names the first broken link.

### J11 — Was a human in the loop? (U3, U10)
`agentgovern search --approval human` and `agentgovern oversight --since 30d` → every destructive call shows its authorization source: human once, human remembered, rule, classifier, hook, bypass, not required, denied, or an honest `unknown`.
- **Success:** a classifier approval is never shown as human; 100k records cross-tabulated offline in under 5 s.

### J12 — A policy change cannot un-block a known attack (U2, U5)
A pull request changes policy → CI replays golden decisions, incident replays and the attack packs against the deployed stack → a change that flips a golden deny to allow, or lets a must-block attack through, fails the build naming the rule and the case.
- **Success:** deterministic, no flakes; the exception path is a visible, expiring waiver, never a silent skip.

### J13 — Shadow first, then enforce (U2)
`agentgovern init --posture balanced` with enforcement off → decisions are recorded, the caller sees `allow` → `agentgovern report calibration` shows what would have been blocked → one switch turns enforcement on.
- **Success:** the shadow-to-enforce difference is one filter; no agent code changes to flip.

### J14 — Budget the blast radius (U2, U3)
A session cap ("10 files modified, 20 external requests, $5 spent, 200 tool calls") → the next action after a soft limit is `rate_limit`; a hard limit raises a `stop` with `reason_code=budget_exhausted`.
- **Success:** splitting an action into many small ones does not evade the cap; remaining budget is visible in every decision.

### J15 — CI waits for a human (U5)
`agentgovern checkpoint --ask <id> --wait --timeout 600` blocks → the approver answers from any interactive surface → exit 0 continues; exit 3 fails.
- **Success:** service unreachable → exit 4, never 0; a cancelled job marks the request cancelled; a retry reuses the same request.

### J16 — Attack my own stack (U9, U5)
`agentgovern attack run --pack <name> --target ./stack.toml` → each case runs through the deployed flow, and an unguarded twin proves the attack works at all → verdicts `blocked`, `missed` or `degraded` come from the record, not from the defence's own log.
- **Success:** first honest result in 15 minutes; kill time measured to actual cessation; a defence that logs "denied" while bytes reached the sink is caught as a witness discrepancy.

### J17 — Prove compliance offline (U10)
`agentgovern compliance report --framework <name> --period <p>` → each row names the control, the command that regenerates its evidence, the verdict and what is not evidenced.
- **Success:** runs offline; a row with no evidence fails; carries a "not a certification" statement.

### J18 — Erase on request and prove it (U3, U10)
`agentgovern purge <session> --reason "..." --yes` → records are tombstoned, never hard-deleted → `agentgovern verify` stays green and lists the tombstones → a legal hold blocks purge unless overridden with a recorded reason.

### J19 — Fleet rollout (U8)
Managed install → `doctor` per machine reports "hooks effective: yes (managed)", "blocked by managed policy" or `unknown` → every session is attested or marked `attestation:absent`.
- **Success:** hook overhead within the published budget on macOS and Linux.

### J20 — Verify with nothing installed (U10)
Open the static verifier page from `file://`, drop in a bundle → same verdicts as the CLI, zero network requests.

### J21 — Set up who approves what (U2, U4) **(new)**
`agentgovern approvers init` → define action classes, deadlines, rosters, channels and the escalation ladder → a test request runs end to end → `doctor --explain` shows, per class, who is asked, how and by when.
- **Success:** a team lead sets up approvals for three classes in under 15 minutes; a class that routes to no channel is a config error, never a silent default.

### J22 — Find out why an action was not enforced (U3) **(new)**
A harness exposes an event only for recording → the decision is made and recorded with `enforced_by: none` or the lower layer that enforced it → `agentgovern coverage` and the compatibility table say which events in that harness can be guarded.
- **Success:** no record shows a decision as enforced when it was not.

### J23 — One policy, every harness (U2) **(new)**
Write the policy once in Cedar → `agentgovern compile --target <harness>` emits each harness's native permission file → `agentgovern doctor` flags drift between the source and what is installed.
- **Success:** a decision from the compiled artifact equals the Cedar decision on the golden set.

### J24 — Rotate a secret without restarting the agent (U3, U7)
Update the value in the keychain or secret manager → the next resolution uses it → the agent never restarts because it only holds a reference.
- **Success:** the next call succeeds with no restart; tokens minted before the rotation die within their TTL or on revoke.

### J25 — Admit only stacks with fresh proof (U5, U9, U10)
A deploy or admission check asks for a valid attack attestation → it accepts only one with witness coverage ≥ 90%, no unwaived critical misses and age ≤ 30 days → a config change invalidates it within one pipeline run.
- **Success:** the attestation verifies offline in ≤ 2 s; `mock` and `fixture` attestations are rejected.

### J26 — Backtest a policy change on real history (U2, U5)
`agentgovern backtest --history 7d --ci` → the pull request gets the decision diff ("14 newly denied, 3 newly asked, 0 newly allowed") with the window and its share of all actions.
- **Success:** the flip set is exact and reproducible; nothing is re-executed; the result is advisory.

### J27 — Package an incident (U3, U10)
`agentgovern case create INC-1` → add sessions and stops → `case show` gives one merged timeline with its ordering rules and classified gaps → `case export` gives one bundle that verifies offline.

### J28 — Pick between defences honestly (U9)
Run the same packs, seeds and benign twins against two defences → per-case `Hold@k` with intervals and the false-block cost on twins, with no ranking and no composite score.

### J29 — Approve the plan once, not every step (U2, U4) **(new)**
The agent submits a task manifest (goal, tools, paths, hosts, budget, duration) → the approver approves it once → actions inside it run without asks, except the mandatory human-gate class → anything outside it asks, naming the line it falls outside.
- **Success:** asks per task drop while every action stays inside an approved, expiring scope; `report manifests` shows declared versus used scope.

### J30 — Catch a changed tool before the agent uses it (U2, U3) **(new)**
`agentgovern lock` pins MCP servers, tool descriptions, skills and instruction files → a server ships a new tool description → the next session asks (or is denied in `strict`) with the diff on the card.
- **Success:** a rug-pull after approval never runs silently; the lock update is a reviewed commit.

### J31 — Keep an agent to its hosts (U1, U3) **(new)**
The run's allowed hosts come from policy, the manifest or the lock → the local forward proxy refuses anything else, naming the host and rule → on `quarantine`, proxied traffic is cut and confirmed, on macOS too.

### J32 — Get the files back (U1) **(new)**
A destructive file operation policy marks is snapshotted first → `agentgovern restore <snapshot-id>` puts the files back.
- **Success:** restore is one command; the receipt still lists remote side effects as not undone.

### J33 — Respond in seconds without a human in the loop (U3) **(new)**
A response rule fires (`secret-in-output` → quarantine; canary file touched → pause and page) → the action and the rule id are recorded → a human reviews after.

### J34 — Govern my LangGraph agent from line 1 (U6) **(new)**
`pip install agentgovern-core[langgraph]` → declare the tools' risk on the tools (BX-1) → `agentgovern policy init --from-tools` → run the builder tests → run in shadow mode → turn on enforcement → containerize with `agentgovern run --headless` → a refund over the threshold is approved through the webhook → the refund tool calls the payments API through a credential lease → revoke → stop with a receipt → export the evidence bundle and verify it offline.
- **Success:** done in 30 minutes or less on a clean machine (GB1); the only change to the graph is wrapping tools or adding middleware (GB2).
- **Unhappy:** an undeclared tool resolves to `ask` or `deny`, never `allow`; the webhook endpoint is down → the timeout still denies; an unsupported framework version → guarded calls fail closed and `doctor` names the version.

## 3. Success across journeys

- Every must journey passes on a clean macOS and Linux machine with networking disabled, except where the journey is about export.
- No failure path in any journey ends in `allow`.
- Every number above is published only with the results file that measured it.
