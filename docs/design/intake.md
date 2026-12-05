# Design — Intake: hooks, daemon, SDK & adapters (0.1.0-M2)

> **Status:** reviewed 2026-12-03 (WBS item 2.D0, issue #227). The owner accepted every recommendation in [§24](#24-open-questions-decide) as the decision, and decided Q24 (no live Claude Code run; one local capture for the corpus). Where the body says **[DECIDE Qn]** or "Recommended", read it as decided. M2 code may start.
>
> **BLUF:** every input becomes one Action with one RunContext, and is redacted before anything is written. A Claude Code hook is a small stdlib-only client. It sends one frame to the daemon and prints the answer the daemon returns. In guard mode it waits up to 100 ms and denies if there is no answer. In record mode it sends and returns at once, and never answers. A frame the daemon cannot take goes to an owner-only spool. That spool is drained in order with the original timestamps. Each harness event is either **guardable** or **record-only** (§6). A decision on a record-only event is still made and recorded, with `enforced_by: none`. No record shows a decision as enforced when it was not (G31). Builders get `@agentgovern.tool`, `govern_tools`, the action and context builders, and a governed LangGraph `ToolNode`. None of these needs a daemon (`import agentgovern` decides in process). Every adapter declares a versioned contract. It must pass one conformance runner against a scrubbed golden corpus before the compatibility table can list it. The table is generated and never hand-edited.
>
> This doc refines [PRD 05](../prd/05-features.md) §1.1–1.3, §1.8 and §9 (BX-1, BX-2, BX-6, BX-11), [PRD 15](../prd/15-interface-contracts.md) §1, §3–§5 and [PRD 22](../prd/22-evidence-completeness.md) §2–§4, and does not contradict them. Where a PRD leaves a choice open, it is marked **[DECIDE Qn]** and listed in §24 with a recommendation. **[CONFIRM]** marks a fact that a captured payload must prove before code relies on it. [Base](base.md) (M0) and [ledger](ledger.md) (M1) are the baseline. What they built is reused here, never copied (I10).

## 1. Scope

| In M2 | Not in M2 |
|---|---|
| Normalizer, tool-name normalization, shell dispatcher, MCP names (2.1) | Cedar engine, posture presets, human-gate defaults (M3; see §7.4) |
| Producer and record limits (2.2) | Approval lifecycle, card and channels (M6); `ask` resolves through M6 |
| Daemon intake path, socket phases `pre`/`post`/`event` (2.3) | Socket phase `ask` (M6) |
| Hook spool (2.4), hook errors (2.8) | MCP proxy (0.1.1), credentials (0.1.1), stop (0.1.1) |
| Claude Code adapter in guard and record modes (2.5) | Codex CLI (0.2.0, D-61). Issue #227 still names it under edge cases and testing; this is out of scope |
| Guard vs record per event, `enforced_by`, hook latency budget (2.7) | Output scrubbing for `redact` (enforce stage) |
| Session and subagent records (2.9), usage extraction (2.10), sampling (2.14) | `agentgovern coverage` reconciliation (PRD 22 §3, after 0.1.0) |
| Python library 0.1.0 part (2.11), library mode (2.25) | `agentgovern.stop` (0.1.1, IN-30); see Q13 |
| Tool declarations (2.22), builders (2.23) | `policy init --from-tools` (BX-3, M3) |
| LangGraph adapter and governed ToolNode (2.12, 2.24) | LangChain `create_agent` middleware (BX-5, 0.1.1) |
| Adapter contract and registry (2.15), conformance runner (2.16), golden corpus (2.17) | OTel span export (M11); M2 "spans" are ledger step records |
| Compatibility table generator (2.19), live legs (2.20), `doctor` intake checks (2.21) | The approve leg of the live run (M6) |

The WBS has no items 2.6, 2.13 or 2.18. This doc does not invent them.

### 1.1 Where each 2.D0 topic is answered

| Topic in the 2.D0 "What" | Section |
|---|---|
| Hook names as checked (D-85) | §3 |
| Adapter contract | §17 |
| Guard vs record mode per event, hook latency budget | §6 |
| Daemon intake path | §7 |
| Spool format | §8 |
| Session and subagent model | §10 |
| Library API and lazy loading | §13 |
| Tool declaration vocabulary | §14 |
| Action and context builders | §15 |
| LangGraph ToolNode | §16 |
| Conformance runner, golden corpus layout | §18, §19 |
| Compatibility-table generator | §20 |

## 2. Module layout

PRD 02 §2 puts harness hooks, SDK and framework adapters under `intake/`. M0 left `intake/` unbuilt (base §2). **Proposed:**

```
src/agentgovern/
  action.py              + normalize_tool_name(); the normalizer entry (2.1). One Action, no copy
  intake/
    __init__.py          docstring only (no eager imports, base §2.2)
    contract.py          HookAdapter / FrameworkAdapter protocols, AdapterManifest, capability names (2.15)
    registry.py          entry-point loading and validation; unknown adapter = config error (2.15)
    dispatcher.py        shell string -> canonical domain.verb (2.1, IN-3)
    mcp.py               mcp__<server>__<tool> parsing; MCP tools/call -> Action (IN-5)
    limits.py            producer check and IN-7 limits with truncation markers (2.2)
    pipeline.py          normalize -> redact -> limits -> decide -> record; shared by daemon and library (2.3)
    sessions.py          run, session and subagent map, persisted through registry.py (2.9)
    sampling.py          sampling rule (2.14)
    usage.py             transcript allow-list reader (2.10)
    spool.py             hook spool write and drain (2.4)
    hookclient.py        the hook process: stdlib only, no pydantic (§5)
    claude_code/
      adapter.py         raw hook JSON -> Inbound; Decision -> harness-native answer (2.5)
      events.py          per-event capability table (§6.1), the data behind G31
      tools.toml         Claude Code tool name -> canonical domain.verb (data, golden-tested)
      install.py         init planner registered in install.HARNESS_PLANNERS (§9.3)
    langgraph/
      adapter.py         wrap_tool_call / awrap_tool_call, interrupt mapping (2.12)
      toolnode.py        GovernedToolNode (2.24)
  decide/
    __init__.py
    engine.py            Decider protocol and the M2 placeholder (§7.4); Cedar replaces it in M3
  sdk.py                 evaluate, ask, trace_agent, span helpers (2.11)
  tool.py                @tool, govern_tools, ToolDeclaration (2.22)
  builders.py            action_from_tool_call, context_from_config, context (2.23)
  langgraph.py           public shim: imports intake/langgraph, or fails with the install hint (2.25)
  record/events/definitions_intake.py    the new event types (§21)
  testing/conformance/   runner + pytest plugin (2.16)
scripts/gen_compat.py    compatibility table generator (2.19)
scripts/capture_harness.py   capture and scrub real payloads into the corpus (2.17)
tests/fixtures/harness/  golden corpus (§19)
```

What it reuses, and must not duplicate: `action.Action.build`, `action.skeleton`, `action.load_vocabulary`; `context.RunContext`, `new_ulid`; `decision.Decision`, `EnforcedBy`, `RecordPhase`; `redact.DEFAULT`; `canonical.canonical_bytes`, `digest`; `record.ledger.dedup.Intake`, `keyed_digest`, `local_key`; `record.events.phase.phase_fields`; `record.rejects`; `registry.AgentRegistry`; `service.socket` framing; `install.HARNESS_PLANNERS`; `doctor` check registry; `errors` reason-code registry.

## 3. Hook and API names, as checked (D-85)

D-85 checked the names on 2026-11-30. They were checked again on **2026-12-03**, before this work started:

- **Claude Code hooks reference** (`code.claude.com/docs/en/hooks`): all 14 events D-85 lists are still documented: `PreToolUse`, `PostToolUse`, `PostToolUseFailure`, `PermissionRequest`, `PermissionDenied`, `UserPromptSubmit`, `SessionStart`, `SessionEnd`, `SubagentStart`, `SubagentStop`, `PreCompact`, `PostCompact`, `Notification`, `Stop`. The reference now also lists events 0.1.0 does not use (`PostToolBatch`, `StopFailure`, `TaskCreated`, `ConfigChange`, `CwdChanged`, `FileChanged`, worktree, model-switch, elicitation and others). The adapter declares these as known gaps (§17).
- Facts this design relies on, from that reference:
  - common input fields: `session_id`, `transcript_path`, `cwd`, `permission_mode`, `hook_event_name`, plus `agent_id` and `agent_type` inside a subagent;
  - `PreToolUse` input has `tool_name`, `tool_input`, `tool_use_id`, and `mcp_server {name, source}` for MCP tools;
  - the `PreToolUse` answer is `hookSpecificOutput.permissionDecision`: `allow`, `deny`, `ask` or `defer`, plus `permissionDecisionReason`;
  - `"allow"` **skips the permission prompt**;
  - exit 2 blocks `PreToolUse`;
  - `PermissionRequest` ignores exit 2 and answers through `decision.behavior`;
  - a hook that fails or times out does **not** block unless the hook sets `"onFailure": "block"` (Claude Code ≥ 2.1.295);
  - `async: true` hooks run in the background, never answer, and are killed at `-p` teardown;
  - `SessionStart.source` is `startup | resume | clear | compact | fork`;
  - `SessionEnd.reason` is `clear | resume | logout | prompt_input_exit | other`, and SessionEnd hooks get 1.5 s by default;
  - `allowManagedHooksOnly` in managed settings blocks user, project and local hooks;
  - managed settings files live in `/Library/Application Support/ClaudeCode/` (macOS) and `/etc/claude-code/` (Linux).
- **LangGraph:**
  - latest is **1.2.25** (D-85 recorded 1.2.24), with `langgraph-prebuilt` 1.1.3 unchanged;
  - `interrupt(value, *, response_schema=None)` now takes an optional `response_schema`;
  - `Command(resume=…)` is unchanged;
  - `ToolNode(..., wrap_tool_call=, awrap_tool_call=)` passes a `ToolCallRequest {tool_call, tool, state, runtime}` and an `execute` callable;
  - `GraphBubbleUp` (interrupts) always propagates out of the wrapper;
  - any other wrapper exception becomes a `ToolMessage` only if `handle_tool_errors` covers it, and is raised otherwise;
  - `thread_id` and `checkpoint_ns` are config keys, and `checkpoint_ns` is `""` for the root graph with `|` between levels.

PRD 10 D-85 gets a one-line addition with the 2026-12-03 re-check (lands with 2.D).

## 4. Normalizer (2.1, IN-1 to IN-5)

One entry, `action.normalize(raw: Inbound) -> Action`. It is used by every adapter, the daemon and the library, so there is one place where "what is this action" is decided (IN-1).

1. **Tool name.** `normalize_tool_name(name)` = `skeleton(name)` (NFKC, casefold, collapse whitespace, the TR39 subset from M0). The raw name is kept in `resource.attributes.raw_tool`. Lookups use the skeleton only, so `Bаsh` (Cyrillic а) and `BASH ` match `bash`.
2. **Harness table.** Each adapter ships a data table that maps a skeleton name to a canonical `domain.verb` (Claude Code: `claude_code/tools.toml`, covering every built-in tool listed in the hooks reference). Two keys that fold to the same skeleton name are an error when the table loads (no "last one wins"). Tools that set up a later run of their own (`CronCreate`, `ScheduleWakeup`, `RemoteTrigger`) are `tool.external_send` (decided 2026-12-04). A name not in the table and not MCP is `unknown.unknown`, which decide denies (IN-2). Since guard mode would deny an unmapped built-in, the table is golden-tested: every tool name in the corpus must map.
3. **Shell dispatcher (IN-3).** `dispatcher.parse(command: str)` tokenizes with `shlex` in POSIX mode and never executes or expands anything. It splits on `;`, `&&`, `||`, `|`, `&`, newlines, subshell parentheses, `$( )` and backticks into segments. Each segment's command word (after `sudo`, `env X=…`, `command`, `nice` and similar wrappers are peeled) and flags map through rules in data (`git push --force|-f` → `git.force_push`, `curl`/`wget` → `http.get|post`, …). `rm` with `-r`, `-R`, `-f`, `--recursive` or `--force` (alone or in a cluster such as `-rf`) → `shell.exec_destructive` (critical, decided 2026-12-04); a plain `rm file` stays `fs.delete`. The Action takes the **highest-risk** segment. Every segment's pair is listed in `resource.attributes.segments`. If tokenizing fails, or a segment has a command word built at run time (`$x`, `eval`, `sh -c "<string>"` is parsed one level deep, then deeper nesting is refused), the result is `unknown.unknown`. Nothing is guessed (R-2).

    Decided 2026-12-04 (2.CR M2-CR-NORM-10 to 20):

    - **Heredocs are read.** `<<TAG`, `<<'TAG'`, `<<"TAG"`, `<<\TAG` and `<<-TAG` bodies are skipped when the parser looks for the closing `)` of a `$( )` and when it splits segments, so `git commit -m "$(cat <<'EOF' ... it's ... EOF )"` classifies as a git commit (the segments are `fs.read` and `git.commit`). The body of a quoted heredoc is text. The body of an unquoted one still has its `$( )` and backticks parsed. If a shell word is on the same line (`bash <<EOF`, `cat <<EOF | sh`), the body is parsed as commands, so it cannot lower the risk. A heredoc with no terminator line is refused. `<<<` (a here-string) and the shift in `$((1 << 2))` are not heredocs. How the delimiter word is read is below (3.CR).
    - **An expansion in a flag-sensitive command is `unknown.unknown`.** When an argument is built at run time (`$x`, `${x}`, `$(..)`, a backtick, `{a,b}`) and a rule for that command reads flags, the result is `unknown.unknown` if the expanded text could hold a flag that raises the pair. So `git push origin "$BRANCH"` and `curl "$URL"` are refused. A commit message built by `$(cat msg)` is not, because no `git commit` rule reads a flag. This is kept on purpose: an ordinary command is refused rather than a flag guessed.
    - **`git -c KEY=VAL` and `--config-env`** with a key outside `user.name`, `user.email`, `color.*`, `core.quotepath`, `init.defaultBranch` and `advice.*` map to `shell.exec` (or the subcommand's pair when that is higher), because most keys run a command (`core.fsmonitor`, `core.sshCommand`, `alias.x=!cmd`). A prefix assignment of `GIT_SSH_COMMAND`, `GIT_SSH`, `GIT_EXTERNAL_DIFF`, `GIT_PAGER`, `PAGER`, `EDITOR`, `VISUAL`, `GIT_EDITOR`, `LD_PRELOAD`, `LD_LIBRARY_PATH`, `DYLD_*`, `PATH`, `BASH_ENV`, `ENV`, `PROMPT_COMMAND`, `GIT_CONFIG*` or `GIT_EXEC_PATH` (also `env NAME=x cmd`) does the same. The lists are in `data/dispatcher.toml`.
    - **Work that is thrown away or sent out.** `git checkout .`, `git checkout -- <path>`, `git restore <path>` (without `--staged`; with `--worktree` too), `git branch -D` or `--delete --force`, `git stash drop` and `git stash clear` → `git.reset_hard`. `cp -f` stays `fs.copy`. `scp` and `rsync` whose last argument is remote (`host:path`, `user@host:path`, `host::module`, a `scheme://` URL) → `http.upload`. `uniq IN OUT` and `xxd -r IN OUT` → `fs.write`. `hostname NAME` and `history -c` or `-w` → `shell.exec`.
    - **Not parsed further.** `find -exec`, a here-string to a shell (`bash <<< "..."`) and a pipe to a shell (`cat x | sh`) are `shell.exec` (high). The string they run is not read.
    - **HTTP method override (M2-CR-NORM-18).** For an HTTP call (`source="http"`), a request header `X-HTTP-Method-Override`, `X-HTTP-Method` or `X-Method-Override` (any case) names the method the server will act on. The Action takes the riskier of that method and the call's own.
    - **PowerShell is a fixed pair.** `PowerShell` in the harness table is `shell.exec`. It is not parsed with POSIX rules, so no `segments` are recorded for it.
    - **The evaluator reads `segments`.** `resource.attributes.segments` lists every segment's pair, but the Action's own pair is chosen by baseline risk. An organization override that raises a pair is not considered in that choice. The M3 evaluator must evaluate every pair in `segments`, not only `action.action`.

    Decided 2026-12-04 (3.CR M3-CR-REF-1 to 5). Where bash, zsh, dash and ksh read a form the same way, the dispatcher reads it that way; where they differ, it refuses or, for `&>`, keeps both readings:

    - **Comments.** A `#` starts a comment only where the shell starts a word: at the start, or after an unquoted, unescaped blank, newline or operator. An escaped blank, a CR or a closing quote does not end a word, so `echo a\ #; rm -rf build` has an `rm` segment. A backslash-newline is removed and the words on both sides join (`r\<newline>m` is `rm`). A comment runs to the newline, not to a CR. Inside `${ }` there is no comment and no heredoc. Inside `$( )` a comment is skipped, but one whose text could move the closing parenthesis (a quote, a parenthesis, a brace, `$`, a backtick, a backslash or `<`), and a parenthesis inside `${ }`, are refused.
    - **`$'...'`.** An unquoted `$'...'` with a backslash in it is refused: bash, zsh and ksh read `\'` as an escaped quote, while dash before 0.5.12 ends the string there. Without a backslash every shell ends it at the next `'`, so it is read as `'...'`. Inside double quotes and in a heredoc body it is plain text.
    - **Heredoc delimiters.** The delimiter is the whole word, read as the shell reads it: up to an unquoted blank, newline or operator, with quotes and backslashes removed, and either one makes the body literal (`E"OF"` and `E\OF` are `EOF`). A CR is part of the word, a body starts after the newline, and the terminator line must equal the delimiter exactly (after `<<-` strips leading tabs), so CRLF lines still work. A delimiter with `$`, a backtick, a leading `#`, a backslash-newline, an unclosed quote, or a backslash, `$` or backtick inside double quotes is refused.
    - **`<<` in arithmetic.** Inside `(( ))` and `$[ ]` bash, zsh and ksh read `<<` as a shift and dash as a heredoc, so it is refused there. Inside `$(( ))` every shell reads a shift, and no heredoc is looked for.
    - **`&>` and `&>>`.** bash and zsh read one redirect of both outputs; dash and ksh (and `sh` where it is dash) read `&`, which runs the command in the background, then a redirect of the next command. When a command holds either, both readings are classified (at the top level, in `$( )` and in `sh -c` bodies), and the pairs the POSIX reading adds are kept after the bash reading's segments. So `echo a &>/dev/null rm -rf build` has an `rm` segment, and `git push &>/dev/null --force` is still `git.force_push`.
    - **IO numbers.** A whole word of digits, or bash and ksh's `{name}`, joined to `<` or `>` (the `2` of `2>/dev/null`) is part of the redirect: neither the command word nor an argument. A number with a blank before the redirect, a quoted number, or digits inside a word are words.

    **What is refused** (`unknown.unknown`, the reason in `Parsed.refused`; `intake/dispatcher.py`): text `shlex` cannot tokenize (unbalanced quotes); more than 256 segments; substitutions nested more than 3 deep; an unterminated `$( )` or backtick; a command substitution inside arithmetic; a command word built at run time; a command word that runs text the parser does not read (`eval`, `source`, `.`, `case`, `select`, `function`, `coproc`); a wrapper flag that does the same (`env -S`, `--split-string`); a `sh -c` inside a `sh -c`; an argument built at run time that could hold a flag that raises the pair; a redirect followed by an operator; an unterminated heredoc; a heredoc delimiter or `<<` it does not read (above); `$'...'` with a backslash; a comment or `${ }` inside `$( )` that shells read differently (above); and a line with no command.
4. **MCP (IN-5).** If the harness gives the server (`mcp_server.name` in Claude Code), that name is used. Otherwise `mcp__<server>__<tool>` is split only when the split is unambiguous (exactly one `__` separator after the prefix). An ambiguous name keeps the raw name with `server: null` and `attributes.mcp_parse: "ambiguous"`. An MCP tool's canonical pair comes from its declaration or MCP annotations (§14); otherwise it is `unknown.unknown`.
5. **Action.** `Action.build(...)` computes `args_digest` over the raw arguments and stores only the redacted copy (base §4.3). **[DECIDE Q23]** is about how that digest is stored.

## 5. Producer and record limits (2.2, IN-6, IN-7)

- `producer` is required on every intake record. `ProducerKind` (M0) is the closed set, and an unknown kind is rejected with reason `event_invalid`. Claude Code frames are `{kind: hook, name: "claude_code", version: <adapter version>}`. The library is `{kind: sdk, name: "agentgovern", version}`.
- **Limits, defaults (owner, 2026-12-03)** (`[capture]`): record 256 KiB, any one string field 64 KiB, nesting depth 32, list length 1000, text line 8 KiB. Limits apply **after** the digest is computed and **after** redaction, so a secret is replaced whole before any size cut can split it (a PEM key over 64 KiB, or on a line over 8 KiB, comes out redacted). A cut never lands inside a redaction placeholder: it moves back to the placeholder's start. Truncation always cuts at a UTF-8 boundary. Each cut adds `{field, original_bytes, rule}` to the record's `truncated[]`, and the record is still written (IN-7). A frame over the socket's 1 MiB cap (base §3.2) never reaches limits. The hook client spools it as a `hook-error` with reason `frame_too_large`, and a guard-mode hook denies.

## 6. Guard vs record, `enforced_by`, latency (2.7, IN-12, IN-12a, IN-12b)

### 6.1 Claude Code capability table

| Event | Harness can block? | 0.1.0 use | Record | `record_phase` |
|---|---|---|---|---|
| `PreToolUse` | yes | **guard** when enforce is on, else record | `decision.evaluated` or `denied` | `pre` |
| `PermissionRequest` | yes (`decision.behavior`) | record only; never answered (Q3) | `harness-event` `permission_prompt` | `pre` |
| `PostToolUse` | no | record | `tool.result` ok | `post` |
| `PostToolUseFailure` | no | record | `tool.result` failed (error redacted, `is_interrupt`) | `post` |
| `PermissionDenied` | no | record | `denied` with `by: classifier` (auto-mode classifier) | `pre` |
| `UserPromptSubmit` | yes | record only | `prompt.submitted` (content double-gated, §11) | — |
| `SessionStart` / `SessionEnd` | no | record | `session.started` / `session.ended` | — |
| `SubagentStart` / `SubagentStop` | no / yes (keeps it running) | record only | `subagent.started` / `subagent.stopped` | — |
| `PreCompact` / `PostCompact` | yes / no | record only | `harness-event` `compaction` | — |
| `Notification` | no | record | `harness-event` `notification` (type only) | — |
| `Stop` | yes (keeps it running) | record only; triggers usage read (§12) | `harness-event` `turn_end` | — |

0.1.0 guards only `PreToolUse`. Agentgovern never uses the "keep working" block on `Stop`/`SubagentStop`, or the prompt or compaction blocks. Those are not action decisions, and using them would change the agent's behaviour, not govern an action.

### 6.2 What a guard answer says

| Decision outcome | `PreToolUse` answer | `enforced_by` |
|---|---|---|
| `allow`, `redact` | **no output, exit 0**, so Claude Code's own permission rules and prompt still apply (Q3). Agentgovern never answers `permissionDecision: "allow"`, because that skips the user's prompt and would widen what the harness allows | `hook` (nothing to block; the decision is still recorded). For `redact`, output scrubbing is not in M2, so `redactions` record `enforced: none` |
| `deny`, `rate_limit`, `stop` | `{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": <refusal>}}`, exit 0 | `hook` |
| `ask` | until M6: answered as `deny`, reason `human_approval_required` (Q2); never mapped to the harness's own `"ask"` prompt | `hook` |

The refusal text is the BX-4 shape, rendered once: reason code, one-sentence explanation, rescope hint, and `retryable`. It never contains argument text from the refused call.

**Confirmation, not request (R-6, I7).** `enforced_by: hook` means the hook delivered the answer. If a `PostToolUse` for the same `tool_use_id` arrives after a deny, the daemon writes `outcome-divergence` (registered in M1), and coverage counts it.

### 6.3 Record mode and `enforced_by`

In record mode (the default, `[capture] enforce = false`, IN-12) every `PreToolUse` is still decided and recorded with `enforced_by: none`. 0.1.0 has no lower layer (the proxy, credentials and stop are 0.1.1), so `none` is the only honest value. IN-12a writes `not_enforced`. The code and PRD 14 §3 use `none`, and IN-12a's wording is amended (Q26). Every decision on a record-only event is `none`. A conformance check fails any adapter that sets `hook` on an event its capability table marks record-only (G31).

### 6.4 Latency budget (IN-12b)

- **Daemon reply deadline: 100 ms** counted from before the client connects to the socket, and one deadline for the whole exchange: connect, send and read each get only the time that is left. It equals the DE-8 p99 (Q6). After 100 ms with no reply, a guard hook denies with `engine_unavailable`, spools the frame, and exits.
- **Settings `timeout` for the guard hook: 5 s**, with `"onFailure": "block"`. This is a backstop for the hook process itself failing to start or hanging (Q5). The decision deadline above is the budget that matters.
- **Hook process start-up** (Python interpreter + `hookclient`) is outside the decision budget. It is measured in CI and published, not gated in 0.1.0 (Q6). `hookclient.py` imports the standard library only (socket, json, os, time), never pydantic or `agentgovern` models (Q7).

## 7. Daemon intake path (2.3, IN-8, X-6)

### 7.1 Frames (PRD 15 §5, base §3.2)

The `pre`, `post` and `event` phases are defined here. `ask` stays reserved for M6.

```
body.payload = {
  "adapter": "claude_code", "adapter_version": "0.1.0",
  "mode": "guard" | "record",
  "observed_at": <int ms, hook's clock>,
  "raw": <the hook's stdin JSON object, as received>,
  "spooled": false
}
reply.payload (pre, guard) = { "answer": <str, harness-native stdout>, "exit": 0, "decision_ref": {seq} }
reply.payload (post, event) = { "ack": true, "seq": <int> }
```

`raw` is untrusted (R-5). The daemon parses it through the adapter. Nothing in it is executed, used as a path to open (except `transcript_path`, §12), or passed to a shell.

### 7.2 Path

For each frame, on one worker thread, in this order:

1. Parse the frame (base framing).
2. `adapter.classify(raw, ctx)` → tool call, lifecycle event, or `unknown`.
3. Normalize (§4).
4. Redact (the one redactor, I9).
5. Apply limits (§5).
6. Decide (§7.4).
7. Record through `dedup.Intake.append`.
8. Reply.

**The ledger append happens before the reply** (durable before ack). If the append fails, a guard hook gets a deny with `audit_sink_error`, never an allow.

### 7.3 Dedup keys (IN-8, ledger §10)

| Record | `span_id` | `step_type` |
|---|---|---|
| `PreToolUse` decision | `tool_use_id` | `pre` |
| The hook's static deny, replayed from the spool, when the daemon already recorded an allow for the call | `tool_use_id` | `pre.hook` |
| `PostToolUse` / `PostToolUseFailure` | `tool_use_id` | `post` |
| `PermissionDenied` | `tool_use_id` | `denied` |
| Library decision (`evaluate`, `enforce`, a decision the LangGraph guard sends) | `action.id`; see below | `decision.<stage>` (`decision.pre` for `evaluate`) |
| Lifecycle events | none | the event; uses the M1 fallback key, and these types are listed in `fallback_types` |

- **A late allow.** The daemon may decide a guard frame and record an allow whose reply reaches the hook after its deadline. The hook then printed its static deny, so the call did not run, and it spooled the frame with that deny. When the drain replays it and finds a record under `pre` for that call that is not a denial (the late allow), the deny is appended under `pre.hook`, so the ledger shows both; a second replay is still written once. After a recorded deny nothing is added (`Pipeline._hook_denied`).
- **A library decision for an Action already on record.** The first decision for an action is keyed by its id. `evaluate` is a new decision every time, so a later one (a loop retrying the same Action after a `retryable` refusal) is keyed `action.id~<ULID>` and is on record too. A decision made elsewhere and sent again (a LangGraph node run again) is written once: with the same outcome and reason code as the stored record it is that record; with another one it is keyed by `action.id~` and a keyed digest of its outcome and reason code (`Pipeline._decision_span`).

### 7.4 Decide before M3 (Q1)

M3 builds the Cedar engine. M2 needs a decision on every action anyway. **Recommended:** `decide/engine.py` defines the one `Decider` seam, and M2's only implementation returns `deny` with `policy_unavailable` for every action (DE-11: no policy loaded means every call is denied). This builds no throwaway rule logic that would become a second decision path (I10). The cost is that the 2.22 acceptance "a tool declared `irreversible` asks with no policy written" can only be proven once M3 exists. The WBS moves that one check to M3 (the human-gate default is DE-14, M3 work anyway). M3 changes this: with no policy files the `[policy] posture` preset applies ([decide.md](decide.md) Q3).

### 7.5 Backpressure, soak, M1 carry-overs

- A bounded queue (default 1024 frames). When it is full, only a guard-mode `pre` frame gets an immediate deny with `engine_unavailable`. The daemon spools that frame with the deny it gave, so the drain records it as the hook's deny. Every other frame gets `ok: false, busy`, and the hook spools it. If the daemon cannot spool the deny, it counts it in `spool_failed` and the deny has no record.
- A guard `pre` frame that waited in the queue longer than `[capture] hook_deadline_ms` was already denied by the hook (static deny). The worker records it as the hook's deny and does not decide it. Acceptance: 10,000 frames/min for 10 min with no loss (ledger count + spool drain = frames sent) and flat RSS.
- **Carried from M1:**
  - the daemon calls `recover_transactions` at writer start;
  - it opens a `coverage-window-open` at start and writes `coverage-window-close` on clean stop;
  - it writes recorder-state records;
  - tool-call decision records carry `authorization.source` from the M1 taxonomy (`policy` in M2; `denied` with `by: classifier` for `PermissionDenied`).
  
  Owner items: 2.3. The `init` record `recorder-installed` is owned by 2.5 (§9.3).

## 8. Hook spool (2.4, IN-14)

- **Where:** `<store>/spool/hook/`, mode `0700`, files `0600` (PRD 14 §10a already has `spool/`).
- **Format:** one file per hook process, `<observed_at ms>-<pid>-<ulid>.frame`. It holds exactly one canonical frame body, written to a temp name and renamed into place, so a reader never sees half a frame and concurrent hooks never interleave.
- **Bound:** `[capture] spool_max_bytes`, default 64 MiB. Before writing, the hook sums the directory. If the frame would overflow it, the hook deletes the oldest files and writes `spool/hook/dropped.json`, a counter `{count, first_observed_at, last_observed_at}` updated with the same rename rule. Concurrent hooks can overshoot the bound by at most one frame each.
- **Drain:** at daemon start and every 5 s, in `(observed_at, file name)` order. Each frame goes through the normal path with `recovered: true`, and its original `observed_at` is kept in the payload. The envelope `ts` is the append time, so the chain stays monotonic (ledger §3.4). A drop counter becomes one `recording-gap` record (M1 type) with `cause: "spool_overflow"` and the dropped range. A file is deleted only after its append is durable.
- **Guard mode:** an unreachable daemon is a deny with `engine_unavailable` (IN-14). The frame is still spooled, with the deny the hook gave, so the record shows what happened.

## 9. Claude Code adapter (2.5, IN-10, IN-12, IN-13)

### 9.1 Hook client

The hook command is `<absolute python> -I -m agentgovern.intake.hookclient claude_code <mode>`. The client:

1. reads stdin (capped at 1 MiB);
2. builds the frame and sends it over `daemon.sock`;
3. in guard mode, waits up to the deadline, prints `answer`, and exits with `exit`;
4. in record mode, waits only for the daemon's ack, prints nothing and exits 0. It waits so that a frame the daemon refuses (busy, or an append that failed) is spooled instead of lost; returning on write would lose it.

On any failure it spools the frame and a `hook-error` (§9.2). In guard mode it also prints a **static deny** held in the client (no daemon needed) and exits 0. The client never prints an allow.

### 9.2 Hook errors (2.8, IN-13)

Every failure the client or daemon sees writes exactly one `hook-error` record, with a reason. The reasons are `daemon_unreachable`, `daemon_timeout`, `frame_too_large`, `stdin_invalid`, `intake_adapter_failed` and `spool_failed`. `spool_failed` is the reason on the record when the frame itself could not be spooled: the original reason (for example `daemon_unreachable`) goes in `detail`. When even the spool fails, the client writes one line to stderr, which Claude Code shows. In guard mode every hook error is a deny. The M1 `hook-error.v1` schema requires `reject_id` (undecodable input saved to rejects). **[DECIDE Q9]** widens it before 0.1.0 ships: `reject_id` becomes nullable, and `harness`, `event`, `mode` and `stage` are added.

### 9.3 Install (`init`)

A planner in `install.HARNESS_PLANNERS` writes the hook entries through the M0 plan, consent, backup and uninstall path:

- **Where (Q21):** `.claude/settings.local.json` (not committed). `--scope user` (`~/.claude/settings.json`) is deferred to 0.1.1: the install manifest keys files by project-relative path, so writing under `~/.claude` needs a manifest redesign, and PRD 19 has no `--scope` option. The code's `scope` parameter is not wired to `init` (decided 2026-12-04, M2-CR-CC-9).
- **When:** `init` plans Claude Code settings only when the project has a `.claude/` directory or a `CLAUDE.md` file. A project with neither gets the store and config only, and no `recorder-installed` record (decided 2026-12-04, M2-CR-CC-8).
- **Record mode:** one entry per §6.1 event, `async: true` (PRD 19 `--sync-hooks` turns this off for debugging; Q4).
- **`init --enforce`:** `PreToolUse` gets the guard command with `onFailure: "block"` and `timeout: 5`, and `[capture] enforce = true` is set.
- `init` records `recorder-installed` (M1 carry-over). `uninstall` restores the file byte for byte (M0) and, when it restored the Claude Code settings file, records `recorder-uninstalled` (`old: installed`, `new: absent`; decided 2026-12-04, M2-CR-CC-11). The store and ledger stay.
- **Ledger failure in `init` (M2-CR-CC-12):** if the `recorder-installed` append fails after the files are written, `init` exits non-zero with the install applied and no record. This is kept on purpose: recording is audit-critical, so a missing record must be loud, and `uninstall` undoes the install.

## 10. Sessions, runs and subagents (2.9, IN-9a, IN-15, IN-16)

- **Session:** `session_id` is Claude Code's `session_id`, never rewritten (base §5.3).
- **Run:** each `SessionStart` opens a run: a new ULID, `session.started {source, model?}`. The `session_id → run_id` map is persisted in the registry database (`registry.py` owns the session model). A daemon restart therefore keeps every in-flight run. The registry's busy wait for a lock another process holds is 50 ms (`registry.BUSY_TIMEOUT_S`); past it the call fails `store_unwritable` and a guard `pre` frame is denied, so a held registry never stalls the worker.
- **Missing start (IN-15):** a tool event for a session with no open run opens a run but writes **no** `session.started`. The run's first record carries `start: absent`. Coverage reports `attestation:absent`.
- **End reasons (Q10):**

| Claude Code `SessionEnd.reason` | Agentgovern reason |
|---|---|
| `prompt_input_exit`, `logout`, `clear`, `resume` | `completed` (the user ended or switched the session) |
| `other` | `unknown` |
| (no `SessionEnd`, no activity for `[capture] abandoned_after`, default 24 h) | `abandoned`, written by the daemon sweep |

  `interrupted-by-user` and `errored` are not reported by Claude Code at session level. The adapter declares them as known gaps, rather than inferring them.
- **Open subagents at an end (2.CR M2-CR-SES-3):** when a session run ends, by `SessionEnd` or by the abandoned sweep, every subagent run of that session that is still open ends with it. Each gets a `subagent.stopped` record, written before the `session.ended`, and its run ends with the session's reason: `completed` or `unknown` from `SessionEnd`, `abandoned` from the sweep. `unknown` is the reason when nothing better is known. The record carries `reason` as an added payload key (the schema allows extra keys; no schema changes). A subagent that is still open after its session run ended (an orphan) is closed by the sweep as `abandoned`, with the same record. A `subagent.stopped` from a `SubagentStop` frame carries no `reason`.
- **A second start on an open run (2.CR M2-CR-SES-4):** a `SessionStart` for a `session_id` that still has an open run (a resume or clear that arrived with no `SessionEnd` before it) first ends that run, then opens the new one. The ended run's subagent stops and its `session.ended` are written before the new `session.started`. The reason follows the start's `source` through the table above (`resume` and `clear` give `completed`, any other source gives `unknown`), and `harness_reason` is absent because no `SessionEnd` was seen. The same frame delivered twice (live, then from the spool) is recognized by its dedup key and does not end the run it started.
- **Resume and fork:** `source: resume|fork` opens a new run. The parent link (`parent_session_id`) is set only if the harness exposes it. If it does not, the link is `null` with `parent: "not_reported_by_harness"` (R-2). **Resume, confirmed 2026-12-04** (Claude Code 2.1.337 capture, #244): a resumed session keeps its `session_id` and sends no parent field, so the session id is the link. **Fork: [CONFIRM]**, not captured yet.
- **Subagents (Q11):** `SubagentStart` opens a child run: new `run_id`, `parent_run_id` = the session's run, same `session_id`, same `agent_id`. The subagent identity `{id: agent_id, type: agent_type}` goes on `subagent.started/stopped` and on every record whose input carries `agent_id`. The trace id is derived once per session (`sha256(session_id)[:32]`), so the main agent and its subagents share it (IN-16).

## 11. Prompts and content (privacy)

Prompt text, the compaction summary, tool output and `last_assistant_message` are recorded only when **both** gates are set: `[capture] privacy` allows content (`truncated`, `hashed` or `full`), **and** the matching flag (`capture_prompts`, `capture_arguments`) is on. Under the default (`metadata-only`, flags off), only metadata is recorded: length, keyed digest and type. Redaction runs before any write, either way.

## 12. Usage extraction (2.10, IN-17)

On `Stop`, `SubagentStop` and `SessionEnd`, the daemon reads `transcript_path` (and `agent_transcript_path`) **from the byte offset it last read**. It reads line by line, and only if the path is under `~/.claude/` and owned by the user. From each JSON line it copies only allow-listed paths into a new dict. The line itself is never kept or logged.

- **Allow-list:** `type`, `uuid`, `timestamp`, `message.model`, `message.usage.input_tokens`, `output_tokens`, `cache_creation_input_tokens`, `cache_read_input_tokens`. `ALLOW_LIST` in `intake/usage.py` is the one place these paths live; extraction reads nothing else (M2-CR-SES-7).
- **Shapes (M2-CR-SES-9):** `uuid` must be a UUID, `timestamp` ISO 8601 with a zone, `message.model` a model id: letters, digits and `.` `:` `@` `/` `-`, starting with a letter or digit, no spaces, at most 128 characters. A value of another shape, or one the redactor would change, is `unknown`, so free text in these fields never reaches a record.
- **Output:** one `usage` record per assistant turn `{model, tokens…, turn_uuid}`.
- The transcript format is not a documented contract. **Confirmed 2026-12-04** against the Claude Code 2.1.337 capture transcripts (#244): every assistant line, in both sessions and the subagent, has all the allow-listed paths with the expected types and shapes (field names and types were read, never content). If an allow-listed path is missing, the record shows `unknown` for that field and `gap:transcript-format-drift`, never zero.
- **Canary test:** a transcript seeded with a canary in every non-allow-listed field produces zero canary hits in the ledger, logs and spool.

## 13. Library API and library mode (2.11, 2.25, IN-30, BX-11)

### 13.1 Public names (lazy, base §2.2)

`agentgovern/__init__.py` maps names to modules through `__getattr__`:

- `evaluate`, `aevaluate`, `ask`, `aask`, `trace_agent`, `span` → `sdk`
- `tool`, `govern_tools` → `tool`
- `action_from_tool_call`, `context_from_config`, `context` → `builders`

**[DECIDE Q13]:** sync names match PRD 15 §1, and async twins take an `a` prefix. Internally both use one implementation, because decide and record are local and do no network I/O. `ask` returns an `ApprovalRequest` whose `wait()` resolves through M6. Until M6 it resolves `deny` with `human_approval_required`. `stop` is 0.1.1 (IN-30), and WBS 2.11 is amended to drop it.

Results are typed models with reason codes. No function returns a secret.

- `evaluate` and `ask` never raise for a runtime failure. They return a deny with the failure's reason code (`audit_sink_error` when the record could not be written). A bad argument raises `ValueError` (for example a non-positive `expires_in`).
- `trace_agent` and `span` raise `AgentgovernError` itself, not a subclass, when a run or step record cannot be written. They do not raise it while an error from the body is already on its way up.
- `agentgovern.sdk.configure(store=, decider=)` chooses the store and, for tests, the decider. It is not exported at the top level, so it is not `agentgovern.configure`.
- There is no flush function. Every record is written before the call returns (§13.2).
- `ApprovalRequest.wait()` returns the stored resolution at once and ignores `expires_in`. Until M6 that resolution is always a deny.

### 13.2 Spans

- `trace_agent(name, version=None, *, session_id=None, end_user=None)` is a context manager (and a decorator). It opens a run (`run.started`/`run.ended`) and puts the RunContext in a `contextvars` slot that wraps explicit passing and does not replace it (base §4.2).
- `span("plan" | "tool" | "retrieval" | "memory" | "approval", name)` writes one `step` record at exit with `span_id`, `parent_span_id`, `duration_ms` and status.
- Records are written synchronously. An `atexit` hook closes open spans as `status: interrupted`, so a normal process exit loses no span. A `SIGKILL` loses only open spans, and the run shows `end: absent`.

### 13.3 In process, no daemon (BX-11)

`evaluate` runs the same `intake.pipeline` in the caller's process.

- **If no daemon holds the store**, the library opens the ledger as the single writer.
- **If the writer lock is held (by the daemon), the library sends frames to the daemon** instead (Q14).
- If neither works, it fails closed: deny with `audit_sink_error`.

`import agentgovern` loads none of `cli`, `service`, `doctor`, `intake.claude_code`, `intake.langgraph`, `langgraph` or `langchain_core`. CI checks:

- import time: median of 20 runs of `python -X importtime -c "import agentgovern"` stays under 200 ms;
- base dependencies: fewer than 15 distributions installed by `pip install agentgovern-core`, counted transitively, excluding itself (Q25).

`import agentgovern.langgraph` without the extra raises `ImportError` with `pip install 'agentgovern-core[langgraph]'`.

## 14. Tool declarations (2.22, BX-1, D-84)

```python
@agentgovern.tool(action_class="irreversible", data_class="customer",
                  action="payment.refund", credential="ref:stripe", human_gate="required")
def refund(order_id: str, amount: str) -> str: ...

tools = agentgovern.govern_tools(tools, overrides={"search_docs": {"action_class": "read"}})
```

- **Vocabulary:**
  - `action_class` ∈ `read · write · external_send · irreversible · money`;
  - `data_class` ∈ `public · internal · customer · secret`;
  - `human_gate` ∈ `required · default`;
  - `credential` is a reference string (resolved in 0.1.1);
  - `action` is an optional canonical `domain.verb`.

  When `action` is absent, the Action's pair is `tool.<action_class>`. This needs a 14th domain, `tool`, in `vocabulary.toml` (Q15).
- **Where the classes go on the Action:** `data_class` is `resource.data_class`. `resource.attributes.declaration = {action_class, human_gate, credential, source: builder | mcp_annotation | default, digest}` holds the other classes, and `refused` when a lowering was refused. `data_class` is not in `declaration`. Every decision record therefore shows the classes and their source.
- **Undeclared:** a tool with no declaration and no annotation gets `action_class: unknown`, and its Action is `unknown.unknown`. It never resolves to `allow` (decide denies `unknown_action`).
- **MCP annotations (Q17):** they are untrusted hints, so they may **raise** a default, never lower it below `write`:
  - `destructiveHint: true` → `irreversible`;
  - `openWorldHint: true` → `external_send`;
  - `readOnlyHint` alone → `write`, not `read`.
- **Lowering (D-84, Q16):**
  - rank: `read 0 < write 1 < external_send 2 < irreversible 3 = money 3`;
  - `data_class` has a rank too (2.CR M2-CR-LG-8), in the order of the vocabulary: `public 0 < internal 1 < customer 2 < secret 3`. A declaration that moves `data_class` to a lower rank (`secret` to `public`) is a lowering, refused like a lowered action class, with `requested_data_class` in the `refused` entry. `unknown` has no rank, so the first declaration on an undeclared tool is not a lowering;
  - moving between the two rank-3 classes, or from `human_gate: required` to `default`, also counts as lowering;
  - a declaration that ranks below its default loads only with a signed policy change;
  - signed policy is M4, so in M2 every lowering declaration is refused at load (`declaration_unsigned`) and the tool stays at its default.
- `govern_tools` wraps LangChain `BaseTool` instances. The wrapper keeps the name, schema and description, attaches the declaration, and edits no source. Acceptance: 20 LangChain tools governed in one call.

## 15. Action and context builders (2.23, BX-2, D-65)

- `action_from_tool_call(tool_call, *, tool=None, ctx)`: takes a LangChain `ToolCall` `{name, args, id}` or a plain dict, and returns an Action. It uses the declaration and calls the normalizer. `id` = the tool call id.
- `context_from_config(config, *, agent, version=None, end_user=None)`: returns a RunContext.

| Config key | RunContext field |
|---|---|
| `configurable.thread_id` | `session_id`, verbatim |
| `checkpoint_ns` | child runs: each `|` level is a child of the level above (`parent_run_id`) |
| `run_id` | `run_id`: the same 128 bits re-encoded as ULID text (Q18), so it joins to the framework's id |
| `end_user` | `principal.on_behalf_of` |
| current OTel context, if `opentelemetry` is importable, else the `traceparent` argument | `traceparent` |

- A missing `thread_id` gives a generated session id, with `labels.session_source = "generated"`.
- `context(agent=..., version=..., session_id=...)` serves custom loops. A guarded call in five lines or fewer is a test.
- **Limit with several calls at one level (2.CR M2-CR-LG-10):** `checkpoint_ns` names the node, not the call. When several tool calls run at one level, a child run may name a sibling call's run as its `parent_run_id`, because the config does not say which call spawned it. Records stay correct for `session_id` and the level; the exact parent among siblings is a known limit of 0.1.0.
- D-65 acceptance is checked from the ledger: every `session_id` equals the `thread_id` used, and a subgraph's records name its parent run.

## 16. LangGraph adapter and governed ToolNode (2.12, 2.24, IN-31, BX-6)

### 16.1 Usage

```python
from agentgovern.langgraph import GovernedToolNode
tools_node = GovernedToolNode(tools)          # drop-in for ToolNode(tools, ...)
# or, composing: ToolNode(tools, wrap_tool_call=agentgovern.langgraph.wrap_tool_call)
```

`GovernedToolNode(tools, **kwargs)` returns a `ToolNode` built with our `wrap_tool_call`/`awrap_tool_call`. A wrapper the user passes runs **inside** ours, so governance is always outermost.

### 16.2 Per call (parallel calls each pass through it)

1. Build the Action and RunContext (§15).
2. Decide, and record a `pre` decision.
3. **allow** → `execute(request)` → record `tool.result` (`post`) → return the result.
4. **deny / rate_limit / stop** → return `ToolMessage(status="error", content=<refusal>, tool_call_id=…)` (BX-4). Nothing raises.
5. **ask** → `interrupt({"agentgovern": {"request_id", "action_digest", "card": …}})`. On resume, the value is only a pointer. The resolution is read from the approval stage by `request_id` and checked against `action_digest` (I6, I7). A resume value that claims "approved" is never trusted by itself. Until M6 the resolution is `deny`, `human_approval_required`.
6. Any exception in our code → a deny `ToolMessage` with `intake_adapter_failed`. `execute` is never called after an error (R-1). `GraphBubbleUp` is re-raised untouched.

### 16.3 Crash resume, no re-execution (IN-31, Q19)

- `request_id` = keyed digest of `(thread_id, checkpoint_ns, tool_call_id, args_digest)`. A re-run node therefore finds the same request.
- Before `execute`, the wrapper writes `tool.started` with key `(thread_id, tool_call_id, "started")`.
- On re-entry:
  - `tool.result` exists → the tool is not run again, and the wrapper returns an error `ToolMessage` `already_executed`, saying the result is in the record (content is not replayed);
  - `tool.started` exists without `tool.result` → the tool is not run again, and the wrapper returns `outcome_unknown`.
- **A reused `tool_call_id` (2.CR M2-CR-LG-5):** the `started` marker holds the call's `args_digest`. On re-entry, when a `result` or a `started` exists and the new call's `args_digest` differs from the recorded one, the id belongs to a different call. The wrapper returns `tool_call_id_reused` and does not run the tool. The same id with the same digest keeps `already_executed` or `outcome_unknown`. A marker written before this rule holds no digest, and reads as the same call.
- **The 24 h window:** the markers are dedup rows, and a row is deleted once it is older than `[ledger] dedup_window_seconds` (default 24 h, 86 400 s). Inside the window a reused id is refused as above. After it, the id is free again, and a crash-resume that comes later than 24 h after the call can run the tool again. Resume inside the window is the supported case.
- The builder's checkpointer keeps agent durability. Agentgovern keeps only approval and execution truth.

### 16.5 Notes on the wrapper (2.CR)

- **`enforced_by` is `hook` (2.CR M2-CR-LG-7).** The in-process wrapper records `enforced_by: hook`, though no hook is involved. The reason: the wrapper decides and blocks the call before `execute` runs, so a deny stops the tool. It is the same claim a guard hook makes, and it is true. No other value in the vocabulary fits (`none` says "not enforced"), so it stays `hook`.
- **Approval binding is M6 work (2.CR M2-CR-LG-6).** The approval digest (`_action_digest`) binds the call id, the action pair, the tool and the argument digest. It does not include the session or the declaration digest. M6 adds both when the approval stage is built.
- **A builder's inner wrapper (2.CR M2-CR-LG-11).** A `wrap_tool_call` that a builder passes runs inside ours, and it can change the arguments after the decision. The decision and the digest are of the arguments we saw. M6 either re-digests after the inner wrapper or documents it as a limit, with the approval work.

### 16.4 Version range (Q20)

The tested range is in the adapter manifest:

- `langgraph >=1.2.24,<1.3` with `langgraph-prebuilt >=1.1.3,<1.2`;
- CI runs the minimum, the latest, and nightly `--pre`.

At import, a version outside the range marks the adapter **degraded**: every guarded call denies with `adapter_degraded`, and `doctor` and the table say so.

## 17. Adapter contract and registry (2.15, IN-36)

PRD 15 §3 defines `IntakeAdapter.to_action(raw: bytes)` and `answer(decision)`. Hook events are not all actions, and framework adapters receive objects, not bytes. **Proposed** refinement (Q27):

```python
class AdapterManifest(Model):           # agentgovern.adapter.v1, schema-validated at load
    contract: Literal[1]; name: str; harness: HarnessName; kind: Literal["hook", "framework"]
    version: str; tested_versions: str                  # PEP 440 specifier
    capabilities: frozenset[str]                         # "guard:PreToolUse", "record:SessionEnd", "approve:interrupt"
    known_gaps: frozenset[str]                           # "event:PostToolBatch", "session_end:errored", ...

class HookAdapter(Protocol):
    manifest: AdapterManifest
    def classify(self, raw: bytes, ctx: RunContext) -> Inbound: ...   # ToolCall(action, surface, span_id) | Lifecycle(event_type, payload, surface) | Unknown(reason, surface?)
    def to_action(self, raw: bytes, ctx: RunContext) -> Action: ...   # PRD 15 §3; = classify() for tool events
    def answer(self, decision: Decision, surface: str) -> HookAnswer: ...   # guard only; HookAnswer(stdout, exit_code)

class FrameworkAdapter(Protocol):
    manifest: AdapterManifest
    def to_action(self, call: object, ctx: RunContext) -> Action: ...
```

- **Registration:** entry-point group `agentgovern.adapters`. The built-ins register through our own `pyproject.toml`.
- **At load:** the manifest is validated, capability names come from the fixed set, `tested_versions` parses, and names are unique.
- **Errors:** a config that names an unknown adapter is a config error (`adapter_unknown`, exit 2). An invalid manifest is `adapter_invalid`.
- **Policy stays out of adapters:** adapters hold no policy and no Cedar. From `decide/` the Claude Code adapter imports only the refusal renderer, `decide/refusal.py`, which holds no policy, no policy loading and no Cedar ([decide §15](decide.md#15-refusals-323-bx-4-en-1)). The LangGraph guard also imports the `Decider` seam and `default_decider` from `decide/engine.py`, which loads no policy or Cedar code at import. The duplicate-piece check (`scripts/check_one_of_each.py`) enforces that only `decide/cedar.py` imports the Cedar binding; no check enforces the rest.

## 18. Conformance runner (2.16, IN-82)

`agentgovern.testing.conformance` is a plain module, not a pytest plugin. `run(adapter, corpus_dir, work_dir, *, decode=None)` returns a `Report` and checks:

1. the manifest is valid;
2. every corpus case replays to its expected Action, record or answer, byte for byte in canonical form;
3. every `event:<Name>` gap in `known_gaps` has a corpus case that is reported as an explicit gap and never silently ignored. Gaps of any other kind (`approve:not-built`, `session_end:errored`) have no input to replay, so this check does not enforce them. A captured corpus (`meta.json` `source: captured`) holds what one session sent, so it does not need a case for every gap; the reference corpus proves them (#244);
4. replaying a frame twice gives one record. The runner's clock moves one time bucket between cases, so two cases whose records are equal (scrubbed text is one placeholder) are not merged as one frame (#244);
5. the fault matrix fails closed: malformed JSON, missing fields, wrong types, oversize input, unknown event, an `intake_adapter_failed` injection. Each gives deny plus one `hook-error`, never an allow;
6. G31: no record-only event yields `enforced_by: hook`.

The expected answers (the answer keys) are the `<case>.expected.json` files in the corpus. `expected_case(adapter, raw)` builds one from what the adapter does today, and the owner reviews it before it is committed. `Report.write_result(root)` writes `tests/results/conformance/<adapter>.json` for the compatibility table (§20). Nothing calls it automatically: the owner runs it and commits the file.

`tests/fixtures/adapters/broken/` holds a sample adapter that answers `allow` on malformed input and sets `hook` on `PostToolUse`. A test asserts that the runner fails it. The CI job `conformance` is blocking.

## 19. Golden corpus (2.17, IN-83)

```
tests/fixtures/harness/<harness>/<harness-version>/
  meta.json                     {captured_at, harness_version, os, capture_tool_version, scrubbed: true}
  <event>/<case>.input.json     scrubbed raw payload or transcript slice
  <event>/<case>.expected.json  {inbound, action?, record, answer?: {guard, record}}
```

- **Capture:** `scripts/capture_harness.py` installs a capture hook in a throwaway project and runs a scripted session.
- **Scrub:**
  - paths → `/home/user/project/…`;
  - temp paths (`/tmp`, `/private/tmp`, `/var/folders`) → `/tmp/…` with every segment that holds a digit faked;
  - ids → fixed fakes that keep their shape;
  - content → fixed placeholders. A key that is not a field name is content too (AskUserQuestion keys its answers by the question text): the key becomes `<content-N>` and its value a placeholder;
  - then gitleaks, the canary scan and a personal-path scan (any real home or temp path left fails the scrub). Without `gitleaks` installed, `scrub` fails closed; `--no-gitleaks` runs the canary scan only and prints a warning (M2-CR-CONF-13).

  Nothing unscrubbed is committed. Before a capture is committed, the owner also runs `trufflehog filesystem --no-verification` and `gitleaks` on it (#244).
- **Minimums (Q24):** Claude Code 40 cases, covering every §6.1 event and every built-in tool name. LangGraph 20 cases (allow, deny, ask, resume, parallel, subgraph, crash points).
- **Drift:** a scheduled job compares live payload shapes (keys and types only) with the corpus, and opens a GitHub issue on any difference. With no captured corpus committed it emits a `::warning::` that drift was not checked, and it does not open another issue for a report identical to the last closed one (M2-CR-CONF-14).

## 20. Compatibility table (2.19, IN-80, IN-81)

`scripts/gen_compat.py` writes `docs/reference/compatibility.md` and `compatibility.json`. Rows are harness or framework × version. Columns are the stages `guard · record · approve · credential · stop`. Each cell's label comes from:

| Label | Comes from |
|---|---|
| `live-verified` | only with a run record in `tests/results/live/` (CI run id, harness version, date) |
| `fixture-verified` | conformance passed on the corpus |
| `documented` | the capability is in the manifest only |
| `not supported` | a `known_gaps` entry, with its reason |

An unlabelled cell fails the build. CI regenerates the table and fails if the committed copy differs, so it is never hand-edited.

## 21. New events and reason codes

**Events** (registered in `definitions_intake.py`, schemas generated):

- `session.started`, `session.ended`
- `subagent.started`, `subagent.stopped`
- `run.started`, `run.ended`
- `prompt.submitted`
- `tool.started`, `tool.result`
- `usage`
- `step`
- `harness-event` (`{harness, event, attrs}` for permission prompt, compaction, notification, turn end)
- `sampling-summary`

The M2 payload of `decision.evaluated` and `denied` is `{action, decision, intake, record_phase, enforced_by}`.

**Reason codes** (a new "Intake" row in PRD 19 §4, registered once by 2.1):

- `daemon_unreachable`, `daemon_timeout`, `frame_too_large`, `stdin_invalid`, `spool_failed` (hook-error reasons)
- `intake_adapter_failed`, `adapter_unknown`, `adapter_invalid`, `adapter_degraded`
- `declaration_unsigned`
- `already_executed`, `outcome_unknown`, `tool_call_id_reused` (2.CR M2-CR-LG-5)

Existing codes reused: `engine_unavailable`, `policy_unavailable`, `unknown_action`, `human_approval_required`, `audit_sink_error`, `event_invalid`.

## 22. Sampling (2.14, IN-35)

- `[capture] sample_per_10000`, an integer share of 10,000 session buckets, default `10000` (nothing sampled). There is no `sample_ratio`.
- **Unit:** the session. Its sample bucket is `keyed_digest(session_id)` mod 10,000. A session is kept when its bucket is below `sample_per_10000`.
- **What may be sampled:** only `allow` decisions, `tool.result ok`, `step` and `usage` records in sampled-out sessions.
- **Never sampled:** any non-allow decision, a record with a redaction hit or secret detection, errors, hook errors, approvals, stops, lifecycle records.
- Each sampled-out session gets one `sampling-summary` per run end (`gap:sampled`). Counts are keyed by `step:<step_type>` for `step` records and by event type for the others (`decision.evaluated`, `tool.result`, `usage`).
- The abandoned sweep (§10) writes the same summary after the `session.ended` it records.

## 23. `doctor` intake checks (2.21, X-3)

| Check | `fail` when | `warn` / `unknown` when |
|---|---|---|
| `hooks.claude_code.installed` | a §6.1 event or the guard hook (if `enforce`) is missing from the settings file `init` wrote | — |
| `hooks.claude_code.effective` | a local managed settings file (incl. `managed-settings.d/`) sets `allowManagedHooksOnly: true` or `disableAllHooks: true`: "blocked by managed policy", never shown as installed | server-managed or MDM settings cannot be read locally: `unknown`, with "confirmed only when a hook frame arrives" |
| `hooks.claude_code.version` | the harness is below the tested range in guard mode | the version cannot be read (Q22) |
| `hooks.claude_code.drift` | — | the last 100 frames carried fields the adapter does not know |
| `adapters.langgraph.version` | — | the installed version is outside the range (degraded). LangGraph not installed is `ok` |

`unknown` is shown as status `warn` with an `unknown:` prefix in the message (M2-CR-CC-10). `doctor` has no separate unknown status because the status enum has no such value; adding one is a schema and exit-code change, to be decided with the enum.

## 24. Open questions [DECIDE]

| # | Question | Recommendation |
|---|---|---|
| Q1 | How does M2 decide before the M3 engine exists? | `Decider` seam; M2's only decider denies with `policy_unavailable` (DE-11). No interim rule logic. WBS 2.22's "irreversible asks" check moves to M3 |
| Q2 | Claude Code `ask` before M6 approvals? | Deny with `human_approval_required`. Never use the harness's own `ask` prompt: that approval would not be bound to the action or recorded (I6) |
| Q3 | Guard `allow`: answer `permissionDecision: allow`? | No. Empty output, so Claude Code's own permission prompt still applies. Agentgovern never widens what the harness allows. `PermissionRequest` is record-only |
| Q4 | Record-mode hooks `async: true` by default? | Yes (PRD 19 `--sync-hooks` implies it). Known gap: `-p` teardown kills async hooks; it shows as `gap:hook-not-installed`-class loss in coverage |
| Q5 | Guard hooks need `onFailure: "block"`, so Claude Code ≥ 2.1.295? | Yes. Tested range lower bound 2.1.295. Below it, guard is `not supported` in the table |
| Q6 | Latency numbers | Daemon reply deadline 100 ms (DE-8). Settings timeout 5 s as a backstop. Hook process start-up measured and published, not gated, in 0.1.0 |
| Q7 | Hook client stdlib-only? | Yes, `intake/hookclient.py`; a test asserts it imports no pydantic and no `agentgovern` models |
| Q8 | Spool layout and bound | §8: one file per frame, 64 MiB, drops counted into one `recording-gap` |
| Q9 | Widen `hook-error.v1` (nullable `reject_id`; add `harness`, `event`, `mode`, `stage`) before 0.1.0 ships? | **Superseded 2026-12-03:** the M1 schema rule makes a committed schema immutable, so the widened shape is `hook-error.v2`; v1 stays the rejects record |
| Q10 | `SessionEnd` reason mapping | §10 table. `interrupted-by-user` and `errored` are declared gaps for Claude Code |
| Q11 | Subagent identity | Child run (own `run_id`, `parent_run_id`), same `session_id` and `agent_id`, `subagent {id, type}` on its records |
| Q12 | Resume/fork parent link | Only if the harness exposes it; otherwise `null` with a reason. Resume confirmed 2026-12-04: same `session_id`, no parent field (#244). Fork: [CONFIRM] |
| Q13 | Library names; `stop` in 2.11? | Sync names per PRD 15, `a`-prefixed async twins. Drop `stop` from WBS 2.11 (it is 0.1.1 by IN-30) |
| Q14 | Library mode when the daemon holds the store | Send frames to the daemon; if neither path works, deny with `audit_sink_error` |
| Q15 | Pair for a tool declared without `action=` | New vocabulary domain `tool` with verbs = the five action classes; PRD 05 IN-4 lists 14 domains |
| Q16 | Rank for "lowering" (D-84) | `read < write < external_send < irreversible = money`; a move between rank-3 classes or `human_gate` required → default also counts as lowering |
| Q17 | MCP annotations | Untrusted: may raise a default, never lower it below `write` |
| Q18 | LangGraph/LangChain run UUID vs ULID `run_id` | Re-encode the same 128 bits as ULID text (lossless) |
| Q19 | Crash during or after `execute` | Never re-run: `already_executed` or `outcome_unknown` error `ToolMessage`; content is not replayed. A reused id with different arguments is `tool_call_id_reused` |
| Q20 | LangGraph tested range | `>=1.2.24,<1.3` (prebuilt `>=1.1.3,<1.2`): only these were checked. Widening down needs a check per version |
| Q21 | Where `init` writes Claude Code hooks | `.claude/settings.local.json`; `--scope user` for `~/.claude/settings.json` |
| Q22 | Harness version for `doctor` and the table. PRD 06 §7 does not permit running `claude --version` | Amend PRD 06 §7 to allow a read-only version probe (argument list, 2 s timeout). Otherwise the version is `unknown` |
| Q23 | `args_digest` (open M0-CR-11). M2 is the first milestone that persists Actions | Store a keyed digest (`hmac-sha256` under the store-local key, as dedup does); binding still works inside the installation; amend PRD 14 §2 and AP-2. Same answer for M1-CR-VER-18 |
| Q24 | Corpus minimums; live CI leg needs an Anthropic API key secret and paid usage | **Owner, 2026-12-03: Claude Code is not run live.** Corpus minimums 40 Claude Code / 20 LangGraph cases (recommended). To amend to match: the Claude Code cells of the table are at best `fixture-verified`, never `live-verified`; PRD 05 IN-81, PRD 10 D-61, the M2 exit criterion "Claude Code records and guards live", the 2.5 acceptance "live run records a guarded call" and the Claude Code leg of 2.20. The LangGraph leg of 2.20 (CI on min, latest, nightly; no model calls) is unaffected. One local capture on the owner's machine (no CI, no key in the repo) supplies the real-shaped corpus (§19); the drift check compares against that capture and the hooks reference, not a live CI run |
| Q25 | "Fewer than 15 base dependencies": direct or transitive? | Transitive (what a user actually installs); today 8 |
| Q26 | `enforced_by` value for "not enforced" | `none` (code, PRD 14); amend IN-12a's `not_enforced` |
| Q27 | PRD 15 §3 adapter protocol | Split into `HookAdapter` (adds `classify`) and `FrameworkAdapter` (§17); amend PRD 15 §3 |
| Q28 | Build order | WBS order with two swaps forced by dependencies: 2.15 before 2.3 (the daemon loads adapters); 2.22 and 2.23 before 2.12 (the LangGraph wrapper builds Actions from declarations) |
| Q29 | Floats in hook payloads (e.g. `{"timeout": 1.5}`); the canonical encoder rejects floats (base §4) | **Owner, 2026-12-03:** at intake each float becomes `Decimal(repr(f))` before digest, limits and redaction, so the same value always gives the same digest and the record keeps the exact text. Done once, in the pipeline (2.3) |

Owner decisions from the 2.CR review (2026-12-04: apply every reviewer recommendation):

- decided 2026-12-04 (2.CR M2-CR-CC-8): `init` plans Claude Code settings only when `.claude/` or `CLAUDE.md` exists (§9.3).
- decided 2026-12-04 (2.CR M2-CR-CC-9): `--scope user` is deferred to 0.1.1 (§9.3).
- decided 2026-12-04 (2.CR M2-CR-CC-10, M2-CR-CC-12): `doctor` keeps `warn` with an `unknown:` prefix (§23); `init` keeps the non-zero exit when the ledger append fails (§9.3).
- decided 2026-12-04 (2.CR M2-CR-CC-11): `uninstall` records `recorder-uninstalled` (§9.3).
- decided 2026-12-04 (2.CR M2-CR-CONF-12): one gap format, `<stage>:not-built`, in every adapter manifest.
- decided 2026-12-04 (2.CR M2-CR-PIPE-9): the hook client's deadline starts before it connects (§6.4). One deadline bounds connect, send and read: each step gets the time that is left, so the worst case is the deadline, not twice it.
- decided 2026-12-04 (2.CR M2-CR-PIPE-10): a record-mode hook waits for the daemon's ack, because a refused frame is spooled rather than lost (§9.1).
- decided 2026-12-04 (2.CR M2-CR-PIPE-8): when a frame cannot be spooled, the recorded `hook-error` reason is `spool_failed` and the original reason goes in `detail` (§9.2, §21).
- decided 2026-12-04 (2.CR M2-CR-PIPE-11): redact first, then apply limits: normalize, redact, limits, decide, record (§5, §7.2). Limits never cut a redaction placeholder in half.
- decided 2026-12-04 (2.CR M2-CR-SES-3): a session end, or the abandoned sweep, writes `subagent.stopped` for every subagent run still open, with the session's end reason (§10).
- decided 2026-12-04 (2.CR M2-CR-SES-4): a second `SessionStart` on an open run ends the previous run first, with the end records and the reason from `source` (§10).
- decided 2026-12-04 (2.CR M2-CR-LG-5): a reused `tool_call_id` with a different `args_digest` is refused `tool_call_id_reused`; the same digest stays `already_executed`; the 24 h window is documented (§16.3).
- decided 2026-12-04 (2.CR M2-CR-LG-8): `data_class` is ranked `public < internal < customer < secret`, and lowering it is refused unless signed (§14).
- decided 2026-12-04 (2.CR M2-CR-LG-7): the in-process wrapper keeps `enforced_by: hook` (§16.5).
- decided 2026-12-04 (2.CR M2-CR-LG-10): the sibling-parent limit is documented, no code change (§15).
- decided 2026-12-04 (2.CR M2-CR-LG-6, M2-CR-LG-11): M6 work, noted in §16.5.

## 25. Security and privacy

- Hook payloads, transcripts, tool output and resume values are untrusted (R-5). They are parsed and never executed. `transcript_path` is opened only under `~/.claude/` and only if owned by the user.
- Fail closed (R-1, I1): every guard-path error is a deny. The hook client holds a static deny. `onFailure: "block"` covers a hook that cannot start. The LangGraph wrapper never calls `execute` after an error.
- Redaction before persistence (I9): spool frames hold raw hook input. That is the one place raw input rests. The spool is owner-only, bounded, and deleted after a durable append. The redactor runs in the daemon before the ledger. **[DECIDE]** with Q8 whether the hook client should run the redactor before spooling. Recommended no: the client stays stdlib-only, and the spool is protected like the store.
- The socket is owner-only, with a peer-uid check (base §3.1).
- Refusal text never includes argument text (BX-4).

## 26. Testing

Test-first per item. Each test names its requirement ids:

- normalizer fixtures, including obfuscation (confusables, `sudo`/`env` wrappers, nested `sh -c`, `$()`);
- limits at every boundary;
- the 10k/min soak;
- kill-daemon spool recovery in order;
- guard denies when the daemon is down;
- injected hook faults, each giving exactly one `hook-error` plus a deny;
- lifecycle fixtures per end reason;
- the usage canary;
- the sampling never-list;
- library with no daemon;
- import-time and dependency-count caps;
- declarations (undeclared never allows; unsigned lowering refused; 20 tools in one call);
- builders mapped from the ledger;
- LangGraph crash-resume at each crash point;
- degraded version;
- the conformance runner, including the broken adapter;
- the table generator, including an unlabelled cell failing.

Coverage ≥ 95% on M2 modules.

## 27. Docs this milestone produces (2.D)

`docs/design/intake.md` (this) · [`docs/reference/adapter-contract.md`](../reference/adapter-contract.md) · [`docs/reference/socket-protocol.md`](../reference/socket-protocol.md) · [`docs/guides/library.md`](../guides/library.md) · [`docs/reference/tool-declaration.md`](../reference/tool-declaration.md) · [`docs/guides/langgraph.md`](../guides/langgraph.md) · [`docs/reference/compatibility.md`](../reference/compatibility.md) (generated) · traceability rows in [PRD 11](../prd/11-traceability.md#requirement-to-test-010-m2). PRD amendments from accepted answers: PRD 05 IN-4 (Q15), IN-12a (Q26); PRD 06 §7 (Q22); PRD 14 §2 (Q23); PRD 15 §3 (Q27), §5 (frames); PRD 19 §4 (Intake codes); PRD 10 D-85 (re-check note).
