# Decision controls: explain, shadow mode, signed policy, permitted alternatives

**Status:** Reviewed by the owner on 2026-12-10; all open choices settled (see "Owner decisions"). Work item 4.D0 (issue #281), release 0.1.0, milestone M4.
Items marked `[CONFIRM Cn]` were open when drafted: the sources did not settle them, and each lists its options. All other
content is either derived from a cited source or is proposed interface detail for the reviewer. Nothing here
is built yet.

## Owner decisions (2026-12-10)

The owner settled every `[CONFIRM Cn]` below on 2026-12-10. **Where the inline text of a section differs from this
list, this list wins.** The inline text still shows the options for the record.

| # | Decision |
|---|---|
| C1 | `suggested_change` is action-side first, then policy-side (the mechanism in §3.4). |
| C2 | Computed only in `explain`. `Decision.suggested_change` stays `None` on the hot path and in the ledger. |
| C3 | Shadow lets through deny and ask from owner rules and the default only. `unknown_action`, gate asks, `gate.self_protect` and every failure still enforce. |
| C4 | Manifest `shadow` and `[capture] enforce = false` stay separate. A call runs if either says so. Flipping `shadow = false` in the manifest is the one switch to enforce. |
| C5 | A call run only by shadow carries `authorization.source = unknown`. No taxonomy change. |
| C6 | Register `audit query` (with `--shadow` and `--calibration`). Patch F adds the registry row. |
| C7 | Labels come from an owner file, `--labels FILE`. With no labels, the rates are omitted, never 0. |
| C8 | Add a `policy` key purpose to `PURPOSES`, `docs/reference/keys-and-trust.md` and PRD 20. |
| C9 | Reviewer keys are trusted only from the user overlay (`$AGENTGOVERN_HOME/trust.toml`) or a pin. Repo `trust.toml` is never proof of a reviewer. `required_signers` is read only from user config and the environment, never the project layer. |
| C10 | Distinct means distinct trust-entry `signer` names. A signature is judged at load time. |
| C11 | All three shipped presets require signing. `required_signers` 1 gives the `single-signer` label, 2 or more gives `signed`. The label is carried only in the `policy-verified` event and evidence bundles. No `decision.v2`. |
| C12 | `init` and `policy init` never sign. The owner runs `policy sign`. An unsigned store denies all until then. |
| C13 | Last good is held in memory only. After a restart with a refused policy, deny all. |
| C14 | A valid signature unlocks loading only. `[gate] waive`, declarations and `[vocabulary.risk]` are not wired to signing in M4. |
| C15 | Alternatives come from a curated table, `decide/data/alternatives.toml`. Offered for `deny` only. One template line, curated verb description, no rule id, policy detail or argument text. DE-51 curated wording stays 0.2.0. |

**Bottom line.** M3 shipped the decision engine. It already carries the fields M4 fills in: `factors`,
`matched_rule`, `shadow`, `permitted_alternatives`, `suggested_change` (`src/agentgovern/decision.py`). Today
`shape()` sets `shadow=False`, `permitted_alternatives=[]` and `suggested_change=None`
(`src/agentgovern/decide/shape.py:144`). M4 makes four controls real:

1. **Explain** (4.1, 4.2). `agentgovern explain` prints why a call got its outcome and the one change that
   would flip it. A test proves that every deny has an explanation a person can act on (G5).
2. **Shadow mode** (4.3). A policy marked `shadow = true` is evaluated and recorded as shadow, but nothing is
   blocked. `audit query --shadow` lists what would have been blocked. A calibration report measures it.
3. **Signed policy** (4.11). Policy loads only if it carries enough valid signatures from trusted keys.
   `policy sign` and `policy verify` are the commands (G40, D-74).
4. **Permitted alternatives** (4.14). A deny can name other actions that the same policy would allow. Each is
   evaluated to `allow` before it is returned.

All four reuse the M3 engine, the loader and the signing code. No new engine, no new key format.

This doc covers **only** these four. It does not cover approvals (M6), rosters (M6), stop and trigger config
(0.1.1), the query index (M12) or the 0.2.0 features DE-51 and DE-86.

## 1. Scope

| In M4 (this doc) | Not in M4 |
|---|---|
| `explain` command and the `agentgovern.explain.v1` JSON document | Curated "safe variant" rewriting of an action (DE-86, 0.2.0) |
| `suggested_change` for every non-allow outcome | A query index; `audit query` reads the ledger directly (M12) |
| The actionability test (G5) | Rate-limit, redact and stop shadowing (their contributors are 0.1.1) |
| Shadow flag, the would-have-blocked report, the calibration report | Loaders for rosters, stop and trigger config (M6, 0.1.1) |
| Policy signature file, `policy sign`, `policy verify`, load-time check | A `key` command or a keychain (none exists in 0.1.0) |
| Permitted alternatives, each re-evaluated to `allow` | Curated agent-facing text for every action (DE-51, 0.2.0) beyond the one template in §6.5 |

### 1.1 Where each 4.D0 topic is answered

| Topic the ticket asks for | Section |
|---|---|
| Explanation templates and factor model | §3 |
| `suggested_change` and the flip search | §3.4 |
| Shadow semantics | §4 |
| Would-have-blocked report | §4.5 |
| Calibration report | §4.6 |
| Policy signing format | §5.2 |
| Verification order | §5.3 |
| Single-signer posture and the default of two reviewers | §5.4 |
| Last good version stays on failure | §5.5 |
| Rosters, stop and trigger config | §5.8 |
| Permitted alternatives and the curated agent text | §6 |
| Files each implementer owns, shared files | §2 |

### 1.2 Requirements and sources

| Source | What it asks | Section |
|---|---|---|
| DE-3 (`docs/prd/05-features.md:133`) | Every decision carries factors and a matched rule | §3 |
| DE-50 (`05-features.md:170`) | An explanation and one change that would flip the outcome | §3 |
| DE-52 (`05-features.md:171`) | Shadow mode: record without enforcing | §4 |
| DE-85 (`05-features.md:191`) | Alternatives evaluated before return | §6 |
| DE-51 (`docs/prd/09-roadmap.md:426`, 0.2.0) | Curated agent-facing text | §6.5 (one template only) |
| D-74 (`docs/prd/10-decisions.md:82`) | Single-signer posture for a solo builder | §5.4 |
| D-84 (`10-decisions.md:92`) | Declarations that lower risk need a signature | §5.8 |
| G5 (`docs/prd/07-success-metrics.md:15`) | Actionability of every deny | §3.6 |
| G40 (`07-success-metrics.md:49`) | Unsigned policy never loads | §5 |
| PRD 06 section 6a (`docs/prd/06-*.md:59`) | Signed policy is verified before what it covers is loaded | §5.3 |
| PRD 14 section 3, Decision table | `shadow`, `permitted_alternatives`, `suggested_change` meanings | §3, §4, §6 |

The PRD 14 wording that binds the fields: `shadow` is "true when recorded but not enforced";
`permitted_alternatives` are "each evaluated true before return"; `suggested_change` is "the one change that
would flip the outcome".

## 2. Ownership and shared files

### 2.1 Module layout

All new code is under `src/agentgovern/decide/`.

| Module | Ticket | Implementer | Holds |
|---|---|---|---|
| `explain.py` | 4.1 | A | `explain()`, the explanation document, the `suggested_change` templates, `cmd_explain` |
| `flip.py` | 4.1, 4.2 | A | The flip search (§3.4) |
| `shadow.py` | 4.3 | B | `lets_through()`, the would-have-blocked report, `calibrate()`, `cmd_query` |
| `signing/format.py` | 4.11 | C | The signature file model and the content digest |
| `signing/verify.py` | 4.11 | C | `verify_signed()` and the load-time check |
| `signing/sign.py` | 4.11 | C | Writing a signature |
| `signing/commands.py` | 4.11 | C | `cmd_sign`, `cmd_verify` |
| `alternatives.py` | 4.14 | D | `permitted_alternatives()` |

### 2.2 The foundation patch (F)

Several files are touched by more than one ticket. Four agents editing them at once would collide. Decide
section 21 solved the same problem with a "foundation ticket" that pre-wires handlers so later tickets do
not edit `cli.py` (`docs/design/decide.md` §21, lines 829-841). This doc proposes the same.

**F is not a WBS ticket.** It is one small patch that the lead applies before the four implementers start. The ticket does not say who applies it, so this is a proposal for the lead to accept. F contains:

- `cli.py`: a handler for `explain`, `policy sign`, `policy verify`, and a new registry row for `audit query`.
  Each handler imports its module lazily. Until the module is built it raises `command_not_available`.
- `errors.py`: the new reason codes (§8), then `make generate` rewrites `docs/reference/reason-codes.md`.
- `record/events/definitions_decide.py`: the new events (§8), then `make generate` writes `schemas/*.json`
  and `docs/reference/events.md`, with a `schemas/CHANGELOG.<type>.md` for each.
- `decide/engine.py` seams: a `shadow` property on the `Snapshot` Protocol (`engine.py:93`) and on the
  loader's `Snapshot`; a `shadow` argument to `shape()`; `Engine.evaluate_detailed()` (§3.3); and an
  enrichment call at the end of `_evaluate` (`engine.py:267` and `:284`, the two
  `return shape(combine(candidates), policy=snapshot.policy)` lines).
- Stub files for every module in §2.1.

**F is applied (2026-12-10).** What F did, so the implementers do not redo it, and where it differs from the
sketch above:

- `cli.py`: handlers for `explain`, `policy sign`, `policy verify` and the new `audit query` row are wired to
  `decide/explain.py:cmd_explain`, `decide/signing/commands.py:cmd_sign` and `cmd_verify`, and
  `decide/shadow.py:cmd_query`. Each is a stub that exits 2 (`command_not_available`); the owner of the module
  replaces the body. The flags registered are those of §3.2, §4.5, §5.6 and §5.7. Adding a flag is an edit to
  `cli.py` and `make generate`; ask the lead.
- `errors.py`: `policy_under_signed` (exit 4) and `policy_signature_invalid` (exit 6). `PURPOSES` has `policy`
  (also in PRD 20 and `keys-and-trust.md`).
- `definitions_decide.py`: `PolicyVerified` and `PolicyRefused`; schemas and changelogs generated.
- `engine.py`: `Snapshot.shadow`, `Evaluation`, `Engine.evaluate_detailed`. `Evaluation.snapshot` and
  `Evaluation.state` are `None` on the two paths that fail before they exist (no valid policy; unreadable
  session store). `shape(..., shadow=)` is set in `engine._evaluation`: `Decision.shadow` is true only when the
  snapshot is shadow **and** the winner is an owner rule or the manifest default (decision C3). Code review
  (M4-CR-DEC-1) tightened this: every non-allow candidate must also be an owner rule or the default, so a gate ask,
  an unknown-action segment or a failed contributor that lost the combine still enforces. A gate rule,
  an unknown action, a contributor or a failure keeps `shadow = false` and enforces. The loader's `Snapshot`
  has a `shadow` property that reads `manifest.shadow`.
- Stubs exist for every module in §2.1. Test fakes of `Snapshot` gained `shadow: bool = False`.

So `lets_through(decision)` (§4.2) is `decision.shadow and decision.outcome in {deny, ask}` and nothing more.

### 2.3 Who owns what

| Implementer | Ticket | Owns (new) | Edits (existing) |
|---|---|---|---|
| A | 4.1, 4.2 | `decide/explain.py`, `decide/flip.py`, `tests/decide/test_explain*.py`, `tests/decide/test_actionability.py`, `tests/fixtures/decide/actionability.toml` | none |
| B | 4.3 | `decide/shadow.py`, `tests/decide/test_shadow*.py` | `intake/pipeline.py` (`_decide`, `_pre`, `_decision_body`, `_lib_decision_record`), `intake/claude_code/adapter.py`, `intake/langgraph/adapter.py`, `sdk.py` (`enforce`), `decide/policy/check.py` (shadow note only) |
| C | 4.11 | `decide/signing/*`, `tests/decide/test_signing*.py` | `decide/policy/load.py`, `decide/policy/check.py` (signature note only), the config read of `required_signers` |
| D | 4.14 | `decide/alternatives.py`, `tests/decide/test_alternatives*.py`, the table in §6.2 if chosen | `decide/refusal.py` (`render_text` and the alternatives template) |
| F (lead) | none | stubs | `cli.py`, `errors.py`, `reason-codes.md`, `definitions_decide.py`, `schemas/`, `events.md`, `decide/engine.py`, `decide/shape.py` |

Two files appear in two rows. `decide/policy/check.py` is edited by B and C: B adds the shadow note, C adds
the signature note. They touch different functions (`check.py:236-238` for shadow). The lead merges them.
Nobody else edits `cli.py`, `errors.py`, `engine.py`, `shape.py` or any generated file.

### 2.4 What is reused

| Existing code | Used for |
|---|---|
| `Engine.evaluate`, `combine`, `shape` (`decide/engine.py`, `combine.py`, `shape.py`) | The single path to an outcome. Nothing here changes how an outcome is chosen. |
| `testing/golden.py`: `GoldenCall`, `GoldenAgent`, `GoldenCase`, `action_for(case)`, `state_for(case)` | `explain` input (§3.2) |
| `record/sign/`: `Signer`, `Ed25519Signer`, `sign_subject`, `verify_signature`, `TrustStore`, `resolve_public_key`, `create_signer`, `open_signer` | Policy signing (§5) |
| `record/verify.py`: `SegmentLines`, `SqliteLines` | Reading the ledger for `audit query` (§4.5) |
| `results.py`: `agentgovern.results.v1`, `Metric`, `does_not_prove` | The calibration report (§4.6) |
| `decide/refusal.py`: `refusal_for`, `render_text`, `Refusal.alternatives` | Agent-facing text for alternatives (§6.5) |

## 3. Explain (4.1, 4.2)

### 3.1 What already exists

- `Decision` (`agentgovern.decision.v1`) has `factors`, `matched_rule`, `policy` (`PolicyRef`: `version`,
  `hash`, `posture`, `packs`), `explanation`, `suggested_change`, `permitted_alternatives`, `shadow`,
  `enforced_by`, `record_phase` (`src/agentgovern/decision.py`).
- `shape()` already writes `factors`, `matched_rule` and `explanation` (`decide/shape.py`). The existing
  sentences in `shape.explanation` are the base templates. 4.1 does not rewrite them.
- A factor is `{dimension, value, contribution}`. The dimensions are the DE-13 set: `tool_category`,
  `action_class`, `environment`, `data_class`, `agent_class`, `session_state`, plus `action` and `risk`.
  `contribution` is `matched` when the deciding rule reads that dimension, otherwise `input`
  (`decide/candidate.py`, `Candidate.reads`; `decide/cedar.py:266-290`, `_reads`).
- Some things a rule can read are not factors: `path_scope`, `target`, `human_gate`, `declared`, `harness`.
  This is a gap that §3.4 states as a limit.

### 3.2 Command

```
agentgovern explain ACTION_JSON [--policy PATH] [--json]
```

- `ACTION_JSON` is a JSON string, or `-` for stdin. Its shape is the golden-case `call`, plus an optional
  `agent` object (`testing/golden.py`: `GoldenCall`, `GoldenAgent`). The command reuses `action_for(case)`
  and `state_for(case)`. No second JSON-to-Action path is added. `expect` is optional and ignored.
- `--policy PATH` names a policy root. The default is the store's policy root, as `check` resolves it.
- `--json` prints the §3.5 document. Without it, a short text form prints the same fields.
- Common flags `--json`, `--dry-run` follow PRD 19. `--yes` is illegal on Decide commands, so it is not
  accepted.
- `explain` evaluates against policy content. It does not require signatures and does not write a ledger
  record. It prints one line saying whether the policy is signed (§5.6). `policy verify` is the gate.
- Exit codes: 0 when an explanation was produced, including when the decision is a failure deny. 2 for bad
  input (not JSON, not a valid call). 4 when `explain` itself cannot run (the policy cannot be read at all).
  An explained deny is not exit 3: the command succeeded.

The registry already has `explain` with no handler (`cli.py`). F wires it.

### 3.3 Engine seam

`explain` needs the winning candidate and the losing ones, not only the shaped `Decision`.

```python
@dataclass(frozen=True)
class Evaluation:
    decision: Decision
    winner: Candidate
    candidates: tuple[Candidate, ...]
    snapshot: Snapshot
    state: SessionState

class Engine:
    def evaluate_detailed(self, action: Action, ctx: RunContext) -> Evaluation: ...
```

`evaluate_detailed` runs the same code as `evaluate` (`engine.py:230`, which is pure) and returns the
pieces `combine` already has. `evaluate` becomes `evaluate_detailed(...).decision`. There is one path. F adds
it.

### 3.4 The flip search and `suggested_change`

`suggested_change` is one sentence. It names one change that would turn a non-allow into an allow.

**Meaning of "change".** The PRD does not say whose change it is: a change to the call, or to the policy.
`[CONFIRM C1]`. Options: (a) action-side only: a different environment or data class on the call;
(b) policy-side only: edit or add a rule; (c) action-side first, policy-side if no action change flips it.
This doc writes the mechanism for (c) because it covers every deny, and flags it as proposed. If the reviewer
picks (a) or (b), delete the other branch.

**Action-side search** (proposed, deterministic):

1. Take the `matched` factors of the winner, in this fixed order: `environment`, `data_class`.
2. For each, try the values of its set in a fixed order, skipping the current value and `unknown`.
   `ENVIRONMENTS = {dev, test, staging, prod, unknown}` and
   `DATA_CLASSES = {public, internal, customer, secret, unknown}` (`decide/context.py:69-70`).
3. Build a copy of the action with that one value changed (`resource.environment`, `resource.data_class`;
   `Resource` is at `action.py:208`; the environment falls back to `[policy] environment` when the call says
   `unknown`, `context.py:288-293`).
4. Re-evaluate through `Engine.evaluate_detailed`. The first value that gives `allow` is the change.
5. The change is `verified = true` because it was re-evaluated.

**Policy-side change** (proposed): when no action-side change flips the outcome, the text names the matched
rule and says what to change in it. It is built from a template, not re-evaluated, so `verified = false`.

**Operator change**: for failure and unknown-action candidates (`RuleKind.FAILURE`, `UNKNOWN`) there is no
rule to edit. The text reuses the existing refusal hint for the reason code (`decide/refusal.py`, `TEMPLATES`
at line 68).

**Limits, stated plainly.** The search does not vary `path_scope`, `target`, `agent_class` or `session_state`.
It tries one change at a time, never a combination. A deny that no single change flips gets a policy-side or
operator sentence, not a false "set X to Y".

**When it is computed.** `[CONFIRM C2]`. Options: (a) on every non-allow decision, so every record carries it
(each flip costs one extra evaluation, at most 8 in the worst case with the fixed sets); (b) only in
`explain`, so `Decision.suggested_change` stays `None` on the hot path. The G5 test (§3.6) reads `explain`
output in both cases. Option (b) keeps the engine fast but PRD 14 lists `suggested_change` as a Decision
field.

### 3.5 Explain document

JSON document id `agentgovern.explain.v1`. No schema file is written, the same as `agentgovern.check.v1` and
`posture-diff.v1`.

| Field | Meaning |
|---|---|
| `schema` | `"agentgovern.explain.v1"` |
| `outcome`, `reason_code`, `criticality` | From the Decision |
| `explanation` | The Decision's `explanation` |
| `factors` | The Decision's `factors` |
| `matched_rule` | The Decision's `matched_rule` (a rule id, or a reserved `engine.*` id) |
| `rule` | `{id, effect, file, line, column, reads, annotations}` for the matched rule, or `null` for a failure or default |
| `policy` | `{version, hash, posture, packs}` |
| `shadow` | `bool` |
| `suggested_change` | The sentence, or `null` for `allow` |
| `change` | `{kind, dimension, from, to, verified}`; `kind` is `action`, `policy` or `operator`; `dimension`, `from`, `to` are `null` unless `kind` is `action` |
| `signature` | `signed`, `single-signer`, `unsigned` or `unchecked` (§5.6) |

`rule.file`, `line` and `column` come from the policy root's source map. If the loader does not keep one for a
rule, the fields are `null`; A must check what `Snapshot.rules` holds (`decide/policy/load.py`) before
promising them.

### 3.6 Actionability test (G5)

G5 (`docs/prd/07-success-metrics.md:15`) says every deny is actionable. The test makes "actionable" precise.

- **Fixtures.** Every `deny` and `ask` outcome in `tests/fixtures/decide/matrix.toml` across all three
  presets, the golden sets, and the fault rows. A adds `tests/fixtures/decide/actionability.toml` for gaps.
- **Oracle.** The test reads only the `explain --json` document and the action JSON. It does not read engine
  internals.
- **Assertions**, for each non-allow case:
  1. `matched_rule` names a rule that exists in the snapshot, or a reserved `engine.*` id.
  2. `suggested_change` is not `null` and is not empty.
  3. If `change.kind == "action"`, applying `from -> to` to the action and re-running `explain` gives
     `allow`.
  4. If `change.kind == "policy"`, the sentence contains the matched rule id.
  5. If `change.kind == "operator"`, the sentence contains a command or a path the person can act on.
- **Result.** The test fails if any case fails. It reports counts: cases, with action change, with policy
  change, with operator change. A `does_not_prove` line states that passing proves the sentence exists and the
  action change flips the outcome. It does not prove a person understood it.

### 3.7 Fail-closed and test seams

- `explain` never changes an outcome. If it throws, the exit is 4 and nothing is recorded.
- A failure deny (DE-7 closed set) still explains: the explanation is the existing failure sentence, the
  change is `operator`.
- Seams: `Engine.evaluate_detailed` takes an in-memory snapshot, so tests need no policy files. The flip
  search takes the evaluate function as a parameter: `flip_search(evaluation, evaluate)`. A test passes a
  fake `evaluate` to prove the search order and the "one change at a time" limit.

## 4. Shadow mode (4.3)

### 4.1 What already exists

- Record mode: with `[capture] enforce = false` (the default, `config.py:66`), every `PreToolUse` is decided
  and recorded with `enforced_by: none`, and `Decision.shadow` is `false` (intake design §6.3).
- The manifest key `shadow` is parsed but not acted on until M4 (`decide/policy/manifest.py:59,213`;
  `decide/policy/check.py:236-238`). `policy init --from-tools` writes `shadow = true` (`decide/generate.py:896`).
- `policy-loaded.v1` has `shadow_requested`. That name stays: shipped schemas are never edited, a change is a
  new `vN+1` file.

### 4.2 Semantics

- A snapshot has `shadow: bool`, from the manifest key. `shape()` sets `Decision.shadow` from it (F adds the
  argument).
- In shadow, the engine computes the **real** outcome and records it unchanged. `outcome`, `reason_code`,
  `matched_rule` say what the policy decided. `Decision.shadow = true` and `enforced_by = none` say it was not
  enforced.
- Enforcement layers read one function:

```python
# decide/shadow.py
def lets_through(decision: Decision) -> bool:
    """True when the call must run although the outcome is not allow: a shadow deny or ask."""
```

  It returns `True` only when `decision.shadow` is true and `decision.outcome` is `deny` or `ask`. It returns
  `False` for `allow` (nothing to override), `redact`, `rate_limit`, `stop`, and any failure candidate.
  [CONFIRM C3 covers the failure cases.]
- **Which outcomes shadow.** In 0.1.0 only `deny` and `ask` are shadowable. `rate_limit`, `redact` and `stop`
  have no contributors until 0.1.1.

**Scope of shadow** `[CONFIRM C3]`. Options for whether a shadow policy may let through: (a) only deny and ask
that come from owner rules and the default; (b) also `unknown_action`; (c) also gate asks and the
`gate.self_protect` forbid; (d) also failure denies (DE-7). DE-52 says record without enforcing. DE-7 and D-31
say failures deny. This doc does **not** let failures through: an engine or policy failure is not a policy
decision, so there is nothing to observe. Options (b) and (c) are open.

**The one switch** `[CONFIRM C4]`. There are two ways to not enforce today: `[capture] enforce = false`
(record mode) and the manifest `shadow = true`. Options: (a) they stay separate: record mode is set per
store, shadow is set per policy, and a call runs if either says so; (b) record mode is redefined as "shadow
for all policy", so its records carry `shadow = true`; (c) the manifest key wins and `[capture] enforce` is
only the default for the key. Today record-mode records carry `shadow = false`. WBS M4 says "shadow flips to
enforce with no code change", which means flipping `shadow = false` in the manifest.

**Authorization source** `[CONFIRM C5]`. A call that ran only because of shadow has no fit in taxonomy 1
(`record/events/authz.py`: `human-once`, `human-remembered`, `rule`, `classifier`, `hook`, `bypass`,
`not-required`, `denied`, `unknown`). Options: (a) `unknown`, which is honest but loses the reason;
(b) add a new source `shadow` in a new taxonomy version; (c) `not-required`, which is wrong because the policy
did require something. RE-33 forbids inferring a source (`docs/prd/05-features.md:423`).

### 4.3 Enforcement sites

A shadow call must change these places. A missed site keeps enforcing, which is the safe direction.

| Site | Today | Change |
|---|---|---|
| `intake/pipeline.py` `_decide` (514-522; the ask to deny `unapproved` conversion at 163) | Turns `ask` into `deny` until approvals exist (M6) | Skip the conversion when `lets_through` is true |
| `intake/pipeline.py` `_pre` (562-587; `allowed` at 572) | `allowed` false means record type `denied` and a deny reply | `allowed = allowed or lets_through(d)`; the record type is `decision.evaluated`, not `decision.denied` |
| `intake/pipeline.py` `_decision_body` (589-601; `allowed` at 591) | Writes evidence and authorization from `allowed` | Same flag; authorization per C5 |
| `intake/pipeline.py` `_lib_decision_record` (about 888-930; `T_DECISION if shown` at 922) | Library path record type | Same rule |
| `intake/claude_code/adapter.py` (`_DENYING` at 66; `answer` at 325-329) | A deny, ask, rate-limit or stop answers the hook with a block | Do not block when the pipeline replied "allowed by shadow" |
| `intake/langgraph/adapter.py` (about 387-401) | `ASK` raises an interrupt, a non-allow raises `_Deny` | Neither, when shadow let it through |
| `sdk.py:205` `enforce` | Raises `Refused` unless `allow` or `redact` | Return the decision when `lets_through` |
| `decide/refusal.py:182` `refusal_for` | Raises for allow and redact | No change; B confirms it is not reached for a shadow call |

B owns these edits. B must also check any other reader of `decision.outcome`. A grep of
`Outcome.` and `.outcome` found only the sites above plus `intake/sampling.py:47`, where a shadow deny stays
unsampleable because its outcome is not `allow`, which is wanted: a would-have-blocked record must never be
dropped.

### 4.4 Records

- The record type for a shadow deny or ask is `decision.evaluated` (a decision that was allowed through), not
  `decision.denied`. The would-have-blocked fact is in `Decision.outcome` plus `Decision.shadow`.
- No existing schema changes. `decision.v1` already has `shadow`. The `record_phase` and `enforced_by`
  fields already exist.

### 4.5 Would-have-blocked report: `audit query --shadow`

`audit query` is **not** in the command registry and **not** in PRD 19's command map (the Investigate group
there lists `search`, `sessions`, `tail`, and others). `[CONFIRM C6]`. Options for the command surface:
(a) register `audit query` as the WBS names it; (b) put the same function under an existing Investigate
command, for example `search --shadow`; (c) both. This doc writes `audit query` because the ticket and the
WBS name it, and F adds the registry row.

