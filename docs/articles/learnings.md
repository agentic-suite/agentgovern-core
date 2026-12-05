# agentgovern — Learnings

What the build taught us, written down as it happens. Articles draw on these entries. The rules in [README.md](README.md) apply:

- Entries are added as the build happens, never back-filled.
- Each entry gives what we expected, what happened, the evidence, and what changes.
- A number appears only if it comes from a committed file. Evidence that is not committed yet is marked **not committed**.
- Each entry says what it does not prove, where that matters.

## 2026-12-04 — 0.1.0-M2 code review (#252)

Six independent reviews of the intake code. 82 findings, 13 of them high. 62 fixed, each with a test that failed first. 9 decided by the owner, 3 deferred to 0.1.0-M3 or 0.1.0-M6, 6 closed as no bug or merged into another finding, 2 moved to #244. Full list: [codereview-log.md](../wbs/v0.1.0/codereview-log.md#010-m2).

### L1. A command table is a deny list in disguise

- **Expected:** a table of commands and flags would classify shell commands by risk.
- **What happened:** 5 of the 13 high findings were in the shell classifier. Each one let a critical command pass as a lower risk:
  - an expansion hid a force flag: `git push $(echo --force)` came out as a plain push;
  - `env -S"git push --force"` was read as reading the environment;
  - `bash evil.sh -c ls` was read as listing files;
  - `curl --request=DELETE` was read as a GET;
  - `git push --delet origin x` (an abbreviated long flag) was a plain push.

  Medium findings added more: flags that run code (`git -c core.fsmonitor=…`, `rsync -e`, `rg --pre`), and wrappers the table did not know (`watch git push -f`). The fail-closed parser also refused the most common commit form, `git commit -m "$(cat <<'EOF' …)"`, so ordinary commits were denied.
- **Evidence:** M2-CR-NORM-1 to NORM-19; commits `7aae0d95`, `6e84df04`.
- **What changes:** an expansion in the arguments of a command that could rank higher gives `unknown.unknown`, which decide denies. Unambiguous long-flag prefixes match. Wrappers can refuse flags. Heredoc bodies are read. The cost, kept by owner decision (NORM-12): `curl "$URL"` is refused too.
- **Does not prove:** that the table is now complete. Every flag that runs code, deletes or forces is a gap until it is listed.

### L2. The record must say what the hook told the harness

- **Expected:** on the guard path, a blocked call is always recorded as blocked.
- **What happened:**
  - **Busy daemon:** when the daemon was busy, the hook denied the call, but nothing was recorded or spooled. A blocked call left no evidence (PIPE-1).
  - **Late frame:** a guard frame that arrived after the hook had already denied could still be decided and recorded as `allow`. The ledger said allow for a call that never ran (PIPE-2).
  - **Bad spool file:** one unreadable spool file killed the worker, and every hook after it timed out (PIPE-3).
  - **Limits before redaction:** size limits ran before redaction, so a secret cut in half could escape the redactor (PIPE-11).
  - **Redaction exemption:** a nested `authorization` object in tool arguments was exempt from redaction (PIPE-6).
- **Evidence:** M2-CR-PIPE-1, 2, 3, 6, 11; commits `86f25de8`, `93a3219b`, `7650bf07`.
- **What changes:** when the daemon is late or busy, the hook's own answer is what gets recorded. Redaction runs before limits, and the exemption applies only at the top level of a record.

### L3. Test what a flag does, not what it sets

- **Expected:** `init --enforce` installs the guard hook.
- **What happened:**
  - **Guard never installed:** `init --enforce` set `capture.enforce` in the config but still wrote record-mode hooks (CC-3).
  - **Half-done init:** in a project with only `CLAUDE.md`, `init` crashed after it had already written the config and manifest (CC-7).
  - **Stuck uninstall:** uninstall refused to run once the settings file was broken (CC-1).
  - **User hook removed:** re-running `init` dropped a user hook that shared a hook group with ours (CC-2).
- **Evidence:** M2-CR-CC-1, 2, 3, 7; commit `2f89e2b9`.
- **What changes:** install tests check the hooks actually written, and run against untidy projects. Uninstall uses a fixed list of paths.

### L4. A green conformance run proved less than it claimed

