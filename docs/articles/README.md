# agentgovern — Article seedlings

Ideas for articles about building agentgovern: hooks, angles, and the evidence each one would need. They are **seedlings**, not drafts.

**Rules (same as the PRDs):**
- No number appears in an article unless it comes from a committed file.
- Every article says what it does not prove.
- Learnings are added as the build happens, never back-filled.

## Ideas

| # | Working title | Hook | Evidence to draw on | Status |
|---|---|---|---|---|
| A1 | The signature that proved nothing | "An audit log signed with a fresh key every time proves integrity, not who signed it." | [PRD 20](../prd/20-keys-and-trust.md) | seedling |
| A2 | One meaning per exit code | "A script cannot read an exit status unless every command means the same thing by it." | [PRD 19](../prd/19-cli-exit-codes-errors-config.md) §2 | seedling |
| A3 | Tombstones that keep the chain | "How to erase evidence for privacy without breaking a hash chain, and why the act of erasing must itself be evidence." | [PRD 14](../prd/14-data-model.md), [PRD 21](../prd/21-retention-holds-erasure.md) | seedling |
| A4 | Numbers from the disk, prose from people | "Recompute every count from committed results at read time, and audit every number in the prose against the disk." | [PRD 18](../prd/18-standards-and-claims.md) | seedling |
| A5 | Agent security that works without hooks | "What you can guard inline depends on the harness. What you can stop does not." | [PRD 02](../prd/02-architecture.md) §6; [PRD 22](../prd/22-evidence-completeness.md) | seedling |
| A6 | Approvals that can't be replayed | "An approval for one action must never release another: action binding, claims, quorums, no self-approval." | [PRD 23](../prd/23-approver-identity-and-authority.md) | seedling |
| A7 | The agent never sees the key | "References in context, scoped credentials at egress, and a revoke that finishes in a second." | [PRD 05](../prd/05-features.md) §4.2–4.3 | seedling: needs the build |
| A8 | A stop that proves itself | "Pause, quarantine, kill; block new first; evidence before termination; a receipt that lists what survived." | [PRD 05](../prd/05-features.md) §4.4 | seedling: needs the build |
| A9 | Grading a defence by its own log | "A defence that logs 'denied' while the bytes reach the sink. Why attack verdicts need independent witnesses." | [PRD 05](../prd/05-features.md) §7 | seedling: needs the build |
| A10 | One flow, not five tools | "Why decide, approve, enforce and record only work when they share one action, one id and one ledger." | [PRD 01](../prd/01-why.md) §2 | seedling |

## Learnings (added as the build happens)

Each entry records the date, what we expected, what actually happened, the evidence (commit, results file or test), and what changes because of it. The entries live in [learnings.md](learnings.md).

| Date | Source | Entries |
|---|---|---|
| 2026-12-04 | 0.1.0-M2 code review (#252) | L1–L5 |
| 2026-12-04 | First real Claude Code capture (#244) | L6–L11 |