```
agentgovern audit query --shadow [--all] [--since T] [--until T] [--project P] [--session-id S]
                        [--limit N] [--json]
                        [--calibration [--labels FILE] [--out FILE]]
```

- Reads the ledger directly with `SegmentLines` (and `SqliteLines` when the sink is SQLite) from
  `record/verify.py`. They are read-only and take no lock. There is no query index until M12.
- Output says "not verified; run `agentgovern verify`". `audit query` does not verify the chain.
- Default view: records whose decision has `shadow = true` and `outcome` in `{deny, ask}`. That is the
  would-have-blocked list. `--all` lists every shadow record, including allows.
- Each row: time, session id, action (`domain.verb`), outcome, reason code, matched rule, policy version.
- A summary above the list: counts by outcome, by matched rule, by reason code, and the number of records
  scanned.
- JSON document id `agentgovern.audit-query.v1`. No schema file.
- Exit codes: 0 with results or none; 2 for a bad flag or time; 4 when the ledger cannot be read.
- Fail closed: a segment that cannot be read is reported and the exit is 4. A partial list is never
  presented as complete.

### 4.6 Calibration report

The goal is to say how good the shadow policy is before it is turned on. It needs a truth label per call.
`[CONFIRM C7]`. Options for where labels come from: (a) a file the owner supplies with `--labels FILE`, rows
of `{record id, label}` where label is `ok` or `should_block`; (b) the later human approval result (M6);
(c) none in 0.1.0, so the report is counts only.