- **Expected:** the conformance runner proves each adapter against its corpus.
- **What happened:**
  - **Pinned version:** the expected files pinned the producer version. The LangGraph corpus passed only because a test patched the version (CONF-1).
  - **Gap check too loose:** a case that was not `unknown` counted as proving a known gap (CONF-2).
  - **Reused store:** a second run saw the first run's frames (CONF-4).
  - **Results never re-checked:** the committed results were never compared with a fresh run (CONF-11).
- **Evidence:** M2-CR-CONF-1, 2, 4, 11; commits `7bd175dc`, `972ed7fb`.
- **What changes:** the runner ignores the producer version, uses a fresh store each run, and a test compares the committed results with a fresh run.

### L5. "Never re-run" needs crash tests at every point

- **Expected:** a LangGraph tool never runs twice (Q19).
- **What happened:**
  - **Tool ran twice:** a tool that called `interrupt()` itself, was resumed, and crashed before `tool.result` ran a second time. This was reproduced with the real recorder (LG-1).
  - **Blocked event loop:** the async path did ledger and SQLite I/O on the event-loop thread (LG-2).
- **Evidence:** M2-CR-LG-1, LG-2; commit `b7805322`.
- **What changes:** one marker per attempt. A crash mid-attempt gives `outcome_unknown`, never a re-run.

## 2026-12-04 — first real Claude Code capture (#244)

The owner ran one scripted Claude Code 2.1.337 session with recording hooks in a throwaway project. Until now the Claude Code corpus had been written by hand from the hooks reference (`reference-2026-12-03`). A second, headless capture the same day was merged into it (L8). The cleaned capture is committed in `a710c8a7` (`tests/fixtures/harness/claude_code/2.1.337/`); the fixes it led to are in `d096679e`.

### L6. The hooks docs are not the payload contract

- **Expected:** a corpus shaped from the hooks reference matches what Claude Code sends.
- **What happened:**
  - **New fields everywhere:** almost every real payload carries fields the reference corpus lacks: `prompt_id`, `scratchpad_dir` and `effort`. Calls made inside a subagent carry `agent_id` and `agent_type`. Stop and SubagentStop carry `background_tasks` and `session_crons`, and SessionStart carries context-size and cache-cost fields.
  - **Missing `permission_mode`:** several lifecycle events do not send it.
  - **Read result:** it comes back as `tool_response.file.{content, filePath, numLines, startLine, totalLines}`, not `tool_response.content`. Our reference corpus had it wrong.
  - **Subagent events:** SubagentStop fired more often than SubagentStart. The cause is not known.
  - **Parsing:** every captured payload was read as a tool call or a lifecycle event, and none came back unreadable.
- **Evidence:** run `scripts/check_harness_drift.py` on the committed corpora: `reference-2026-12-03` against `2.1.337` (`a710c8a7`).
- **What changes:** the captured corpus becomes the baseline the weekly drift job compares against. A corpus written from docs is a starting point, not proof.
- **Does not prove:**
  - it covers one session, on one machine (macOS), one version, in auto permission mode;
  - the expected files for the capture were generated by the adapter itself, so the replay shows the adapter reads these shapes, not that its output is right.

### L7. Secret scanners do not catch personal data

- **Expected:** scrub, then `gitleaks` and the canary scan, keeps personal data out of the corpus.
- **What happened:** both scans passed, and the cleaned files still held personal data:
  - **Question text:** the questions Claude asked in the session, including the home-directory path, survived as **key names** in the AskUserQuestion `answers` object. The scrubber cleans values, not keys. The answer labels were kept too.
  - **Temp path:** the new `scratchpad_dir` field carried the real temp path in almost every file. The scrubber did not know the field.
- **Evidence:** fixes and tests in `d096679e`; the cleaned capture in `a710c8a7`. The leaks were found by checking which raw strings survived verbatim in the cleaned files; the raw files hold unscrubbed data and are never committed. Tests: `test_keys_that_are_not_field_names_are_content`, `test_temp_paths_lose_their_machine_parts_and_stay_consistent`, `test_scan_fails_on_a_real_home_or_temp_path`.
- **What changes:**
  - a key that is not a field name is content: the key becomes `<content-N>` and its value a placeholder. Everything under AskUserQuestion's text fields is content.
  - temp paths keep their shape, but every segment holding a digit (user id, session numbers) is faked.
  - the scrub now fails if any real home or temp path is left in its output.
  - before a capture is committed, `trufflehog` (without verification, so nothing is sent out) and `gitleaks` run on it.
  - design/intake.md §19 describes the new scrub rules.
