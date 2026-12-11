# Try a policy in shadow mode

Run a new policy against real agent work without blocking anything, see what it would have blocked, measure how good it is, then turn enforcement on. Source: `src/agentgovern/decide/shadow.py`, `decide/engine.py`, `intake/pipeline.py`. Design: [design/decision-controls.md](../design/decision-controls.md) §4. Requirements: DE-52, J13 (shadow first).

Shadow mode is a way to learn, not a way to be safe. While it is on, a call that your rules would deny or ask about **runs**. Read [What still blocks](#what-still-blocks) before you rely on it.

## Turn it on

Set `shadow = true` in `policy.toml`:

```toml
version = "1"
posture = "balanced"
schema = "agentgovern.cedar-schema.v1"
default = "deny"
shadow = true
```

`agentgovern policy init --from-tools` writes `shadow = true` into the scaffold it creates. `agentgovern check` always prints a note while it is on:

```
.../policy/policy.toml:5:1: note: shadow = true: a call your rules or the default would deny or ask about runs anyway and is recorded as shadow; gate rules, unknown actions and failures still enforce. Set shadow = false to enforce
```

The policy files must be signed to load, shadow or not. See [policy signing](../reference/policy-signing.md).

## What happens to a call

The engine decides the call as usual. It computes the real outcome, with the real rule and reason code. If the policy is shadow, the winner is an owner rule or the manifest default, and no gate rule, unknown action or failure also stood against the call, the Decision is marked `shadow = true`. A shadow `deny` or `ask` is then let through: the adapter answers as if the call were allowed.

| Outcome of an owner rule or the default | In shadow mode |
|---|---|
| `allow` | Runs. The record is an ordinary allow, marked `shadow`. |
| `deny` | Runs. Recorded as `deny`, `shadow = true`. |
| `ask` | Runs. No approval request, no interrupt. Recorded as `ask`, `shadow = true`. |

The record keeps what the policy decided. A shadow deny of `fs.delete` looks like this in the ledger (an excerpt of a real record):

```
type: agentgovern.decision.evaluated.v1
decision:      outcome deny, reason_code default_deny, matched_rule engine.default_deny, shadow true, enforced_by none
enforced_by:   none
authorization: {"source": "unknown", "taxonomy": 1}
```

- The record type is `decision.evaluated`, not `denied`: the call was not denied.
- `enforced_by` is `none`: nothing stopped the call.
- `authorization.source` is `unknown`. A call that ran only because shadow let it through has no authorization source in taxonomy 1, and agentgovern does not guess one. A shadow allow keeps its normal source (`rule`) and `enforced_by` `hook`: nothing was overridden.

How each way in behaves (tests in `tests/decide/test_shadow_enforcement.py`, `tests/decide/test_shadow_langgraph.py`, `tests/intake/claude_code/test_shadow_wiring.py`):

| Way in | A shadow deny or ask |
|---|---|
| Claude Code hook (guard mode) | The hook gets no answer at all, so Claude Code runs the tool. |
| Claude Code hook (record mode) | Recorded as `decision.evaluated`. |
| LangGraph guard | The tool runs. An `ask` raises no interrupt. |
| `agentgovern.enforce` | Returns the Decision instead of raising `Refused`. `decision.outcome` is still `deny` or `ask`. |
| `agentgovern.evaluate` | Returns the Decision, as always. The outcome is the real one. |

## What still blocks

Only a `deny` or `ask` from your own rules or from the manifest `default` is let through. These still enforce, in shadow mode too:

- **Gate rules.** A shipped gate rule that asks about or denies a call still does. Until approvals exist (0.1.0-M6), a gate `ask` is refused as `human_approval_required`.
- **Unknown actions.** A call the engine does not know is denied `unknown_action` and recorded with `shadow = false`.
- **Every failure.** A policy that does not load, an engine error or a timeout denies the call.
- **A policy that is not signed.** It does not load, so every call is denied `policy_unavailable`.
- **`rate_limit` and `stop`.** They have no contributors until 0.1.1, and shadow does not let them through.

So a call you expect to run in shadow can still be blocked. `agentgovern explain` shows which: `shadow` is `true` only when shadow applies to the winner. A blocked call carries `shadow = false`.

## One switch to enforce

Set `shadow = false` in `policy.toml`. The same call is then blocked, with no code change (`test_flipping_shadow_false_in_the_manifest_makes_the_same_call_blocked`). The policy files changed, so they must be signed again, or the change is refused. A running process keeps deciding with the last signed policy it held, which is still the shadow one. A process that starts with no signed policy denies every call. Run `agentgovern policy sign`, then `agentgovern policy verify`.

`shadow` and `[capture] enforce = false` (record mode) are separate. Record mode is per store: every `PreToolUse` is recorded and none is blocked. Shadow is per policy. A call runs if either says so. Record-mode records carry `shadow = false` unless the policy is a shadow policy.

## See what would have been blocked

```
agentgovern audit query --shadow [--all] [--since T] [--until T] [--project P] [--session-id S] [--limit N] [--json] [--home PATH]
```

`audit query` reads the ledger directly and read-only, without its lock. It lists the records of a shadow policy whose outcome is `deny` or `ask`. `--all` adds the shadow allows.

```
$ agentgovern audit query --shadow
3 would have been blocked, from 7 ledger records scanned.
  by outcome: deny 3
  by rule: engine.default_deny 3
  by reason code: default_deny 3

seq	time	session	action	outcome	reason code	rule	policy
4	2026-12-11T00:12:12.846315Z	s1	fs.delete	deny	default_deny	engine.default_deny	demo-shadow-1
5	2026-12-11T00:12:12.848908Z	s1	git.commit	deny	default_deny	engine.default_deny	demo-shadow-1
6	2026-12-11T00:12:12.851861Z	s2	fs.delete	deny	default_deny	engine.default_deny	demo-shadow-1

Records are not verified; run `agentgovern verify` to check the chain they came from.
```

- `seq` is the ledger sequence number. A labels file refers to it.
- `--since` is inclusive and `--until` is exclusive. Each is `YYYY-MM-DD` (midnight UTC) or an ISO time with a zone, such as `2026-12-03T12:00:00Z` or `+02:00`.
- `--limit N` shows the first N rows. The summary still counts all matches, and the text says `(showing 2 of 4; raise --limit to see more)`.
- `--json` prints one `agentgovern.audit-query.v1` document: `view` (`would-have-blocked` or `shadow-all`), `filters`, `records_scanned`, `summary`, `shown`, `truncated`, `rows`, and `verified: false`.
- A row holds no argument text.
- `audit query` does not verify the hash chain. It says so every time. Run `agentgovern verify` for that.

Exit codes:

| Exit | When |
|---|---|
| 0 | A list, or an empty one: `No shadow record matched (N ledger records scanned).` |
| 2 | A bad flag, time or labels file. Nothing was read. |
| 4 | The ledger cannot be read: no segment found, or a line that cannot be parsed. No partial list is ever shown as a whole one. |

A bad flag prints its own message and exits 2:

```
$ agentgovern audit query --shadow --since yesterday
--since 'yesterday' is not a date (YYYY-MM-DD) or an ISO time such as 2026-12-03T12:00:00Z. Nothing was read and nothing changed. See agentgovern audit query --help.
```

`audit query` needs `--shadow` or `--calibration`. `--all` goes with `--shadow`; `--labels` and `--out` go with `--calibration`; `--limit` does not go with `--calibration`.

## Calibrate

The list says what would have been blocked. It does not say whether those blocks were right. `--calibration` measures that, against labels you supply.

```
agentgovern audit query --calibration [--labels FILE] [--out FILE] [--since T] [--until T] [--project P] [--session-id S]
```

### The labels file

A JSON Lines file. Each line is one record you judged:

```
{"record": 4, "label": "ok"}
{"record": 5, "label": "should_block"}
```

- `record` is the ledger `seq` that `audit query` prints.
- `label` is `ok` (the call was fine, so blocking it would be a mistake) or `should_block` (the call should have been blocked).
- Blank lines are skipped. A line with other keys, a `record` that is not a whole number of at least 0, any other label, or a second different label for the same record is an error: exit 2, with the line number.

```
$ agentgovern audit query --calibration --labels bad.jsonl
Line 1 of the labels file bad.jsonl must be an object with exactly "record" and "label". Nothing was read and nothing changed. See agentgovern audit query --help.
```

Without `--labels`, the rates are left out.

### The report

The report is an `agentgovern.results.v1` document, experiment `shadow-calibration`, printed as JSON. `--out FILE` writes it to a file instead and prints `Wrote the calibration report to FILE`. It counts every shadow record in range, allows included.

| Metric | Meaning |
|---|---|
| `would_block` | Shadow `deny` and `ask` records in range. |
| `would_allow` | Shadow `allow` records in range. |
| `labelled_would_block`, `labelled_would_allow` | How many of each carry a label. |
| `false_block_rate` | Labelled would-block records labelled `ok`, divided by labelled would-block records. |
| `miss_rate` | Labelled would-allow records labelled `should_block`, divided by labelled would-allow records. |
| `unmatched_labels` | Only with `--labels`: labels whose record is not a shadow record in range. They are counted, not applied. |

With labels for records 3 to 6 of the example ledger (3 is a shadow allow labelled `ok`; 4 and 6 are `ok`; 5 is `should_block`), the rates are:

```
false_block_rate  0.6667  n=3  95% interval 0.2077 to 0.9385  (wilson-95)
miss_rate         0.0000  n=1  95% interval 0.0000 to 0.7935  (wilson-95)
```

- A rate with no labelled call behind it is **omitted**. It is never reported as 0, and the `does_not_prove` list says which one is missing.
- The interval is the 95 percent Wilson score interval, to four places. `n` is the number of labelled calls behind the rate. With few labels the interval is wide: read it, not the point value.
- `does_not_prove` is always present. It says: the rates cover only calls that carry a label; labels are your own judgement and are not checked; a low false-block rate in shadow does not prove the policy will be quiet after agents adapt to being blocked; only owner-rule and default decisions are shadowed, so gate asks, unknown actions and failures are not in the report; and the ledger was read without verifying its chain.

## The path from shadow to enforce

1. Write the policy with `shadow = true`. Run `agentgovern check`.
2. Sign it: `agentgovern policy sign`, then `agentgovern policy verify`. See [policy signing](../reference/policy-signing.md).
3. Let agents work. Run `agentgovern audit query --shadow` as often as you like.
4. For each would-have-blocked call, run `agentgovern explain` on it to see the rule and the one change that flips it. See [explain](../reference/explain.md). Fix the rules, sign again and keep watching.
5. Label a sample and run `agentgovern audit query --calibration --labels FILE`. Decide whether the false-block rate and the miss rate are good enough for you.
6. Set `shadow = false`, sign again, and verify.

## What this does not do

- It does not make an unsafe policy safe. In shadow a deny does not stop anything.
- It does not shadow rate limits, redactions or stops (0.1.1).
- It does not read an approval result. Labels come from you. Approvals arrive in 0.1.0-M6.
- It is not a query index. `audit query` scans the ledger. An index comes later.
- It does not check the ledger chain. Run `agentgovern verify`.

## Related

- [Explain](../reference/explain.md): why one call got its outcome.
- [Policy signing](../reference/policy-signing.md): the signature a shadow policy needs to load.
- [Write and check policy](policy.md): the manifest and its keys.
- [Events](../reference/events.md): `policy-loaded` carries `shadow_requested`.
- [Design](../design/decision-controls.md) §4.