This doc writes (a). The report is an `agentgovern.results.v1` document (`results.py`), experiment
`shadow-calibration`.

| Metric | Formula (proposed, part of C7) |
|---|---|
| `would_block` | Count of shadow deny and ask records in range |
| `labelled` | Count of those with a label |
| `false_block_rate` | would-block labelled `ok`, divided by would-block labelled |
| `miss_rate` | would-allow labelled `should_block`, divided by would-allow labelled |

- With no labels, `false_block_rate` and `miss_rate` are **omitted**. They are never reported as 0.
- `n` is set on every metric. Confidence bounds use a method `results.py` already supports (`ci_method`); B names
  it once `[CONFIRM C7]` is settled.
- `does_not_prove` is required and non-empty. It says: the rates cover only labelled calls; labels are the
  owner's judgement; a low false-block rate in shadow does not prove the same policy will be quiet after
  agents adapt to being blocked.

### 4.7 Test seams

- `lets_through` is a pure function of a `Decision`. Test it on every outcome with `shadow` true and false.
- Pipeline tests build a snapshot with `shadow = True` and a deny rule, and assert: the call is allowed to
  run, the record type is `decision.evaluated`, `Decision.shadow` is true, and flipping the manifest to
  `shadow = false` (a policy reload, no code change) makes the same call denied.