- **After the fixes:** the capture was scrubbed again from the raw files. No home path, temp path, user name or email is left, and `gitleaks` and `trufflehog` find nothing. Real text that stays by design: the Bash commands (the adapter needs them to rank risk), the model name and the search queries. One Bash call listed folders in the owner's home by name; its two payloads were left out of the corpus. The same text in the assistant's message is replaced by a placeholder.
- **Also found:** the first draft of the scrubber test copied the real temp path from the capture as its example. Test data needs made-up values too.

### L8. A scripted session is a request, not a guarantee

- **Expected:** the session script exercises Glob, Grep, WebFetch, TodoWrite and a permission denial.
- **What happened:**
  - **Different tools:** the model used Bash `find`/`grep` and `curl` instead.
  - **No permission prompt:** in auto permission mode it asked the owner a question instead of showing one, so no PermissionDenied event was sent.
  - **Rules from the owner's environment:** it also followed rules from the owner's own `AGENTS.md`, such as asking before starting a subagent.
- **Evidence:** in `a710c8a7`, every Glob and Grep case comes from the second session, and there is no WebFetch, TodoWrite or PermissionDenied case.
- **What changes:**
  - the session script (`capture_harness.py script`) now names each tool outright, starts Claude Code with `--permission-mode default`, and ends with a resume step;
  - coverage is checked against the corpus minimums (design/intake.md §19) after every capture. The tools this capture missed need a second capture.
- **Second capture, same day:** one headless prompt (`claude -p` with the capture hooks, `--permission-mode default` and a short `--allowedTools` list) took about a minute instead of a scripted interactive session.
  - **Covered:** Glob and Grep.
  - **Permission prompt:** a Bash command left out of the allowed tools sent a PermissionRequest event even though no prompt was shown.
  - **Missing tools:** this Claude Code has no WebFetch or TodoWrite tool. Fetching goes through a subagent, which the owner's rules say to ask about first, and the todo list went through TaskCreate.
  - **Still not seen:** a PermissionDenied event.
  - Both captures were merged into one corpus.
- **Does not prove:** that WebFetch and TodoWrite payloads match the reference corpus. They were not captured.

### L9. Scrubbed events can look like one event to the replay

- **Expected:** the replay passes on a real capture, as it does on the reference corpus.
- **What happened:**
  - **Merged events:** the replay reported that a Stop, UserPromptSubmit or SessionEnd payload replayed twice did not give one record, from the second such event onward. It first looked like an adapter bug. It was not:
    - the scrub turns every prompt and message into one placeholder, so different events had the same record;
    - the runner replayed every case in one session at one frozen time, so the de-duplication key for events without a span (session, step, content digest, one-second bucket) merged them as one event delivered twice.

    The reference corpus had one case of each event, so it never reached this.
  - **Runner assumption:** the runner also expected every corpus folder to hold a case for each unsupported event, which a capture of the events we use cannot have.
  - **Reported too early:** we told the owner the merged events "look like a real adapter bug" before reading the runner. Printing the records of the failing cases showed they were identical, which pointed at the scrub and the runner, not the adapter.
- **Evidence:** fixes in `d096679e`; the corpus they replay is `a710c8a7`. Tests: `test_two_cases_with_the_same_record_are_two_frames`, `test_a_captured_corpus_needs_no_gap_cases`.
- **What changes:**
  - the runner moves its clock one time bucket between cases, as real events are;
  - a captured corpus does not need gap cases, because the reference corpus proves them;
  - design/intake.md §18 states both rules;
  - a failure is reported as "cause not found yet" until the cause is found.
- **Does not prove:** that two real events with equal content in the same second are kept apart. By design (Q15) they are merged.

### L10. Resume keeps the session id

- **Expected:** resume or fork opens a new run; the parent link is set only if the harness reports it (design/intake.md §10, Q12).
- **What happened:** after `claude --continue`, SessionStart arrived with `source: resume` and the **same** `session_id` as the original session. No parent field was sent.
- **Evidence:** the three SessionStart cases of the first session in `a710c8a7` (`startup`, `compact`, `resume`) share one `session_id` and carry no parent field.
- **What changes:** for resume, the shared session id is the link. Fork (`--fork-session`) is still untested.

### L11. A scan that did not run looks like a scan that passed

- **Expected:** a loop over the changed files runs `gitleaks` on each one and prints its exit code.
- **What happened:**
  - **List not split:** zsh does not split an unquoted variable into words. `gitleaks` got every file name as one path that does not exist, and printed one result for it.
  - **Wrong exit code:** on the second try, the exit code printed was `tail`'s, from the end of a pipe, not `gitleaks`'. The output said "no leaks found", but the exit codes proved nothing.
  - Both were caught before the result was reported. The scans were run again over an explicit list of paths, reading each tool's own exit code and `trufflehog`'s summary of what it scanned.
- **Evidence:** the commands of the 2026-12-04 session (not committed).
- **What changes:**
  - a scan result names each path scanned and that tool's own exit code;
  - `trufflehog`'s count of what it scanned is read, not assumed;
  - a scan that scanned nothing is a failure, not a pass.

### L12. The transcript fields held; the code around them did not

- **Expected:** the transcript is not a documented contract, so the allow-listed fields might have drifted (design/intake.md §12).
- **What happened:**
  - **Fields held:** every assistant line in the capture transcripts, in both sessions and the subagent, had all eight allow-listed paths with the expected types. Every `uuid` is a UUID, every `timestamp` is ISO 8601 in UTC, and every model is a plain model id. Only field names, types and value shapes were read, never content.
  - **List not used:** the code did not read through its own allow-list. `ALLOW_LIST` was a constant that nothing used, and the paths were written out again in `extract_turn` (M2-CR-SES-7).
  - **Any text copied:** it copied any string in `uuid`, `timestamp` or `model`, up to 128 characters. A prompt placed there would have reached a record (M2-CR-SES-9).
  - **Other usage fields:** the `usage` object also carries fields we never read, such as service tier, speed, cache detail and server tool use.
- **Evidence:** commit `f716b056`; tests `test_extraction_reads_only_the_allow_list`, `test_text_fields_of_another_shape_are_unknown`, `test_real_model_ids_are_kept`.
- **What changes:**
  - extraction reads only through `ALLOW_LIST`;
  - a `uuid`, `timestamp` or `model` of any other shape, or one the redactor would change, is `unknown` and marks the turn as drifted;
  - test fixtures now use real-shaped ids.
- **Does not prove:** shapes for providers we did not capture, such as Bedrock or Vertex model ids. They are allowed by the pattern but were not seen.

## 2026-12-05 — 0.1.0-M3 decide and its code review (#279)