- A test per enforcement site in §4.3. A site missed shows as a call that still blocks.
- `audit query` tests build a ledger in a temp dir with a mix of shadow and normal records.

## 5. Signed policy (4.11)

### 5.1 What already exists

- `record/sign/` has `Signer`, `Ed25519Signer`, `sign_subject`, `verify_signature(public_key, purpose,
  subject, signature)`, and `TrustStore`. The signing input is `domain || 0x0A || canonical_bytes(subject)`
  with domain `agentgovern.sign.<purpose>.v1`.
- `PURPOSES` has seven values: `ledger`, `executor`, `layer`, `webhook`, `pack`, `attestation`, `release`
  (`record/sign/keys.py:40-42`). **There is no `policy` purpose.** `[CONFIRM C8]`. Options: (a) add `policy`
  to `PURPOSES` and to the PRD 20 table; (b) reuse an existing purpose. This doc writes (a), because a key
  trusted to sign a release must not by that fact be trusted to sign policy. Adding a purpose is a change to
  a closed set and to `docs/reference/keys-and-trust.md`; F makes it.
- `TrustStore.accepts` and `accepted_by(key_id, purpose, at)`. Entries are `{key_id, purpose, signer,
  not_before, not_after?, revoked_at?}`, read from `<store>/trust.toml` (inside the repo, so an agent can
  write it) plus the user overlay `$AGENTGOVERN_HOME/trust.toml`, which only adds entries, or a pin
  (`record/sign/trust.py:197`, `:212`).
- Config `[policy.signing] required_signers` is a positive integer, default 2 (`config.py:85-96`).
- Reason codes that exist: `policy_unsigned` (exit 4), `declaration_unsigned` (4), `signing_key_missing` (4),
  `trust_untrusted_key` (6), `bad_signature` (6), `policy_invalid` (2), `policy_unavailable` (4).
- The loader reads each file's bytes once, hashes, parses, validates and builds a `Snapshot`. On error it
  returns `Failed`, which becomes a deny-all (`policy_unavailable`). `PolicyLoader.current()`, `reload()`,
  `seed()` and `drain_events()` are the API. `_note()` queues `PolicyLoaded`, `PolicyLoadFailed` and
  `PolicyChanged(reviewed=False, review="unsigned")` (`decide/policy/load.py:846`).
- `policy_name()` accepts only `policy.toml`, `tools.toml` and `*.cedar`. Other files in the root are
  "extras" (`load.py:927`).
- `policy_hash = digest({files, gate, schema})` (`decide/policy/digest.py`). It changes when agentgovern
  itself changes the gate or schema.

### 5.2 Signature file

The signature lives beside the policy: `<policy root>/policy.sig.toml`.

```toml
format  = "agentgovern.policy-sig.v1"
content = "sha256:<hex>"          # the digest the signatures cover

[[signature]]
key_id    = "<key id>"
alg       = "ed25519"
signed_at = "2026-12-10T09:00:00Z"
sig       = "<base64>"
```

- **Not part of the policy hash.** The loader must treat the file as a known regular file, not an "extra",
  and must not include it in `policy_hash`. C adds the name to the loader's known set.
- **`content`** is the digest of the canonical form of
  `{"kind": "policy", "files": [[relpath, sha256], ...]}`, over the files `policy_name()` accepts, sorted by
  relative path. It does **not** include the shipped gate or the schema. A signature then survives an
  agentgovern upgrade. The cost is that the signature does not cover those two, which are shipped code and
  covered by the release signature.
- **Each signature** signs the subject `{format, kind, content, key_id, alg, signed_at}` under domain
  `agentgovern.sign.policy.v1`. `signed_at` is inside the signed subject, so it cannot be changed.
- The file is TOML and is parsed with the same strict reader as `trust.toml`. Unknown keys are an error.

### 5.3 Verification order

Verification runs **before** any policy file is parsed (PRD 06 section 6a, `docs/prd/06-*.md:59`: signed
policy is verified before anything it covers is loaded). The loader reads the bytes once; it never rereads
them between the check and the parse.

1. Read the policy files' bytes once. Compute `content`.
2. If the preset or posture needs no signature (§5.4), skip to step 9 with label `unsigned-allowed`.
3. Read and parse `policy.sig.toml`. Missing or not parseable: `policy_unsigned` (parse errors also
   `policy_invalid`).
4. Check `format`. A different `format` is `policy_invalid`. Check that `content` equals the computed
   digest. A mismatch means the files changed after signing: `policy_signature_invalid`.
5. For each `[[signature]]`: `alg` must be `ed25519`; `key_id` must be a safe identifier; skip a repeated
   `key_id` (count it once); resolve the public key with `resolve_public_key(store, key_id)`; the key's own
   id must equal `key_id` (`key_id_of(public_key) == key_id`). A key that cannot be resolved is
   `signing_key_missing`.