Six independent reviews of the decide code, plus findings made while merging. 49 findings: 3 critical, 9 high, 19 medium, 18 low. All 49 fixed, each with a test that failed first. Full list: [codereview-log.md](../wbs/v0.1.0/codereview-log.md#010-m3).

### L13. A shell line has more than one reading

- **Expected:** after M2's fixes (L1), the shell splitter would find every command in a line.
- **What happened:** the three critical findings were ways to hide a command from the policy. In each, the dispatcher read the line one way and the shell another:
  - a `#` after an escaped blank, a CR or a line continuation started a comment for the dispatcher, but not for bash or zsh;
  - inside `$'...'`, `\'` does not end the quote, but the dispatcher ended it there;
  - the heredoc delimiter was matched by a prefix (`EOF` of `EOF+x`), so lines the shell runs were read as heredoc body.

  Two high findings came from shells that disagree with each other. `&>` is one redirect in bash but "background, then redirect" in dash. And the fd in `2>/dev/null` became the command word.
- **Evidence:** M3-CR-REF-1 to REF-5; commits `ff3e874d`, `8d5c3d7c`, `5355c127`, `41dfdc3d`, `faae9092`.
- **What changes:** where shells read a form differently, the dispatcher keeps the segments of every reading (`&>`) or refuses the line (`$'...'` with a backslash, a delimiter it cannot match exactly, `<<` inside `(( ))`). A refused line is `unknown.unknown`, and decide denies it.
- **Does not prove:** that no other form is read differently. Each new form is a gap until a test names it.

### L14. A budget measured after the fact timed work that happens once

- **Expected:** a 50 ms evaluation budget (Q17) only catches pathological policies; a normal decision takes about 1 ms.
- **What happened:** CI failed twice on a cold first decision, denied `evaluation_timeout` when it should ask. The first time, loading and parsing the policy was inside the budget (run 47489213906, five test legs). The second time, opening a fresh store's registry, which creates the SQLite file, was inside it (run 47494284359, the no-network and macOS 3.11 jobs). Locally both fit in 50 ms; slow CI disks did not.
- **Evidence:** commits `2c3f71ea`, `6b239c99`; tests `test_loading_the_policy_is_not_counted_against_the_budget`, `test_opening_the_session_store_is_not_counted_against_the_budget`.
- **What changes:** loading settings and policy, and opening the session store, the request builder and Cedar, are timed as loading, outside the budget. A failure there still denies.
- **Does not prove:** that no real decision times out on a loaded machine. The macOS bench legs counted 3 to 9 `evaluation_timeout` decisions in 21,570, over every pass, the 84-pair stress pass included (`tests/results/bench/`).

### L15. A rule that never matches is a silent allow

- **Expected:** if the policy loads, every rule in it applies.
- **What happened:** several rules loaded cleanly and then never matched:
  - once `policy init` declared a tool, its calls became `DeclaredTool::"x"`, so an owner forbid on `Tool::"x"` stopped matching, and the generated permit allowed the call (T49-1);
  - a rule on `Tool::"DropTables"` never matches, because intake normalizes tool names (LEAD-8);
  - a lone CR ended a `//` comment for Cedar but not for the splitter, which hid a forbid from the evaluated rules (POL-1);
  - a dangling symlink named `deny.cedar` was skipped without an error (POL-2);
  - `gate.self_protect` did not cover `fs.copy` (LEAD-3).
- **Evidence:** commits `7b4a3904`, `d25117a0`, `a88a98c9`, `dfdfe66c`, `6b3f9dab`.
- **What changes:**
  - Owner decision: declared calls stay `Tool::"x"`, with `DeclaredTool::"x"` as parent, so rules on either keep matching.
  - A comparison that can never be true (`== DeclaredTool`) does not load.
  - `check` names a `Tool` id that no call can carry.
  - A policy file that is not a regular file denies every call.
- **Does not prove:** that every never-matching form is caught. Cedar validation catches type errors, not rules that are always false.

### L16. A native parser crash is not an exception

- **Expected:** a malformed policy is `policy_unavailable`: decide denies and `check` names the line.
- **What happened:** deeply nested policy text overflowed the stack of Cedar's Rust parser, which killed the process (SIGSEGV) inside `decide` and inside `check`. A rule with 64 or more chained `||` terms parsed, then failed the binding's JSON rebuild with a bare `ValueError`, so every call was `engine_unavailable`.
- **Evidence:** M3-CR-ENG-2, ENG-4; commits `16db7a93`, `62f45030`; the subprocess tests crash with exit -11 when the limits are switched off.
- **What changes:** nesting and depth are checked before Cedar sees the text (32 brackets, 128 levels, and the rebuild depth), and a rule over a limit is refused with its line.
- **Does not prove:** safety on thread stacks under 512 KiB, which the limits were not measured on.

### L17. Tests that cannot fail

- **Expected:** a passing test means the behaviour it names holds.
- **What happened:** four tests passed whatever the code did:
  - the preset helper never checked the outcome, so a decision denied `evaluation_timeout` passed as "decided by the preset";
  - the `default_decider` thread test passed with its lock removed;
  - the pipeline's pre-decision policy read could be deleted and nothing failed;
  - G3 gave the engine the oracle's own default instead of loading the shipped preset.
- **Evidence:** commits `c8bf25c5`, `a09c1c79`, `888d50a7`, `a2fab352`. Each fix was proven by making the old code fail the new test.
- **What changes:** a test of a guard is checked by removing the guard. A helper that says "decided" must check the outcome and that the reason is not a failure code.

### L18. A scan inside a chained command did not stop the commit

- **Expected:** `scan && commit` commits only when both scanners exit 0.
- **What happened:** the scanners ran inside `bash -c '...'`, and the last command in that script was `echo`, so the script exited 0 even though `trufflehog` exited 183. The commit and push went ahead before anyone read the result. The hit was an old, made-up example URL already in an M1 row of the review log, not a new secret. But the gate did not work.
- **Evidence:** the commands of the 2026-12-05 session (not committed); the URL is in the M1 section of `docs/wbs/v0.1.0/codereview-log.md`, added in `46ed3077`.
- **What changes:** each scanner's exit code is tested on its own (`[ $G -eq 0 ] && [ $T -eq 0 ]`) before `git commit` runs. A wrapper's exit code is never taken as a scanner's.