6. `verify_signature(public_key, "policy", subject, sig)`. A failure is `policy_signature_invalid`.
7. `TrustStore.accepted_by(key_id, "policy", at)` must return an entry. No entry: `trust_untrusted_key`.
   The entry's `signer` is the reviewer name.
8. Count **distinct** signers. If the count is below `required_signers`: `policy_under_signed`.
9. Label the result: `signed` when `required_signers >= 2`, `single-signer` when it is 1.
10. Success: parse and build the snapshot as today, and queue the events in §8. Failure: §5.5.

Every failure step stops. No later step runs. The first failure's code is the one reported; later signatures
that might have passed do not rescue an earlier invalid one.

**Distinct reviewers and signature time** `[CONFIRM C10]`. Options for "distinct": (a) distinct trust-entry
`signer` names; (b) distinct `key_id` values. With (b) one person with two keys counts twice. Options for the
time a signature is judged at: (a) load time, so a key revoked after signing stops working; (b) `signed_at`,
so old signatures stay valid. This doc writes (a) for time and (a) for distinctness, because both are the
stricter choice. The reviewer decides.

### 5.4 Postures and the single-signer label

- D-74 (`docs/prd/10-decisions.md:82`) gives a solo builder a `single-signer` posture. The default for
  production postures is two distinct reviewer signatures.
- `required_signers` is the number. 1 gives the label `single-signer`. 2 or more gives `signed`.

**Which postures are production** `[CONFIRM C11]`. The sources name the default of 2 but this doc found no
list of which postures count as production. Options: (a) all three shipped presets require signing and
`required_signers` decides the label; (b) only the strictest preset is "production", the others default to
`required_signers = 1`; (c) the owner sets it. Also open: how the label travels in each record. `PolicyRef`
has no field for it and `decision.v1` is immutable. Options: (a) carry it only in the new
`policy-verified.v1` event (§8) and in evidence bundles by reference; (b) add a field in `decision.v2`;
(c) encode it in `PolicyRef.posture`, which changes what that string means.

**Where `required_signers` lives** `[CONFIRM C9]`. The project config layer, which comes from a cloned repo,
can lower the number. Code review item M0-CR-13 notes there is no tighten-only rule and says "signed config
is M4; owner to decide" (`docs/wbs/v0.1.0/codereview-log.md:25`). Options: (a) read it only from the user
config and the environment, never the project layer; (b) project layer may raise, never lower; (c) leave as
is and state the limit. The same item decides where reviewer keys are trusted: (a) user overlay or a pin only;
(b) repo `trust.toml` too. The repo file is writable by an agent, so (b) lets an agent add its own reviewer.
Until C9 is settled, the verifier must accept trust from the user overlay and the pin and must **not** treat
repo `trust.toml` as proof of two reviewers; C implements the switch as one boolean so either answer is a
one-line change.

### 5.5 On failure: last good version stays

- Any failure in §5.3 means the new files are **refused**. The loader keeps the snapshot it already holds
  and keeps deciding with it. It queues a `policy-refused` event (§8). It does not queue `policy-loaded`.
- With no snapshot held (first load), the loader returns the deny-all `policy_unavailable` as today.
  The specific code (`policy_unsigned`, `policy_under_signed`, and so on) is in the event and in `check` and
  `policy verify` output. It is not the runtime deny reason: the DE-7 failure set is closed at five codes
  (`decide/failure.py`, `FAILURE_CODES`).
- A policy that is **signed but malformed** still denies everything. "Last good stays" is for signature
  failures only. This is the existing rule at `docs/design/decide.md` §9.5 line 488, and this doc does not
  change it.
- A root that held signed policy and now holds none is a refused change, not an unsigned load. Last good
  stays.

**Last good across restarts** `[CONFIRM C13]`. In-memory last good is lost when the process restarts, and a
restarted process with a bad signature would deny everything. Options: (a) in memory only; after a restart
with a refused policy, deny all (fail closed), and the ledger shows a signed policy was in force
(`last_policy_version(ledger)`, `intake/pipeline.py:265`); (b) a persisted verified copy in a new store
directory (PRD 14 section 10a), which adds a place an agent could write. This doc writes (a).

### 5.6 `policy sign`

```
agentgovern policy sign [--policy PATH] [--key KEY_ID] [--new-key] [--dry-run]
```

- Loads the policy first. If the content does not load, it refuses and exits 2. Signing content that does not
  load would produce a signature for a deny-all.
- Computes `content`, signs with the key (`open_signer(store, "policy", key_id)`), and writes
  `policy.sig.toml`.
- Replaces **its own** signature entry (same `key_id`). Drops entries whose `content` no longer matches
  (stale), and prints which it dropped. It never drops another reviewer's current entry.
- `--new-key` creates a `policy` key with `create_signer` and prints a public `[[key]]` trust stanza for the
  owner to add. It never edits `trust.toml`.
- `--dry-run` prints what would be written and writes nothing.
- No `--yes`: illegal on Decide commands.
- Exit 0 on success. 2 for bad input or content that does not load. 4 when the key is missing
  (`signing_key_missing`).
- It never prints key material. The private key stays in the existing `secrets/` store.

**Authoring flow** `[CONFIRM C12]`. Under G40 an unsigned store loads nothing. Options: (a) `init --posture` and
`policy init` sign what they write when a signing key exists, so a solo builder works at once; (b) the owner
always runs `policy sign`, and an unsigned store denies all until then; (c) (a) only for `single-signer`.

### 5.7 `policy verify`

```
agentgovern policy verify [--policy PATH] [--trust FILE] [--json]
```

- Runs §5.3 without loading the result into any engine.
- Prints the content digest, `required_signers`, and one line per signature: signer, key id, valid or the
  reason code it failed with.
- Result: `signed`, `single-signer`, `under-signed` or `unsigned`.
- Exit 0 for `signed` or `single-signer`. 4 for `unsigned` or `under-signed`. 6 for an invalid or untrusted
  signature.
- `--trust FILE` is a pin, as `TrustStore.load(..., pin=...)` already supports. It exists so a reviewer can
  verify against their own anchor.
- JSON document id `agentgovern.policy-verify.v1`. No schema file.

`check` and `explain` report the same state in one line (`signature: signed | single-signer | unsigned |
unchecked`). They do not gate on it. `policy verify` and the loader do.

### 5.8 What signed policy covers, and what it does not

**Covers in M4.** The policy-named files (`policy.toml`, `tools.toml`, `*.cedar`) as one unit.

**Unlocks** `[CONFIRM C14]`. The sources point to several things signing might unlock: `[gate] waive` (decide
§11.2, line 594); declaration and `tools.toml` risk lowering (D-84, `docs/prd/10-decisions.md:92`, reason code
`declaration_unsigned`); `[vocabulary.risk]` lowering. This doc does **not** say which of these 4.11 wires up.
Options: (a) the loader loads only signed policy and nothing else changes; (b) also gate waive and
declarations require a valid signature at their own sites. Choose before C starts. Option (a) is the minimum
that meets G40.

**Rosters, stop and trigger config.** Rosters are M6, stop and trigger config are 0.1.1. They have no
loaders in M4. 4.11 delivers a generic function so they can sign later:

```python
# decide/signing/verify.py
def verify_signed(kind: str, files: Mapping[str, bytes], *, store: Path, settings: Settings,
                  at: datetime) -> Verified: ...
```

`kind` becomes part of the signed subject (§5.2 uses `"policy"`). `Verified` holds the label, the digest and
the signer list, or raises with the reason code. The policy loader is its first caller. Nobody else calls it
in M4.

### 5.9 What a signature does not prove

State this in `docs/reference/` (§11) and in the `policy verify` output:

- A single key on the same OS user account as the agent does not stop an agent that can run
  `agentgovern policy sign`. `single-signer` is a record of who signed, not a barrier.
- Two signatures prove two keys signed these bytes. They do not prove two different people did, unless
  `[CONFIRM C10]` and `[CONFIRM C9]` are settled that way.
- A trust file that the agent can write can add a key. See C9.
- The signature does not cover the shipped gate or the schema (§5.2).

### 5.10 Test seams

- `verify_signed` takes the store path, settings and a fixed `at`, so tests need no real clock.
- A fixture helper creates two in-memory `Ed25519Signer` keys and a `TrustStore` built from entries, so
  tests never touch real key files.
- Cases, one test each, in §5.3 order: no sig file; wrong `format`; content mismatch; bad `alg`; unsafe
  `key_id`; duplicate `key_id`; key not found; key id does not match key; bad signature; untrusted key;
  revoked key; one signer when two are required; two distinct signers; the same signer twice; one signer when
  one is required.
- Loader tests: a bad signature keeps the previous snapshot; a bad signature on first load is deny-all; a
  signed malformed file is deny-all; a removed sig file is refused.
- Order test: a fake file reader proves no policy file is parsed before step 8 succeeds.

## 6. Permitted alternatives (4.14)

### 6.1 Meaning

When a call is denied (or asked), the decision can list other actions the same policy **would allow**.
`Decision.permitted_alternatives` is `list[str]` of pair ids (`domain.verb`), empty by default. PRD 14
section 3 says each is "evaluated true before return": an alternative is listed only if re-evaluating it
returns `allow`. The Decision's own outcome is never changed by this step.

### 6.2 Where candidates come from

`[CONFIRM C15]`. The sources do not name the candidate set. Options:

- (a) **Computed**: other verbs in the same domain with equal or lower risk than the denied pair, from the
  vocabulary (14 domains, 84 pairs).
- (b) **Curated**: a table in `src/agentgovern/decide/data/alternatives.toml`, mapping a denied pair to a list
  of pairs, written by hand and reviewed.
- (c) **Both**: curated first, computed to fill in.

Related open choices in C15: whether alternatives are offered for `deny` only or for `deny` and `ask`; and the
exact wording of the agent text (§6.5). DE-51 (curated agent-facing text) is a 0.2.0 item
(`docs/prd/09-roadmap.md:426`), so 4.14 delivers the minimum: one template.

### 6.3 Interface

```python
# decide/alternatives.py
MAX_TRIED = 8      # proposed
MAX_RETURNED = 3   # proposed

def permitted_alternatives(
    action: Action, evaluation: Evaluation, evaluate: Callable[[Action], Decision]
) -> list[str]: ...
```

Behaviour:

- Runs only when the winner's `RuleKind` is `OWNER`, `GATE` or `DEFAULT`. Never for `FAILURE` or `UNKNOWN`:
  when the engine itself failed, no alternative can be trusted.
- Takes candidate pairs from §6.2, up to `MAX_TRIED`, in a fixed order.
- For each, builds the same action with the pair replaced and runs the **full** decision through `evaluate`
  (both phases, owner policy and gate). Evaluating only the owner phase would list pairs the gate then asks
  about. The request builder's `request(action, ctx, pair, state, snapshot)` takes a `pair`, and the engine
  builds one Cedar request per distinct pair, so the pair is the unit.
- Keeps a pair only if the decision is `allow`. Returns at most `MAX_RETURNED`, in candidate order.
- **Best effort, never changes the outcome.** Any exception, or running over its sub-budget, returns `[]`. The
  evaluation timeout already in the engine (`evaluation_timeout`) is not extended by this step. The sub-budget
  value is proposed at one quarter of it; D confirms against `engine.py` before fixing it.
- Called from `Engine._evaluate`, right after `_evaluation(...)` returns (lead decision, 2026-12-10: F did not
  add this hook, so ticket 4.14 adds it, in `engine.py` `_evaluate` only). It runs after `shape()`, so it can
  only fill `permitted_alternatives` (`decision.model_copy(update=...)`), and only for an `Outcome.DENY`
  decision. The `evaluate` it is given is `Engine._evaluate(..., enrich=False).decision`, so a candidate is
  never enriched in turn.
- `action` is the original call. A candidate action is that call with `domain` and `verb` replaced by the
  candidate pair **and `resource.attributes["segments"]` removed**, so the engine decides exactly one pair
  and a leftover shell segment cannot deny the candidate.

### 6.4 `Decision` impact

- `permitted_alternatives: list[str]` already exists. No schema change.
- It holds pair ids only. No rule ids and no argument text.
- Shadow calls also get alternatives (the real outcome is a deny).

### 6.5 Agent-facing text

`Refusal.alternatives` already exists (`decide/refusal.py:160-161`) and is copied from
`permitted_alternatives` at line 201. `render_text` (line 205) does not render it yet. D adds one template to
`TEMPLATES` (line 68), proposed wording:

```
Allowed instead: <description> (<domain.verb>); <description> (<domain.verb>).
```

- `<description>` is `Vocabulary.verb_description`, curated text per pair, for example `db.query`: "Read
  rows with a SELECT or equivalent."
- The line is added only when the list is non-empty.
- The text contains no rule id, no policy detail and no argument text. A refusal goes to the agent, and the
  agent must not learn how the policy is written.

Final wording is `[CONFIRM C15]`.

### 6.6 Fail-closed and test seams

- Fail closed here means fail to empty: an error never produces an alternative, never changes the outcome.
- `permitted_alternatives` takes `evaluate` as a parameter, so tests pass a fake that allows exactly some pairs.
- Cases: none allowed gives `[]`; more than `MAX_RETURNED` allowed gives three; the evaluator raises gives `[]`;
  a `FAILURE` winner gives `[]` and the evaluator is never called; an alternative that the gate asks about is
  not listed; ordering is stable.
- `tests/decide/test_refusal.py` is extended for the new template.

## 7. Failure behaviour in one place

| Control | On failure | Outcome changes? |
|---|---|---|
| Explain | Exit 4, nothing recorded | No |
| Flip search | `change.kind` falls back to `policy` or `operator` | No |
| Shadow let-through | A missed site keeps enforcing | Only toward block |
| `audit query` | Exit 4 on an unreadable segment; never a partial result shown as complete | No |
| Signature check | Last good stays; no last good gives deny-all | Toward deny |
| Alternatives | Empty list | No |

## 8. Events, schemas and reason codes

### 8.1 Events

Rule: a schema committed on `origin/feat-v0.1.0` is shipped and never edited. A change is a new `vN+1` file
and a changelog. `policy-loaded.v1`, `policy-load-failed.v1` and `policy-changed.v1` are shipped.

| Event | Status | Fields | Written when |
|---|---|---|---|
| `agentgovern.policy-loaded.v1` | shipped, unchanged | `shadow_requested` keeps its name | Every successful load |
| `agentgovern.policy-changed.v1` | shipped, unchanged | `reviewed` is `true` and `review` is `"signed"` or `"single-signer"` for a signed load. `review` is a free string, so no schema change | A load that changes the policy |
| `agentgovern.policy-verified.v1` | new | `{policy{version, hash}, content, label, required_signers, signers[{signer, key_id}]}` | Beside `policy-loaded`, for a signed load |
| `agentgovern.policy-refused.v1` | new | `{root_kind, attempted{version, hash}, in_force{version, hash} or null, required_signers, errors[LoadError]}` | A signature failure (§5.5) |
| `decision.evaluated.v1` | shipped, unchanged | Carries `Decision.shadow` | A shadow deny or ask (§4.4) |

New events are declared in `record/events/definitions_decide.py` (an `EVENTS` tuple). `make generate` writes
`schemas/*.json` and `docs/reference/events.md`. Each new schema needs `schemas/CHANGELOG.<type>.md`. F does
this once.

`PolicyRef` has no field for the single-signer label (`[CONFIRM C11]`). Until that is settled the label is in
`policy-verified.v1` only.

### 8.2 Reason codes

| Code | Exit | Status | Meaning |
|---|---|---|---|
| `policy_unsigned` | 4 | exists | No signature file |
| `signing_key_missing` | 4 | exists | A key named by a signature or by `--key` cannot be found |
| `trust_untrusted_key` | 6 | exists | The key is not trusted for the `policy` purpose |
| `policy_invalid` | 2 | exists | The file is not valid (format, parse) |
| `policy_unavailable` | 4 | exists | The runtime deny-all code, unchanged |
| `policy_under_signed` | 4 | new | Fewer distinct trusted signers than required |
| `policy_signature_invalid` | 6 | new | A signature does not verify, or the content digest does not match |
| `command_not_available` | 2 | exists | Used by F's stubs until a module is built |

`bad_signature` (exit 6) already exists with a summary that mentions approval. It is not reused for policy,
to keep its meaning. `[CONFIRM C8]` interacts: if the `policy` purpose is not added, `trust_untrusted_key`
cannot say which purpose.

No new shadow or explain reason code is needed: the outcome keeps the real reason code.

`docs/reference/reason-codes.md` is generated from `errors.py`. F edits `errors.py`, then regenerates.

## 9. Security notes

- **Shadow weakens enforcement on purpose.** It must never be on by accident. The check at load prints a note
  when `shadow = true` (`check.py:236-238`). B keeps it and adds the record count line if cheap.
- **Shadow plus a missed site** is safe: it blocks, not allows.
- **A single signer is not a barrier** (§5.9). The doc a user reads must say so.
- **The trust anchor must not be agent-writable.** Repo `trust.toml` is. See C9.
- **Verification happens before parse** (§5.3), so a hostile file is never fed to the Cedar parser unsigned.
- **No key material** is printed, logged or written by `sign`, `verify` or `explain`. `--new-key` prints the
  public part only.
- **`audit query` output may hold sensitive arguments** that the ledger already holds. It prints no more than
  the ledger record's own redacted fields, and does not print argument bodies.
- **Alternatives leak policy shape** if they name rules. They name pair ids and curated text only.

## 10. Testing

Each ticket carries its own tests (WBS 4.T). The standard exit criteria in
`docs/wbs/v0.1.0/wbs-v0.1.0-index.md:7-30` apply: design doc first, tests, coverage of at least 95 percent,
lint, review, docs, commit and push, WBS update.

M4 exit criteria that the four controls must satisfy (`wbs-v0.1.0-part3-controls-supplychain.md`):

| Exit criterion | Test |
|---|---|
| Actionability for every deny (G5) | §3.6 |
| Shadow flips to enforce with no code change | §4.7, reload test |
| Every record made in shadow is marked as shadow; the would-have-blocked report lists every action that would have asked or been denied | §4.4, §4.5 tests |
| Unsigned policy never loads (G40) | §5.10 |

Per the project rule on subagents, each implementer runs its own tests, lint and type checks only. The lead
runs the full suite and coverage once after merge. This doc does not run them.

## 11. Docs to update when built

Not done by 4.D0. For the implementers and the 4.D ticket:

- `docs/reference/reason-codes.md` and `docs/reference/events.md` (generated).
- `docs/reference/keys-and-trust.md`: the `policy` purpose and the §5.9 limits.
- The CLI reference page, if one exists by then (not checked): `explain`, `audit query`, `policy sign`, `policy verify`.
- `docs/reference/configuration.md`: `[policy.signing] required_signers`, the manifest `shadow` key.
- `docs/reference/refusals.md`: the alternatives line.
- `docs/design/decide.md` section 19 ("Seams for 0.1.0-M4"): point to this doc. 4.D0 does not make that link.

## 12. Questions that were open `[CONFIRM]` (all settled; see "Owner decisions" at the top)

| # | Question | Options | This doc writes |
|---|---|---|---|
| C1 | Whose change is `suggested_change`? | action-side; policy-side; action first then policy | action first (marked proposed) |
| C2 | When is `suggested_change` computed? | every non-allow decision; only in `explain` | undecided |
| C3 | Which outcomes may a shadow policy let through? | owner and default only; plus `unknown_action`; plus gate asks and `gate.self_protect`; plus failures | owner and default deny and ask; failures never; the rest open |
| C4 | Relation of manifest `shadow` to `[capture] enforce` | separate; record mode becomes shadow; manifest wins | undecided |
| C5 | `authorization.source` for a call run only by shadow | `unknown`; new `shadow` source; `not-required` | undecided |
| C6 | Command surface for the would-have-blocked and calibration reports | register `audit query`; extend an Investigate command; both; calibration under `report calibration` (J13) | `audit query` (named by the WBS) |
| C7 | Calibration labels and rate formulas | owner file; later approval result (M6); none | owner file, formulas in §4.6 |
| C8 | A `policy` key purpose | add to `PURPOSES`; reuse one | add |
| C9 | Trust anchor for reviewer keys and where `required_signers` lives (M0-CR-13) | user overlay or pin only; also repo `trust.toml`; project layer may only raise | one boolean, either answer is a one-line change |
| C10 | "Distinct reviewers" and the time a signature is judged at | signer name or key id; load time or `signed_at` | signer name; load time |
| C11 | Production postures, and how the single-signer label is carried | all presets or strictest only or owner; event only, `decision.v2`, or in `posture` | event only for now |
| C12 | Authoring flow under G40 | init signs; owner always signs; init signs only single-signer | undecided |
| C13 | Last good across restarts | in memory with deny-all after a restart; persisted verified copy | in memory |
| C14 | What signed policy unlocks in M4 | loading only; plus gate waive and declarations | undecided |
| C15 | Alternatives candidates, scope and text | computed; curated; both; deny only or deny and ask; wording | undecided |
